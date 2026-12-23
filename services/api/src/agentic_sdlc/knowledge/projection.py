"""Project one project's records onto the ORQIVON SDLC ontology.

The projection is a pure function of the database: the same records always give the same triples
and the same content hash, so a sync can skip unchanged graphs and re-running it is harmless.

What goes in: identifiers, keys, titles, statements, statuses, priorities, versions, confidence,
source locators and the links between artifacts. What never goes in: document bodies, normalized
blocks, diffs, test logs, prompts, secrets, findings detail or anything a skill marked sensitive.
Long text is truncated to `knowledge_max_literal_chars`.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.knowledge.ontology import ID_NS, NS, TYPES, node_iri, vocabulary
from agentic_sdlc.knowledge.rdf import RDF_TYPE, RDFS_LABEL, XSD, Graph, Term, Triple
from agentic_sdlc.orm import (
    AcceptanceCriterion,
    ArchitectureDecisionRecord,
    ArchitectureProposal,
    BacklogDependency,
    BacklogItem,
    BusinessRule,
    CodeChange,
    Defect,
    Deployment,
    DocumentVersion,
    ImplementationPlan,
    OpenQuestion,
    Project,
    Release,
    Requirement,
    SecurityScan,
    SourceDocument,
    TestRun,
    VerificationResult,
    WorkflowEvent,
    WorkflowRun,
)
from agentic_sdlc.orm.backlog import backlog_item_criteria, backlog_item_requirements

BACKLOG_CLASSES = {
    "epic": "Epic",
    "feature": "Feature",
    "story": "Story",
    "task": "Task",
    "bug": "Bug",
    "enhancement": "Enhancement",
}


@dataclass
class Node:
    iri: str
    type: str
    key: str | None = None
    title: str | None = None
    status: str | None = None


@dataclass
class ProjectGraph:
    project_id: uuid.UUID
    graph: Graph
    nodes: dict[str, Node] = field(default_factory=dict)
    # (subject iri, ontology property local name, object iri) for every object property
    edges: list[tuple[str, str, str]] = field(default_factory=list)
    source_seq: int = 0
    truncated: bool = False

    @property
    def content_hash(self) -> str:
        return self.graph.content_hash()


class _Builder:
    def __init__(self, project_id: uuid.UUID) -> None:
        self.vocab = vocabulary()
        settings = get_settings()
        self.max_chars = settings.knowledge_max_literal_chars
        self.max_triples = settings.knowledge_max_triples
        self.out = ProjectGraph(project_id=project_id, graph=Graph())
        self.project_iri = node_iri("project", project_id)

    def _add(self, s: str, p: str, o: Term) -> None:
        if len(self.out.graph) >= self.max_triples:
            self.out.truncated = True
            return
        self.out.graph.add(Triple(Term.iri(s), Term.iri(p), o))

    def node(
        self,
        type_: str,
        id_: uuid.UUID,
        *,
        cls: str | None = None,
        key: str | None = None,
        title: str | None = None,
        status: str | None = None,
    ) -> str:
        iri = node_iri(type_, id_)
        self.out.nodes[iri] = Node(iri, type_, key, title, status)
        self._add(iri, RDF_TYPE, Term.iri(self.vocab.term(cls or TYPES[type_])))
        if type_ != "project":
            self.link(iri, "inProject", self.project_iri)
        label = " ".join(x for x in (key, title) if x) or None
        if label:
            self._add(iri, RDFS_LABEL, Term.literal(self._clip(label)))
        if key:
            self.data(iri, "key", key)
        if title:
            self.data(iri, "title", title)
        if status:
            self.data(iri, "status", status)
        return iri

    def link(self, s: str, prop: str, o: str | None) -> None:
        if o is None:
            return
        if prop not in self.vocab.object_properties:
            raise KeyError(f"orq:{prop} is not an object property in the ontology")
        self._add(s, NS + prop, Term.iri(o))
        self.out.edges.append((s, prop, o))

    def data(self, s: str, prop: str, value: Any) -> None:
        if value is None or value == "":
            return
        if prop not in self.vocab.datatype_properties:
            raise KeyError(f"orq:{prop} is not a datatype property in the ontology")
        if isinstance(value, datetime):
            term = Term.literal(value.isoformat(), XSD + "dateTime")
        elif isinstance(value, dict | list):
            term = Term.literal(self._clip(json.dumps(value, sort_keys=True, default=str)))
        elif isinstance(value, str):
            term = Term.literal(self._clip(value))
        else:
            term = Term.literal(value)
        self._add(s, NS + prop, term)

    def _clip(self, text: str) -> str:
        return text if len(text) <= self.max_chars else text[: self.max_chars - 1] + "…"


def _ref(type_: str, id_: uuid.UUID | None) -> str | None:
    return node_iri(type_, id_) if id_ is not None else None


def build(db: Session, project_id: uuid.UUID) -> ProjectGraph:
    """The knowledge graph of one project, from its current records."""
    project = db.get(Project, project_id)
    if project is None:
        raise LookupError(f"project {project_id} not found")
    b = _Builder(project_id)
    b.out.source_seq = int(
        db.scalar(
            select(func.coalesce(func.max(WorkflowEvent.seq), 0)).where(
                WorkflowEvent.project_id == project_id
            )
        )
        or 0
    )
    b.node("project", project_id, title=project.name)

    for d in db.scalars(select(SourceDocument).where(SourceDocument.project_id == project_id)):
        diri = b.node("document", d.id, title=d.title)
        b.data(diri, "kind", d.kind)
    versions = db.execute(
        select(DocumentVersion, SourceDocument.id)
        .join(SourceDocument, SourceDocument.id == DocumentVersion.document_id)
        .where(SourceDocument.project_id == project_id)
    ).all()
    for v, doc_id in versions:
        viri = b.node("document_version", v.id, title=v.original_filename, status=v.status)
        b.data(viri, "version", v.version)
        b.data(viri, "sha256", v.sha256)
        b.link(viri, "versionOf", node_iri("document", doc_id))

    def provenance(iri: str, row: Any) -> None:
        b.link(iri, "derivedFrom", _ref("document_version", row.document_version_id))
        if row.locator:
            b.data(iri, "sourceLocator", row.locator)
        b.data(iri, "extractionMethod", row.extraction_method)
        b.data(iri, "confidence", float(row.confidence) if row.confidence is not None else None)

    for r in db.scalars(select(Requirement).where(Requirement.project_id == project_id)):
        iri = b.node("requirement", r.id, key=r.key, title=r.title, status=r.status)
        b.data(iri, "statement", r.statement)
        b.data(iri, "kind", r.kind)
        b.data(iri, "priority", r.priority)
        b.data(iri, "version", r.version)
        b.data(iri, "updatedAt", r.updated_at)
        provenance(iri, r)
    for c in db.scalars(select(AcceptanceCriterion).where(AcceptanceCriterion.project_id == project_id)):
        iri = b.node("criterion", c.id, key=c.key, title=c.text[:200], status=c.status)
        b.data(iri, "statement", c.text)
        b.data(iri, "version", c.version)
        req = node_iri("requirement", c.requirement_id)
        b.link(iri, "criterionOf", req)
        b.link(req, "hasCriterion", iri)
        provenance(iri, c)
    for rule in db.scalars(select(BusinessRule).where(BusinessRule.project_id == project_id)):
        iri = b.node("rule", rule.id, key=rule.key)
        b.data(iri, "statement", rule.statement)
        b.data(iri, "version", rule.version)
        b.link(iri, "constrains", _ref("requirement", rule.requirement_id))
        provenance(iri, rule)
    for q in db.scalars(select(OpenQuestion).where(OpenQuestion.project_id == project_id)):
        iri = b.node("question", q.id, title=q.question[:200], status=q.status)
        b.data(iri, "statement", q.question)
        b.data(iri, "kind", q.kind)
        b.link(iri, "raisedAgainst", _ref("requirement", q.requirement_id))
        provenance(iri, q)

    items = list(db.scalars(select(BacklogItem).where(BacklogItem.project_id == project_id)))
    item_ids = {i.id for i in items}
    for i in items:
        iri = b.node(
            "backlog_item",
            i.id,
            cls=BACKLOG_CLASSES.get(i.kind, "BacklogItem"),
            key=i.key,
            title=i.title,
            status=i.status,
        )
        b.data(iri, "kind", i.kind)
        b.data(iri, "priority", str(i.priority))
        b.data(iri, "version", i.version)
        b.link(iri, "childOf", _ref("backlog_item", i.parent_id))
        b.link(iri, "producedInRun", _ref("run", i.run_id))
    if item_ids:
        for item_id, req_id in db.execute(
            select(
                backlog_item_requirements.c.backlog_item_id, backlog_item_requirements.c.requirement_id
            ).where(backlog_item_requirements.c.backlog_item_id.in_(item_ids))
        ):
            b.link(node_iri("backlog_item", item_id), "implements", node_iri("requirement", req_id))
        for item_id, crit_id in db.execute(
            select(
                backlog_item_criteria.c.backlog_item_id, backlog_item_criteria.c.acceptance_criterion_id
            ).where(backlog_item_criteria.c.backlog_item_id.in_(item_ids))
        ):
            b.link(node_iri("backlog_item", item_id), "covers", node_iri("criterion", crit_id))
    for dep in db.scalars(select(BacklogDependency).where(BacklogDependency.project_id == project_id)):
        b.link(
            node_iri("backlog_item", dep.item_id), "dependsOn", node_iri("backlog_item", dep.depends_on_id)
        )

    for p in db.scalars(select(ArchitectureProposal).where(ArchitectureProposal.project_id == project_id)):
        iri = b.node("proposal", p.id, title=p.title, status=p.status)
        b.data(iri, "version", p.version)
        b.data(iri, "contentHash", p.content_hash)
        b.link(iri, "producedInRun", _ref("run", p.run_id))
    for a in db.scalars(
        select(ArchitectureDecisionRecord).where(ArchitectureDecisionRecord.project_id == project_id)
    ):
        iri = b.node("adr", a.id, key=f"ADR-{a.number:04d}", title=a.title, status=a.status)
        b.data(iri, "version", a.version)
        b.data(iri, "contentHash", a.content_hash)
        b.link(iri, "decidedIn", _ref("proposal", a.proposal_id))
    for plan in db.scalars(select(ImplementationPlan).where(ImplementationPlan.project_id == project_id)):
        iri = b.node("plan", plan.id, status=plan.status)
        b.data(iri, "version", plan.version)
        b.link(iri, "planFor", _ref("proposal", plan.proposal_id))
        b.link(iri, "producedInRun", _ref("run", plan.run_id))

    for run in db.scalars(select(WorkflowRun).where(WorkflowRun.project_id == project_id)):
        iri = b.node("run", run.id, title=run.definition, status=run.status)
    for cc in db.scalars(select(CodeChange).where(CodeChange.project_id == project_id)):
        iri = b.node("code_change", cc.id, title=cc.summary[:200] or None, status=cc.status)
        b.data(iri, "branch", cc.branch)
        b.data(iri, "commit", cc.head_commit)
        b.data(iri, "pullRequest", cc.pull_request_url)
        b.link(iri, "changes", node_iri("backlog_item", cc.backlog_item_id))
        b.link(iri, "producedInRun", node_iri("run", cc.run_id))
    for tr in db.scalars(select(TestRun).where(TestRun.project_id == project_id)):
        iri = b.node("test_run", tr.id, title=tr.suite, status=tr.status)
        b.data(iri, "commit", tr.commit)
        b.link(iri, "tests", _ref("code_change", tr.code_change_id))
        b.link(iri, "producedInRun", node_iri("run", tr.run_id))
    for vr in db.scalars(select(VerificationResult).where(VerificationResult.project_id == project_id)):
        iri = b.node("verification", vr.id, status=vr.status)
        b.data(iri, "confidence", float(vr.confidence))
        b.link(iri, "verifies", node_iri("criterion", vr.acceptance_criterion_id))
        b.link(iri, "producedInRun", node_iri("run", vr.run_id))
    for df in db.scalars(select(Defect).where(Defect.project_id == project_id)):
        iri = b.node("defect", df.id, title=df.title, status=df.status)
        b.data(iri, "severity", df.severity)
        b.link(iri, "foundIn", _ref("backlog_item", df.source_item_id))
        b.link(iri, "trackedBy", _ref("backlog_item", df.backlog_item_id))
        b.link(iri, "violates", _ref("requirement", df.requirement_id))
        b.link(iri, "violates", _ref("criterion", df.acceptance_criterion_id))
        b.link(iri, "introducedBy", _ref("code_change", df.code_change_id))
        b.link(iri, "detectedBy", _ref("test_run", df.test_run_id))
        b.link(iri, "producedInRun", node_iri("run", df.run_id))
    for sc in db.scalars(select(SecurityScan).where(SecurityScan.project_id == project_id)):
        iri = b.node("security_scan", sc.id, status=sc.status)
        b.data(iri, "commit", sc.head_commit)
        b.link(iri, "producedInRun", node_iri("run", sc.run_id))
    for rel in db.scalars(select(Release).where(Release.project_id == project_id)):
        iri = b.node("release", rel.id, key=rel.version_label, status=rel.status)
        b.data(iri, "commit", rel.commit)
        b.data(iri, "sha256", rel.artifact_sha256)
        b.link(node_iri("run", rel.run_id), "releasedIn", iri)
    for dp in db.scalars(select(Deployment).where(Deployment.project_id == project_id)):
        iri = b.node("deployment", dp.id, title=dp.environment, status=dp.status)
        b.data(iri, "environment", dp.environment)
        b.link(iri, "deploys", node_iri("release", dp.release_id))

    # Links to records outside the project (or deleted) must not dangle into nowhere.
    known = set(b.out.nodes)
    b.out.edges = [e for e in b.out.edges if e[0] in known and e[2] in known]
    b.out.graph = Graph(
        t
        for t in b.out.graph
        if t.s.value in known
        and not (t.o.kind == "iri" and t.o.value.startswith(ID_NS) and t.o.value not in known)
    )
    return b.out
