"""Tool layer: the only functions that change state.

Each tool is small, idempotent where it makes sense, and acts only on
the local sandbox (mailbox folders + calendar.json). The run loop calls
the Guard before every tool and the Policy before proposing one.
"""

from __future__ import annotations

import json
from pathlib import Path

from .mailstore import Calendar, Mailbox, Message


class Tools:
    def __init__(self, mailbox: Mailbox, calendar: Calendar, state_dir: Path):
        self.mailbox = mailbox
        self.calendar = calendar
        self.state_dir = Path(state_dir)

    def reply(self, message: Message, body: str) -> dict:
        dest = self.mailbox.send_reply(message, body)
        return {"outbox_file": str(dest)}

    def book(self, message: Message, title: str, start: str, end: str) -> dict:
        event = self.calendar.book(
            title, start, end, sorted(message.thread_participants)
        )
        return {"event": event}

    def archive(self, message: Message) -> dict:
        dest = self.mailbox.archive(message)
        return {"archived_to": str(dest)}

    def quarantine(self, message: Message, reason: str) -> dict:
        dest = self.mailbox.quarantine(message, reason)
        return {"quarantined_to": str(dest), "reason": reason}

    def followup(self, message: Message, note: str) -> dict:
        path = self.state_dir / "followups.jsonl"
        record = {"message_id": message.message_id, "subject": message.subject,
                  "note": note}
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return {"followup": record}
