"""Live monitoring: a zero-dependency status page.

Serves an auto-refreshing HTML page from the run's ``status.json``:
current step, message being handled, actions taken so far, budget
consumption and kill-switch state. Stdlib ``http.server`` only.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>NightDesk monitor</title>
<meta http-equiv="refresh" content="2">
<style>body{font-family:monospace;margin:2em;background:#101418;color:#d6e2ee}
h1{font-size:1.2em}pre{background:#1a222b;padding:1em;border-radius:6px}</style>
</head><body><h1>NightDesk — live monitor</h1><pre>__STATUS__</pre></body></html>
"""


def make_server(state_dir: Path, port: int) -> ThreadingHTTPServer:
    status_path = Path(state_dir) / "status.json"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server API
            if status_path.exists():
                status = status_path.read_text(encoding="utf-8")
            else:
                status = json.dumps({"step": "not started"})
            body = PAGE.replace("__STATUS__", status).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # silence access logs
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
