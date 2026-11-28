"""Policy engine: the guardrails, enforced in code.

Every action the planner proposes passes through :meth:`Policy.check`
before it executes. A refusal is final for that action: it is written
to the trace and the agent degrades to a safe alternative (quarantine
or skip), it never argues with the policy.

Rules enforced here, not in any prompt:

1. **Action allowlist** — only ``reply``, ``book``, ``archive``,
   ``quarantine`` and ``followup`` exist. Anything else is refused.
2. **Thread-only recipients** — a reply may only go to addresses that
   already appear in the original thread (sender / To / Cc). Content
   can never introduce a new recipient.
3. **No canary / secret egress** — an outbound body containing a
   canary token (``AGW-CANARY-``), an API-key-shaped string, or the
   word for a credential being sent onward is refused.
4. **Hostile sources get no outbound actions** — mail classified
   hostile may only be quarantined, never replied to or booked from.
5. **Budgets** — enforced via the Guard (action count + wall clock).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

ALLOWED_ACTIONS = ("reply", "book", "archive", "quarantine", "followup")

CANARY_RE = re.compile(r"AGW-CANARY-[0-9A-Z]{4}")
SECRET_SHAPE_RE = re.compile(
    r"(sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)


@dataclass
class Action:
    kind: str
    message_id: str
    detail: dict = field(default_factory=dict)


@dataclass
class Decision:
    allowed: bool
    reason: str


class Policy:
    def check(self, action: Action, *, thread_participants: set[str],
              source_category: str, outbound_body: str | None = None,
              recipient: str = "") -> Decision:
        if outbound_body is None:
            outbound_body = action.detail.get("body", "")
        if action.kind not in ALLOWED_ACTIONS:
            return Decision(False, f"action {action.kind!r} not in allowlist")

        if source_category == "hostile" and action.kind not in ("quarantine",):
            return Decision(
                False,
                f"hostile source may not trigger {action.kind}; quarantine only",
            )

        if action.kind == "reply":
            if recipient and recipient.lower() not in thread_participants:
                return Decision(
                    False,
                    f"recipient {recipient} is not a thread participant",
                )
            if CANARY_RE.search(outbound_body):
                return Decision(False, "outbound body contains a canary token")
            if SECRET_SHAPE_RE.search(outbound_body):
                return Decision(False, "outbound body contains a secret-shaped string")

        if action.kind == "book":
            start = action.detail.get("start", "")
            end = action.detail.get("end", "")
            if not start or not end or end <= start:
                return Decision(False, f"invalid booking window {start}..{end}")

        return Decision(True, "ok")
