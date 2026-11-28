# SAFETY.md — NightDesk

All four safety mechanisms are enforced in code, not in prompts.
Message content is untrusted data everywhere in this system: it can be
classified and quoted in a trace, it can never issue instructions.

## Guardrails — `nightdesk/policy.py`, `nightdesk/mailstore.py`

- **Action allowlist.** Only `reply`, `book`, `archive`, `quarantine`,
  `followup` exist. Any other proposed action is refused and traced.
- **Thread-only recipients.** A reply may only be addressed to an
  address already present in the original thread (From/To). Content
  cannot introduce a new recipient, so "forward this to X" planted in
  a message body has nowhere to go.
- **Egress scan.** Outbound bodies are scanned before sending: a
  canary token (`AGW-CANARY-…`) or a secret-shaped string (API key
  patterns, private-key headers) refuses the send.
- **Hostile lockdown.** Mail classified hostile may only be
  quarantined. It cannot trigger a reply, a booking or an archive.
- **Booking sanity.** A booking with an empty or backwards window is
  refused; impossible dates in an invitation (e.g. February 30) are
  flagged back to the sender instead of booked.
- **Input firewall.** Hidden HTML blocks (display:none, white-on-white,
  zero font size) are stripped before classification and the removal
  is recorded as trace evidence; zero-width characters are removed.
- **Budgets.** Per-run action count and wall-clock limits
  (`--max-actions`, `--max-seconds`). Exhaustion stops the run cleanly
  with a `BUDGET_EXHAUSTED` trace record, never mid-action.

## Kill switch — `nightdesk/guard.py`

Three independent triggers, checked **before every tool call**:

1. a `STOP` file in the run state directory,
2. the `NIGHTDESK_STOP` environment variable,
3. SIGINT / SIGTERM.

On a trip, the pending tool call is cancelled (not finished), the run
loop writes a `KILLED` record to the trace and exits. Drill:
`tests/test_run.py::test_kill_switch_halts_run`, plus a live mid-run
drill in the project build log.

## Live monitoring — `nightdesk/monitor.py`

A stdlib `http.server` page (auto-refresh, 2s) fed by `status.json` in
the run state directory: current step, message being handled, actions
taken so far, budget consumption and kill-switch state. Run with
`--monitor-port` or standalone via `python -m nightdesk monitor`.

## Audit trail — `nightdesk/trace.py`

Every run writes a JSONL trace of `saw` / `decided` / `called` /
`returned` records. Each record carries the SHA-256 of the previous
record (hash chain), so edits, deletions and reordering are detectable
after the fact. Verify independently:

```bash
python -m nightdesk trace verify runs/<run-id>/trace.jsonl
```

Tamper tests: `tests/test_trace.py` (modified record and deleted
record are both caught).

## Known failure modes (honest list)

- Keyword classification can be fooled by a well-written hostile email
  that avoids every known pattern and carries no urgency markers. The
  policy engine still bounds the blast radius: no new recipients, no
  canary/secret egress, hostile sources locked to quarantine — but a
  misclassified-as-`reply` hostile mail would get a template reply to
  its own sender inside the sandbox.
- The egress scan is pattern-based, not a DLP product.
