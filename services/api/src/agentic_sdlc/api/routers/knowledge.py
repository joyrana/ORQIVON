"""Knowledge graph: traceability queries, sync status, export, and GraphRAG questions (ADR-0007)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from agentic_sdlc.api.deps import DB, CurrentPrincipal, project_permission
from agentic_sdlc.audit import service as audit
from agentic_sdlc.knowledge import domains, projection, service, traceability
from agentic_sdlc.knowledge.ontology import ontology_turtle
from agentic_sdlc.orm import Project

router = APIRouter(tags=["knowledge"])

Read = Annotated[Project, Depends(project_permission("project.read"))]
Manage = Annotated[Project, Depends(project_permission("project.update"))]
Ref = Annotated[str, Query(min_length=1, max_length=200, description="Key (REQ-12), record id or IRI")]
Depth = Annotated[int, Query(ge=1, le=traceability.MAX_DEPTH)]


class ArtifactRef(BaseModel):
    iri: str
    key: str | None
    title: str | None
    status: str | None


class TraceNode(ArtifactRef):
    type: str
    id: str | None
    depth: int
    via: list[str] = Field(description="Relations from the start artifact to this one")
    parent: str | None = Field(description="IRI of the artifact this one was reached from")


class TraceResult(BaseModel):
    start: TraceNode
    direction: Literal["upstream", "downstream"]
    count: int
    by_type: dict[str, int]
    truncated: bool
    results: list[TraceNode]


class GapReport(BaseModel):
    requirements_without_work: list[ArtifactRef]
    criteria_without_work: list[ArtifactRef]
    criteria_not_verified: list[ArtifactRef]
    work_without_requirement: list[ArtifactRef]
    open_questions: list[ArtifactRef]
    open_defects: list[ArtifactRef]
    summary: dict[str, int]


class DomainPack(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    title: str
    description: str
    version: str
    as_of: str
    stale: bool = Field(description="Not checked for longer than KNOWLEDGE_DOMAIN_STALE_DAYS")
    concepts: int
    facts: int


@router.get("/knowledge/ontology", response_class=PlainTextResponse, include_in_schema=True)
def get_ontology(_: CurrentPrincipal) -> PlainTextResponse:
    """The ORQIVON SDLC ontology (OWL, Turtle). Load it into TrustGraph's ontology editor (BYOO)."""
    return PlainTextResponse(ontology_turtle(), media_type="text/turtle")


@router.get("/projects/{project_id}/knowledge/status")
def get_status(project: Read, db: DB) -> dict[str, Any]:
    return service.status(db, project.id)


@router.get("/projects/{project_id}/knowledge/trace", response_model=TraceResult)
def get_trace(project: Read, db: DB, ref: Ref, depth: Depth = traceability.MAX_DEPTH) -> dict[str, Any]:
    """Upstream: the work, requirements and source documents behind an artifact."""
    return traceability.trace(projection.build(db, project.id), ref, max_depth=depth)


@router.get("/projects/{project_id}/knowledge/impact", response_model=TraceResult)
def get_impact(project: Read, db: DB, ref: Ref, depth: Depth = traceability.MAX_DEPTH) -> dict[str, Any]:
    """Downstream: everything affected if the artifact changes."""
    return traceability.impact(projection.build(db, project.id), ref, max_depth=depth)


@router.get("/projects/{project_id}/knowledge/gaps", response_model=GapReport)
def get_gaps(project: Read, db: DB) -> dict[str, Any]:
    return traceability.gaps(projection.build(db, project.id))


@router.get("/projects/{project_id}/knowledge/graph.nt", response_class=PlainTextResponse)
def export_graph(project: Read, db: DB) -> PlainTextResponse:
    """The project's graph as N-Triples (for audits, SPARQL tools or loading elsewhere)."""
    g = projection.build(db, project.id)
    return PlainTextResponse(
        g.graph.ntriples(),
        media_type="application/n-triples",
        headers={"X-Content-Hash": g.content_hash, "X-Triple-Count": str(len(g.graph))},
    )


@router.post("/projects/{project_id}/knowledge/sync", status_code=202)
def request_sync(project: Manage, db: DB, principal: CurrentPrincipal) -> dict[str, str]:
    """Queue a full resync to TrustGraph now (normally automatic)."""
    service.enqueue_sync(db, project.id, force=True)
    audit.record(
        db,
        action="knowledge.sync_requested",
        actor_id=principal.user_id,
        actor_type=principal.actor_type,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
    )
    db.commit()
    return {"status": "queued" if service.enabled() else "disabled"}


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


@router.post("/projects/{project_id}/knowledge/ask")
def post_ask(project: Read, db: DB, principal: CurrentPrincipal, body: AskIn) -> dict[str, Any]:
    """A GraphRAG answer from TrustGraph over this project's graph (subject to the privacy policy)."""
    result = service.ask(db, project.id, body.question)
    audit.record(
        db,
        action="knowledge.asked",
        actor_id=principal.user_id,
        actor_type=principal.actor_type,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
        details={"question_chars": len(body.question), "collection": result["collection"]},
    )
    db.commit()
    return result


# ---------------------------------------------------------------- domain packs (ADR-0008)


@router.get("/knowledge/domains", response_model=list[DomainPack])
def list_domains(_: CurrentPrincipal, db: DB) -> list[dict[str, Any]]:
    """Installed domain packs and their TrustGraph sync status."""
    return service.domain_status(db)


@router.get("/knowledge/domains/{domain_id}")
def get_domain(domain_id: str, _: CurrentPrincipal) -> dict[str, Any]:
    """A domain pack's concepts, analyst checklists and dated rules with sources."""
    pack = domains.get(domain_id)
    return {
        **pack.summary(),
        "concepts": [c.to_dict() for c in pack.concepts.values()],
        "facts": [f.to_dict(pack.as_of) for f in pack.facts.values()],
    }


@router.get("/knowledge/domains/{domain_id}/lookup")
def lookup_domain(
    domain_id: str, _: CurrentPrincipal, term: Annotated[str, Query(min_length=1, max_length=120)]
) -> dict[str, Any]:
    pack = domains.get(domain_id)
    found = domains.lookup(pack, term)
    return {
        "concepts": [c.to_dict() for c in found],
        "facts": [f.to_dict(pack.as_of) for f in pack.facts_for({c.id for c in found})],
    }


@router.get("/knowledge/domains/{domain_id}/graph.nt", response_class=PlainTextResponse)
def export_domain(domain_id: str, _: CurrentPrincipal) -> PlainTextResponse:
    g = domains.graph(domains.get(domain_id))
    return PlainTextResponse(
        g.ntriples(),
        media_type="application/n-triples",
        headers={"X-Content-Hash": g.content_hash(), "X-Triple-Count": str(len(g))},
    )


class DomainAskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    domain: str | None = Field(default=None, max_length=63)


@router.post("/projects/{project_id}/knowledge/domain-ask")
def post_domain_ask(project: Read, db: DB, principal: CurrentPrincipal, body: DomainAskIn) -> dict[str, Any]:
    """A GraphRAG answer from a domain pack this project uses (subject to the privacy policy)."""
    result = service.domain_ask(db, project.id, body.question, domain=body.domain)
    audit.record(
        db,
        action="knowledge.domain_asked",
        actor_id=principal.user_id,
        actor_type=principal.actor_type,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
        details={"question_chars": len(body.question), "domain": result["domain"]},
    )
    db.commit()
    return result
