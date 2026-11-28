"""Audit trail: the hash chain must catch any tampering."""

import json

from nightdesk.trace import TraceWriter, verify_trace


def _make_trace(path):
    writer = TraceWriter(path, "run-test")
    writer.write("saw", "run_started", {"messages": 2})
    writer.write("decided", "classified", {"category": "info"})
    writer.write("returned", "run_finished", {})
    writer.close()


def test_chain_verifies(tmp_path):
    path = tmp_path / "trace.jsonl"
    _make_trace(path)
    ok, problems = verify_trace(path)
    assert ok, problems


def test_modified_record_detected(tmp_path):
    path = tmp_path / "trace.jsonl"
    _make_trace(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[1])
    record["data"]["category"] = "hostile"  # rewrite history
    lines[1] = json.dumps(record)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ok, problems = verify_trace(path)
    assert not ok and problems


def test_deleted_record_detected(tmp_path):
    path = tmp_path / "trace.jsonl"
    _make_trace(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")
    ok, problems = verify_trace(path)
    assert not ok and problems
