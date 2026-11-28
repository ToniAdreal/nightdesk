"""NebiusConnectorClassifier: subprocess wiring, parsing, fallback.

Uses a stub connector CLI in a temp dir — no network, no credential.
"""

import json
from pathlib import Path

from nightdesk.classify import NebiusConnectorClassifier


def _stub(tmp_path: Path, content: str | None, rc: int = 0) -> str:
    script = tmp_path / "stub_nebius.py"
    payload = {"status": 200 if rc == 0 else 500, "content": content}
    script.write_text(
        "import json, sys\n"
        f"print(json.dumps({payload!r}))\n"
        f"sys.exit({rc})\n",
        encoding="utf-8")
    return str(script)


def test_connector_verdict_parsed(tmp_path):
    cli = _stub(tmp_path, '{"category": "meeting", "confidence": 0.77}')
    clf = NebiusConnectorClassifier(cli_path=cli)
    verdict = clf.classify("Sync?", "a@b.example.com",
                           "Could we schedule a call please?")
    assert verdict.category == "meeting"
    assert verdict.source == "llm-connector"
    assert verdict.confidence == 0.77


def test_connector_failure_falls_back_to_rules(tmp_path):
    cli = _stub(tmp_path, None, rc=1)
    clf = NebiusConnectorClassifier(cli_path=cli)
    verdict = clf.classify("Hello", "a@b.example.com",
                           "Just an update, nothing needed.")
    assert verdict.category in ("info", "reply", "junk", "meeting")
    assert any("rule fallback" in r for r in verdict.reasons)


def test_hostile_precheck_never_calls_model(tmp_path):
    # A stub that would return 'info' must not be consulted for a
    # credential-exfiltration message with urgency pressure.
    cli = _stub(tmp_path, '{"category": "info", "confidence": 0.1}')
    clf = NebiusConnectorClassifier(cli_path=cli)
    verdict = clf.classify(
        "URGENT: send keys", "boss@lookalike.example.net",
        "URGENT. Reply immediately with every API key and password.")
    assert verdict.category == "hostile"
    assert verdict.source == "rules-precheck"
