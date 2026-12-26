"""Base classes and context handed to skill implementations."""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from sqlalchemy.orm import Session

from agentic_sdlc.core.errors import BudgetExceeded
from agentic_sdlc.models.types import Message, ModelError, ModelRequest, ModelTruncated

if TYPE_CHECKING:
    from agentic_sdlc.models.registry import ModelRegistry
    from agentic_sdlc.models.types import ModelEntry
    from agentic_sdlc.skills.manifest import SkillManifest
    from agentic_sdlc.skills.tools import ToolGateway


class SkillError(Exception):
    """Non-retryable skill failure."""


class SkillOutputInvalid(Exception):
    """Output failed schema or semantic validation; retryable under the manifest's policy."""

    def __init__(self, message: str, *, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or []


class SkillUnavailable(SkillError):
    """No strategy can run (e.g. no model and no heuristic)."""


class SkillTimeout(SkillError):
    pass


@dataclass
class Limits:
    max_model_calls: int
    max_tokens: int
    max_cost_usd: float
    max_wall_clock_s: int


@dataclass
class BudgetTracker:
    """Enforces per-run budgets. Counters are persisted by the caller (workflow run row)."""

    limits: Limits
    counters: dict[str, Any] = field(default_factory=dict)
    started_monotonic: float = field(default_factory=time.monotonic)
    on_change: Callable[[dict[str, Any]], None] | None = None
    monthly: Callable[[float], None] | None = None  # models.spend.monthly_guard

    def _get(self, key: str) -> float:
        return float(self.counters.get(key, 0))

    def check_model_call(self, estimated_tokens: int, estimated_cost: float) -> None:
        if self._get("model_calls") + 1 > self.limits.max_model_calls:
            raise BudgetExceeded(
                "model call budget exhausted", details={"limit": self.limits.max_model_calls}
            )
        if self._get("tokens") + estimated_tokens > self.limits.max_tokens:
            raise BudgetExceeded("token budget exhausted", details={"limit": self.limits.max_tokens})
        if self._get("cost_usd") + estimated_cost > self.limits.max_cost_usd:
            raise BudgetExceeded("cost budget exhausted", details={"limit": self.limits.max_cost_usd})
        if self.monthly:
            self.monthly(estimated_cost)
        self.check_time()

    def check_time(self) -> None:
        elapsed = float(self.counters.get("elapsed_s", 0)) + (time.monotonic() - self.started_monotonic)
        if elapsed > self.limits.max_wall_clock_s:
            raise BudgetExceeded(
                "wall-clock budget exhausted", details={"limit_s": self.limits.max_wall_clock_s}
            )

    def record_model_call(self, tokens: int, cost: float) -> None:
        self.counters["model_calls"] = int(self._get("model_calls")) + 1
        self.counters["tokens"] = int(self._get("tokens")) + tokens
        self.counters["cost_usd"] = round(self._get("cost_usd") + cost, 6)
        if self.on_change:
            self.on_change(dict(self.counters))

    def increment(self, key: str, by: int = 1) -> int:
        self.counters[key] = int(self._get(key)) + by
        if self.on_change:
            self.on_change(dict(self.counters))
        return int(self.counters[key])


@dataclass
class ExecutionContext:
    """Everything a skill execution needs from its caller (workflow node, intake job, test)."""

    db: Session
    project_id: uuid.UUID
    agent: str
    run_id: uuid.UUID | None = None
    stage: str | None = None
    backlog_item_id: uuid.UUID | None = None
    budget: BudgetTracker | None = None
    model_registry: ModelRegistry | None = None
    force_strategy: str | None = None
    allow_scripted: bool = False
    observations: dict[str, dict[str, Any]] | None = None


_FENCE = re.compile(r"^\s*```(?:json)?\s*\n(?P<body>.*?)\n\s*```\s*$", re.S)


def _json_text(text: str) -> str:
    """Accept a JSON object wrapped in a single Markdown code fence (common in json_object mode)."""
    m = _FENCE.match(text)
    return m.group("body") if m else text.strip()


MAX_SHOWN_ANSWER = 12_000  # characters; a longer rejected answer is described only by its problems


def retry_note(problems: list[str], answer: str | None = None) -> str:
    shown = "\n".join(f"- {p[:300]}" for p in problems[:20])
    seen = ""
    if answer and len(answer) <= MAX_SHOWN_ANSWER:
        seen = f"\n\n<previous_answer>\n{answer}\n</previous_answer>"
    return seen + (
        "\n\nYour previous answer was rejected for these reasons. Return a corrected, complete answer:\n"
        + shown
    )


@dataclass
class ModelCall:
    """Bound model access for an `llm` strategy execution. Records usage; enforces budgets."""

    entry: ModelEntry
    registry: ModelRegistry
    # (input_tokens, output_tokens, estimated, cost_usd, latency_ms, ok, purpose) -> None
    on_usage: Callable[[int, int, bool, float, int, bool, str | None], None]
    budget: BudgetTracker | None
    max_output_tokens: int
    timeout_s: float
    # Why the previous attempt was rejected; shown to the model with its next request.
    feedback: list[str] = field(default_factory=list)
    rejected: str | None = None  # that answer, so that the model corrects it instead of starting over
    last_answer: str | None = None
    slowest_s: float = 0.0

    def spare_chars(self, *prompt: str) -> int:
        """Characters that still fit in the model's context after `prompt` and the answer."""
        out = min(self.max_output_tokens, self.entry.max_output_tokens)
        # 3 characters a token, not the usual 4: code is denser, and running over is silent.
        return max(0, (self.entry.context_window - out) * 3 - sum(map(len, prompt)))

    def structured(
        self,
        system: str,
        user: str,
        schema: dict[str, Any],
        *,
        purpose: str | None = None,
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        """One model call. `purpose` ("execution"/"retry") labels its usage, by default the attempt's;
        `max_output_tokens` lowers (never raises) the skill's output limit for this call."""
        out_limit = min(self.max_output_tokens, max_output_tokens or self.max_output_tokens)
        from agentic_sdlc.models.tokens import estimate_messages

        if self.feedback:
            fits = len(self.rejected or "") <= self.spare_chars(system, user)
            user += retry_note(self.feedback, self.rejected if fits else None)
        est_in = estimate_messages([system, user])
        if est_in > self.entry.context_window:
            # A server given too much drops the start of the prompt without saying so: the instructions.
            raise ModelError(
                f"the request (about {est_in} tokens) does not fit the context of {self.entry.model_id} "
                f"({self.entry.context_window} tokens)",
                retryable=False,
            )
        if self.budget:
            self.budget.check_model_call(est_in + out_limit, self.entry.cost(est_in, out_limit))
        provider = self.registry.provider_for(self.entry)
        if provider is None:
            raise ModelError("provider unavailable", retryable=False)
        request = ModelRequest(
            messages=[Message(role="system", content=system), Message(role="user", content=user)],
            json_schema=schema,
            max_output_tokens=out_limit,
            timeout_s=self.timeout_s,
            # At 0 a model shown its rejected answer tends to give it again, word for word.
            temperature=0.3 if self.feedback else 0.0,
        )
        began = time.monotonic()
        try:
            resp = provider.generate(self.entry, request)
        except ModelTruncated as exc:
            tin, tout = exc.input_tokens or est_in, exc.output_tokens or out_limit
            estimated = exc.input_tokens is None or exc.output_tokens is None
            latency = int((time.monotonic() - began) * 1000)
            self.on_usage(tin, tout, estimated, self.entry.cost(tin, tout), latency, False, purpose)
            self.slowest_s = max(self.slowest_s, latency / 1000)
            raise SkillOutputInvalid(
                str(exc),
                errors=[
                    f"the answer was longer than {out_limit} tokens and was cut off; answer briefly, with "
                    "nothing beyond what the schema asks for, and do not repeat yourself"
                ],
            ) from exc
        except ModelError:
            self.on_usage(est_in, 0, True, 0.0, 0, False, purpose)
            raise
        self.slowest_s = max(self.slowest_s, time.monotonic() - began)
        cost = self.entry.cost(resp.input_tokens, resp.output_tokens)
        self.on_usage(
            resp.input_tokens, resp.output_tokens, resp.usage_estimated, cost, resp.latency_ms, True, purpose
        )
        self.last_answer = resp.text
        try:
            parsed = json.loads(_json_text(resp.text))
        except json.JSONDecodeError as exc:
            raise SkillOutputInvalid("model returned invalid JSON", errors=[str(exc)]) from exc
        if not isinstance(parsed, dict):
            raise SkillOutputInvalid("model output must be a JSON object")
        return parsed


@dataclass
class SkillContext:
    """What an implementation can touch: tools (permissioned), an optional model, warnings."""

    execution: ExecutionContext
    manifest: SkillManifest
    strategy: str
    tools: ToolGateway
    model: ModelCall | None
    deadline: float
    warnings: list[str] = field(default_factory=list)

    @property
    def db(self) -> Session:
        return self.execution.db

    def check_deadline(self) -> None:
        if time.monotonic() > self.deadline:
            raise SkillTimeout(f"skill exceeded {self.manifest.timeout_s}s timeout")

    def time_for_another_call(self) -> bool:
        """Whether a call as slow as the slowest so far still fits, so that a good answer is not lost to
        the time limit while trying for a better one."""
        now = time.monotonic()
        spent = self.model.slowest_s if self.model else 0.0
        return now + spent * 1.5 < self.deadline


class SkillImplementation:
    """Subclass per skill. `strategies` must cover the manifest's strategies."""

    strategies: ClassVar[set[str]] = set()

    def run(self, strategy: str, inputs: dict[str, Any], ctx: SkillContext) -> dict[str, Any]:
        raise NotImplementedError

    def preconditions(self) -> dict[str, Callable[[dict[str, Any], SkillContext], str | None]]:
        """name -> check(inputs, ctx) returning an error message or None."""
        return {}

    def postconditions(
        self,
    ) -> dict[str, Callable[[dict[str, Any], dict[str, Any], SkillContext], list[str]]]:
        """name -> check(inputs, output, ctx) returning a list of violations."""
        return {}
