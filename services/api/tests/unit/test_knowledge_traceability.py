"""Trace, impact and gaps over a hand-built project graph (no database)."""

from __future__ import annotations

import uuid

import pytest

from agentic_sdlc.core.errors import NotFound, ValidationFailed
from agentic_sdlc.knowledge import traceability
from agentic_sdlc.knowledge.ontology import node_iri
from agentic_sdlc.knowledge.projection import Node, ProjectGraph
from agentic_sdlc.knowledge.rdf import Graph


class G:
    def __init__(self) -> None:
        self.g = ProjectGraph(project_id=uuid.uuid4(), graph=Graph())

    def n(self, type_: str, key: str | None = None, status: str | None = None) -> str:
        iri = node_iri(type_, uuid.uuid4())
        self.g.nodes[iri] = Node(iri, type_, key=key, title=key, status=status)
        return iri

    def e(self, s: str, p: str, o: str) -> None:
        self.g.edges.append((s, p, o))


@pytest.fixture
def chain() -> tuple[G, dict[str, str]]:
    """BRD -> REQ-1 -> AC-1; STORY-1 implements REQ-1, covers AC-1; TASK-1 child; STORY-2 depends on
    STORY-1; code change on STORY-1, tested and released; verification of AC-1."""
    t = G()
    ids = {
        "doc": t.n("document_version", "brd.docx"),
        "req": t.n("requirement", "REQ-1", "approved"),
        "req2": t.n("requirement", "REQ-2", "approved"),
        "ac": t.n("criterion", "AC-1"),
        "rule": t.n("rule", "BR-1"),
        "story": t.n("backlog_item", "STORY-1", "ready"),
        "task": t.n("backlog_item", "TASK-1", "ready"),
        "story2": t.n("backlog_item", "STORY-2", "ready"),
        "orphan": t.n("backlog_item", "STORY-9", "ready"),
        "run": t.n("run", None, "completed"),
        "cc": t.n("code_change", None, "applied"),
        "test": t.n("test_run", None, "passed"),
        "ver": t.n("verification", None, "failed"),
        "rel": t.n("release", "1.0.0", "candidate"),
        "dep": t.n("deployment", "staging", "succeeded"),
        "q": t.n("question", None, "open"),
    }
    e = t.e
    e(ids["req"], "derivedFrom", ids["doc"])
    e(ids["ac"], "criterionOf", ids["req"])
    e(ids["req"], "hasCriterion", ids["ac"])  # inverse: must not create a second path
    e(ids["rule"], "constrains", ids["req"])
    e(ids["q"], "raisedAgainst", ids["req"])
    e(ids["story"], "implements", ids["req"])
    e(ids["story"], "covers", ids["ac"])
    e(ids["task"], "childOf", ids["story"])
    e(ids["story2"], "dependsOn", ids["story"])
    e(ids["cc"], "changes", ids["story"])
    e(ids["cc"], "producedInRun", ids["run"])
    e(ids["test"], "tests", ids["cc"])
    e(ids["ver"], "verifies", ids["ac"])
    e(ids["run"], "releasedIn", ids["rel"])
    e(ids["dep"], "deploys", ids["rel"])
    return t, ids


def test_impact_of_a_requirement_reaches_code_tests_and_releases(chain) -> None:  # type: ignore[no-untyped-def]
    t, ids = chain
    out = traceability.impact(t.g, "REQ-1")
    hit = {r["iri"]: r for r in out["results"]}
    for k in ("ac", "rule", "q", "story", "task", "story2", "cc", "test", "ver", "run", "rel", "dep"):
        assert ids[k] in hit, k
    assert ids["doc"] not in hit and ids["req2"] not in hit and ids["orphan"] not in hit
    assert hit[ids["story"]]["via"] == ["implements"]
    assert hit[ids["dep"]]["via"][-2:] == ["releasedIn", "deploys"]
    assert out["by_type"]["backlog_item"] == 3
    assert out["start"]["key"] == "REQ-1" and out["truncated"] is False


def test_trace_of_a_deployment_reaches_the_source_document(chain) -> None:  # type: ignore[no-untyped-def]
    t, ids = chain
    out = traceability.trace(t.g, ids["dep"])
    found = {r["iri"] for r in out["results"]}
    assert {ids["rel"], ids["run"], ids["cc"], ids["story"], ids["req"], ids["ac"], ids["doc"]} <= found
    assert ids["story2"] not in found  # dependents are downstream, not provenance


def test_depth_and_size_limits(chain) -> None:  # type: ignore[no-untyped-def]
    t, _ids = chain
    shallow = traceability.impact(t.g, "REQ-1", max_depth=1)
    assert {r["depth"] for r in shallow["results"]} == {1}
    capped = traceability.impact(t.g, "REQ-1", max_nodes=2)
    assert capped["truncated"] is True and capped["count"] <= 3


def test_resolve_by_key_id_and_iri_with_clear_errors(chain) -> None:  # type: ignore[no-untyped-def]
    t, ids = chain
    rid = ids["req"].rsplit(":", 1)[1]
    assert traceability.resolve(t.g, "req-1") == ids["req"]
    assert traceability.resolve(t.g, rid) == ids["req"]
    assert traceability.resolve(t.g, ids["req"]) == ids["req"]
    with pytest.raises(NotFound):
        traceability.resolve(t.g, "REQ-404")
    t.n("requirement", "REQ-1")
    with pytest.raises(ValidationFailed):
        traceability.resolve(t.g, "REQ-1")


def test_gaps(chain) -> None:  # type: ignore[no-untyped-def]
    t, ids = chain
    gaps = traceability.gaps(t.g)
    keys = lambda k: {g["iri"] for g in gaps[k]}  # noqa: E731
    assert keys("requirements_without_work") == {ids["req2"]}
    assert keys("criteria_not_verified") == {ids["ac"]}  # its only verification failed
    assert ids["orphan"] in keys("work_without_requirement")
    assert ids["task"] not in keys("work_without_requirement")  # covered through its parent
    assert keys("open_questions") == {ids["q"]}
    assert gaps["summary"]["requirements"] == 2
