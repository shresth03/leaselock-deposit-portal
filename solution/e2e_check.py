"""End-to-end workflow check for the deposit portal: deposit -> payment -> move-in inspection ->
move-out finding -> dispute -> statement -> approval -> refund/owner hold. Resets demo data before and after.

  python3 e2e_check.py                                   # local portal on 127.0.0.1:8600
  python3 e2e_check.py https://<your-app>.vercel.app "$(cat ../.portal-passcode)"   # hosted demo
"""
import io, json, struct, sys, zlib, http.cookiejar, urllib.request, urllib.parse
from urllib.error import HTTPError

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8600").rstrip("/")
CODE = sys.argv[2] if len(sys.argv) > 2 else None
jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
op.addheaders = [("User-Agent", "e2e-check"), ("Origin", BASE), ("X-Portal", "1")]
results = []


def call(method, path, body=None, raw=None, ctype="application/json"):
    data = raw if raw is not None else (json.dumps(body or {}).encode() if method == "POST" else None)
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", ctype)
    try:
        with op.open(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


def check(name, ok, info=""):
    ok = bool(ok); results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   ({info})" if info and not ok else ""))
    return ok


def png(seed):
    raw = b"".join(b"\x00" + bytes([(seed * 37 + x + y) % 256 for x in range(8 * 3)]) for y in range(8))
    ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")


def upload(rid, room, party, seed):
    return call("POST", f"/api/inspection/{rid}/upload?room={room}&party={party}&caption=e2e", raw=png(seed), ctype="image/png")


def cover(rid, party, rooms, seed0):
    ids = {}
    for r in range(rooms):
        for k in range(2):
            s, j = upload(rid, r, party, seed0 + r * 2 + k)
            if s != 200:
                return False, f"room {r}: {s} {j}"
            ids.setdefault(r, []).append(j)
    return True, ids


# ---------------------------------------------------------------- sign in (hosted only)
if CODE:
    req = urllib.request.Request(BASE + "/login", data=urllib.parse.urlencode({"passcode": CODE}).encode(), method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        op.open(req, timeout=30)
    except HTTPError:
        pass
    check("Sign in with passcode", any(c.name == "pp" for c in jar))

s, _ = call("POST", "/api/reset");                       check("Reset demo data", s == 200, s)
s, dash = call("GET", "/api/dashboard");                 check("PM dashboard loads", s == 200 and dash.get("cases"), s)

# ---------------------------------------------------------------- resident: deposit -> payment -> inspection unlocked
mi = next(m for m in dash["move_ins"] if m["status"] == "WAITING" and not m.get("choice"))
mid, rid_in = mi["id"], f"{mi['id']}-move_in"
print(f"\n-- Move-in {mid} ({mi['resident']}, deposit ${mi['deposit']})")
s, j = call("GET", f"/api/inspection/{rid_in}")
check("Inspection is locked before the deposit is paid", s == 200 and j.get("blocked"), f"{s} blocked={j.get('blocked')}")
s, j = upload(rid_in, 0, "tenant", 1);                   check("Upload refused before payment", s in (403, 409, 423), s)
s, j = call("POST", f"/api/move-in/{mid}/pay", {"method": "card"}); check("Can't pay before choosing deposit", s == 409, s)
s, j = call("POST", f"/api/move-in/{mid}/choose", {"choice": "deposit"}); check("Resident chooses cash deposit", s == 200, f"{s} {j}")
s, j = call("POST", f"/api/move-in/{mid}/pay", {"method": "card"})
check("Card payment goes through (test mode)", s == 200 and j.get("status") == "PAID", f"{s} {j.get('status')} {j.get('error')}")
s, j2 = call("POST", f"/api/move-in/{mid}/pay", {"method": "card"})
check("Paying twice doesn't charge twice", s == 200 and j2.get("receipt") == j.get("receipt"), f"{j.get('receipt')} vs {j2.get('receipt')}")
s, pay = call("GET", "/api/payments")
row = next((x for x in pay.get("money_in", []) if x["id"] == mid), {})
check("Deposit shows in Payments > money in", row.get("status") == "PAID", row)

# ---------------------------------------------------------------- bank transfer: clearing blocks inspection
mi2 = next((m for m in dash["move_ins"] if m["status"] == "WAITING" and not m.get("choice") and m["id"] != mid), None)
if mi2:
    call("POST", f"/api/move-in/{mi2['id']}/choose", {"choice": "deposit"})
    s, j = call("POST", f"/api/move-in/{mi2['id']}/pay", {"method": "bank"})
    check("Bank transfer starts as CLEARING", j.get("status") == "CLEARING", j.get("status"))
    s, j = call("GET", f"/api/inspection/{mi2['id']}-move_in")
    check("Inspection stays locked while the transfer clears", j.get("blocked"), j.get("blocked"))

# ---------------------------------------------------------------- move-in inspection, both sides
s, rep = call("GET", f"/api/inspection/{rid_in}")
check("Inspection opens after payment", s == 200 and not rep.get("blocked"), rep.get("blocked"))
rooms = len(rep.get("rooms", []))
s, j = call("POST", f"/api/inspection/{rid_in}/sign", {"party": "tenant"}); check("Can't sign with rooms missing", s == 422, s)
s, j = call("POST", f"/api/inspection/{rid_in}/upload?room=0&party=tenant", raw=b"MZ\x90\x00not-an-image", ctype="image/png")
check("Non-image file rejected", s == 415, s)
ok, info = cover(rid_in, "tenant", rooms, 10);           check(f"Tenant uploads 2 photos x {rooms} rooms", ok, info)
ok, info = cover(rid_in, "pm", rooms, 50);               check(f"Manager uploads 2 photos x {rooms} rooms", ok, info)
s, j = call("POST", f"/api/inspection/{rid_in}/sign", {"party": "tenant"}); check("Tenant signs", s == 200, f"{s} {j}")
s, j = call("POST", f"/api/inspection/{rid_in}/sign", {"party": "pm"});     check("Manager signs", s == 200, f"{s} {j}")
s, rep = call("GET", f"/api/inspection/{rid_in}");      check("Report locks after both sign", rep.get("status") == "LOCKED", rep.get("status"))
s, j = upload(rid_in, 0, "tenant", 99);                  check("Locked report refuses new uploads", s == 409, s)
item = rep["rooms"][0]["items"][0] if rep.get("rooms") and rep["rooms"][0].get("items") else None
if item:
    req = urllib.request.Request(f"{BASE}/media/{rid_in}/{item['id']}")
    try:
        with op.open(req, timeout=30) as r:
            check("Photo served with no-sniff + locked-down CSP",
                  r.headers.get("X-Content-Type-Options") == "nosniff" and "default-src 'none'" in (r.headers.get("Content-Security-Policy") or ""))
    except HTTPError as e:
        check("Photo served", False, e.code)

# ---------------------------------------------------------------- move-out: finding -> dispute -> statement -> approve -> payouts
case = next(c for c in dash["cases"] if c["stage"] in ("DRAFT", "NEEDS_FIX"))
cid = case.get("case_id", case.get("id"))
rid_out = f"{cid}-move_out"
print(f"\n-- Move-out {cid} (stage {case['stage']})")
s, rep = call("GET", f"/api/inspection/{rid_out}");      check("Move-out report loads", s == 200, s)
ok, ids = cover(rid_out, "pm", len(rep.get("rooms", [])), 200)
s, rep = call("GET", f"/api/inspection/{rid_out}")
media = [it["id"] for it in rep["rooms"][1]["items"] if it.get("party", "pm") == "pm"][:1]
s, j = call("POST", f"/api/inspection/{rid_out}/finding", {"party": "tenant", "room": 1, "media": media, "baseline": "not_visible", "description": "x", "cost": 10})
check("Tenant can't record findings", s == 403, s)
s, j = call("POST", f"/api/inspection/{rid_out}/finding", {"party": "pm", "room": 1, "media": [], "baseline": "not_visible", "description": "Hole in wall", "cost": 120})
check("Finding without photo evidence is refused", s == 422, s)
s, j = call("POST", f"/api/inspection/{rid_out}/finding", {"party": "pm", "room": 1, "media": media, "baseline": "not_visible", "description": "Hole in bedroom wall", "cost": 120})
check("Manager records finding citing a photo", s == 200, f"{s} {j}")
s, rep = call("GET", f"/api/inspection/{rid_out}")
fid = (rep.get("findings") or [{}])[-1].get("id")
s, j = call("POST", f"/api/inspection/{rid_out}/respond", {"party": "tenant", "finding": fid, "response": "dispute", "note": ""})
check("Dispute needs a reason", s == 400, s)
s, j = call("POST", f"/api/inspection/{rid_out}/respond", {"party": "tenant", "finding": fid, "response": "dispute", "note": "That hole was there at move-in"})
check("Tenant disputes the finding", s == 200, f"{s} {j}")

s, d = call("GET", f"/api/case/{cid}")
check("Case shows the inspection evidence", any("INSP" in json.dumps(l) for l in d.get("lines", [])) or "INSP" in json.dumps(d), "no INSP evidence")
body = {"role": "agent", "lines": d["lines"], "message": d.get("message", "")}
s, j = call("POST", f"/api/case/{cid}/check", body);     check("Rules check runs", s == 200, s)
s, j = call("POST", f"/api/case/{cid}/submit", body);    check("Leasing agent submits statement", s == 200, f"{s} {j.get('error')}")
s, j = call("POST", f"/api/case/{cid}/approve", {"role": "agent"}); check("Agent can't approve", s == 403, s)
s, j = call("POST", f"/api/case/{cid}/approve", {"role": "manager"}); check("Community manager approves", s == 200, f"{s} {j.get('error')}")
s, d = call("GET", f"/api/case/{cid}")
check("Resident refund is issued", (d.get("payout") or {}).get("status") in ("REFUNDED", "REFUND_PENDING"), d.get("payout"))
s, j = call("POST", f"/api/case/{cid}/owner-payout", {"role": "manager"})
check("Owner payout held while dispute is open", s == 409, f"{s} {j.get('error')}")

s, pay = call("GET", "/api/payments")
row = next((x for x in pay.get("cases", []) if x["id"] == cid), {})
check("Payments page shows refund + hold", row.get("dispute") and row.get("refund_status"), row)
s, ll = call("GET", "/api/leaselock");                   check("LeaseLock dashboard loads", s == 200 and ll, s)

# ---------------------------------------------------------------- security basics
req = urllib.request.Request(BASE + "/api/reset", data=b"{}", method="POST", headers={"Origin": "https://evil.example", "Content-Type": "application/json"})
try:
    op.open(req, timeout=30); check("Cross-site POST blocked", False, "200")
except HTTPError as e:
    check("Cross-site POST blocked", e.code == 403, e.code)

call("POST", "/api/reset")
print(f"\n{sum(results)}/{len(results)} passed  (demo data reset afterwards)")
sys.exit(0 if all(results) else 1)
