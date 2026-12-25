"""A worker told to stop while it is still starting takes no job."""

from __future__ import annotations

import os
import signal

import pytest

from agentic_sdlc.skills.registry import SkillRegistry
from agentic_sdlc.workflows import worker

pytestmark = pytest.mark.usefixtures("database")


def test_a_stop_signal_during_start_up_is_not_lost(monkeypatch: pytest.MonkeyPatch) -> None:
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    # As for a container's first process, a signal nobody handles yet is dropped.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    sync = SkillRegistry.sync_to_db

    def told_to_stop(self: SkillRegistry, db: object) -> object:
        os.kill(os.getpid(), signal.SIGTERM)
        return sync(self, db)  # type: ignore[arg-type]

    def took_a_job() -> bool:
        raise AssertionError("a stopping worker took a job")

    monkeypatch.setattr(SkillRegistry, "sync_to_db", told_to_stop)
    monkeypatch.setattr(worker, "process_one", took_a_job)
    try:
        worker.run_worker()
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
