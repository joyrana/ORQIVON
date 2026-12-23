"""Monthly model budgets for a project and for the workspace."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from agentic_sdlc.core.db import session_scope
from agentic_sdlc.core.errors import BudgetExceeded
from agentic_sdlc.core.settings import get_settings
from agentic_sdlc.models.spend import month_start, monthly_guard, spent_this_month
from agentic_sdlc.orm import TokenUsage
from agentic_sdlc.skills.base import BudgetTracker, Limits
from tests.conftest import H


def spend(pid: uuid.UUID, usd: float, *, last_month: bool = False) -> None:
    at = month_start() + timedelta(days=-1 if last_month else 0)
    with session_scope() as db:
        db.add(TokenUsage(project_id=pid, model_id="m", cost_usd=usd, created_at=at))


def set_limits(client: TestClient, pid: uuid.UUID, limits: dict) -> int:  # type: ignore[type-arg]
    version = client.get(f"/api/v1/projects/{pid}", headers=H("owner")).json()["version"]
    return client.patch(
        f"/api/v1/projects/{pid}", json={"expected_version": version, "limits": limits}, headers=H("owner")
    ).status_code


def test_project_budget(client: TestClient, project: dict) -> None:  # type: ignore[type-arg]
    pid = uuid.UUID(project["id"])
    spend(pid, 500, last_month=True)
    spend(pid, 9)
    budget = BudgetTracker(
        Limits(max_model_calls=99, max_tokens=10**9, max_cost_usd=100, max_wall_clock_s=60),
        monthly=monthly_guard(pid),
    )
    budget.check_model_call(10, 5)  # no monthly limit yet
    assert set_limits(client, pid, {"max_cost_usd_per_month": 10}) == 200
    budget.check_model_call(10, 1)  # reaches it exactly; last month does not count
    with pytest.raises(BudgetExceeded, match="this project's monthly"):
        budget.check_model_call(10, 1.01)
    budget.check_model_call(10, 0)  # models that cost nothing keep working


def test_workspace_budget(
    client: TestClient,
    project: dict,  # type: ignore[type-arg]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid = uuid.UUID(project["id"])
    with session_scope() as db:
        used = spent_this_month(db)
    monkeypatch.setattr(get_settings(), "max_cost_usd_per_month", used + 10)
    monthly_guard(pid)(9)
    other = client.post("/api/v1/projects", json={"name": "Other spender"}, headers=H("owner")).json()
    spend(uuid.UUID(other["id"]), 5)
    with pytest.raises(BudgetExceeded, match="workspace's monthly"):
        monthly_guard(pid)(9)
    text = client.get("/api/v1/metrics").text
    assert f"asw_model_budget_usd_month {used + 10:g}" in text and "asw_model_cost_usd_month " in text


@pytest.mark.parametrize("bad", ["10", -1, None, True])
def test_unusable_limits_are_refused(client: TestClient, project: dict, bad: object) -> None:  # type: ignore[type-arg]
    pid = uuid.UUID(project["id"])
    assert set_limits(client, pid, {"max_cost_usd_per_month": bad}) == 422
    assert set_limits(client, pid, {"model_privacy": "self_hosted_only", "max_tokens": 5}) == 200
