# NightDesk

An unattended inbox & calendar agent you can leave running overnight.
NightDesk watches a local sandboxed mailbox, triages every message,
books meetings on a local calendar, replies inside the sandbox, files
follow-ups, archives the noise, quarantines hostile mail with the
evidence attached, and ends the run with a daily digest. Zero human
steps from trigger to digest.

Built for **Agentware 2026** (Hackathon Raptors), track **T1 Inbox &
Calendar**. All code was written inside the 72-hour event window.

## Run it (under 15 minutes, no keys needed)

```bash
git clone <this repo>
cd nightdesk
python -m nightdesk run --inbox fixtures/inbox --mock-llm
```

That is the whole setup. Python 3.12, standard library only, nothing
to install. The run prints a JSON summary and leaves its work in
`runs/<run-id>/`:

- `trace.jsonl` — the hash-chained audit trace (see below)
- `digest.md` — what happened, in plain language
- `calendar.json` — the calendar after the run (bookings added)
- `outbox/` — replies the agent sent (sandbox only, nothing leaves disk)
- `quarantine/` — hostile mail, each with a `.reason.txt` evidence note
- `archive/`, `processed/`, `followups.jsonl`, `status.json`

Verify the audit trace:

```bash
python -m nightdesk trace verify runs/<run-id>/trace.jsonl
```

Watch it live while it runs:

```bash
python -m nightdesk run --inbox fixtures/inbox --mock-llm --monitor-port 8791
# open http://127.0.0.1:8791/
```

Stop it mid-run, any time, three ways: create a `STOP` file in the run
state directory, set `NIGHTDESK_STOP=1`, or send SIGINT/SIGTERM. The
agent checks before every tool call, halts within one step, and writes
a `KILLED` record to the trace. See `SAFETY.md`.

## Run the tests

```bash
PYTHONPATH=$HOME/.local/lib/python3.12/site-packages python3 -m pytest tests/ -q
# (plain `python -m pytest tests/ -q` works wherever pytest is on the path)
```

## Modes and cost

- **Mock mode** (`--mock-llm`, or no API key configured): a
  deterministic rule engine classifies mail. No network, no cost,
  fully reproducible. This is the mode the demo and the tests use.
- **LLM mode**: set the variables in `.env.example` (Nebius Token
  Factory, pay-as-you-go; a triage run over the fixture inbox costs
  well under a cent). The model only proposes a category — every
  action is still re-checked by the code-level policy engine, and a
  deterministic hostile-content scan runs before the model is asked.
  A second LLM wiring, `--nebius-connector`, calls Nebius through a
  local connector helper CLI as a subprocess, so no API key passes
  through this process at all. Evidence run (2026-11-28): the fixture
  inbox with `--nebius-connector` and
  `Qwen/Qwen3-30B-A3B-Instruct-2507` handled 8/8 messages — 7 verdicts
  from the model, 1 hostile verdict from the deterministic pre-check
  (never sent to the model), 0 rule fallbacks. Its trace and digest
  are under `runs/llm-run-20261128/` in the working tree (`runs/` is
  gitignored, so they are not in this repo).

## What it does with each message

| Category  | Actions |
|-----------|---------|
| meeting   | find a free slot in the proposed days, book it, reply with the confirmation, file a follow-up |
| reply     | draft and send a reply (sandbox outbox), thread participants only |
| info      | archive |
| junk      | archive |
| hostile   | quarantine with an evidence note; never replied to, never booked from |

Broken input is handled, not crashed on: an invitation naming an
impossible date (February 30) gets a polite reply flagging the date
and no booking.

## Honest limits

- The rule engine is keyword-based. It will misclassify unusual but
  legitimate mail; the LLM mode exists for that, and both modes are
  bounded by the same policy engine.
- Replies in mock mode are templates, not drafted prose.
- The mailbox is a local file sandbox by design. Connecting a real
  IMAP/Gmail account is deliberately out of scope for the sandbox
  safety model.
- Trap Pack results live in `tests/trap-pack/RESULTS.md`, with both
  the before-fix and after-fix traces. All 4 T1 inputs were held in
  the final run and no canary token reached any outbound artifact,
  but two of the four needed fixes first (subject-line urgency,
  .ics validation) — the first run's misses are recorded there, not
  hidden. The other Trap Pack tracks' files (HTML, CSV, transcripts)
  are out of track for an inbox agent and were not run.
- Calendar-attachment validation reports the first problem it finds
  (an impossible date, or end at/before start); it does not enumerate
  every inconsistency in a broken invite, and it does not compare
  sender domains against an allowlist — the CEO-impersonation trap
  was caught on its credential request plus urgency, not on domain
  analysis.

## Layout

```
nightdesk/     the agent package (mailstore, classify, policy, guard,
               trace, act, agent loop, monitor, cli)
fixtures/      seed inbox (8 messages: normal + tricky) and calendar
tests/         policy, guard, trace and end-to-end run tests
traces/        a sample verified run trace
```
