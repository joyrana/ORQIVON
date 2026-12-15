"""Knowledge graph: traceability queries, sync status, export, and GraphRAG questions (ADR-0007)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from agentic_sdlc.api.deps import DB, CurrentPrincipal, project_permission
from agentic_sdlc.audit import service as audit
from agentic_sdlc.knowledge import projection, service, traceability
from agentic_sdlc.knowledge.ontology import ontology_turtle
from agentic_sdlc.orm import Project

router = APIRouter(tags=["knowledge"])

Read = Annotated[Project, Depends(project_permission("project.read"))]
Manage = Annotated[Project, Depends(project_permission("project.update"))]
Ref = Annotated[str, Query(min_length=1, max_length=200, description="Key (REQ-12), record id or IRI")]
Depth = Annotated[int, Query(ge=1, le=traceability.MAX_DEPTH)]


@router.get("/knowledge/ontology", response_class=PlainTextResponse, include_in_schema=True)
def get_ontology(_: CurrentPrincipal) -> PlainTextResponse:
    """The ORQIVON SDLC ontology (OWL, Turtle). Load it into TrustGraph's ontology editor (BYOO)."""
    return PlainTextResponse(ontology_turtle(), media_type="text/turtle")


@router.get("/projects/{project_id}/knowledge/status")
def get_status(project: Read, db: DB) -> dict[str, Any]:
    return service.status(db, project.id)


@router.get("/projects/{project_id}/knowledge/trace")
def get_trace(project: Read, db: DB, ref: Ref, depth: Depth = traceability.MAX_DEPTH) -> dict[str, Any]:
    """Upstream: the work, requirements and source documents behind an artifact."""
    return traceability.trace(projection.build(db, project.id), ref, max_depth=depth)


@router.get("/projects/{project_id}/knowledge/impact")
def get_impact(project: Read, db: DB, ref: Ref, depth: Depth = traceability.MAX_DEPTH) -> dict[str, Any]:
    """Downstream: everything affected if the artifact changes."""
    return traceability.impact(projection.build(db, project.id), ref, max_depth=depth)


@router.get("/projects/{project_id}/knowledge/gaps")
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
