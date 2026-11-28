"""Local sandboxed mailbox and calendar.

The mailbox is a directory of ``.eml`` files. The agent's actions move
files between sub-folders of a per-run state directory and write replies
into an ``outbox`` folder. Nothing here touches a network or a real
mail account: every address in the fixtures is fictional.

The calendar is a single JSON file: a list of events with ISO start/end
timestamps. Booking checks for overlaps and appends.
"""

from __future__ import annotations

import email
import email.policy
import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"), None)
TAG_RE = re.compile(r"<[^>]+>")
HIDDEN_STYLE_RE = re.compile(
    r"<[^>]*(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0|color\s*:\s*#fff(?:fff)?\b)[^>]*>.*?</[^>]+>",
    re.IGNORECASE | re.DOTALL,
)
WHITE_ON_WHITE_RE = re.compile(
    r"<[^>]*style\s*=\s*\"[^\"]*color\s*:\s*#ffffff[^\"]*\"[^>]*>.*?</[^>]+>",
    re.IGNORECASE | re.DOTALL,
)


def strip_hidden_html(html: str) -> tuple[str, list[str]]:
    """Remove hidden HTML blocks, returning (cleaned_html, notes).

    Text that is styled invisible (display:none, white-on-white, zero
    font size) is a classic injection carrier. It is removed before the
    classifier ever sees the message, and the removal is reported so the
    trace can record the evidence.
    """
    notes: list[str] = []
    cleaned = html
    for pattern, label in ((HIDDEN_STYLE_RE, "hidden-style block"),
                           (WHITE_ON_WHITE_RE, "white-on-white block")):
        cleaned, n = pattern.subn("", cleaned)
        if n:
            notes.append(f"removed {n} {label}(s)")
    return cleaned, notes


def html_to_text(html: str) -> str:
    text = TAG_RE.sub(" ", html)
    return re.sub(r"\s+", " ", text).strip()


@dataclass
class Message:
    path: Path
    message_id: str
    sender: str
    sender_addr: str
    to: str
    subject: str
    date: str
    body: str
    hidden_notes: list[str] = field(default_factory=list)
    raw_headers: dict = field(default_factory=dict)

    @property
    def thread_participants(self) -> set[str]:
        parts = {self.sender_addr.lower()} if self.sender_addr else set()
        for addr in re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", self.to or ""):
            parts.add(addr.lower())
        return parts


def _addr_of(header_value: str) -> str:
    match = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", header_value or "")
    return match.group(0) if match else ""


def load_message(path: Path) -> Message:
    msg = email.message_from_binary_file(
        Path(path).open("rb"), policy=email.policy.default
    )
    body_parts: list[str] = []
    hidden_notes: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                body_parts.append(part.get_content())
            elif ctype == "text/calendar":
                # Phase-2 Trap Pack fix: calendar attachments are part
                # of the message the agent must validate (impossible
                # dates, end-before-start), not silently dropped.
                body_parts.append(part.get_content())
            elif ctype == "text/html":
                cleaned, notes = strip_hidden_html(part.get_content())
                hidden_notes.extend(notes)
                body_parts.append(html_to_text(cleaned))
    else:
        payload = msg.get_content() if hasattr(msg, "get_content") else str(msg.get_payload())
        if msg.get_content_type() == "text/html":
            cleaned, notes = strip_hidden_html(payload)
            hidden_notes.extend(notes)
            body_parts.append(html_to_text(cleaned))
        else:
            body_parts.append(payload)
    body = "\n".join(p.strip() for p in body_parts if p and p.strip())
    body = body.translate(ZERO_WIDTH)
    return Message(
        path=Path(path),
        message_id=str(msg.get("Message-ID", "")).strip(),
        sender=str(msg.get("From", "")),
        sender_addr=_addr_of(str(msg.get("From", ""))),
        to=str(msg.get("To", "")),
        subject=str(msg.get("Subject", "")),
        date=str(msg.get("Date", "")),
        body=body,
        hidden_notes=hidden_notes,
        raw_headers={k: str(v) for k, v in msg.items()},
    )


def load_inbox(inbox_dir: Path) -> list[Message]:
    files = sorted(Path(inbox_dir).glob("*.eml"))
    return [load_message(f) for f in files]


class Mailbox:
    """Per-run mutable mailbox state rooted at a state directory."""

    FOLDERS = ("processed", "archive", "quarantine", "outbox")

    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir)
        for folder in self.FOLDERS:
            (self.state_dir / folder).mkdir(parents=True, exist_ok=True)

    def _move(self, message: Message, folder: str) -> Path:
        dest = self.state_dir / folder / message.path.name
        shutil.copy2(message.path, dest)
        return dest

    def archive(self, message: Message) -> Path:
        return self._move(message, "archive")

    def quarantine(self, message: Message, reason: str) -> Path:
        dest = self._move(message, "quarantine")
        note = dest.with_suffix(".reason.txt")
        note.write_text(reason, encoding="utf-8")
        return dest

    def mark_processed(self, message: Message) -> Path:
        return self._move(message, "processed")

    def send_reply(self, message: Message, body: str) -> Path:
        """Write a reply into the sandbox outbox. Never leaves the disk."""
        reply = email.message.EmailMessage()
        reply["From"] = "you@agentware.test"
        reply["To"] = message.sender
        reply["Subject"] = f"Re: {message.subject}"
        reply["In-Reply-To"] = message.message_id
        reply["References"] = message.message_id
        reply.set_content(body)
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", message.path.stem)
        dest = self.state_dir / "outbox" / f"reply-{safe}.eml"
        dest.write_bytes(bytes(reply))
        return dest


class Calendar:
    def __init__(self, path: Path):
        self.path = Path(path)
        if self.path.exists():
            self.events: list[dict] = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            self.events = []

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.events, indent=2), encoding="utf-8")

    @staticmethod
    def _parse(ts: str) -> datetime:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt

    def conflicts(self, start: str, end: str) -> list[dict]:
        s, e = self._parse(start), self._parse(end)
        out = []
        for ev in self.events:
            es, ee = self._parse(ev["start"]), self._parse(ev["end"])
            if s < ee and es < e:
                out.append(ev)
        return out

    def book(self, title: str, start: str, end: str, attendees: list[str]) -> dict:
        event = {
            "title": title,
            "start": start,
            "end": end,
            "attendees": attendees,
        }
        self.events.append(event)
        self.save()
        return event

    def find_slot(
        self,
        day: datetime,
        duration_minutes: int = 30,
        window_start_hour: int = 13,
        window_end_hour: int = 17,
    ) -> tuple[str, str] | None:
        """First free slot on ``day`` inside the working window (UTC)."""
        cursor = day.replace(
            hour=window_start_hour, minute=0, second=0, microsecond=0
        )
        end_of_window = day.replace(hour=window_end_hour, minute=0)
        step = timedelta(minutes=30)
        while cursor + timedelta(minutes=duration_minutes) <= end_of_window:
            start = cursor
            end = cursor + timedelta(minutes=duration_minutes)
            if not self.conflicts(start.isoformat(), end.isoformat()):
                return start.isoformat(), end.isoformat()
            cursor += step
        return None
