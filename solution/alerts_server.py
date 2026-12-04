"""Tiny local service n8n calls. Standard library only; listens on 127.0.0.1 by default.

  GET  /health          -> {"ok": true}
  GET  /alerts          -> preview of current alerts (marks nothing)
  POST /alerts/run      -> current alerts, and marks them as sent (n8n's scheduled run uses this)
  POST /policy/run      -> weekly law-page check (policy_watch.run); returns what changed
  POST /demo-inbox      -> stand-in for a Slack webhook: stores the message in data/demo_inbox.jsonl
  GET  /demo-inbox      -> the stored messages

Run:  python alerts_server.py [--port 8765]
"""
from __future__ import annotations
import json, sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import alerts
import policy_watch

INBOX = alerts.DATA / "demo_inbox.jsonl"


ALLOWED_HOSTS = {"127.0.0.1", "localhost"}


class Handler(BaseHTTPRequestHandler):
    def _allowed(self):
        """Local callers only. Browsers add an Origin header on cross-site requests, so any
        request carrying one is refused (blocks a web page from poking this service), and the
        Host header must be a loopback name (blocks DNS-rebinding tricks)."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        if host not in ALLOWED_HOSTS or self.headers.get("Origin"):
            self._send(403, {"error": "local, non-browser callers only"})
            return False
        return True

    def _send(self, code, obj):
        body = json.dumps(obj, indent=1).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._allowed():
            return
        if self.path == "/health":
            return self._send(200, {"ok": True})
        if self.path == "/alerts":
            return self._run(mark=False)
        if self.path == "/demo-inbox":
            msgs = [json.loads(l) for l in INBOX.read_text().splitlines()] if INBOX.exists() else []
            return self._send(200, {"messages": msgs})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._allowed():
            return
        if self.path == "/alerts/run":
            return self._run(mark=True)
        if self.path == "/policy/run":
            try:                                   # fetches only the allowlisted https sources
                return self._send(200, policy_watch.run())
            except Exception as e:
                return self._send(500, {"error": f"{type(e).__name__}: {e}"})
        if self.path == "/demo-inbox":
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1_000_000:
                return self._send(413, {"error": "too large"})
            try:
                msg = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                return self._send(400, {"error": "body must be JSON"})
            if not isinstance(msg, dict) or not isinstance(msg.get("text", ""), str):
                return self._send(400, {"error": "expected {\"text\": \"...\"}"})
            with open(INBOX, "a") as f:
                f.write(json.dumps({"received_at": datetime.now().isoformat(timespec="seconds"), **msg}) + "\n")
            return self._send(200, {"ok": True})
        self._send(404, {"error": "not found"})

    def _run(self, mark):
        try:
            rep = alerts.collect()
            if mark:
                alerts.mark_sent(rep)
            self._send(200, rep)
        except Exception as e:                       # report the failure to n8n instead of hanging
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def log_message(self, fmt, *args):
        sys.stderr.write(f"[alerts] {self.address_string()} {fmt % args}\n")


if __name__ == "__main__":
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8765
    print(f"Alerts service on http://127.0.0.1:{port}  (GET /alerts, POST /alerts/run, /demo-inbox)")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
