"""Per-run usage accounting and budget enforcement (NF-4, NF-6)."""

from __future__ import annotations

import threading
from contextvars import ContextVar
from dataclasses import dataclass, field

from app.llm.types import Usage


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class CallRecord:
    stage: str
    provider: str
    model: str
    usage: Usage
    cost_usd: float | None
    latency_ms: float
    cached: bool


@dataclass
class UsageTracker:
    """Collects every model call in a scope (a case run or an evaluation run)."""

    budget_usd: float | None = None
    calls: list[CallRecord] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def total_cost_usd(self) -> float:
        return sum(c.cost_usd or 0.0 for c in self.calls)

    @property
    def unknown_cost_calls(self) -> int:
        return sum(1 for c in self.calls if c.cost_usd is None and not c.cached)

    @property
    def total_usage(self) -> Usage:
        total = Usage()
        for c in self.calls:
            total = total + c.usage
        return total

    def check_budget(self) -> None:
        if self.budget_usd is not None and self.total_cost_usd >= self.budget_usd:
            raise BudgetExceeded(
                f"budget of ${self.budget_usd:.2f} reached (spent ${self.total_cost_usd:.4f})"
            )

    def record(self, rec: CallRecord) -> None:
        with self._lock:
            self.calls.append(rec)

    def by_stage(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for c in self.calls:
            s = out.setdefault(
                c.stage, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
            )
            s["calls"] += 1
            s["input_tokens"] += c.usage.input_tokens
            s["output_tokens"] += c.usage.output_tokens
            s["cost_usd"] += c.cost_usd or 0.0
        return out


current_tracker: ContextVar[UsageTracker | None] = ContextVar("usage_tracker", default=None)
