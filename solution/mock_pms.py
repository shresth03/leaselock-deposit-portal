"""Mock property-management system (PMS) for the UiPath bot to type into.

A stand-in for screens like Yardi/RealPage/Entrata, which often have no API for posting offline
payments, which is why an RPA bot is used. Local only (127.0.0.1), no logins, sample data.

  GET  /                      lease search page
  GET  /ledger?lease=D00012   resident ledger + "Post entry" form (stable element ids for selectors)
  POST /ledger?lease=...      post an entry (server refuses duplicate references and bad values)
  GET  /api/ledger?lease=...  JSON, for checking the bot's work
  POST /api/reset             reset to the seed data

Run:  python mock_pms.py [--port 8770]
"""
from __future__ import annotations
import csv, html, json, re, sys
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DATA = Path(__file__).resolve().parent / "data"
STORE = DATA / "mock_pms.json"
ENTRY_TYPES = ["Deposit received", "Deposit refund", "Deduction to owner"]
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}


def seed() -> dict:
    leases = {}
    with open(DATA / "deposits.csv") as f:
        for r in csv.DictReader(f):
            leases[r["case_id"]] = {"lease": r["case_id"], "property": r["property_id"], "state": r["state"],
                                    "deposit": float(r["deposit_amount"]), "entries": []}
    for c in json.loads((DATA / "sample_moveouts.json").read_text()):
        leases[c["case_id"]] = {"lease": c["case_id"], "property": "P-DEMO", "state": c["state"], "deposit": float(c["deposit"]),
                                "entries": [{"type": "Deposit received", "amount": float(c["deposit"]), "date": "2025-11-15",
                                             "reference": f"DEP-{c['case_id']}", "memo": "Card payment (Stripe)", "posted_at": "seed"}]}
    return {"leases": leases}


def load() -> dict:
    try:
        return json.loads(STORE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        db = seed(); save(db); return db


def save(db):
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(db))
    tmp.replace(STORE)


def validate(db, lease, form) -> tuple[dict | None, str]:
    if lease not in db["leases"]:
        return None, f"Error: lease {lease} not found"
    typ, ref = form.get("entryType", ""), form.get("reference", "").strip()
    if typ not in ENTRY_TYPES:
        return None, "Error: choose an entry type"
    try:
        amt = float(form.get("amount", "").replace(",", "").replace("$", ""))
    except ValueError:
        return None, "Error: amount must be a number"
    if amt <= 0 or round(amt, 2) != amt or amt > 100000:
        return None, "Error: amount must be positive, max 2 decimals"
    try:
        d = date.fromisoformat(form.get("date", ""))
    except ValueError:
        return None, "Error: date must be YYYY-MM-DD"
    if d > date.today():
        return None, "Error: date is in the future"
    if not re.fullmatch(r"[A-Za-z0-9-]{3,40}", ref):
        return None, "Error: reference must be 3-40 letters, digits or dashes"
    if any(e["reference"] == ref for l in db["leases"].values() for e in l["entries"]):
        return None, f"Error: duplicate reference {ref} (already posted)"
    return {"type": typ, "amount": amt, "date": d.isoformat(), "reference": ref,
            "memo": form.get("memo", "")[:200], "posted_at": datetime.now().isoformat(timespec="seconds")}, f"Posted: {ref}"


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>{title} - Demo PMS</title>
<style>body{{font:15px system-ui;margin:24px;max-width:960px}}h1{{font-size:22px}}table{{border-collapse:collapse;width:100%}}
td,th{{border-bottom:1px solid #ddd;padding:6px;text-align:left}}.msg{{padding:8px;margin:10px 0;border-radius:4px}}
.ok{{background:#e6f4ea}}.err{{background:#fde8e8}}label{{display:block;margin-top:8px}}input,select{{font:15px system-ui;padding:4px}}</style>
</head><body><p><a href="/">Lease search</a> · <b>Demo Property Manager</b> (mock system, sample data)</p>{body}</body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _ok(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if host not in ALLOWED_HOSTS:
            self._send(403, "text/plain", "local only"); return False
        return True

    def _send(self, code, ctype, body):
        b = body.encode()
        self.send_response(code); self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def _page(self, title, body, code=200):
        self._send(code, "text/html", PAGE.format(title=html.escape(title), body=body))

    def do_GET(self):
        if not self._ok():
            return
        u = urlparse(self.path); q = parse_qs(u.query)
        lease = (q.get("lease") or [""])[0].strip()
        if u.path == "/":
            return self._page("Lease search", """<h1>Find a lease</h1><form action="/ledger" method="get">
<input id="leaseSearch" name="lease" placeholder="Lease id, e.g. D00012"> <button id="btnFind" type="submit">Open ledger</button></form>""")
        if u.path == "/ledger":
            return self._ledger(lease, (q.get("msg") or [""])[0])
        if u.path == "/api/ledger":
            db = load()
            return self._send(200, "application/json", json.dumps(db["leases"].get(lease) or {"error": "not found"}))
        self._send(404, "text/plain", "not found")

    def do_POST(self):
        if not self._ok():
            return
        u = urlparse(self.path)
        if u.path == "/api/reset":
            save(seed()); return self._send(200, "application/json", '{"ok": true}')
        if u.path != "/ledger":
            return self._send(404, "text/plain", "not found")
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20000:
            return self._send(413, "text/plain", "too large")
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
        lease = (parse_qs(u.query).get("lease") or [""])[0].strip()
        db = load()
        entry, msg = validate(db, lease, form)
        if entry:
            db["leases"][lease]["entries"].append(entry); save(db)
        return self._ledger(lease, msg, code=200 if entry else 422)

    def _ledger(self, lease, msg, code=200):
        db = load(); l = db["leases"].get(lease)
        m = f'<div id="result" class="msg {"ok" if msg.startswith("Posted") else "err"}">{html.escape(msg)}</div>' if msg else '<div id="result"></div>'
        if not l:
            return self._page("Not found", f'<h1>Lease not found</h1><div id="result" class="msg err">Error: lease {html.escape(lease)} not found</div>', 404)
        rows = "".join(f'<tr id="ref-{html.escape(e["reference"])}"><td>{e["date"]}</td><td>{html.escape(e["type"])}</td>'
                       f'<td>${e["amount"]:,.2f}</td><td>{html.escape(e["reference"])}</td><td>{html.escape(e["memo"])}</td></tr>'
                       for e in l["entries"])
        bal = sum(e["amount"] if e["type"] == "Deposit received" else -e["amount"] for e in l["entries"])
        opts = "".join(f"<option>{t}</option>" for t in ENTRY_TYPES)
        body = f"""<h1 id="leaseTitle">Lease {html.escape(lease)} · {l['state']} · property {l['property']}</h1>{m}
<p>Deposit on lease: ${l['deposit']:,.2f} · Deposit balance held: <b id="balance">${bal:,.2f}</b></p>
<table id="ledger"><tr><th>Date</th><th>Type</th><th>Amount</th><th>Reference</th><th>Memo</th></tr>{rows}</table>
<h2>Post entry</h2><form id="postForm" method="post" action="/ledger?lease={html.escape(lease)}">
<label>Type <select id="entryType" name="entryType"><option value="">Choose…</option>{opts}</select></label>
<label>Amount <input id="amount" name="amount"></label>
<label>Date (YYYY-MM-DD) <input id="date" name="date"></label>
<label>Reference <input id="reference" name="reference"></label>
<label>Memo <input id="memo" name="memo" size="50"></label>
<p><button id="btnPost" type="submit">Post</button></p></form>"""
        self._page(f"Lease {lease}", body, code)

    def log_message(self, fmt, *args):
        sys.stderr.write(f"[pms] {fmt % args}\n")


if __name__ == "__main__":
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8770
    print(f"Mock PMS on http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
