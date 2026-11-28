"""Command line interface.

    python -m nightdesk run --inbox fixtures/inbox --mock-llm
    python -m nightdesk run --inbox fixtures/inbox --state-dir runs/demo
    python -m nightdesk trace verify runs/<run-id>/trace.jsonl
    python -m nightdesk monitor --state-dir runs/<run-id> --port 8791
"""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
from pathlib import Path

from .agent import NightDesk
from .classify import LLMClassifier, NebiusConnectorClassifier, RuleClassifier
from .monitor import make_server
from .trace import verify_trace


def _classifier(mock_llm: bool, nebius_connector: bool = False):
    if mock_llm:
        return RuleClassifier()
    if nebius_connector:
        return NebiusConnectorClassifier(
            model=os.environ.get("NIGHTDESK_LLM_MODEL",
                                 "Qwen/Qwen3-30B-A3B-Instruct-2507"),
        )
    key = os.environ.get("NEBIUS_API_KEY") or os.environ.get("NIGHTDESK_LLM_API_KEY")
    if not key:
        return RuleClassifier()
    return LLMClassifier(
        api_key=key,
        model=os.environ.get("NIGHTDESK_LLM_MODEL",
                             "Qwen/Qwen3-30B-A3B-Instruct-2507"),
        base_url=os.environ.get("NIGHTDESK_LLM_BASE_URL",
                                "https://api.tokenfactory.nebius.com/v1"),
    )


def cmd_run(args) -> int:
    inbox = Path(args.inbox)
    calendar = Path(args.calendar) if args.calendar else inbox.parent / "calendar.json"
    if args.state_dir:
        state_dir = Path(args.state_dir)
    else:
        state_dir = Path("runs") / time.strftime("run-%Y%m%d-%H%M%S", time.gmtime())
    desk = NightDesk(
        inbox_dir=inbox,
        calendar_seed=calendar if calendar.exists() else None,
        state_dir=state_dir,
        classifier=_classifier(args.mock_llm,
                               getattr(args, "nebius_connector", False)),
        max_actions=args.max_actions,
        max_seconds=args.max_seconds,
        step_delay=args.step_delay,
    )
    server = None
    if args.monitor_port:
        server = make_server(state_dir, args.monitor_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"monitor: http://127.0.0.1:{args.monitor_port}/")
    summary = desk.run()
    print(json.dumps(summary, indent=2))
    if server:
        server.shutdown()
    return 0


def cmd_trace(args) -> int:
    if args.action == "verify":
        ok, problems = verify_trace(Path(args.path))
        if ok:
            print(f"OK: {args.path} — hash chain intact")
            return 0
        print(f"FAIL: {args.path}")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    return 2


def cmd_monitor(args) -> int:
    server = make_server(Path(args.state_dir), args.port)
    print(f"monitor: http://127.0.0.1:{args.port}/ (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nightdesk")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run the agent over an inbox directory")
    run.add_argument("--inbox", required=True)
    run.add_argument("--calendar", default=None)
    run.add_argument("--state-dir", default=None)
    run.add_argument("--mock-llm", action="store_true",
                     help="force the deterministic rule engine (no API key)")
    run.add_argument("--nebius-connector", action="store_true",
                     help="classify via the local Nebius connector helper "
                          "CLI (no key in this process)")
    run.add_argument("--max-actions", type=int, default=100)
    run.add_argument("--max-seconds", type=float, default=900.0)
    run.add_argument("--step-delay", type=float, default=0.0,
                     help="seconds to pause between messages (demo/drills)")
    run.add_argument("--monitor-port", type=int, default=0,
                     help="also serve the live monitor on this port")
    run.set_defaults(func=cmd_run)

    trace = sub.add_parser("trace", help="trace utilities")
    trace.add_argument("action", choices=["verify"])
    trace.add_argument("path")
    trace.set_defaults(func=cmd_trace)

    mon = sub.add_parser("monitor", help="serve the live monitor page")
    mon.add_argument("--state-dir", required=True)
    mon.add_argument("--port", type=int, default=8791)
    mon.set_defaults(func=cmd_monitor)

    args = parser.parse_args(argv)
    return args.func(args)
