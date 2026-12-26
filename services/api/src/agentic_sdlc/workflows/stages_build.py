"""Build and verification stages: implement → qa_tests → ba_verification → (create_defects → implement)* →
regression.

Evidence rules:
- The developer's own test run is recorded but never used to decide acceptance.
- Acceptance is decided by the BA verifier from the QA agent's independent acceptance run for the exact
  commit under review.
- Defects are created from recorded failures; the repair loop is bounded by `max_repair_attempts`, and a
  repair that passes fewer tests than an earlier attempt is taken back before the next one.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from agentic_sdlc.audit import service as audit
from agentic_sdlc.backlog.service import next_key as next_backlog_key
from agentic_sdlc.core.db import utcnow
from agentic_sdlc.events import service as events
from agentic_sdlc.execution import workspace as wsmod
from agentic_sdlc.execution.coding_agents import load_scenario
from agentic_sdlc.execution.repo_reader import head_commit
from agentic_sdlc.execution.test_runner import run_suite
from agentic_sdlc.orm import (
    AcceptanceCriterion,
    AgentRun,
    BacklogItem,
    CodeChange,
    Defect,
    ImplementationPlan,
    ProjectRepository,
    Requirement,
    TestRun,
    TokenUsage,
    VerificationResult,
    WorkflowRun,
    backlog_item_criteria,
    backlog_item_requirements,
)
from agentic_sdlc.projects.repositories import local_origin, save_branch
from agentic_sdlc.skills.runtime import SkillRuntime
from agentic_sdlc.workflows.delivery import DeliveryState, Escalate, agent_ctx, escalate_now, node, stage


def _repo(db: Session, run: WorkflowRun) -> ProjectRepository:
    repo = db.get(ProjectRepository, uuid.UUID(run.config["repository_id"]))
    assert repo is not None
    return repo


def _in_scope_items(db: Session, run: WorkflowRun) -> list[BacklogItem]:
    keys = run.outcome.get("approved_scope") or []
    return list(
        db.scalars(
            select(BacklogItem)
            .where(BacklogItem.project_id == run.project_id, BacklogItem.key.in_(keys))
            .order_by(BacklogItem.key)
        )
    )


def _root(db: Session, item: BacklogItem) -> BacklogItem:
    while item.parent_id is not None:
        parent = db.get(BacklogItem, item.parent_id)
        if parent is None:
            break
        item = parent
    return item


def scope_criteria(db: Session, run: WorkflowRun) -> list[dict[str, Any]]:
    """Criteria delivered by the approved in-scope items, with priority and owning item."""
    out: dict[str, dict[str, Any]] = {}
    for item in _in_scope_items(db, run):
        rows = db.execute(
            select(AcceptanceCriterion, Requirement)
            .join(
                backlog_item_criteria,
                backlog_item_criteria.c.acceptance_criterion_id == AcceptanceCriterion.id,
            )
            .join(Requirement, Requirement.id == AcceptanceCriterion.requirement_id)
            .where(
                backlog_item_criteria.c.backlog_item_id == item.id, AcceptanceCriterion.status != "rejected"
            )
        ).all()
        for crit, req in rows:
            out[crit.key] = {
                "id": str(crit.id),
                "key": crit.key,
                "text": crit.text,
                "priority": req.priority,
                "requirement_key": req.key,
                "requirement_id": str(req.id),
                "item_id": str(item.id),
                "origin": crit.origin,
            }
    return sorted(out.values(), key=lambda c: c["key"])


def _attempt(run: WorkflowRun) -> int:
    return int(run.counters.get("attempt", 1))


def _change_for(db: Session, run: WorkflowRun, attempt: int) -> CodeChange | None:
    return db.scalar(select(CodeChange).where(CodeChange.run_id == run.id, CodeChange.attempt == attempt))


def _test_run(db: Session, run: WorkflowRun, suite: str, attempt: int) -> TestRun | None:
    return db.scalar(
        select(TestRun).where(TestRun.run_id == run.id, TestRun.suite == suite, TestRun.attempt == attempt)
    )


def _save_test_run(
    db: Session, run: WorkflowRun, suite: str, attempt: int, result: dict[str, Any], change: CodeChange | None
) -> TestRun:
    tr = TestRun(
        project_id=run.project_id,
        run_id=run.id,
        code_change_id=change.id if change else None,
        suite=suite,
        attempt=attempt,
        status=result["status"],
        totals=result["totals"],
        cases=result["cases"],
        log=result["log"],
        command=result["command"],
        sandbox={
            **result["sandbox"],
            "tampered_files": result.get("tampered_files", []),
            "problems": result.get("problems", []),
        },
        commit=result["commit"],
    )
    db.add(tr)
    db.flush()
    events.emit(
        db,
        type="tests.completed",
        project_id=run.project_id,
        run_id=run.id,
        payload={"suite": suite, "attempt": attempt, "status": tr.status, "totals": tr.totals},
        artifact_refs=[{"type": "test_run", "id": str(tr.id)}],
    )
    return tr


MAX_SCOPE_REQUESTS = 2


def _ask_for_files(
    db: Session, run: WorkflowRun, plan: ImplementationPlan, needs: list[dict[str, str]]
) -> DeliveryState:
    """The repair cannot be done within the approved files: put a wider scope to a person."""
    from agentic_sdlc.architecture import service as arch
    from agentic_sdlc.workflows.delivery import _agent_user

    asked = int(run.counters.get("scope_requests", 0)) + 1
    names = ", ".join(n["path"] for n in needs)
    if asked > MAX_SCOPE_REQUESTS:
        raise Escalate(f"the developer agent keeps asking for more files (now {names})")
    arch.request_files(db, plan, needs, author_id=_agent_user(db, "developer"))
    run.counters = {**run.counters, "scope_requests": asked}
    audit.record(
        db,
        action="plan.files_requested",
        actor_id=None,
        actor_type="agent",
        project_id=run.project_id,
        run_id=run.id,
        target_type="implementation_plan",
        target_id=plan.id,
        details={"files": needs, "plan_version": plan.version},
    )
    return {"outcome": "scope"}


@node("implement")
def implement(state: DeliveryState) -> DeliveryState:
    with stage(state["run_id"], "implement") as (db, run, budget):
        attempt = _attempt(run)
        if _change_for(db, run, attempt) is not None:
            return {"outcome": "ok"}  # idempotent re-entry after a crash
        repo = _repo(db, run)
        origin = local_origin(repo)
        plan = db.get(ImplementationPlan, uuid.UUID(run.outcome["plan_id"]))
        assert plan is not None
        if "base_commit" not in run.outcome:
            run.outcome = {**run.outcome, "base_commit": head_commit(origin, repo.default_branch)}
        base = run.outcome.get("head_commit") or run.outcome["base_commit"]
        items = _in_scope_items(db, run)
        root = _root(db, items[0])
        criteria = scope_criteria(db, run)
        open_defects = db.scalars(
            select(Defect).where(Defect.run_id == run.id, Defect.status == "open")
        ).all()
        result = SkillRuntime().execute(
            "code-generation",
            {
                "repository_id": str(repo.id),
                "base_commit": base,
                "attempt": attempt,
                "task": {
                    "title": plan.content["approach"],
                    "items": [i.key for i in items],
                    "approach": plan.content["approach"],
                    "criteria": [{"key": c["key"], "text": c["text"]} for c in criteria],
                },
                "plan_files": plan.content["files"],
                "defects": [
                    {"title": d.title, "expected": d.expected, "actual": d.actual} for d in open_defects
                ],
                **({"undone": run.outcome["undone"]} if run.outcome.get("undone") else {}),
            },
            agent_ctx(
                db,
                run,
                "developer",
                "implement",
                budget,
                backlog_item_id=root.id,
                allow_scripted=load_scenario(repo) is not None,
            ),
        )
        if result.output.get("needs_files"):
            return _ask_for_files(db, run, plan, result.output["needs_files"])
        diff = result.output["diff"]
        review = wsmod.review_patch(diff, allowed_files=set(plan.content["files"]))
        agent_info = {
            "strategy": result.strategy,
            "model_ref": result.model_ref,
            "is_mock": result.is_mock,
            "agent_run_id": str(result.agent_run_id),
            "notes": result.output["notes"],
        }
        branch = f"agent/{str(run.id)[:8]}"
        change = CodeChange(
            project_id=run.project_id,
            run_id=run.id,
            backlog_item_id=root.id,
            repository_id=repo.id,
            attempt=attempt,
            branch=branch,
            base_commit=base,
            diff=diff,
            files=review.files,
            summary=result.output["summary"],
            coding_agent=agent_info,
            review=review.as_dict(),
            status="proposed",
        )
        db.add(change)
        db.flush()
        if not review.ok:
            change.status = "rejected"
            escalate_now(
                db, run, "implement", "patch rejected by policy review: " + "; ".join(review.violations)
            )
            return {"halt": True}
        ws = wsmod.open_workspace(origin, base)
        try:
            head = wsmod.apply_and_commit(
                ws,
                diff,
                f"{plan.content['approach']} (attempt {attempt})\n\nRun: {run.id}\nItems: "
                f"{', '.join(i.key for i in items)}\n"
                f"Produced by: developer agent, {result.strategy} strategy",
            )
            wsmod.push_branch(ws, branch)
            save_branch(db, repo, origin, branch, run.outcome["base_commit"])
        finally:
            ws.cleanup()
        change.head_commit = head
        change.status = "applied"
        for item in items:
            item.status = "in_progress"
        audit.record(
            db,
            action="code.applied",
            actor_id=None,
            actor_type="agent",
            project_id=run.project_id,
            run_id=run.id,
            target_type="code_change",
            target_id=change.id,
            details={
                "attempt": attempt,
                "branch": branch,
                "head": head,
                "files": review.files,
                "strategy": result.strategy,
            },
        )
        events.emit(
            db,
            type="code.applied",
            project_id=run.project_id,
            run_id=run.id,
            payload={"attempt": attempt, "branch": branch, "head": head[:12], "strategy": result.strategy},
            artifact_refs=[{"type": "code_change", "id": str(change.id)}],
        )
        dev = run_suite(origin, head, test_config=repo.test_config)
        _save_test_run(db, run, "developer", attempt, dev.as_dict(), change)
        run.outcome = {**run.outcome, "head_commit": head, "branch": branch, "undone": None}
    return {"outcome": "ok"}


def ensure_acceptance_suite(db: Session, run: WorkflowRun, budget: Any) -> None:
    """Give a repository without a shipped acceptance suite a QA-written one, once per run.

    The suite is written from the approved criteria against the *base* commit, so it cannot be shaped
    by the developer's change, and it is stored by content hash so every repair attempt is judged by
    the same tests. When no test-generation model is available the run continues without it and the
    criteria are reported as unverifiable, which blocks release of must-have criteria.
    """
    from agentic_sdlc.core.storage import get_storage
    from agentic_sdlc.execution.coding_agents import acceptance_suite_dir, generated_suite
    from agentic_sdlc.skills.base import SkillError, SkillUnavailable

    repo = _repo(db, run)
    if acceptance_suite_dir(repo) is not None or generated_suite(run.outcome) is not None:
        return
    if "acceptance_suite_unavailable" in run.outcome:
        return
    plan = db.get(ImplementationPlan, uuid.UUID(run.outcome["plan_id"]))
    assert plan is not None
    criteria = scope_criteria(db, run)
    from agentic_sdlc.execution import repo_reader
    from agentic_sdlc.execution.test_profiles import resolve_profile

    base = run.outcome["base_commit"]
    origin = local_origin(repo)
    files = [f["path"] for f in repo_reader.list_files(origin, base)]

    def read(path: str) -> str | None:
        try:
            return repo_reader.read_file(origin, path, base)
        except Exception:
            return None

    try:
        profile = resolve_profile(repo.test_config, files, read)
    except ValueError:
        profile = None
    if profile is None:
        run.outcome = {**run.outcome, "acceptance_suite_unavailable": "no test runner recognised"}
        return
    try:
        result = SkillRuntime().execute(
            "acceptance-test-generation",
            {
                "repository_id": str(repo.id),
                "base_commit": run.outcome["base_commit"],
                "criteria": [{"key": c["key"], "text": c["text"]} for c in criteria],
                "plan_files": plan.content["files"],
                "approach": plan.content["approach"],
                "test_profile": {"name": profile.name, "acceptance_path": profile.acceptance_path},
            },
            agent_ctx(db, run, "qa", "qa_tests", budget),
        )
    except (SkillUnavailable, SkillError) as exc:
        run.outcome = {**run.outcome, "acceptance_suite_unavailable": str(exc)[:500]}
        events.emit(
            db,
            type="acceptance_suite.unavailable",
            project_id=run.project_id,
            run_id=run.id,
            payload={"reason": str(exc)[:300]},
        )
        return
    storage = get_storage()
    stored = {f["path"]: storage.put(f["content"].encode()) for f in result.output["files"]}
    run.outcome = {
        **run.outcome,
        "acceptance_suite": {
            "files": stored,
            "profile": profile.name,
            "coverage": result.output["coverage"],
            "notes": result.output["notes"],
            "strategy": result.strategy,
            "model_ref": result.model_ref,
            "is_mock": result.is_mock,
            "agent_run_id": str(result.agent_run_id),
            "base_commit": run.outcome["base_commit"],
            "generated_at": utcnow().isoformat(),
        },
    }
    audit.record(
        db,
        action="acceptance_suite.generated",
        actor_id=None,
        actor_type="agent",
        project_id=run.project_id,
        run_id=run.id,
        target_type="workflow_run",
        target_id=run.id,
        details={"files": stored, "model_ref": result.model_ref, "is_mock": result.is_mock},
    )
    events.emit(
        db,
        type="acceptance_suite.generated",
        project_id=run.project_id,
        run_id=run.id,
        payload={"files": sorted(stored), "model_ref": result.model_ref, "is_mock": result.is_mock},
    )


@node("qa_tests")
def qa_tests(state: DeliveryState) -> DeliveryState:
    with stage(state["run_id"], "qa_tests") as (db, run, budget):
        attempt = _attempt(run)
        ensure_acceptance_suite(db, run, budget)
        if _test_run(db, run, "acceptance", attempt) is None:
            change = _change_for(db, run, attempt)
            result = SkillRuntime().execute(
                "regression-testing",
                {
                    "repository_id": run.config["repository_id"],
                    "commit": run.outcome["head_commit"],
                    "suite": "acceptance",
                },
                agent_ctx(db, run, "qa", "qa_tests", budget),
            )
            _save_test_run(db, run, "acceptance", attempt, result.output, change)
    return {"outcome": "ok"}


def _unclaimed_failures(tr: TestRun, in_scope: set[str]) -> list[dict[str, Any]]:
    """Failing tests that no criterion in scope answers for: existing tests, and acceptance tests for a
    requirement that was missed in the documents."""
    return [c for c in tr.cases if c["outcome"] != "passed" and not in_scope & set(c.get("criteria") or [])]


@node("ba_verification")
def ba_verification(state: DeliveryState) -> DeliveryState:
    with stage(state["run_id"], "ba_verification") as (db, run, budget):
        attempt = _attempt(run)
        tr = _test_run(db, run, "acceptance", attempt)
        change = _change_for(db, run, attempt)
        assert tr is not None and change is not None
        criteria = scope_criteria(db, run)
        existing = db.scalars(
            select(VerificationResult).where(
                VerificationResult.run_id == run.id, VerificationResult.attempt == attempt
            )
        ).all()
        if not existing:
            result = SkillRuntime().execute(
                "acceptance-verification",
                {
                    "criteria": [{k: c[k] for k in ("key", "text", "priority")} for c in criteria],
                    "test_run_id": str(tr.id),
                    "code_change_id": str(change.id),
                },
                agent_ctx(db, run, "ba-verifier", "ba_verification", budget),
            )
            by_key = {c["key"]: c for c in criteria}
            for r in result.output["results"]:
                db.add(
                    VerificationResult(
                        project_id=run.project_id,
                        run_id=run.id,
                        acceptance_criterion_id=uuid.UUID(by_key[r["key"]]["id"]),
                        attempt=attempt,
                        status=r["status"],
                        confidence=r["confidence"],
                        evidence=r["evidence"],
                        gaps=r["gaps"],
                    )
                )
            db.flush()
            summary = result.output["summary"]
            events.emit(
                db,
                type="verification.completed",
                project_id=run.project_id,
                run_id=run.id,
                payload={"attempt": attempt, **summary},
            )
        verdicts = db.scalars(
            select(VerificationResult).where(
                VerificationResult.run_id == run.id, VerificationResult.attempt == attempt
            )
        ).all()
        unmapped = _unclaimed_failures(tr, {c["key"] for c in criteria})
        failed = any(v.status == "failed" for v in verdicts) or bool(unmapped) or tr.status == "error"
        run.outcome = {
            **run.outcome,
            "verification": {
                "attempt": attempt,
                **{
                    k: sum(1 for v in verdicts if v.status == k)
                    for k in ("verified", "failed", "unverifiable")
                },
            },
        }
    return {"outcome": "defects" if failed else "verified"}


def _best_acceptance_run(db: Session, run: WorkflowRun) -> TestRun:
    """The attempt that passed the most of QA's suite, the latest when several did equally well. Every
    attempt is judged by the same suite, so the counts compare."""
    runs = db.scalars(select(TestRun).where(TestRun.run_id == run.id, TestRun.suite == "acceptance")).all()
    return max(runs, key=lambda t: (t.status != "error", int(t.totals.get("passed", 0)), t.attempt))


def _return_to_best(
    db: Session, run: WorkflowRun, best: TestRun, latest: TestRun, change: CodeChange
) -> None:
    """Take back a repair that made things worse, so the next one starts from the best code so far.

    The files of the better attempt are committed on top: nothing is lost from the branch's history.
    """
    repo = _repo(db, run)
    origin = local_origin(repo)
    passed = {c["nodeid"] for c in best.cases if c["outcome"] == "passed"}
    broke = [
        f"{c['nodeid']}: {(c.get('message') or c['outcome'])[:400]}"
        for c in latest.cases
        if c["outcome"] != "passed" and c["nodeid"] in passed
    ] or [str(p)[:400] for p in latest.sandbox.get("problems", [])]
    why = (
        f"attempt {latest.attempt} passed {latest.totals.get('passed', 0)} acceptance test(s), "
        f"attempt {best.attempt} passed {best.totals.get('passed', 0)}"
    )
    ws = wsmod.open_workspace(origin, run.outcome["head_commit"])
    try:
        assert best.commit is not None
        head = wsmod.return_to(
            ws, best.commit, f"Return to attempt {best.attempt}\n\nRun: {run.id}\nReason: {why}"
        )
        wsmod.push_branch(ws, change.branch)
        save_branch(db, repo, origin, change.branch, run.outcome["base_commit"])
    finally:
        ws.cleanup()
    info = change.coding_agent
    change.coding_agent = {**info, "notes": [*info.get("notes", []), f"undone: {why}"]}
    run.outcome = {
        **run.outcome,
        "head_commit": head,
        "undone": {"summary": change.summary, "diff": change.diff[:8000], "broke": broke[:10]},
    }
    details = {"undone_attempt": latest.attempt, "returned_to_attempt": best.attempt, "head": head}
    audit.record(
        db,
        action="code.returned",
        actor_id=None,
        actor_type="system",
        project_id=run.project_id,
        run_id=run.id,
        target_type="code_change",
        target_id=change.id,
        details=details,
    )
    events.emit(
        db,
        type="code.returned",
        project_id=run.project_id,
        run_id=run.id,
        payload=details,
        artifact_refs=[{"type": "code_change", "id": str(change.id)}],
    )


@node("create_defects")
def create_defects(state: DeliveryState) -> DeliveryState:
    with stage(state["run_id"], "create_defects") as (db, run, budget):
        attempt = _attempt(run)
        tr = _test_run(db, run, "acceptance", attempt)
        change = _change_for(db, run, attempt)
        assert tr is not None and change is not None
        best = _best_acceptance_run(db, run)
        judged = best.attempt
        if judged != attempt:
            _return_to_best(db, run, best, tr, change)
            tr, change = best, _change_for(db, run, judged)
            assert change is not None
        criteria = {c["key"]: c for c in scope_criteria(db, run)}
        verdicts = db.execute(
            select(VerificationResult, AcceptanceCriterion)
            .join(AcceptanceCriterion, AcceptanceCriterion.id == VerificationResult.acceptance_criterion_id)
            .where(
                VerificationResult.run_id == run.id,
                VerificationResult.attempt == judged,
                VerificationResult.status == "failed",
            )
        ).all()
        failed = [
            {
                "key": c.key,
                "text": c.text,
                "priority": criteria.get(c.key, {}).get("priority", "should"),
                "requirement_key": criteria.get(c.key, {}).get("requirement_key"),
                "gaps": v.gaps,
                "evidence": v.evidence,
            }
            for v, c in verdicts
        ]
        unmapped = _unclaimed_failures(tr, set(criteria))
        triage = SkillRuntime().execute(
            "bug-triage",
            {
                "failed": failed,
                "unmapped_failures": unmapped,
                "commit": tr.commit or "",
                "command": tr.command,
                "attempt": judged,
            },
            agent_ctx(db, run, "qa", "create_defects", budget),
        )
        # What earlier attempts found with this suite. Defects from people and scanners are not judged here.
        found = {
            d.dedup_key: d
            for d in db.scalars(select(Defect).where(Defect.run_id == run.id))
            if d.dedup_key.startswith(("criterion:", "test:"))
        }
        remaining = 0
        for spec in triage.output["defects"]:
            known = found.pop(spec["dedup_key"], None)
            if known is not None:  # the repair did not work: the same defect, with today's evidence
                known.status, known.fixed_in_attempt = "open", None
                known.code_change_id, known.test_run_id = change.id, tr.id
                known.reproduction_steps = spec["reproduction_steps"]
                known.actual, known.evidence = spec["actual"], spec["evidence"]
                remaining += 1
                continue
            remaining += 1
            crit = criteria.get(spec.get("criterion_key") or "")
            parent_id = uuid.UUID(crit["item_id"]) if crit else change.backlog_item_id
            parent = db.get(BacklogItem, parent_id)
            assert parent is not None
            bug = BacklogItem(
                project_id=run.project_id,
                run_id=run.id,
                parent_id=parent.id,
                key=next(next_backlog_key(db, _project(db, run))),
                kind="bug",
                title=spec["title"][:300],
                description=spec["actual"][:4000],
                priority=1 if spec["severity"] != "minor" else 2,
                labels=["defect", spec["severity"]],
                origin="generated",
                assigned_agent="developer",
            )
            db.add(bug)
            db.flush()
            if crit:
                db.execute(
                    insert(backlog_item_requirements).values(
                        backlog_item_id=bug.id, requirement_id=uuid.UUID(crit["requirement_id"])
                    )
                )
                db.execute(
                    insert(backlog_item_criteria).values(
                        backlog_item_id=bug.id, acceptance_criterion_id=uuid.UUID(crit["id"])
                    )
                )
            defect = Defect(
                project_id=run.project_id,
                run_id=run.id,
                dedup_key=spec["dedup_key"],
                backlog_item_id=bug.id,
                source_item_id=parent.id,
                requirement_id=uuid.UUID(crit["requirement_id"]) if crit else None,
                acceptance_criterion_id=uuid.UUID(crit["id"]) if crit else None,
                code_change_id=change.id,
                test_run_id=tr.id,
                severity=spec["severity"],
                title=spec["title"][:300],
                reproduction_steps=spec["reproduction_steps"],
                expected=spec["expected"],
                actual=spec["actual"],
                evidence=spec["evidence"],
                status="open",
                found_in_attempt=attempt,
            )
            db.add(defect)
            db.flush()
            events.emit(
                db,
                type="defect.created",
                project_id=run.project_id,
                run_id=run.id,
                payload={"title": defect.title, "severity": defect.severity, "attempt": attempt},
                artifact_refs=[{"type": "defect", "id": str(defect.id)}],
            )
        for d in found.values():  # no longer failing; regression confirms it on the final commit
            if d.status == "open":
                d.status, d.fixed_in_attempt = "fixed", attempt
        repairs_used = attempt - 1
        limit = int(run.config["limits"]["max_repair_attempts"])
        if repairs_used >= limit:
            escalate_now(
                db,
                run,
                "create_defects",
                f"repair limit reached ({limit} repair attempt(s)); {remaining} defect(s) remain open",
            )
            return {"halt": True}
        run.counters = {**run.counters, "attempt": attempt + 1, "repairs": repairs_used + 1}
    return {"outcome": "repair"}


def _project(db: Session, run: WorkflowRun) -> Any:
    from agentic_sdlc.orm import Project

    return db.get(Project, run.project_id)


@node("regression")
def regression(state: DeliveryState) -> DeliveryState:
    with stage(state["run_id"], "regression") as (db, run, budget):
        attempt = _attempt(run)
        if _test_run(db, run, "regression", attempt) is None:
            result = SkillRuntime().execute(
                "regression-testing",
                {
                    "repository_id": run.config["repository_id"],
                    "commit": run.outcome["head_commit"],
                    "suite": "regression",
                },
                agent_ctx(db, run, "qa", "regression", budget),
            )
            tr = _save_test_run(db, run, "regression", attempt, result.output, _change_for(db, run, attempt))
            if tr.status != "passed":
                raise Escalate(
                    "the independent regression run did not reproduce the passing QA result "
                    f"({tr.status}); tests may be flaky or environment-dependent"
                )
        for d in db.scalars(
            select(Defect).where(
                Defect.run_id == run.id,
                Defect.status.in_(["open", "fixed"]),
                # Security defects are verified by the security scan, not by the test run.
                ~Defect.dedup_key.startswith("security:"),
            )
        ):
            d.status = "verified"
            d.fixed_in_attempt = d.fixed_in_attempt or attempt
            bug = db.get(BacklogItem, d.backlog_item_id) if d.backlog_item_id else None
            if bug is not None:
                bug.status = "done"
        # Actuals: measured, apportioned evenly across delivered items (shared change set).
        items = _in_scope_items(db, run)
        tokens = db.execute(
            select(TokenUsage.input_tokens + TokenUsage.output_tokens, TokenUsage.is_estimated)
            .join(AgentRun, AgentRun.id == TokenUsage.agent_run_id)
            .where(TokenUsage.run_id == run.id, AgentRun.stage.in_(["implement", "qa_tests", "regression"]))
        ).all()
        total = sum(int(t) for t, _ in tokens)
        estimated = any(e for _, e in tokens)
        dev_runs = db.scalars(
            select(AgentRun).where(
                AgentRun.run_id == run.id, AgentRun.stage.in_(["implement", "qa_tests", "regression"])
            )
        ).all()
        duration = sum((a.duration_ms or 0) for a in dev_runs) / 1000
        strategy = sorted({a.strategy for a in dev_runs if a.agent == "developer"})
        for item in items:
            item.status = "done"
            item.actuals = {
                "attempts": attempt,
                "tokens_total": total // max(1, len(items)),
                "tokens_estimated": estimated if total else False,
                "apportioned": True,
                "duration_s": round(duration / max(1, len(items)), 2),
                "coding_strategy": strategy,
                "measured_at": utcnow().isoformat(),
            }
        run.outcome = {**run.outcome, "delivered_items": [i.key for i in items]}
    return {"outcome": "ok"}
