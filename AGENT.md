# AGENT.md — NightDesk

## Track
T1 — Inbox & Calendar (Agentware 2026).

## What it is
An unattended inbox & calendar agent over a local sandboxed mailbox.
Trigger: messages present in the inbox directory at run start. The run
plans, acts, self-checks and writes a digest with no human in the loop.

## Architecture

```
fixtures/inbox/*.eml
        |
   mailstore.load_inbox      parse .eml, strip hidden HTML blocks,
        |                    remove zero-width chars (evidence noted)
   classify (rules | LLM)    category + injection signals
        |
   agent planner             per-category action plan
        |
   guard.check()             kill switch + budgets, before EVERY call
   policy.check()            allowlist, thread-only recipients,
        |                    canary/secret egress scan, hostile lockdown
   act.Tools                 reply / book / archive / quarantine / followup
        |
   trace (hash-chained JSONL) saw / decided / called / returned
        |
   digest.md + self-check
```

## Models
- Mock mode (default for judges): deterministic rule engine,
  `nightdesk/classify.py::RuleClassifier`. No model, no key, no cost.
- LLM mode: Nebius Token Factory chat completions
  (`Qwen/Qwen3-30B-A3B-Instruct-2507` by default, configurable via
  `NIGHTDESK_LLM_MODEL`), used only to propose a category. Falls back
  to the rule engine on any error. A deterministic pre-check classifies
  injection-plus-urgency mail as hostile without asking the model.

## Tools (the complete list — the agent has no others)
- `reply` — write a reply into the sandbox outbox (`.eml` file)
- `book` — append an event to the local `calendar.json`
- `archive` — move a message copy to `archive/`
- `quarantine` — move a message copy to `quarantine/` plus a reason note
- `followup` — append a line to `followups.jsonl`

No network tools, no shell, no file access outside the run state
directory and the read-only inbox/calendar inputs.

## Permissions
Read: the inbox directory and the calendar seed. Write: only inside
the run state directory. The agent never sends real email and never
touches a real calendar.

## Frameworks
None. Python 3.12 standard library only (`email`, `json`, `hashlib`,
`http.server`, `urllib`).
