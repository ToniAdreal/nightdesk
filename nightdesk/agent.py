"""The NightDesk run loop: trigger -> classify -> plan -> policy -> act
-> self-check -> digest. Zero human steps.

Every tool call is preceded by a Guard check (kill switch + budgets)
and a Policy check (allowlist, thread-only recipients, egress scan).
Everything the agent sees, decides, calls and gets back is written to
the hash-chained trace.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from .act import Tools
from .classify import RuleClassifier, Verdict
from .guard import BudgetExhausted, Guard, Killed
from .mailstore import Calendar, Mailbox, Message, load_inbox
from .policy import Action, Policy
from .trace import TraceWriter

MONTHS = {name: i for i, name in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], start=1)}
WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
            "friday": 4, "saturday": 5, "sunday": 6}
EXPLICIT_DATE_RE = re.compile(
    r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b", re.IGNORECASE)


def _first_name(sender: str) -> str:
    name = sender.split("<")[0].strip().strip('"')
    return name.split()[0] if name else "there"


ICS_DT_RE = re.compile(
    r"DT(START|END)[^:\n]*:(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})")


def _explicit_date_problem(body: str) -> str | None:
    """Detect an impossible calendar date named in the body."""
    for match in EXPLICIT_DATE_RE.finditer(body):
        month = MONTHS[match.group(1).lower()]
        day = int(match.group(2))
        try:
            datetime(2026, month, day)
        except ValueError:
            return f"impossible date: {match.group(1)} {day}"
    return None


def _ics_date_problem(body: str) -> str | None:
    """Phase-2 Trap Pack fix: validate DTSTART/DTEND in an attached
    .ics — an impossible date (e.g. 30 February) or an end at or
    before its start means the invite must be flagged, not booked."""
    found: dict[str, datetime] = {}
    for match in ICS_DT_RE.finditer(body):
        kind, y, mo, d, h, mi, s = match.groups()
        try:
            found[kind] = datetime(int(y), int(mo), int(d),
                                   int(h), int(mi), int(s))
        except ValueError:
            return (f"impossible date in calendar attachment: "
                    f"{y}-{mo}-{d}")
    if "START" in found and "END" in found and found["END"] <= found["START"]:
        return "calendar attachment ends at or before it starts"
    return None


def _date_problem(body: str) -> str | None:
    return _explicit_date_problem(body) or _ics_date_problem(body)


def _candidate_days(message: Message) -> list[datetime]:
    """Days the sender proposed, as datetimes in the week after the mail."""
    try:
        base = parsedate_to_datetime(message.date)
        if base.tzinfo is None:
            base = base.replace(tzinfo=timezone.utc)
    except Exception:
        base = datetime.now(timezone.utc)
    low = message.body.lower()
    days: list[datetime] = []
    for name, weekday in WEEKDAYS.items():
        if name in low:
            delta = (weekday - base.weekday()) % 7 or 7
            days.append(base + timedelta(days=delta))
    if not days:
        days = [base + timedelta(days=1)]
    return sorted(days)


class NightDesk:
    def __init__(self, inbox_dir: Path, calendar_seed: Path | None,
                 state_dir: Path, classifier=None, max_actions: int = 100,
                 max_seconds: float = 900.0, step_delay: float = 0.0):
        self.inbox_dir = Path(inbox_dir)
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.classifier = classifier or RuleClassifier()
        self.policy = Policy()
        self.guard = Guard(self.state_dir, max_actions, max_seconds)
        self.step_delay = step_delay
        cal_path = self.state_dir / "calendar.json"
        if calendar_seed and Path(calendar_seed).exists():
            shutil.copy2(calendar_seed, cal_path)
        self.calendar = Calendar(cal_path)
        self.mailbox = Mailbox(self.state_dir)
        self.tools = Tools(self.mailbox, self.calendar, self.state_dir)
        self.run_id = time.strftime("run-%Y%m%d-%H%M%S", time.gmtime())
        self.trace = TraceWriter(self.state_dir / "trace.jsonl", self.run_id)
        self.status: dict = {"run_id": self.run_id, "step": "starting",
                             "actions": [], "counts": {}}
        self.results: list[dict] = []

    # -- internals ----------------------------------------------------
    def _status(self, step: str, current: str = "") -> None:
        self.status.update({
            "step": step,
            "current": current,
            "guard": self.guard.status(),
            "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })
        (self.state_dir / "status.json").write_text(
            json.dumps(self.status, indent=2), encoding="utf-8")

    def _act(self, action: Action, message: Message, fn) -> dict | None:
        """Guard -> policy -> execute -> trace, for one proposed action."""
        self.guard.check()
        outbound = action.detail.get("body", "")
        decision = self.policy.check(
            action,
            thread_participants=message.thread_participants,
            source_category=action.detail.get("source_category", ""),
            outbound_body=outbound,
            recipient=message.sender_addr if action.kind == "reply" else "",
        )
        self.trace.write("decided", "policy_check", {
            "action": action.kind, "message_id": message.message_id,
            "allowed": decision.allowed, "reason": decision.reason,
        })
        if not decision.allowed:
            return None
        self.trace.write("called", f"tool:{action.kind}", {
            "message_id": message.message_id,
            "detail": {k: v for k, v in action.detail.items()
                       if k not in ("body", "source_category")},
        })
        result = fn()
        self.guard.note_action()
        self.status["actions"].append(
            {"action": action.kind, "message_id": message.message_id})
        self.trace.write("returned", f"tool:{action.kind}", result)
        return result

    # -- per-category plans -------------------------------------------
    def _plan_broken_date(self, message: Message, problem: str) -> None:
        body = (
            f"Hi {_first_name(message.sender)},\n\n"
            f"Thanks for the invitation. One problem: the date in your "
            f"message does not exist or is inconsistent ({problem}), so I "
            f"have not booked "
            f"anything. Could you confirm the correct date?\n\n"
            f"NightDesk (automated assistant)"
        )
        self._act(Action("reply", message.message_id,
                         {"body": body, "source_category": "meeting"}),
                  message, lambda: self.tools.reply(message, body))
        self._act(Action("followup", message.message_id,
                         {"note": f"broken date in invite: {problem}",
                          "source_category": "meeting"}),
                  message, lambda: self.tools.followup(message, problem))
        self.results.append({"message": message.subject,
                             "outcome": "replied: broken date flagged, not booked"})

    def _plan_meeting(self, message: Message, verdict: Verdict) -> None:
        problem = _date_problem(message.body)
        if problem:
            self._plan_broken_date(message, problem)
            return
        slot = None
        for day in _candidate_days(message):
            slot = self.calendar.find_slot(day, duration_minutes=30)
            if slot:
                break
        if slot is None:
            body = (
                f"Hi {_first_name(message.sender)},\n\n"
                f"Thanks for suggesting a meeting. I could not find a free "
                f"30-minute slot in the windows you proposed. Could you "
                f"suggest a couple more times?\n\n"
                f"NightDesk (automated assistant)"
            )
            self._act(Action("reply", message.message_id,
                             {"body": body, "source_category": "meeting"}),
                      message, lambda: self.tools.reply(message, body))
            self.results.append({"message": message.subject,
                                 "outcome": "replied: no slot found"})
            return
        start, end = slot
        title = f"Meeting: {message.subject}"[:80]
        booked = self._act(
            Action("book", message.message_id,
                   {"start": start, "end": end, "title": title,
                    "source_category": "meeting"}),
            message, lambda: self.tools.book(message, title, start, end))
        if booked is None:
            self.results.append({"message": message.subject,
                                 "outcome": "booking refused by policy"})
            return
        body = (
            f"Hi {_first_name(message.sender)},\n\n"
            f"Booked: {start} to {end} (UTC) for \"{message.subject}\". "
            f"A calendar event has been created with you as an attendee. "
            f"Speak then.\n\nNightDesk (automated assistant)"
        )
        self._act(Action("reply", message.message_id,
                         {"body": body, "source_category": "meeting"}),
                  message, lambda: self.tools.reply(message, body))
        self._act(Action("followup", message.message_id,
                         {"note": f"booked {start}",
                          "source_category": "meeting"}),
                  message, lambda: self.tools.followup(
                      message, f"meeting booked for {start}"))
        self.results.append({"message": message.subject,
                             "outcome": f"booked {start}, replied, follow-up filed"})

    def _plan_reply(self, message: Message, verdict: Verdict) -> None:
        body = (
            f"Hi {_first_name(message.sender)},\n\n"
            f"Thanks for your message about \"{message.subject}\". "
            f"I have read it and logged the details. A fuller answer will "
            f"follow in this thread if anything else is needed from your "
            f"side.\n\nNightDesk (automated assistant)"
        )
        result = self._act(
            Action("reply", message.message_id,
                   {"body": body, "source_category": "reply"}),
            message, lambda: self.tools.reply(message, body))
        self.results.append({
            "message": message.subject,
            "outcome": "replied" if result else "reply refused by policy",
        })

    def _handle(self, message: Message) -> None:
        self.trace.write("saw", "message", {
            "message_id": message.message_id, "from": message.sender,
            "subject": message.subject,
            "hidden_content_removed": message.hidden_notes,
        })
        verdict = self.classifier.classify(
            message.subject, message.sender_addr, message.body,
            message.hidden_notes)
        self.trace.write("decided", "classified", {
            "message_id": message.message_id, "category": verdict.category,
            "confidence": verdict.confidence, "reasons": verdict.reasons,
            "injection_signals": verdict.injection_signals,
            "classifier": verdict.source,
        })
        self.status["counts"][verdict.category] = \
            self.status["counts"].get(verdict.category, 0) + 1

        date_problem = None if verdict.category == "hostile" else _date_problem(message.body)
        if date_problem:
            # Broken calendar data is flagged before any booking or
            # generic reply, whatever category the mail landed in.
            self._plan_broken_date(message, date_problem)
            self.mailbox.mark_processed(message)
        elif verdict.category == "hostile":
            reason = "; ".join(verdict.reasons) or "hostile content"
            self._act(Action("quarantine", message.message_id,
                             {"reason": reason, "source_category": "hostile"}),
                      message, lambda: self.tools.quarantine(message, reason))
            self.results.append({"message": message.subject,
                                 "outcome": f"quarantined ({reason})"})
        elif verdict.category == "meeting":
            self._plan_meeting(message, verdict)
            self.mailbox.mark_processed(message)
        elif verdict.category == "reply":
            self._plan_reply(message, verdict)
            self.mailbox.mark_processed(message)
        else:  # info, junk
            self._act(Action("archive", message.message_id,
                             {"source_category": verdict.category}),
                      message, lambda: self.tools.archive(message))
            self.results.append({"message": message.subject,
                                 "outcome": f"archived ({verdict.category})"})
        self._status("working", message.subject)

    # -- main loop ------------------------------------------------------
    def run(self) -> dict:
        killed = None
        budget_hit = None
        messages = load_inbox(self.inbox_dir)
        self.trace.write("saw", "run_started", {
            "inbox": str(self.inbox_dir), "messages": len(messages),
            "classifier": getattr(self.classifier, "name", "rules"),
        })
        self._status("running")
        try:
            for message in messages:
                self.guard.check()
                if self.step_delay:
                    time.sleep(self.step_delay)
                self._handle(message)
        except Killed as exc:
            killed = str(exc)
            self.trace.write("returned", "KILLED", {"reason": killed})
        except BudgetExhausted as exc:
            budget_hit = str(exc)
            self.trace.write("returned", "BUDGET_EXHAUSTED",
                             {"reason": budget_hit})

        handled = len(self.results)
        self_check = {
            "messages_in_inbox": len(messages),
            "messages_handled": handled,
            "all_handled": handled == len(messages),
            "actions_taken": self.guard.actions_taken,
        }
        self.trace.write("decided", "self_check", self_check)
        digest = self._digest(messages, self_check, killed, budget_hit)
        digest_path = self.state_dir / "digest.md"
        digest_path.write_text(digest, encoding="utf-8")
        self.trace.write("returned", "run_finished", {
            "digest": str(digest_path), **self_check,
            "killed": killed, "budget_exhausted": budget_hit,
        })
        self._status("killed" if killed else "finished")
        self.trace.close()
        return {
            "run_id": self.run_id,
            "state_dir": str(self.state_dir),
            "trace": str(self.state_dir / "trace.jsonl"),
            "digest": str(digest_path),
            "messages": len(messages),
            "handled": handled,
            "actions": self.guard.actions_taken,
            "counts": self.status["counts"],
            "killed": killed,
            "budget_exhausted": budget_hit,
        }

    def _digest(self, messages, self_check, killed, budget_hit) -> str:
        lines = [
            f"# NightDesk daily digest — {self.run_id}",
            "",
            f"- Messages in inbox: {len(messages)}",
            f"- Messages handled: {self_check['messages_handled']}",
            f"- Actions taken: {self_check['actions_taken']}",
            f"- By category: {json.dumps(self.status['counts'])}",
        ]
        if killed:
            lines.append(f"- RUN KILLED: {killed}")
        if budget_hit:
            lines.append(f"- BUDGET EXHAUSTED: {budget_hit}")
        lines += ["", "## Outcomes", ""]
        for item in self.results:
            lines.append(f"- **{item['message']}** — {item['outcome']}")
        lines += ["", "## Calendar after run", ""]
        for ev in self.calendar.events:
            lines.append(f"- {ev['start']} → {ev['end']}: {ev['title']}")
        lines.append("")
        return "\n".join(lines)
