"""Traceability over a project graph: provenance (trace), change impact (impact) and coverage gaps.

Computed locally from the projection, so the answers are exact, current and available whether or
not TrustGraph is configured or reachable. Walks are bounded in depth and size.
"""

from __future__ import annotations

import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any

from agentic_sdlc.core.errors import NotFound, ValidationFailed
from agentic_sdlc.knowledge.ontology import parse_node_iri
from agentic_sdlc.knowledge.projection import ProjectGraph

# Edge (subject -p-> object) where the subject depends on the object: when the object changes, the
# subject is affected. Impact walks these backwards; trace walks them forwards.
DEPENDS_ON_OBJECT = frozenset(
    {
        "derivedFrom",
        "criterionOf",
        "constrains",
        "raisedAgainst",
        "childOf",
        "implements",
        "covers",
        "dependsOn",
        "decidedIn",
        "planFor",
        "changes",
        "tests",
        "verifies",
        "foundIn",
        "violates",
        "introducedBy",
        "detectedBy",
        "deploys",
        "versionOf",
    }
)
# Edge where the object depends on the subject (work produced in a run flows into its release).
DEPENDS_ON_SUBJECT = frozenset({"producedInRun", "releasedIn"})

MAX_DEPTH = 8
MAX_NODES = 500


@dataclass
class Hit:
    iri: str
    depth: int
    via: list[str]  # predicate path from the start node
    parent: str | None = None  # the node it was reached from

    def to_dict(self, g: ProjectGraph) -> dict[str, Any]:
        n = g.nodes[self.iri]
        parsed = parse_node_iri(self.iri)
        return {
            "iri": self.iri,
            "type": n.type,
            "id": str(parsed[1]) if parsed else None,
            "key": n.key,
            "title": n.title,
            "status": n.status,
            "depth": self.depth,
            "via": self.via,
            "parent": self.parent,
        }


def resolve(g: ProjectGraph, ref: str) -> str:
    """A node IRI from an IRI, a record UUID or a human key (REQ-12, STORY-3, ADR-0002)."""
    ref = ref.strip()
    if ref in g.nodes:
        return ref
    try:
        rid = uuid.UUID(ref)
    except ValueError:
        rid = None
    if rid is not None:
        hits = [iri for iri in g.nodes if iri.endswith(f":{rid}")]
    else:
        hits = [iri for iri, n in g.nodes.items() if n.key and n.key.lower() == ref.lower()]
    if not hits:
        raise NotFound(f"no artifact '{ref}' in this project's knowledge graph")
    if len(hits) > 1:
        raise ValidationFailed(f"'{ref}' is ambiguous ({len(hits)} matches); use the record id")
    return hits[0]


def _walk(g: ProjectGraph, start: str, *, downstream: bool, max_depth: int, max_nodes: int) -> dict[str, Any]:
    out_edges: dict[str, list[tuple[str, str]]] = {}
    for s, p, o in g.edges:
        if p in DEPENDS_ON_OBJECT:
            src, dst = (o, s) if downstream else (s, o)
        elif p in DEPENDS_ON_SUBJECT:
            src, dst = (s, o) if downstream else (o, s)
        else:
            continue
        out_edges.setdefault(src, []).append((p, dst))

    seen: dict[str, Hit] = {start: Hit(start, 0, [])}
    queue: deque[str] = deque([start])
    truncated = False
    while queue:
        cur = queue.popleft()
        hit = seen[cur]
        if hit.depth >= max_depth:
            continue
        for p, nxt in sorted(out_edges.get(cur, [])):
            if nxt in seen:
                continue
            if len(seen) > max_nodes:
                truncated = True
                break
            seen[nxt] = Hit(nxt, hit.depth + 1, [*hit.via, p], cur)
            queue.append(nxt)
    results = sorted((h for h in seen.values() if h.iri != start), key=lambda h: (h.depth, h.iri))
    by_type: dict[str, int] = {}
    for h in results:
        t = g.nodes[h.iri].type
        by_type[t] = by_type.get(t, 0) + 1
    return {
        "start": Hit(start, 0, []).to_dict(g),
        "direction": "downstream" if downstream else "upstream",
        "count": len(results),
        "by_type": dict(sorted(by_type.items())),
        "truncated": truncated,
        "results": [h.to_dict(g) for h in results],
    }


def impact(
    g: ProjectGraph, ref: str, *, max_depth: int = MAX_DEPTH, max_nodes: int = MAX_NODES
) -> dict[str, Any]:
    """Everything affected if `ref` changes: criteria, rules, work items, code, tests, releases."""
    return _walk(g, resolve(g, ref), downstream=True, max_depth=max_depth, max_nodes=max_nodes)


def trace(
    g: ProjectGraph, ref: str, *, max_depth: int = MAX_DEPTH, max_nodes: int = MAX_NODES
) -> dict[str, Any]:
    """Where `ref` comes from: the work, requirements and source documents behind it."""
    return _walk(g, resolve(g, ref), downstream=False, max_depth=max_depth, max_nodes=max_nodes)


def gaps(g: ProjectGraph) -> dict[str, Any]:
    """Coverage gaps a reviewer or the release-readiness skill should see."""
    incoming: dict[tuple[str, str], set[str]] = {}
    for s, p, o in g.edges:
        incoming.setdefault((o, p), set()).add(s)

    def nodes(type_: str) -> list[str]:
        return sorted(i for i, n in g.nodes.items() if n.type == type_)

    def brief(iri: str) -> dict[str, Any]:
        n = g.nodes[iri]
        return {"iri": iri, "key": n.key, "title": n.title, "status": n.status}

    live_requirements = [
        r for r in nodes("requirement") if g.nodes[r].status not in ("rejected", "superseded")
    ]
    unimplemented = [r for r in live_requirements if not incoming.get((r, "implements"))]
    criteria = nodes("criterion")
    uncovered = [c for c in criteria if not incoming.get((c, "covers"))]
    unverified = [
        c
        for c in criteria
        if not any(g.nodes[v].status == "verified" for v in incoming.get((c, "verifies"), set()))
    ]
    outgoing_impl = {s for s, p, _ in g.edges if p in ("implements", "covers")}
    orphan_work = [
        i
        for i in nodes("backlog_item")
        if g.nodes[i].type == "backlog_item"
        and i not in outgoing_impl
        and not any(p == "childOf" and s == i for s, p, _ in g.edges)
        and g.nodes[i].status not in ("cancelled", "done")
    ]
    open_questions = [q for q in nodes("question") if g.nodes[q].status == "open"]
    open_defects = [d for d in nodes("defect") if g.nodes[d].status == "open"]
    return {
        "requirements_without_work": [brief(i) for i in unimplemented],
        "criteria_without_work": [brief(i) for i in uncovered],
        "criteria_not_verified": [brief(i) for i in unverified],
        "work_without_requirement": [brief(i) for i in orphan_work],
        "open_questions": [brief(i) for i in open_questions],
        "open_defects": [brief(i) for i in open_defects],
        "summary": {
            "requirements": len(live_requirements),
            "requirements_without_work": len(unimplemented),
            "criteria": len(criteria),
            "criteria_not_verified": len(unverified),
            "open_questions": len(open_questions),
            "open_defects": len(open_defects),
        },
    }
