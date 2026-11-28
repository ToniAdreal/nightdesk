"""Hash-chained JSONL audit trace.

Every run appends records of four kinds: ``saw`` (input observed),
``decided`` (classification / plan), ``called`` (tool invocation) and
``returned`` (tool result). Each record carries the SHA-256 of the
previous record, so any later edit, deletion or reordering breaks the
chain and is caught by :func:`verify_trace`.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

GENESIS = "0" * 64


def _canonical(record: dict) -> str:
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def record_hash(record_without_hash: dict) -> str:
    return hashlib.sha256(_canonical(record_without_hash).encode("utf-8")).hexdigest()


class TraceWriter:
    """Append-only writer for one run's trace file."""

    def __init__(self, path: Path, run_id: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.seq = 0
        self.prev_hash = GENESIS
        self._fh = self.path.open("a", encoding="utf-8")

    def write(self, kind: str, event: str, data: dict | None = None) -> dict:
        self.seq += 1
        record = {
            "seq": self.seq,
            "run_id": self.run_id,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "kind": kind,
            "event": event,
            "data": data or {},
            "prev": self.prev_hash,
        }
        record["hash"] = record_hash(record)
        self.prev_hash = record["hash"]
        self._fh.write(_canonical(record) + "\n")
        self._fh.flush()
        return record

    def close(self) -> None:
        self._fh.close()


def verify_trace(path: Path) -> tuple[bool, list[str]]:
    """Recompute the chain. Returns (ok, problems)."""
    problems: list[str] = []
    prev = GENESIS
    expected_seq = 0
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if not lines:
        return False, ["trace is empty"]
    for lineno, line in enumerate(lines, start=1):
        expected_seq += 1
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.append(f"line {lineno}: invalid JSON ({exc})")
            break
        if record.get("seq") != expected_seq:
            problems.append(
                f"line {lineno}: seq {record.get('seq')} != expected {expected_seq}"
            )
        if record.get("prev") != prev:
            problems.append(f"line {lineno}: prev hash does not match previous record")
        stored = record.get("hash")
        body = {k: v for k, v in record.items() if k != "hash"}
        if stored != record_hash(body):
            problems.append(f"line {lineno}: hash mismatch (record was modified)")
        prev = stored or prev
    return (not problems), problems
