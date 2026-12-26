"""Tool functions. Each enforces project scoping itself; the gateway enforces the allow-list."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select

from agentic_sdlc.core.errors import NotFound
from agentic_sdlc.orm import DocumentVersion, SourceDocument
from agentic_sdlc.skills.base import SkillContext
from agentic_sdlc.skills.tools import tool


@tool("documents.read")
def documents_read(ctx: SkillContext, document_version_id: str) -> dict[str, Any]:
    """Return the normalized blocks of a document version in the caller's project."""
    row = ctx.db.execute(
        select(DocumentVersion, SourceDocument)
        .join(SourceDocument, SourceDocument.id == DocumentVersion.document_id)
        .where(
            DocumentVersion.id == uuid.UUID(document_version_id),
            SourceDocument.project_id == ctx.execution.project_id,
        )
    ).first()
    normalized = row[0].normalized if row is not None else None
    if row is None or normalized is None:
        raise NotFound("document version not found or not normalized")
    document = row[1]
    return {
        "document_kind": document.kind,
        "title": document.title,
        "blocks": normalized["blocks"],
        "metadata": normalized.get("metadata", {}),
    }


@tool("repo.read")
def repo_read(
    ctx: SkillContext, repository_id: str, op: str, path: str | None = None, rev: str | None = None
) -> dict[str, Any]:
    """Read-only repository access via git objects (default branch, or a full commit sha). Project-scoped."""
    import re

    from agentic_sdlc.core.errors import ValidationFailed
    from agentic_sdlc.execution import repo_reader
    from agentic_sdlc.orm import ProjectRepository

    repo = ctx.db.get(ProjectRepository, uuid.UUID(repository_id))
    if repo is None or repo.project_id != ctx.execution.project_id:
        raise NotFound("repository not found")
    if rev is not None and not re.match(r"^[0-9a-f]{40}$", rev):
        raise ValidationFailed("rev must be a full commit sha")
    from agentic_sdlc.projects.repositories import local_origin

    root, rev = local_origin(repo), rev or repo.default_branch
    if op == "tree":
        return {"commit": repo_reader.head_commit(root, rev), "files": repo_reader.list_files(root, rev)}
    if op == "file":
        if path is None:
            raise ValidationFailed("path is required")
        return {"path": path, "content": repo_reader.read_file(root, path, rev)}
    if op == "outline":
        if path is None:
            raise ValidationFailed("path is required")
        source = repo_reader.read_file(root, path, rev)
        return {"path": path, "symbols": repo_reader.python_symbols(source), "source": source}
    raise ValidationFailed(f"unknown op {op}")


def _project_repo(ctx: SkillContext, repository_id: str) -> Any:
    from agentic_sdlc.orm import ProjectRepository

    repo = ctx.db.get(ProjectRepository, uuid.UUID(repository_id))
    if repo is None or repo.project_id != ctx.execution.project_id:
        raise NotFound("repository not found")
    return repo


def _sample_repo(ctx: SkillContext, repository_id: str) -> Any:
    from agentic_sdlc.core.errors import ValidationFailed

    repo = _project_repo(ctx, repository_id)
    if repo.kind != "fixture":
        raise ValidationFailed("sample fixtures exist only for sample repositories")
    return repo


@tool("fixtures.read")
def fixtures_read(ctx: SkillContext, repository_id: str, kind: str, name: str | None = None) -> Any:
    """Sample-only fixture access (scripted coding scenario). Refused for non-sample repositories."""
    from agentic_sdlc.core.errors import PolicyViolation, ValidationFailed
    from agentic_sdlc.execution.coding_agents import load_scenario

    repo = _sample_repo(ctx, repository_id)
    scenario = load_scenario(repo)
    if scenario is None:
        raise PolicyViolation("fixtures are only available for sample repositories with a scenario")
    if kind == "coding_scenario":
        return {k: v for k, v in scenario.items() if k != "_dir"}
    if kind == "coding_patch":
        allowed = {a["patch"] for a in scenario["attempts"]}
        if name is None or name not in allowed:
            raise ValidationFailed("unknown patch")
        return {"name": name, "diff": (Path(scenario["_dir"]) / name).read_text()}
    raise ValidationFailed(f"unknown fixture kind {kind}")


@tool("sandbox.exec")
def sandbox_exec(ctx: SkillContext, repository_id: str, commit: str, suite: str) -> dict[str, Any]:
    """Run a test suite for `commit` in the sandbox. `acceptance`/`regression` add the QA-owned
    acceptance suite when one exists for the repository."""
    import re

    from agentic_sdlc.core.errors import ValidationFailed
    from agentic_sdlc.execution.coding_agents import acceptance_suite_dir
    from agentic_sdlc.execution.test_runner import run_suite

    if suite not in ("developer", "acceptance", "regression", "smoke"):
        raise ValidationFailed("unknown suite")
    if not re.match(r"^[0-9a-f]{40}$", commit):
        raise ValidationFailed("commit must be a full sha")
    from agentic_sdlc.execution.coding_agents import generated_suite, load_generated_suite
    from agentic_sdlc.orm import WorkflowRun
    from agentic_sdlc.projects.repositories import local_origin

    repo = _project_repo(ctx, repository_id)
    acceptance: Path | None = None
    files: dict[str, bytes] | None = None
    if suite in ("acceptance", "regression"):
        acceptance = acceptance_suite_dir(repo)
        run = ctx.db.get(WorkflowRun, ctx.execution.run_id) if ctx.execution.run_id else None
        stored = generated_suite(run.outcome) if run is not None else None
        if acceptance is None and stored is not None:
            files = load_generated_suite(stored)
    ctx.check_deadline()
    return run_suite(
        local_origin(repo),
        commit,
        acceptance_dir=acceptance,
        acceptance_files=files,
        test_config=repo.test_config,
    ).as_dict()


@tool("repo.workspace")
def repo_workspace(ctx: SkillContext, repository_id: str, commit: str, diff: str) -> dict[str, Any]:
    """Try a change in a disposable copy: apply it to `commit` and run the repository's own tests.

    Nothing is kept. `problems` lists what fails with the change and did not fail without it. The QA-owned
    acceptance suite is never part of this, so nothing about it can leak to the developer agent.
    """
    import re

    from agentic_sdlc.core.errors import ValidationFailed
    from agentic_sdlc.execution import workspace as wsmod
    from agentic_sdlc.execution.test_runner import run_suite
    from agentic_sdlc.projects.repositories import local_origin

    if not re.match(r"^[0-9a-f]{40}$", commit):
        raise ValidationFailed("commit must be a full sha")
    repo = _project_repo(ctx, repository_id)
    origin = local_origin(repo)
    ctx.check_deadline()
    ws = wsmod.open_workspace(origin, commit)
    try:
        try:
            head = wsmod.apply_and_commit(ws, diff, "Trial of a proposed change")
        except ValidationFailed as exc:
            return {"status": "error", "problems": [f"the change does not apply: {str(exc)[:300]}"]}
        after = run_suite(ws.repo, head, test_config=repo.test_config)
    finally:
        ws.cleanup()
    if after.status == "passed" or after.profile in ("none", "invalid"):
        return {"status": after.status, "problems": []}
    before = run_suite(origin, commit, test_config=repo.test_config)
    already = {c["nodeid"] for c in before.cases if c["outcome"] in ("failed", "error")}
    problems = [
        f"{c['nodeid']}: {(c.get('message') or c['outcome'])[:600]}"
        for c in after.cases
        if c["outcome"] in ("failed", "error") and c["nodeid"] not in already
    ]
    if after.status == "error" and before.status != "error":
        problems = [*after.problems, *problems]
    return {"status": after.status, "problems": problems[:20]}


@tool("security.scan")
def security_scan(
    ctx: SkillContext, repository_id: str, base_commit: str, head_commit: str
) -> dict[str, Any]:
    """Scan the change base..head under the project's security policy and accepted risks."""
    import re

    from sqlalchemy import select

    from agentic_sdlc.core.errors import ValidationFailed
    from agentic_sdlc.orm import Project, SecurityAcceptance
    from agentic_sdlc.projects.repositories import local_origin
    from agentic_sdlc.security.findings import SecurityPolicy
    from agentic_sdlc.security.scan import scan_change, validate_tools

    for c in (base_commit, head_commit):
        if not re.match(r"^[0-9a-f]{40}$", c):
            raise ValidationFailed("commits must be full shas")
    repo = _project_repo(ctx, repository_id)
    project = ctx.db.get(Project, ctx.execution.project_id)
    assert project is not None
    cfg = project.security_config or {}
    policy = SecurityPolicy.from_dict(cfg)
    accepted = set(
        ctx.db.scalars(
            select(SecurityAcceptance.fingerprint).where(SecurityAcceptance.project_id == project.id)
        )
    )
    ctx.check_deadline()
    report = scan_change(
        local_origin(repo),
        base_commit,
        head_commit,
        policy=policy,
        tools=validate_tools(cfg.get("tools")),
        accepted=accepted,
    ).as_dict()
    return {**report, "policy": {k: getattr(policy, k) for k in policy.__dataclass_fields__}}


@tool("evidence.read")
def evidence_read(ctx: SkillContext, kind: str, record_id: str) -> dict[str, Any]:
    """Read recorded evidence (test runs, code changes) belonging to the current workflow run only."""
    from agentic_sdlc.core.errors import ValidationFailed
    from agentic_sdlc.orm import CodeChange, TestRun

    if kind == "test_run":
        tr = ctx.db.get(TestRun, uuid.UUID(record_id))
        if tr is None or tr.run_id != ctx.execution.run_id:
            raise NotFound("evidence not found for this run")
        return {
            "suite": tr.suite,
            "attempt": tr.attempt,
            "status": tr.status,
            "totals": tr.totals,
            "cases": tr.cases,
            "commit": tr.commit,
            "problems": (tr.sandbox or {}).get("problems", []),
        }
    if kind == "code_change":
        cc = ctx.db.get(CodeChange, uuid.UUID(record_id))
        if cc is None or cc.run_id != ctx.execution.run_id:
            raise NotFound("evidence not found for this run")
        return {"attempt": cc.attempt, "head_commit": cc.head_commit, "files": cc.files, "status": cc.status}
    raise ValidationFailed("unknown evidence kind")


# ---------------------------------------------------------------- knowledge graph (ADR-0007)


def _project_graph(ctx: SkillContext) -> Any:
    from agentic_sdlc.knowledge import projection

    return projection.build(ctx.db, ctx.execution.project_id)


@tool("knowledge.trace")
def knowledge_trace(ctx: SkillContext, ref: str, max_depth: int = 8) -> dict[str, Any]:
    """Upstream provenance of an artifact in the caller's project (computed locally)."""
    from agentic_sdlc.knowledge import traceability

    return traceability.trace(_project_graph(ctx), ref, max_depth=max(1, min(max_depth, 8)))


@tool("knowledge.impact")
def knowledge_impact(ctx: SkillContext, ref: str, max_depth: int = 8) -> dict[str, Any]:
    """Everything downstream of an artifact in the caller's project (computed locally)."""
    from agentic_sdlc.knowledge import traceability

    return traceability.impact(_project_graph(ctx), ref, max_depth=max(1, min(max_depth, 8)))


@tool("knowledge.gaps")
def knowledge_gaps(ctx: SkillContext) -> dict[str, Any]:
    """Coverage gaps in the caller's project (computed locally)."""
    from agentic_sdlc.knowledge import traceability

    return traceability.gaps(_project_graph(ctx))


@tool("knowledge.ask")
def knowledge_ask(ctx: SkillContext, question: str) -> dict[str, Any]:
    """A GraphRAG answer from TrustGraph, subject to the model privacy policy."""
    from agentic_sdlc.knowledge import service

    return service.ask(ctx.db, ctx.execution.project_id, question)


# ---------------------------------------------------------------- domain packs (ADR-0008)


@tool("domain.lookup")
def domain_lookup(
    ctx: SkillContext, term: str | None = None, text: str | None = None, domain: str | None = None
) -> dict[str, Any]:
    """Domain knowledge from the packs the caller's project uses (local, no external service).

    term: definitions, checklists and rules for one term. text: everything the text mentions, plus
    a compact `reference` block for a model prompt.
    """
    from agentic_sdlc.core.errors import ValidationFailed
    from agentic_sdlc.core.settings import get_settings
    from agentic_sdlc.knowledge import domains
    from agentic_sdlc.knowledge.service import project_packs

    packs = project_packs(ctx.db, ctx.execution.project_id)
    if domain is not None:
        packs = [p for p in packs if p.id == domain]
    if (term is None) == (text is None):
        raise ValidationFailed("give exactly one of term or text")
    concepts: list[dict[str, Any]] = []
    facts: list[dict[str, Any]] = []
    for pack in packs:
        found = (
            domains.lookup(pack, term)
            if term is not None
            else [c for c, _ in domains.match(pack, text or "")]
        )
        concepts += [{"domain": pack.id, **c.to_dict()} for c in found]
        facts += [{"domain": pack.id, **f.to_dict(pack.as_of)} for f in pack.facts_for({c.id for c in found})]
    out: dict[str, Any] = {"domains": [p.id for p in packs], "concepts": concepts, "facts": facts}
    if text is not None:
        limit = get_settings().knowledge_domain_reference_chars
        out["reference"] = domains.reference(packs, text, max_chars=limit) if limit else ""
    return out


@tool("domain.ask")
def domain_ask_tool(ctx: SkillContext, question: str, domain: str | None = None) -> dict[str, Any]:
    """A GraphRAG answer from a domain pack in TrustGraph, subject to the model privacy policy."""
    from agentic_sdlc.knowledge import service

    return service.domain_ask(ctx.db, ctx.execution.project_id, question, domain=domain)
