"""The model-backed path end to end, over real HTTP to an OpenAI-compatible server.

The repository is treated as a customer repository: no scripted coding scenario and no shipped
acceptance suite. The QA agent writes the acceptance suite from the criteria (before any code exists),
the Developer agent returns whole-file edits that the platform turns into a reviewed diff, and the
independent suite catches the first attempt's boundary defect, which the repair attempt fixes.

The "model" is a scripted HTTP server, so this proves the platform's handling of model output, not a
model's quality. Live quality is measured with `agentic-sdlc models check` and `make evals-live`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import agentic_sdlc.execution.coding_agents
import agentic_sdlc.workflows.stages_build  # noqa: F401 - imported before patching (it binds load_scenario)
from agentic_sdlc.core.db import session_scope
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.models.endpoints import parse_endpoints
from agentic_sdlc.models.registry import ModelRegistry, default_providers
from agentic_sdlc.models.types import ModelEntry
from agentic_sdlc.orm import TokenUsage
from agentic_sdlc.workflows.worker import drain
from tests.conftest import H
from tests.model_server import FakeOpenAI, Truncated, serve, system_prompt, user_prompt
from tests.workflow.helpers import decide, pending, run, setup_project, start

pytestmark = pytest.mark.skipif(
    os.geteuid() != 0 or not shutil.which("unshare") or not Path(get_settings().sandbox_python).exists(),
    reason="needs the namespace sandbox (root, unshare, sandbox toolchain)",
)

SAMPLES = get_settings().fixtures_dir
CODER = "acme/coder-7b"


def _contents_after_patches(patches: list[str], tmp: Path) -> dict[str, str]:
    """Apply the sample's recorded patches in order and return every file they touch, as edits."""
    repo = tmp / "repo"
    shutil.copytree(SAMPLES / "repositories" / "sample-task-service", repo)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    files: set[str] = set()
    for name in patches:
        patch = (SAMPLES / "coding" / "sample-task-service" / name).read_text()
        subprocess.run(["git", "apply", "-"], cwd=repo, input=patch.encode(), check=True)
        files |= set(re.findall(r"^diff --git a/\S+ b/(\S+)$", patch, re.M))
    return {f: (repo / f).read_text() for f in sorted(files)}


@pytest.fixture
def model_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOpenAI]:
    attempts = [
        _contents_after_patches(["attempt-1.patch"], tmp_path / "a1"),
        _contents_after_patches(["attempt-1.patch", "attempt-2.patch"], tmp_path / "a2"),
    ]
    acceptance = next((SAMPLES / "acceptance" / "sample-task-service").glob("test_*.py"))
    calls = {"code": 0}

    def handler(body: dict[str, Any]) -> dict[str, Any]:
        system, user = system_prompt(body), user_prompt(body)
        if "independent QA engineer" in system:
            keys = sorted(set(re.findall(r'"key": "([A-Z]+-\d+-AC\d+)"', user)))
            return {
                "files": [
                    {
                        "path": ".asw/acceptance/test_acceptance_generated.py",
                        "content": acceptance.read_text(),
                    }
                ],
                "coverage": [{"criterion_key": k, "tests": []} for k in keys],
                "notes": ["NFR-001 has no automatable threshold"],
            }
        if "careful software engineer" in system:
            tree = set(user.split("<tree>\n", 1)[1].split("\n</tree>", 1)[0].splitlines())
            content = attempts[min(calls["code"], len(attempts) - 1)]
            calls["code"] += 1
            return {
                "summary": f"attempt {calls['code']}: title validation",
                "edits": [
                    {"path": p, "action": "modify" if p in tree else "create", "content": c}
                    for p, c in content.items()
                ],
                "notes": [],
            }
        raise AssertionError(f"unexpected prompt: {system[:80]}")

    fake = FakeOpenAI(models=[CODER], api_key="test-key", handler=handler)
    fake.attempts = attempts  # type: ignore[attr-defined]  # a test can put worse ones first
    with serve(fake):
        monkeypatch.setenv("TEST_CODER_URL", fake.url)
        monkeypatch.setenv("TEST_CODER_KEY", "test-key")
        endpoints = parse_endpoints(
            [{"name": "coder", "base_url_env": "TEST_CODER_URL", "api_key_env": "TEST_CODER_KEY"}], None
        )
        entry = ModelEntry(
            model_id="acme-coder",
            provider="openai_compatible",
            endpoint="coder",
            served_model_name=CODER,
            revision="2026-11-01",
            family="acme",
            license="Apache-2.0",
            tokenizer="acme",
            context_window=65536,
            max_output_tokens=16384,
            tasks=["code_generation", "test_generation"],
            capabilities=["code", "structured_output", "instruction_following"],
            privacy="self_hosted",
            pricing={"input_per_1k_usd": 0.001, "output_per_1k_usd": 0.002},
        )
        registry = ModelRegistry([entry], default_providers(endpoints), endpoints)
        monkeypatch.setattr("agentic_sdlc.skills.runtime.get_registry", lambda: registry)
        monkeypatch.setattr("agentic_sdlc.backlog.service.get_registry", lambda: registry)
        # Treat the sample as a customer repository: nothing scripted, no shipped acceptance suite.
        monkeypatch.setattr("agentic_sdlc.execution.coding_agents.acceptance_suite_dir", lambda repo: None)
        monkeypatch.setattr("agentic_sdlc.execution.coding_agents.load_scenario", lambda repo: None)
        monkeypatch.setattr("agentic_sdlc.workflows.stages_build.load_scenario", lambda repo: None)
        yield fake


def test_model_backed_delivery_with_independent_acceptance_suite(
    client: TestClient, project: dict, model_server: FakeOpenAI
) -> None:
    ctx = setup_project(client, project)
    pid = ctx["pid"]
    run_id = start(client, ctx)
    arch = pending(client, pid, "reviewer")[0]
    assert decide(client, pid, arch["id"], "approved", "reviewer").status_code == 200
    drain()
    scope = pending(client, pid)[0]
    assert decide(client, pid, scope["id"], "approved", "owner").status_code == 200
    drain()

    r = run(client, pid, run_id)
    assert r["status"] == "awaiting_approval", r["outcome"].get("escalation")
    assert r["current_stage"] == "release_staging_gate"
    assert r["counters"]["attempt"] == 2 and r["counters"]["repairs"] == 1

    # The QA agent wrote the suite from the criteria, against the base commit, with the model.
    suite = r["outcome"]["acceptance_suite"]
    assert suite["model_ref"] == "acme-coder@2026-11-01" and suite["is_mock"] is False
    assert suite["base_commit"] == r["outcome"]["base_commit"]
    assert list(suite["files"]) == [".asw/acceptance/test_acceptance_generated.py"]
    assert suite["profile"] == "pytest"

    # The developer never saw the acceptance suite's source; the first attempt saw no test names either.
    code_requests = [b for b in model_server.requests if "careful software engineer" in system_prompt(b)]
    assert len(code_requests) == 2
    assert all('create_task("a" * 120)' not in user_prompt(b) for b in code_requests)
    assert "exactly_120_characters" not in user_prompt(code_requests[0])
    # The repair request carried the defect report (failing test and message), as a bug report would.
    repair = user_prompt(code_requests[1]).split("<defects>", 1)[1].split("</defects>", 1)[0]
    assert "120" in repair

    changes = client.get(
        f"/api/v1/projects/{pid}/code-changes?run_id={run_id}&include_diff=true", headers=H("reviewer")
    ).json()
    assert [c["coding_agent"]["strategy"] for c in changes] == ["llm", "llm"]
    assert all(c["coding_agent"]["model_ref"] == "acme-coder@2026-11-01" for c in changes)
    assert all(c["coding_agent"]["is_mock"] is False for c in changes)
    assert all(c["review"]["ok"] for c in changes)
    assert "tests/test_title_validation.py" in changes[0]["files"]

    defects = client.get(f"/api/v1/projects/{pid}/defects?run_id={run_id}", headers=H("qa")).json()
    assert [(d["criterion_key"], d["status"]) for d in defects] == [("FR-001-AC2", "verified")]
    rel = client.get(f"/api/v1/projects/{pid}/releases", headers=H("approver")).json()[0]
    assert rel["readiness"]["eligible"] is True

    # Usage reported by the server is recorded as actual, not estimated, and priced.
    with session_scope() as db:
        usage = db.scalars(select(TokenUsage).where(TokenUsage.model_id == "acme-coder")).all()
        mine = [u for u in usage if str(u.run_id) == run_id]
        assert len(mine) == 3  # one acceptance-suite call, two coding calls
        assert all(u.is_estimated is False for u in mine)
        assert all(float(u.cost_usd) > 0 for u in mine)
    assert all(h["authorization"] == "Bearer test-key" for h in model_server.headers_seen)


def test_a_repair_that_fails_is_told_why_and_does_not_pile_up_defects(
    client: TestClient, project: dict, model_server: FakeOpenAI
) -> None:
    """What small real models did here: code that does not parse, then code that does not import."""
    good = model_server.attempts[1]  # type: ignore[attr-defined]
    service = next(p for p in good if p.endswith("service.py"))
    does_not_parse = {service: "class TaskService(:\n"}
    does_not_import = {service: "from task_service.nowhere import Missing\n" + good[service]}
    # Told that its import fails, the model answers the same again, so QA gets to see it.
    model_server.attempts[:0] = [does_not_parse, does_not_import, does_not_import]  # type: ignore[attr-defined]
    ctx = setup_project(client, project)
    pid = ctx["pid"]
    run_id = start(client, ctx)
    decide(client, pid, pending(client, pid, "reviewer")[0]["id"], "approved", "reviewer")
    drain()
    decide(client, pid, pending(client, pid)[0]["id"], "approved", "owner")
    drain()

    r = run(client, pid, run_id)
    assert r["current_stage"] == "release_staging_gate", r["outcome"].get("escalation")
    assert r["counters"]["attempt"] == 3
    asked = [user_prompt(b) for b in model_server.requests if "careful software engineer" in system_prompt(b)]
    assert len(asked) == 5
    assert f"{service}: line 1: " in asked[1]  # never committed: the model is asked again at once
    assert "nowhere" in asked[2].split("<test_output>", 1)[1]  # nor is this, before a chance to correct it
    del asked[2]
    defects = [json.loads(a.split("<defects>\n", 1)[1].split("\n</defects>", 1)[0]) for a in asked]
    assert defects[0] == defects[1] == []
    assert all("No module named 'task_service.nowhere'" in d["actual"] for d in defects[2])
    assert len(defects[2]) > 1
    assert len(defects[3]) == 1 and "120" in defects[3][0]["actual"]  # only what still fails

    found = client.get(f"/api/v1/projects/{pid}/defects?run_id={run_id}", headers=H("qa")).json()
    criteria = [d["criterion_key"] for d in found]
    assert len(criteria) == len(set(criteria)) == len(defects[2])
    assert {d["status"] for d in found} == {"verified"}
    assert {d["criterion_key"]: d["fixed_in_attempt"] for d in found}["FR-001-AC2"] == 3
    assert {d["fixed_in_attempt"] for d in found if d["criterion_key"] != "FR-001-AC2"} == {2}


def _deliver(client: TestClient, project: dict) -> tuple[str, str, dict[str, Any]]:
    ctx = setup_project(client, project)
    pid = ctx["pid"]
    run_id = start(client, ctx)
    decide(client, pid, pending(client, pid, "reviewer")[0]["id"], "approved", "reviewer")
    drain()
    decide(client, pid, pending(client, pid)[0]["id"], "approved", "owner")
    drain()
    return pid, run_id, run(client, pid, run_id)


def _asked(model_server: FakeOpenAI) -> list[str]:
    return [user_prompt(b) for b in model_server.requests if "careful software engineer" in system_prompt(b)]


def test_the_developer_agent_corrects_what_its_own_tests_catch(
    client: TestClient, project: dict, model_server: FakeOpenAI
) -> None:
    good = model_server.attempts[1]  # type: ignore[attr-defined]
    service = next(p for p in good if p.endswith("service.py"))
    breaks = {service: good[service].replace("def list_tasks", "def fetch_tasks")}
    assert breaks != {service: good[service]}
    model_server.attempts[:] = [breaks, good]  # type: ignore[attr-defined]
    _, _, r = _deliver(client, project)
    assert r["current_stage"] == "release_staging_gate", r["outcome"].get("escalation")
    assert r["counters"].get("attempt", 1) == 1  # one hand-over: nothing broken ever reached QA
    first, second = _asked(model_server)
    assert 'path="task_service/models.py"' in first and 'role="read only"' in first
    assert "<your_last_edit>" not in first
    assert "def fetch_tasks" in second.split("<your_last_edit>", 1)[1]
    assert "test_service.py" in second.split("<test_output>", 1)[1]


def test_an_answer_that_is_cut_off_is_asked_for_again_and_paid_for(
    client: TestClient, project: dict, model_server: FakeOpenAI
) -> None:
    """A small real model never stopped writing. That used to end the run, and to count as free."""
    good = model_server.attempts[1]  # type: ignore[attr-defined]
    real, cut = model_server.handler, {"left": 1}

    def handler(body: dict[str, Any]) -> Any:
        if "careful software engineer" in system_prompt(body) and cut["left"]:
            cut["left"] -= 1
            return Truncated()
        return real(body)

    model_server.handler = handler
    model_server.attempts[:] = [good]  # type: ignore[attr-defined]
    _, run_id, r = _deliver(client, project)
    assert r["current_stage"] == "release_staging_gate", r["outcome"].get("escalation")
    first, second = _asked(model_server)
    assert "was cut off" in second and "was cut off" not in first
    limits = [b["max_tokens"] for b in model_server.requests if "careful software" in system_prompt(b)]
    assert all(4000 < n < 8000 for n in limits)  # by the size of the files, not the most a skill may use
    with session_scope() as db:
        mine = db.scalars(select(TokenUsage).where(TokenUsage.run_id == uuid.UUID(run_id))).all()
        assert max(u.output_tokens for u in mine) == limits[0]
        assert all(float(u.cost_usd) > 0 for u in mine)


def test_a_long_file_is_changed_with_replacements(
    client: TestClient, project: dict, model_server: FakeOpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentic_sdlc.skills_impl import code_context

    good = model_server.attempts[1]  # type: ignore[attr-defined]
    service = next(p for p in good if p.endswith("service.py"))
    monkeypatch.setattr(code_context, "WHOLE_FILE_CHARS", 400)
    original = (SAMPLES / "repositories" / "sample-task-service" / service).read_text()
    real, calls = model_server.handler, {"n": 0}

    def handler(body: dict[str, Any]) -> Any:
        out = real(body)
        if "careful software engineer" not in system_prompt(body):
            return out
        assert f'path="{service}" exists="True" role="editable" edit="replacements"' in user_prompt(body)
        assert "replacements" in json.dumps(body["response_format"])
        calls["n"] += 1
        for e in out["edits"]:
            if e["path"] == service:
                e["content"] = None
                find = original if calls["n"] > 1 else "not in the file"
                e["replacements"] = [{"find": find, "replace": good[service]}]
        return out

    model_server.handler = handler
    model_server.attempts[:] = [good]  # type: ignore[attr-defined]
    _, _, r = _deliver(client, project)
    assert r["current_stage"] == "release_staging_gate", r["outcome"].get("escalation")
    _, second = _asked(model_server)
    assert "was not found; copy it exactly" in second and "<previous_answer>" in second


@pytest.mark.parametrize("asks", ["by changing it", "never", "by changing nothing", "by changing tests"])
def test_a_repair_that_needs_another_file_asks_a_person(
    client: TestClient, project: dict, model_server: FakeOpenAI, monkeypatch: pytest.MonkeyPatch, asks: str
) -> None:
    """A small model spent three repairs on a defect it could not fix within the approved files."""
    from agentic_sdlc.architecture import service as arch

    save = arch.save_plan

    def without_errors_file(db: Any, **kw: Any) -> Any:
        content = kw["content"]
        if "added_files" not in content:
            kw["content"] = {**content, "files": [f for f in content["files"] if "errors.py" not in f]}
        return save(db, **kw)

    monkeypatch.setattr(arch, "save_plan", without_errors_file)
    good = model_server.attempts[1]  # type: ignore[attr-defined]
    errors = next(p for p in good if p.endswith("errors.py"))
    service = next(p for p in good if p.endswith("service.py"))
    checks = (
        "        if not title.strip() or len(title.strip()) > 120:\n"
        '            raise ValidationError("bad title")\n'
    )
    original = (SAMPLES / "repositories" / "sample-task-service" / service).read_text()
    head = '    def create_task(self, title: str, description: str = "") -> Task:\n'
    partly = {service: original.replace(head, head + checks + "        title = title.strip()\n")}
    # Then it changes the file it may not, which counts as asking; or, as both models measured did, it uses
    # a constructor that does not exist, over and over.
    guess = {service: partly[service].replace('("bad title")', '("bad title", field="title")')}
    guess["tests/test_title.py"] = (
        "import pytest\nfrom task_service import TaskService, ValidationError\n\n\n"
        "def test_empty() -> None:\n    with pytest.raises(ValidationError):\n"
        '        TaskService().create_task("")\n'
    )
    between = {"by changing it": [good], "never": [guess, guess], "by changing nothing": [partly]}
    between["by changing tests"] = [{"tests/test_title.py": "def test_x() -> None:\n    assert True\n"}]
    model_server.attempts[:] = [partly, *between[asks], good]  # type: ignore[attr-defined]

    pid, run_id, r = _deliver(client, project)
    assert (r["status"], r["current_stage"]) == ("awaiting_approval", "implementation_scope_gate")
    (ask,) = pending(client, pid)
    assert errors in ask["requested_action"] and "outside the approved scope" in ask["requested_action"]
    assert ask["artifact_version"] == 2
    second = _asked(model_server)[1]
    assert f"ValidationError, named in the defects, is defined in {errors}" in second
    assert (
        len(client.get(f"/api/v1/projects/{pid}/code-changes?run_id={run_id}", headers=H("owner")).json())
        == 1
    )

    decide(client, pid, ask["id"], "approved", "owner")
    drain()
    r = run(client, pid, run_id)
    assert r["current_stage"] == "release_staging_gate", r["outcome"].get("escalation")
    assert r["counters"]["attempt"] == 2 and r["counters"]["scope_requests"] == 1
    rel = client.get(f"/api/v1/projects/{pid}/releases", headers=H("approver")).json()[0]
    assert rel["readiness"]["eligible"] is True


def test_a_repair_that_makes_things_worse_is_undone(
    client: TestClient, project: dict, model_server: FakeOpenAI
) -> None:
    """What the best small model did: nine tests passing, then six, then five."""
    almost, good = model_server.attempts  # type: ignore[attr-defined]
    service = next(p for p in good if p.endswith("service.py"))
    # Titles are no longer checked at all, and the model sticks to that when its own tests object.
    worse = {service: (SAMPLES / "repositories" / "sample-task-service" / service).read_text()}
    model_server.attempts[:] = [almost, worse, worse, good]  # type: ignore[attr-defined]
    pid, run_id, r = _deliver(client, project)
    assert r["current_stage"] == "release_staging_gate", r["outcome"].get("escalation")
    assert r["counters"]["attempt"] == 3
    last = _asked(model_server)[-1]
    # The third attempt starts from the first one's code, knows what was tried, and is asked for one thing.
    assert "<undone>" in last and "120" in last.split("<files>", 1)[1]
    defects = json.loads(last.split("<defects>\n", 1)[1].split("\n</defects>", 1)[0])
    assert len(defects) == 1 and "120" in defects[0]["actual"]
    assert r["outcome"]["undone"] is None

    changes = client.get(f"/api/v1/projects/{pid}/code-changes?run_id={run_id}", headers=H("reviewer")).json()
    notes = {c["attempt"]: " ".join(c["coding_agent"]["notes"]) for c in changes}
    assert "undone: attempt 2 passed" in notes[2] and "undone" not in notes[1] + notes[3]
    heads = {c["attempt"]: c["head_commit"] for c in changes}
    (repo,) = client.get(f"/api/v1/projects/{pid}/repositories", headers=H("owner")).json()
    origin = get_settings().data_dir / "repositories" / repo["id"]
    log = subprocess.run(
        ["git", "-c", "safe.directory=*", "log", "--format=%H %s", r["outcome"]["branch"]],
        cwd=origin,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert all(h in log for h in heads.values()) and "Return to attempt 1" in log  # nothing is lost


def test_a_failing_test_for_a_missed_requirement_goes_back_to_the_developer(
    client: TestClient, project: dict, model_server: FakeOpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not to regression, which used to call the tests flaky."""
    from agentic_sdlc.workflows import stages_build

    real = stages_build.scope_criteria
    monkeypatch.setattr(
        stages_build, "scope_criteria", lambda db, r: [c for c in real(db, r) if c["key"] != "FR-001-AC2"]
    )
    monkeypatch.setattr("agentic_sdlc.skills_impl.delivery.suite_policy", lambda *a: [])
    ctx = setup_project(client, project)
    pid = ctx["pid"]
    run_id = start(client, ctx)
    decide(client, pid, pending(client, pid, "reviewer")[0]["id"], "approved", "reviewer")
    drain()
    decide(client, pid, pending(client, pid)[0]["id"], "approved", "owner")
    drain()
    r = run(client, pid, run_id)
    assert r["counters"]["attempt"] == 2, r["outcome"].get("escalation")
    (d,) = client.get(f"/api/v1/projects/{pid}/defects?run_id={run_id}", headers=H("qa")).json()
    assert d["title"].startswith("Acceptance test fails for FR-001-AC2")
    assert "title" in d["actual"] and "Error" in d["actual"]
    assert d["status"] == "verified"


def test_no_model_means_no_generated_suite_and_an_honest_block(
    client: TestClient, project: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a test-generation model the run is not faked: criteria stay unverifiable."""
    monkeypatch.setattr("agentic_sdlc.execution.coding_agents.acceptance_suite_dir", lambda repo: None)
    ctx = setup_project(client, project)
    pid = ctx["pid"]
    run_id = start(client, ctx)
    arch = pending(client, pid, "reviewer")[0]
    decide(client, pid, arch["id"], "approved", "reviewer")
    drain()
    decide(client, pid, pending(client, pid)[0]["id"], "approved", "owner")
    drain()
    r = run(client, pid, run_id)
    assert "acceptance_suite" not in r["outcome"]
    assert "no runnable strategy" in r["outcome"]["acceptance_suite_unavailable"]
    assert r["status"] == "escalated" and r["current_stage"] == "release_readiness"
    reason = r["outcome"]["escalation"]["reason"]
    assert "must-have criteria verified" in reason and "FR-001-AC1 has no test" in reason
