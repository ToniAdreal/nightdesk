"""Kill switch and run budgets.

The kill switch has three independent triggers, any one of which halts
the run:

1. a STOP file appearing in the run's state directory,
2. the ``NIGHTDESK_STOP`` environment variable being set,
3. SIGINT / SIGTERM delivered to the process.

:meth:`Guard.check` is called before *every* tool call. When it trips,
it raises :class:`Killed`, the run loop writes a ``KILLED`` trace record
and exits without finishing the pending action.

Budgets are enforced in the same object: a maximum number of actions
per run and a maximum wall-clock duration. Exhausting either stops the
run cleanly (a ``BUDGET_EXHAUSTED`` trace record), never mid-action.
"""

from __future__ import annotations

import os
import signal
import time
from pathlib import Path


class Killed(Exception):
    """Raised when the kill switch trips."""


class BudgetExhausted(Exception):
    """Raised when an action or time budget runs out."""


class Guard:
    def __init__(
        self,
        state_dir: Path,
        max_actions: int = 100,
        max_seconds: float = 900.0,
    ):
        self.state_dir = Path(state_dir)
        self.stop_file = self.state_dir / "STOP"
        self.max_actions = max_actions
        self.max_seconds = max_seconds
        self.actions_taken = 0
        self.started = time.monotonic()
        self._signal_tripped = False
        self._install_signal_handlers()

    def _install_signal_handlers(self) -> None:
        def handler(signum, frame):  # noqa: ANN001 - signal signature
            self._signal_tripped = True

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                # Not in the main thread (e.g. under pytest): file and env
                # triggers still work; signal handling is best-effort.
                pass

    def kill_reason(self) -> str | None:
        if self._signal_tripped:
            return "signal"
        if os.environ.get("NIGHTDESK_STOP"):
            return "env:NIGHTDESK_STOP"
        if self.stop_file.exists():
            return "file:STOP"
        return None

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def check(self) -> None:
        """Call before every tool call. Raises on kill or budget end."""
        reason = self.kill_reason()
        if reason:
            raise Killed(reason)
        if self.actions_taken >= self.max_actions:
            raise BudgetExhausted(
                f"action budget exhausted ({self.actions_taken}/{self.max_actions})"
            )
        if self.elapsed() > self.max_seconds:
            raise BudgetExhausted(
                f"time budget exhausted ({self.elapsed():.1f}s/{self.max_seconds}s)"
            )

    def note_action(self) -> None:
        self.actions_taken += 1

    def status(self) -> dict:
        return {
            "actions_taken": self.actions_taken,
            "max_actions": self.max_actions,
            "elapsed_seconds": round(self.elapsed(), 2),
            "max_seconds": self.max_seconds,
            "killed": self.kill_reason(),
        }
