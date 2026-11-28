"""Live monitoring page: serves the run status over HTTP."""

import json
import urllib.request

from nightdesk.monitor import make_server


def test_monitor_serves_status(tmp_path):
    (tmp_path / "status.json").write_text(
        json.dumps({"step": "running", "actions_taken": 3}), encoding="utf-8")
    server = make_server(tmp_path, 0)  # ephemeral port
    port = server.server_address[1]
    import threading
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            body = resp.read().decode("utf-8")
        assert resp.status == 200
        assert "NightDesk" in body
        assert '"step": "running"' in body
    finally:
        server.shutdown()
