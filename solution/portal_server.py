"""Deposit portal: local web server for the staff and resident screens (portal/index.html).

It wraps the same engine as the rest of the solution (rules.py, ai_statement.py, payouts.py,
owner_payouts.py), so every check still runs server-side:
  - AI draft -> leasing agent reviews/edits and submits -> community manager approves -> refund sent
  - every edit is re-verified against the state's rules; failing statements can't be submitted or approved
  - the approver can't be the submitter (roles); approving twice never sends two refunds (idempotency keys)
  - owner payout only after the resident refund and the dispute window; a resident question holds it

Local only: binds 127.0.0.1, rejects non-loopback Host headers, and POSTs need a custom header plus a
same-origin Origin, so another website open in the browser can't drive it.

Run:  python3 portal_server.py [--port 8600]   then open http://127.0.0.1:8600
"""
from __future__ import annotations
import csv, json, os, re, sys, threading
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import ai_statement as ai
import inspections as insp
import owner_payouts
import payouts
import reconcile
import rules

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PAGE = ROOT / "portal" / "index.html"
APPROVALS, OVERRIDES, AUDIT = DATA / "approvals.json", DATA / "case_overrides.json", DATA / "audit_log.csv"
WORKFLOW, PROFILES = DATA / "workflow.json", DATA / "case_profiles.json"
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}

# Hosted mode (set only by the Vercel wrapper in deploy/api/index.py). Fails closed: without a passcode, every request is refused.
HOSTED = os.environ.get("PORTAL_HOSTED") == "1"
PASSCODE = os.environ.get("PORTAL_PASSCODE", "") if HOSTED else ""
PUBLIC_HOSTS = {h.strip().lower() for h in os.environ.get("PORTAL_PUBLIC_HOSTS", "").split(",") if h.strip()}
if HOSTED:
    PUBLIC_HOSTS |= {os.environ[k].lower() for k in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL") if os.environ.get(k)}
    if os.environ.get("PORTAL_MAX_UPLOAD"):
        insp.MAX_PHOTO = insp.MAX_VIDEO = int(os.environ["PORTAL_MAX_UPLOAD"])
SESSION = __import__("hmac").new(PASSCODE.encode(), b"leaselock-portal-session-v1", "sha256").hexdigest() if PASSCODE else ""
LOGIN_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Deposit portal</title><style>body{font-family:-apple-system,system-ui,sans-serif;background:#F3F4F2;display:grid;place-items:center;min-height:100vh;margin:0;color:#1B1F1D}
form{background:#fff;border:1px solid #E2E5E1;border-radius:14px;padding:28px;width:min(340px,90vw)}h1{font-size:20px;margin:0 0 6px}p{color:#6B726D;font-size:14px;margin:0 0 16px}
input{width:100%;box-sizing:border-box;border:1px solid #D5D9D4;border-radius:10px;padding:11px 12px;font-size:15px}
button{margin-top:12px;width:100%;background:#2E6B57;color:#fff;border:0;border-radius:10px;padding:11px;font-weight:600;font-size:15px;cursor:pointer}
.e{color:#C2392B;font-size:13.5px;margin-top:10px}</style></head><body><form method="post" action="/login">
<h1>LeaseLock deposit portal</h1><p>Demo with sample data. Enter the passcode you were given.</p>
<input type="password" name="passcode" autocomplete="current-password" autofocus required aria-label="Passcode"><button>Open the demo</button>ERR</form></body></html>"""
ROLES = {"agent": "Leasing agent (demo)", "manager": "Community manager (demo)"}
CATS = {"damage", "cleaning", "unpaid_rent", "other"}
STATE_NAME = {"CA": "California", "TX": "Texas", "CO": "Colorado", "WA": "Washington", "NY": "New York", "FL": "Florida", "GA": "Georgia",
              "IL": "Illinois", "MA": "Massachusetts", "AZ": "Arizona", "NJ": "New Jersey", "NC": "North Carolina", "OH": "Ohio", "PA": "Pennsylvania"}
LOCK = threading.Lock()                       # one writer at a time (approve/refund are read-modify-write)
DEMO = {"as_of": None}                        # demo-only date jump for the dispute window
_cache: dict = {}


# ------------------------------------------------------------------ storage helpers
def load(p, default):
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str))
    tmp.replace(p)


def audit(cid, activity, who, detail=""):
    new = not AUDIT.exists()
    with open(AUDIT, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["case_id", "activity", "timestamp", "resource", "detail"])
        w.writerow([cid, activity, datetime.now().isoformat(sep=" ", timespec="seconds"), who, detail])


def now():
    return datetime.now().isoformat(timespec="seconds")


def as_of():
    return DEMO["as_of"] or date.today()


# ------------------------------------------------------------------ case model
def all_cases():
    ov = load(OVERRIDES, {})
    out = []
    for c in json.loads((DATA / "sample_moveouts.json").read_text()):
        o = ov.get(c["case_id"], {})
        c["evidence"] = c["evidence"] + o.get("evidence_added", [])
        if o.get("forwarding_address"):
            c["forwarding_address"] = o["forwarding_address"]
        out.append(c)
    return out


def get_case(cid):
    c = next((c for c in all_cases() if c["case_id"] == cid), None)
    if not c:
        raise ApiError(404, "No such case")
    return c


def ai_result(case):
    drafter = ai.draft_with_claude if os.environ.get("PORTAL_LIVE") == "1" and os.environ.get("ANTHROPIC_API_KEY") else ai.draft_offline
    key = json.dumps(case, sort_keys=True) + drafter.__name__
    if key not in _cache:
        _cache[key] = ai.run_case(case, drafter)
    return _cache[key]


def due_for(case, res):
    if res.get("due_date"):
        return date.fromisoformat(res["due_date"])
    d, _ = rules.refund_due_date(case["state"], date.fromisoformat(case["move_out"]),
                                 ai._d(case.get("forwarding_address")), ai._d(case.get("tenant_demand")))
    return d


def stage_of(cid, res):
    a = load(APPROVALS, {}).get(f"refund-{cid}")
    wf = load(WORKFLOW, {}).get(cid, {})
    if a and a["decision"] == "ESCALATED":
        return "ESCALATED"
    if a and a["decision"] == "APPROVED":
        rec = load(payouts.PAYOUTS, {}).get(cid, {})
        if rec.get("status") in ("REFUNDED", "REFUND_PENDING", "NO_REFUND_DUE"):
            return "SETTLED" if (rec.get("owner_payout") or {}).get("id") else "REFUND_SENT"
        return "APPROVED"
    if wf.get("stage") == "SUBMITTED":
        return "SUBMITTED"
    if res["status"] == "ESCALATE_LEGAL":
        return "OVERDUE"
    if wf.get("stage") == "SENT_BACK":
        return "SENT_BACK"
    return "NEEDS_FIX" if res["status"] == "NEEDS_HUMAN" else "DRAFT"


def working_lines(cid, res):
    """What the statement currently says: saved/submitted edits, else the AI draft."""
    wf = load(WORKFLOW, {}).get(cid, {})
    d = res.get("draft") or {"deductions": [], "excluded_items": [], "resident_message": ""}
    return wf.get("lines", d["deductions"]), d.get("excluded_items", []), wf.get("message", d.get("resident_message", ""))


def summary(c):
    res = ai_result(c)
    cid = c["case_id"]
    prof = load(PROFILES, {}).get(cid, {})
    due = due_for(c, res)
    today = date.fromisoformat(c["today"])
    a = load(APPROVALS, {}).get(f"refund-{cid}") or {}
    lines, excl, msg = working_lines(cid, res)
    chk = ai.verify(c, {"deductions": lines, "excluded_items": excl, "resident_message": msg}) if res.get("draft") else None
    rr = (chk or {}).get("rules") or {}
    wf = load(WORKFLOW, {}).get(cid, {})
    return {"id": cid, "resident": prof.get("resident", cid), "unit": prof.get("unit", ""), "property": prof.get("property", ""),
            "city": prof.get("city", ""), "state": c["state"], "state_name": STATE_NAME.get(c["state"], c["state"]),
            "deposit": c["deposit"], "move_out": c["move_out"], "due": due.isoformat() if due else None,
            "days_left": (due - today).days if due else None, "stage": stage_of(cid, res), "ai_status": res["status"],
            "refund": a.get("refund", rr.get("refund")), "deductions": a.get("deductions", rr.get("deduction_total")),
            "balance_owed": a.get("balance_owed", rr.get("balance_owed")),
            "submitted_by": wf.get("submitted_by"), "submitted_at": wf.get("submitted_at"),
            "approved_at": a.get("at"), "approved_by": a.get("by"), "question": wf.get("question")}


def detail(cid):
    c = get_case(cid)
    res = ai_result(c)
    s = summary(c)
    r = rules.rule(c["state"])
    prof = load(PROFILES, {}).get(cid, {})
    lines, excl, msg = working_lines(cid, res)
    chk = ai.verify(c, {"deductions": lines, "excluded_items": excl, "resident_message": msg}) if res.get("draft") else None
    rec = load(payouts.PAYOUTS, {}).get(cid, {})
    elig = owner_payouts.eligibility(cid, as_of())
    act = []
    if AUDIT.exists():
        for row in csv.DictReader(open(AUDIT)):
            if row["case_id"] == cid:
                act.append({"what": row["activity"], "when": row["timestamp"], "who": row["resource"], "detail": row["detail"]})
    att = res.get("attempts", [])
    act.append({"what": "AI draft checked by code" + (f" (corrected after {len(att) - 1} retry)" if len(att) > 1 else ""),
                "when": c["today"], "who": "system", "detail": f"{len(att)} attempt(s)"})
    act.append({"what": f"Inspection logged, {sum(e['type'] == 'photo' for e in c['evidence'])} photo(s)",
                "when": c["move_out"], "who": "inspection", "detail": ""})
    return {**s, "profile": prof, "lease": prof.get("lease"), "forwarding": load(OVERRIDES, {}).get(cid, {}).get("forwarding_text") or (prof.get("forwarding") if c.get("forwarding_address") or r.clock_start != "forwarding_address" else None),
            "forwarding_received": c.get("forwarding_address"), "clock_start": r.clock_start,
            "statute": r.statute, "return_days": r.return_days, "business_days": r.business_days, "penalty": r.penalty_multiplier,
            "interest_required": r.interest_required, "photos_required": r.photos_required,
            "deadline_reason": (chk or {}).get("rules", {}).get("deadline_reason") or res.get("reason", ""),
            "reason": res.get("reason", ""), "lines": lines, "excluded": excl, "message": msg,
            "check": {"blocks": chk["blocks"], "warnings": chk["warnings"], "rules": chk["rules"]} if chk else None,
            "evidence": c["evidence"], "inspection_notes": c.get("inspection_notes", ""), "move_in_notes": c.get("move_in_notes", ""),
            "workflow": load(WORKFLOW, {}).get(cid, {}),
            "payout": {"status": rec.get("status"), "refund_id": (rec.get("refund") or {}).get("id"), "error": rec.get("error"),
                       "owner": rec.get("owner_payout"), "owner_error": rec.get("owner_payout_error")},
            "owner": {"eligible": elig["eligible"], "reason": elig["reason"], "amount": elig.get("amount"), "release_on": elig.get("release_on"),
                      "paid": elig.get("paid"), "name": load(owner_payouts.OWNERS, {}).get("cases", {}).get(cid)},
            "inspections": {"move_in": _insp_brief(f"{cid}-move_in"), "move_out": _insp_brief(f"{cid}-move_out")},
            "dispute": load(owner_payouts.DISPUTES, {}).get(cid), "as_of": as_of().isoformat(), "demo_date": bool(DEMO["as_of"]),
            "activity": sorted(act, key=lambda x: x["when"], reverse=True)}


# ------------------------------------------------------------------ input validation
class ApiError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg); self.code = code; self.msg = msg


def clean_lines(raw):
    if not isinstance(raw, list) or len(raw) > 30:
        raise ApiError(400, "lines must be a list of at most 30 charges")
    out = []
    for l in raw:
        if not isinstance(l, dict):
            raise ApiError(400, "bad line")
        item = str(l.get("item", "")).strip()[:200]
        cat = l.get("category") if l.get("category") in CATS else "other"
        try:
            amt = round(float(l.get("amount")), 2)
        except (TypeError, ValueError):
            raise ApiError(400, f"amount for '{item}' is not a number")
        if not item or not 0 <= amt <= 100000:
            raise ApiError(400, "each charge needs a description and an amount between 0 and 100,000")
        ev = [str(e)[:20] for e in (l.get("evidence_ids") or [])][:10]
        out.append({"item": item, "category": cat, "amount": amt, "evidence_ids": ev,
                    "pre_existing": bool(l.get("pre_existing")), "reasoning": str(l.get("reasoning") or "Added by staff")[:300]})
    return out


def role_of(body):
    r = body.get("role")
    if r not in ROLES:
        raise ApiError(400, "unknown role")
    return r


# ------------------------------------------------------------------ actions
def act_check(cid, body):
    c = get_case(cid); res = ai_result(c)
    _, excl, _ = working_lines(cid, res)
    v = ai.verify(c, {"deductions": clean_lines(body.get("lines")), "excluded_items": excl,
                      "resident_message": str(body.get("message", ""))[:2000]})
    return {"blocks": v["blocks"], "warnings": v["warnings"], "rules": v["rules"]}


def act_save(cid, body, submit=False):
    role = role_of(body)
    c = get_case(cid); res = ai_result(c)
    st = stage_of(cid, res)
    if st not in ("DRAFT", "NEEDS_FIX", "SENT_BACK"):
        raise ApiError(409, f"Statement is {st.lower().replace('_', ' ')}; it can't be edited now")
    lines = clean_lines(body.get("lines"))
    msg = str(body.get("message", ""))[:2000]
    _, excl, _ = working_lines(cid, res)
    v = ai.verify(c, {"deductions": lines, "excluded_items": excl, "resident_message": msg})
    if submit and v["blocks"]:
        raise ApiError(422, "Fix these first: " + "; ".join(v["blocks"]))
    wf = load(WORKFLOW, {})
    e = wf.get(cid, {})
    e.update(lines=lines, message=msg, saved_at=now(), saved_by=ROLES[role])
    if submit:
        e.update(stage="SUBMITTED", submitted_by=ROLES[role], submitted_role=role, submitted_at=now(), note=None)
    wf[cid] = e
    save(WORKFLOW, wf)
    audit(cid, "Submitted for Approval" if submit else "Draft Saved", ROLES[role],
          f"refund {v['rules']['refund']:.2f}" if submit else "")
    return detail(cid)


def act_approve(cid, body):
    role = role_of(body)
    if role != "manager":
        raise ApiError(403, "Only the community manager can approve")
    c = get_case(cid); res = ai_result(c)
    if stage_of(cid, res) != "SUBMITTED":
        raise ApiError(409, "Only submitted statements can be approved")
    wf = load(WORKFLOW, {}).get(cid, {})
    if wf.get("submitted_role") == role:
        raise ApiError(403, "The person who submitted a statement can't approve it")
    _, excl, _ = working_lines(cid, res)
    v = ai.verify(c, {"deductions": wf["lines"], "excluded_items": excl, "resident_message": wf.get("message", "")})
    if v["blocks"]:
        raise ApiError(422, "Checks fail now: " + "; ".join(v["blocks"]))
    key = f"refund-{cid}"
    ap = load(APPROVALS, {})
    if key not in ap:                                   # approving twice never queues a second refund
        rr = v["rules"]
        ap[key] = {"by": ROLES[role], "at": now(), "decision": "APPROVED", "refund": rr["refund"], "deductions": rr["deduction_total"],
                   "balance_owed": rr["balance_owed"], "lines": v["lines"], "resident_message": wf.get("message", ""), "due_date": rr["due_date"]}
        save(APPROVALS, ap)
        audit(cid, "PM Approved Statement", ROLES[role], f"refund {rr['refund']:.2f}")
    out = {"refund_error": None}
    try:
        payouts.issue_refund(cid, payouts.gateway())
    except payouts.PayoutBlocked as e:
        out["refund_error"] = str(e)
    return {**detail(cid), **out}


def act_send_back(cid, body):
    role = role_of(body)
    note = str(body.get("note", "")).strip()[:1000]
    if role != "manager":
        raise ApiError(403, "Only the community manager can send a statement back")
    if not note:
        raise ApiError(400, "Add a note saying what to fix")
    c = get_case(cid)
    if stage_of(cid, ai_result(c)) != "SUBMITTED":
        raise ApiError(409, "Only submitted statements can be sent back")
    wf = load(WORKFLOW, {})
    wf[cid].update(stage="SENT_BACK", note=note, sent_back_at=now())
    save(WORKFLOW, wf)
    audit(cid, "Sent Back", ROLES[role], note)
    return detail(cid)


def act_escalate(cid, body):
    role = role_of(body)
    c = get_case(cid); res = ai_result(c)
    if stage_of(cid, res) != "OVERDUE":
        raise ApiError(409, "Only overdue cases go to legal from here")
    ap = load(APPROVALS, {})
    ap.setdefault(f"refund-{cid}", {"by": ROLES[role], "at": now(), "decision": "ESCALATED", "refund": 0})
    save(APPROVALS, ap)
    audit(cid, "Escalated to Legal", ROLES[role], res.get("reason", ""))
    return detail(cid)


def act_refund(cid, body):
    role_of(body)
    try:
        payouts.issue_refund(cid, payouts.gateway())
    except payouts.PayoutBlocked as e:
        raise ApiError(409, str(e))
    return detail(cid)


def act_owner(cid, body):
    if role_of(body) != "manager":
        raise ApiError(403, "Only the community manager can release owner payouts")
    try:
        owner_payouts.pay_owner(cid, payouts.gateway(), as_of())
    except payouts.PayoutBlocked as e:
        raise ApiError(409, str(e))
    return detail(cid)


def act_question(cid, body):
    """Resident questions a charge: holds the owner payout until staff resolve it."""
    note = str(body.get("note", "")).strip()[:1000]
    line = str(body.get("line", "")).strip()[:200]
    if not note:
        raise ApiError(400, "Tell us what you'd like to ask about")
    c = get_case(cid)
    if stage_of(cid, ai_result(c)) not in ("APPROVED", "REFUND_SENT", "SETTLED"):
        raise ApiError(409, "The statement hasn't been sent yet")
    wf = load(WORKFLOW, {})
    wf.setdefault(cid, {})["question"] = {"line": line, "note": note, "at": now(), "status": "open"}
    save(WORKFLOW, wf)
    owner_payouts.set_dispute(cid, "open")
    audit(cid, "Resident Questioned a Charge", "resident", f"{line}: {note}"[:200])
    return detail(cid)


def act_resolve(cid, body):
    if role_of(body) != "manager":
        raise ApiError(403, "Only the community manager can resolve a question")
    wf = load(WORKFLOW, {})
    q = wf.get(cid, {}).get("question")
    if not q or q.get("status") != "open":
        raise ApiError(409, "No open question")
    q.update(status="resolved", resolved_at=now(), answer=str(body.get("answer", ""))[:1000])
    save(WORKFLOW, wf)
    owner_payouts.set_dispute(cid, "resolved")
    return detail(cid)


def act_forwarding(cid, body):
    try:
        d = date.fromisoformat(str(body.get("date")))
    except ValueError:
        raise ApiError(400, "date must be YYYY-MM-DD")
    c = get_case(cid)
    if not date.fromisoformat(c["move_out"]) <= d <= date.fromisoformat(c["today"]):
        raise ApiError(400, "date must be between move-out and today")
    ov = load(OVERRIDES, {})
    ov.setdefault(cid, {})["forwarding_address"] = d.isoformat()
    addr = str(body.get("address", "")).strip()[:200]
    if addr:
        ov[cid]["forwarding_text"] = addr
    save(OVERRIDES, ov)
    audit(cid, "Forwarding Address Received", ROLES.get(body.get("role"), "resident"), d.isoformat())
    return detail(cid)


# ------------------------------------------------------------------ move-ins (resident chooses zero deposit or pays a deposit)
MOVEINS, MOVEIN_STATE = DATA / "move_ins.json", DATA / "move_in_state.json"
DEMO_BANK = "Test Bank · Checking ••6789"          # demo account label; the portal never collects bank or card numbers
OFFICE_HOURS = "Mon–Sat, 9 AM–6 PM"

# Installment plans for a refundable deposit. Required where a state or city law gives the tenant the right; elsewhere the
# property chooses (move_ins.json "installments_offered"). Sources: research/installment-rules.md
INSTALLMENT_LAW = {
    "Seattle, WA": (6, "Seattle (SMC 7.24.035): 6 equal monthly payments for leases of 6 months or more"),
    "Philadelphia, PA": (3, "Philadelphia (Bill 250044-A): the part above one month's rent in 3 monthly payments"),
    "Cincinnati, OH": (6, "Cincinnati (Mun. Code ch. 871): at least 6 monthly payments, landlords with 25+ units"),
    "WA": (3, "Washington (RCW 59.18.610): up to 3 equal monthly payments on written request, no fees or interest"),
}


def installment_plan(m, lease_months):
    law = INSTALLMENT_LAW.get(m.get("city", "")) or INSTALLMENT_LAW.get(m["state"])
    if law and lease_months >= 3:
        n, why = law
        return {"offered": True, "required": True, "payments": n, "why": why}
    if m.get("installments_offered"):
        return {"offered": True, "required": False, "payments": int(m["installments_offered"]),
                "why": f"Offered by {m['property']} (not required by {m['state']} law)"}
    return {"offered": False, "required": False, "payments": 0, "why": f"Not required by {m['state']} law and not offered by this property"}


def _plan_rows(total, n, start):
    """n equal monthly payments; the last one absorbs rounding."""
    each = round(total / n, 2)
    rows = []
    for i in range(n):
        y, mo = start.year + (start.month - 1 + i) // 12, (start.month - 1 + i) % 12 + 1
        rows.append({"n": i + 1, "amount": each if i < n - 1 else round(total - each * (n - 1), 2),
                     "due": date(y, mo, min(start.day, 28)).isoformat(), "paid_at": None})
    return rows


def _mi_cfg():
    return json.loads(MOVEINS.read_text())


def _mi_seed(m):
    base = {"events": []}
    st = m.get("start", "invited")
    if st == "zero":
        return {**base, "choice": "zero", "status": "ZERO_ACTIVE", "chosen_at": "2026-11-25T18:12:00",
                "events": [{"what": "Chose zero deposit", "when": "2026-11-25T18:12:00"}]}
    if st == "paid_card":
        return {**base, "choice": "deposit", "method": "card", "status": "PAID", "paid_at": "2026-11-29T10:05:00", "receipt": "DEP-20455",
                "payment_id": "seeded-before-demo", "events": [{"what": "Paid by card", "when": "2026-11-29T10:05:00"}]}
    if st == "returned":
        return {**base, "choice": "deposit", "method": "bank", "status": "RETURNED", "paid_at": "2026-11-26T09:40:00", "receipt": "DEP-20449",
                "return_reason": "Bank returned the transfer: insufficient funds (test scenario)",
                "events": [{"what": "Bank transfer started", "when": "2026-11-26T09:40:00"}, {"what": "Bank returned the payment", "when": "2026-12-01T08:00:00"}]}
    if st == "check_received":
        return {**base, "choice": "deposit", "method": "check", "status": "RECEIVED_OFFLINE", "paid_at": "2026-12-02T16:20:00", "receipt": "DEP-20468",
                "offline_ref": "Check #1043", "received_by": "Leasing agent (demo)",
                "events": [{"what": "Chose to pay by check at the office", "when": "2026-12-01T11:00:00"},
                           {"what": "Check #1043 received at the office", "when": "2026-12-02T16:20:00"}]}
    if st == "installments":
        plan = _plan_rows(m["deposit"], int(m.get("plan_payments", 3)), date(2026, 12, 1))
        plan[0]["paid_at"] = "2026-12-01T09:15:00"
        return {**base, "choice": "deposit", "method": "installments", "status": "INSTALLMENTS", "paid_at": "2026-12-01T09:15:00",
                "receipt": "DEP-20466", "plan": plan, "events": [{"what": f"Started a {len(plan)}-payment plan; payment 1 of {len(plan)} paid", "when": "2026-12-01T09:15:00"}]}
    if st == "clearing":
        return {**base, "choice": "deposit", "method": "bank", "status": "CLEARING", "paid_at": "2026-12-01T14:41:00", "receipt": "DEP-20461",
                "clears_on": "2026-12-04", "events": [{"what": "Bank transfer started", "when": "2026-12-01T14:41:00"}]}
    return {**base, "status": "WAITING", "invited": m.get("invited")}


def _mi_states():
    stt = load(MOVEIN_STATE, {})
    changed = False
    for m in _mi_cfg()["move_ins"]:
        if m["id"] not in stt:
            stt[m["id"]] = _mi_seed(m); changed = True
    if changed:
        save(MOVEIN_STATE, stt)
    return stt


def mi_view(m, st):
    status = st["status"]
    if status == "CLEARING" and st.get("clears_on") and as_of().isoformat() >= st["clears_on"]:
        status = "PAID"                                # bank transfer cleared
    cfg = _mi_cfg()
    ok, cap_note = rules.check_deposit_amount(m["state"], m["rent"], m["deposit"])
    hold, hold_note = rules.holding_model(m["state"])
    if status == "CLEARING" and st.get("method") == "check" and st.get("clears_on") and as_of().isoformat() >= st["clears_on"]:
        status = "PAID"
    plan = st.get("plan") or []
    paid_plan = round(sum(r["amount"] for r in plan if r["paid_at"]), 2)
    held = (m["deposit"] if status == "PAID" else paid_plan if status == "INSTALLMENTS" else 0.0)
    keys = status in ("PAID", "ZERO_ACTIVE", "INSTALLMENTS") or (status == "RECEIVED_OFFLINE" and st.get("method") == "cash")
    return {**{k: v for k, v in m.items() if k not in ("start", "installments_offered", "plan_payments")}, **st, "status": status, "lease_months": cfg["lease_months"],
            "installments": installment_plan(m, cfg["lease_months"]), "held": held, "office_hours": OFFICE_HOURS,
            "state_name": STATE_NAME.get(m["state"], m["state"]), "cap_ok": ok, "cap_note": cap_note,
            "holding": hold, "holding_note": hold_note, "keys_ready": keys,
            "days_to_move_in": (date.fromisoformat(m["move_in"]) - as_of()).days, "demo_bank": DEMO_BANK,
            "return_days": rules.rule(m["state"]).return_days, "as_of": as_of().isoformat(),
            "inspection": _insp_brief(f"{m['id']}-move_in")}


def move_ins():
    stt = _mi_states()
    return [mi_view(m, stt[m["id"]]) for m in _mi_cfg()["move_ins"]]


def move_in(mid):
    m = next((m for m in _mi_cfg()["move_ins"] if m["id"] == mid), None)
    if not m:
        raise ApiError(404, "No such move-in")
    return m, _mi_states()


def _mi_save(stt, mid, what, who="resident"):
    stt[mid].setdefault("events", []).append({"what": what, "when": now()})
    save(MOVEIN_STATE, stt)
    audit(mid, what, who)


def mi_choose(mid, body):
    m, stt = move_in(mid)
    st = stt[mid]
    choice = body.get("choice")
    if choice not in ("zero", "deposit"):
        raise ApiError(400, "choice must be zero or deposit")
    if st["status"] not in ("WAITING", "RETURNED"):
        raise ApiError(409, "This move-in is already settled")
    if choice == "deposit":
        ok, why = rules.check_deposit_amount(m["state"], m["rent"], m["deposit"])
        if not ok:
            raise ApiError(422, why)
        st.update(choice="deposit", chosen_at=now())
        _mi_save(stt, mid, "Chose to pay a deposit")
    else:
        st.update(choice="zero", status="ZERO_ACTIVE", chosen_at=now())
        _mi_save(stt, mid, "Chose zero deposit")
    return mi_view(m, stt[mid])


def mi_pay(mid, body):
    m, stt = move_in(mid)
    st = stt[mid]
    method = body.get("method")
    if method not in ("bank", "card", "cash", "check", "installments"):
        raise ApiError(400, "method must be bank, card, cash, check or installments")
    if st["status"] in ("PAID", "CLEARING", "INSTALLMENTS", "RECEIVED_OFFLINE"):
        return mi_view(m, st)                          # already paid: never charge twice
    if st["status"] != "WAITING" and st["status"] != "RETURNED" or st.get("choice") != "deposit":
        raise ApiError(409, "Choose to pay a deposit first")
    ok, why = rules.check_deposit_amount(m["state"], m["rent"], m["deposit"])
    if not ok:
        raise ApiError(422, why)
    attempt = len([e for e in st.get("events", []) if "started" in e["what"] or "Paid" in e["what"]]) + 1
    receipt = f"DEP-{20460 + int(mid[1:]) % 100}{attempt}"
    if method in ("cash", "check"):
        st.update(method=method, status="PAY_AT_OFFICE", receipt=None, return_reason=None)
        _mi_save(stt, mid, f"Chose to pay by {method} at the office")
        return mi_view(m, stt[mid])
    if method == "installments":
        ip = installment_plan(m, _mi_cfg()["lease_months"])
        if not ip["offered"]:
            raise ApiError(409, ip["why"])
        plan = _plan_rows(m["deposit"], ip["payments"], as_of())
        try:
            p = payouts.gateway().charge_deposit(f"{mid}-{attempt}-i1", payouts.cents(plan[0]["amount"]))
        except payouts.PayoutBlocked as e:
            raise ApiError(409, str(e))
        plan[0]["paid_at"] = now()
        st.update(method="installments", status="INSTALLMENTS", paid_at=now(), receipt=receipt, payment_id=p["id"], plan=plan, return_reason=None)
        _mi_save(stt, mid, f"Started a {ip['payments']}-payment plan; payment 1 of {ip['payments']} paid")
        return mi_view(m, stt[mid])
    if method == "card":
        try:
            p = payouts.gateway().charge_deposit(f"{mid}-{attempt}", payouts.cents(m["deposit"]))
        except payouts.PayoutBlocked as e:
            raise ApiError(409, str(e))
        except Exception as e:
            raise ApiError(502, f"Payment provider error: {str(e)[:200]}")
        st.update(method="card", status="PAID", paid_at=now(), receipt=receipt, payment_id=p["id"], return_reason=None)
        _mi_save(stt, mid, "Paid by card")
    else:
        clears = rules._add_days(as_of(), 3, True)
        st.update(method="bank", status="CLEARING", paid_at=now(), receipt=receipt, clears_on=clears.isoformat(),
                  payment_id=f"ach_sim_{mid}_{attempt}", return_reason=None)
        _mi_save(stt, mid, "Bank transfer started")
    return mi_view(m, stt[mid])


def mi_pay_next(mid, body):
    m, stt = move_in(mid)
    st = stt[mid]
    if st.get("status") != "INSTALLMENTS":
        raise ApiError(409, "No payment plan is active")
    nxt = next((r for r in st["plan"] if not r["paid_at"]), None)
    try:
        payouts.gateway().charge_deposit(f"{mid}-i{nxt['n']}", payouts.cents(nxt["amount"]))
    except payouts.PayoutBlocked as e:
        raise ApiError(409, str(e))
    nxt["paid_at"] = now()
    n = len(st["plan"])
    if all(r["paid_at"] for r in st["plan"]):
        st["status"] = "PAID"
        _mi_save(stt, mid, f"Payment {nxt['n']} of {n} paid; deposit paid in full")
    else:
        _mi_save(stt, mid, f"Payment {nxt['n']} of {n} paid")
    return mi_view(m, stt[mid])


def mi_record(mid, body):
    """Leasing agent records cash or a check handed in at the office and gives a receipt."""
    role = role_of(body)
    m, stt = move_in(mid)
    st = stt[mid]
    if st.get("status") != "PAY_AT_OFFICE":
        raise ApiError(409, "Nothing to record: the resident hasn't chosen cash or check")
    ref = str(body.get("ref") or ("Cash" if st["method"] == "cash" else "Check")).strip()[:60]
    st.update(status="RECEIVED_OFFLINE", paid_at=now(), receipt=f"DEP-{20460 + int(mid[1:]) % 100}9", offline_ref=ref, received_by=ROLES[role])
    _mi_save(stt, mid, f"{ref} received at the office; receipt issued", ROLES[role])
    return mi_view(m, stt[mid])


def mi_bank_deposit(mid, body):
    """Agent confirms the cash or check went into the owner's escrow account. Only then does it count as held."""
    role = role_of(body)
    m, stt = move_in(mid)
    st = stt[mid]
    if st.get("status") != "RECEIVED_OFFLINE":
        raise ApiError(409, "Record the payment at the office first")
    hold, _ = rules.holding_model(m["state"])
    if st["method"] == "cash":
        st.update(status="PAID", deposited_at=now())
        _mi_save(stt, mid, "Cash deposited into the owner's escrow account", ROLES[role])
    else:
        st.update(status="CLEARING", deposited_at=now(), clears_on=rules._add_days(as_of(), 3, True).isoformat())
        _mi_save(stt, mid, "Check deposited into the owner's escrow account; clearing", ROLES[role])
    return mi_view(m, stt[mid])


def mi_change(mid, body):
    m, stt = move_in(mid)
    st = stt[mid]
    if st["status"] not in ("WAITING", "RETURNED", "PAY_AT_OFFICE"):
        raise ApiError(409, "Already settled; contact the leasing office to change")
    if st["status"] == "PAY_AT_OFFICE":
        st["status"] = "WAITING"; st.pop("method", None)
    st.pop("choice", None)
    _mi_save(stt, mid, "Went back to change the choice")
    return mi_view(m, stt[mid])


def mi_remind(mid, body):
    role = role_of(body)
    m, stt = move_in(mid)
    _mi_save(stt, mid, "Reminder logged by staff (demo: no message sent)", ROLES[role])
    return mi_view(m, stt[mid])


# ------------------------------------------------------------------ LeaseLock operator view (all properties)
def leaselock():
    import alerts, collections, contextlib, io
    deps = list(csv.DictReader(open(DATA / "deposits.csv")))
    props = {p["property_id"]: p for p in csv.DictReader(open(DATA / "properties.csv"))}
    held = [d for d in deps if d["status"] == "HELD"]
    closed = [d for d in deps if d["status"] == "CLOSED"]
    by_state = collections.defaultdict(lambda: {"held": 0.0, "count": 0, "closed": 0, "breached": 0})
    by_prop = collections.defaultdict(lambda: {"held": 0.0, "count": 0, "closed": 0, "breached": 0, "skipped": 0})
    for d in deps:
        for b in (by_state[d["state"]], by_prop[d["property_id"]]):
            if d["status"] == "HELD":
                b["held"] += float(d["deposit_amount"]); b["count"] += 1
            else:
                b["closed"] += 1
            b["breached"] += d["deadline_breached"] == "True"
        by_prop[d["property_id"]]["skipped"] += d["approval_skipped"] == "True"
    margins = [int(d["days_margin"]) for d in closed if d["days_margin"] not in ("", None)]
    with contextlib.redirect_stdout(io.StringIO()):
        rep = alerts.collect(as_of())                     # read-only: nothing is marked as sent
    bank = list(csv.DictReader(open(DATA / "reconciliation_exceptions.csv")))
    pol_status = load(DATA / "policy_status.json", {})
    pol = [{"state": p["state"], "statute": p["statute"], "method": p.get("method"), "reason": p.get("reason", ""),
            "last_checked": pol_status.get(p["state"], {}).get("last_checked"), "needs_review": pol_status.get(p["state"], {}).get("needs_review", False),
            "error": pol_status.get(p["state"], {}).get("last_error")} for p in json.loads((DATA / "policy_sources.json").read_text())]
    pays = load(payouts.PAYOUTS, {})
    mi = move_ins()
    states = []
    for st, b in sorted(by_state.items(), key=lambda x: -x[1]["held"]):
        r = rules.rule(st)
        states.append({"state": st, "name": STATE_NAME.get(st, st), **b, "held": round(b["held"], 2), "return_days": r.return_days,
                       "cap": f"{r.cap_months:g} mo" if r.cap_months else "none", "in_state_bank": r.in_state_bank, "penalty": r.penalty_multiplier,
                       "clock": r.clock_start})
    plist = [{"id": pid, "name": props[pid]["name"], "state": props[pid]["state"], "owner": props[pid]["owner"], "units": int(props[pid]["units"]),
              "escrow": props[pid]["escrow_account"], **b, "held": round(b["held"], 2)} for pid, b in by_prop.items() if pid in props]
    plist.sort(key=lambda p: (-p["breached"], -p["skipped"], -p["held"]))
    return {"today": as_of().isoformat(), "held_total": round(sum(float(d["deposit_amount"]) for d in held), 2), "held_count": len(held),
            "closed": len(closed), "breached": sum(d["deadline_breached"] == "True" for d in closed),
            "on_time_pct": round(100 * sum(d["deadline_breached"] != "True" for d in closed) / max(len(closed), 1), 1),
            "median_margin": sorted(margins)[len(margins) // 2] if margins else None,
            "properties": len(props), "states": states, "property_list": plist,
            "bank": bank, "bank_gap": round(sum(float(b["difference"] or 0) for b in bank), 2),
            "alerts": rep["alerts"], "alert_counts": rep["counts"], "policy": pol,
            "refunds": {"count": sum(1 for p in pays.values() if p.get("status") in ("REFUNDED", "REFUND_PENDING")),
                        "amount": round(sum((p.get("refund") or {}).get("amount", 0) for p in pays.values()) / 100, 2),
                        "owner_paid": round(sum((p.get("owner_payout") or {}).get("amount", 0) for p in pays.values()) / 100, 2)},
            "move_ins": {"total": len(mi), "zero": sum(m.get("choice") == "zero" for m in mi),
                         "deposit": sum(m.get("choice") == "deposit" for m in mi), "undecided": sum(not m.get("choice") for m in mi),
                         "zero_monthly": sum(m["zero_fee"] for m in mi if m.get("choice") == "zero")},
            "cases": [summary(c) for c in all_cases()], "gateway": _gw_name()}


# ------------------------------------------------------------------ inspections (joint condition reports)
RID = r"((?:D\d{5}|M\d{4})-(?:move_in|move_out))"


def _insp_db():
    db = insp.all_reports()
    if not db:
        db = insp.seed(json.loads((DATA / "sample_moveouts.json").read_text()), _mi_cfg()["move_ins"])
    return db


def _who(lease):
    if lease.startswith("M"):
        m = next((m for m in _mi_cfg()["move_ins"] if m["id"] == lease), {})
        return {"resident": m.get("resident"), "unit": m.get("unit"), "property": m.get("property"), "date": m.get("move_in"), "state": m.get("state")}
    p = load(PROFILES, {}).get(lease, {})
    c = next((c for c in json.loads((DATA / "sample_moveouts.json").read_text()) if c["case_id"] == lease), {})
    return {"resident": p.get("resident"), "unit": p.get("unit"), "property": p.get("property"), "date": c.get("move_out"), "state": c.get("state")}


def _insp_brief(rid):
    rep = _insp_db().get(rid)
    if not rep:
        return None
    v = insp.view(rep)
    return {"id": rid, "status": v["status"], "rooms": len(rep["rooms"]), "signed": rep["signed"], "locked_at": rep["locked_at"],
            "covered": {p: sum(r["done"] for r in v["coverage"][p]) for p in insp.PARTIES}, "findings": len(rep["findings"])}


def _insp_blocked(rid):
    """A new resident's move-in inspection opens only after the deposit step is finished (paid and cleared, or zero deposit)."""
    lease = rid.split("-")[0]
    if not lease.startswith("M"):
        return None
    m, stt = move_in(lease)
    v = mi_view(m, stt[lease])
    if v["keys_ready"]:
        return None
    if v["status"] == "CLEARING":
        return f"The move-in inspection opens when the bank transfer clears (by {v.get('clears_on')})."
    return "Finish the deposit step first. The move-in inspection opens once the deposit is received or zero deposit is active."


def _insp_gate(rid):
    why = _insp_blocked(rid)
    if why:
        raise ApiError(409, why)


def insp_list():
    out = []
    for rid, rep in _insp_db().items():
        v = insp.view(rep)
        cov = {p: sum(r["done"] for r in v["coverage"][p]) for p in insp.PARTIES}
        out.append({"id": rid, "lease": rep["lease"], "phase": rep["phase"], "rooms": len(rep["rooms"]),
                    "status": "WAITING_DEPOSIT" if _insp_blocked(rid) else v["status"],
                    "covered": cov, "signed": rep["signed"], "findings": len(rep["findings"]),
                    "disputed": sum(f["tenant"]["response"] == "dispute" for f in rep["findings"]), **_who(rep["lease"])})
    order = {"IN_PROGRESS": 0, "WAITING_SIGNATURE": 1, "READY_TO_SIGN": 1, "NOT_STARTED": 2, "WAITING_DEPOSIT": 3, "LOCKED": 4}
    out.sort(key=lambda x: (order[x["status"]], x["phase"] != "move_out", x["lease"]))
    return out


def insp_detail(rid):
    _insp_db()
    _, rep = insp.get(rid)
    v = insp.view(rep)
    other = insp.all_reports().get(f"{rep['lease']}-{'move_in' if rep['phase'] == 'move_out' else 'move_out'}")
    return {**v, **_who(rep["lease"]), "baseline": insp.view(other) if other and rep["phase"] == "move_out" else None,
            "blocked": _insp_blocked(rid)}


def insp_action(rid, what, body):
    _insp_db()
    if what in ("note", "sign", "delete"):
        _insp_gate(rid)
    party = body.get("party")
    if what == "delete":
        return insp.delete(rid, str(body.get("item")), party)
    if what == "note":
        return insp.set_note(rid, int(body.get("room", -1)), party, body.get("note"))
    if what == "sign":
        skip = bool(body.get("skip_photos"))
        r = insp.sign(rid, party, skip, body.get("reason", ""))
        what_ = "Inspection signed without full photos" if skip and (r.get("skipped") or {}).get(party) else "Inspection signed"
        audit(rid.split("-")[0], f"{what_} ({rid.split('-', 1)[1].replace('_', '-')})", insp.PARTIES.get(party, party))
        return r
    if what == "finding":
        if party != "pm":
            raise ApiError(403, "Only the property manager records findings")
        r = insp.add_finding(rid, body)
        _cache.clear()                                  # new evidence on the case: redraft against it
        audit(rid.split("-")[0], "Inspection finding recorded", "Property manager", body.get("description", "")[:120])
        return r
    if what == "respond":
        if party != "tenant":
            raise ApiError(403, "Only the tenant responds to findings")
        r = insp.respond(rid, str(body.get("finding")), body)
        if body.get("response") == "dispute" and rid.startswith("D"):
            owner_payouts.set_dispute(rid.split("-")[0], "open")   # disputed money stays put until resolved
        audit(rid.split("-")[0], f"Tenant {'disputed' if body.get('response') == 'dispute' else 'agreed with'} a finding", "Tenant", body.get("note", "")[:120])
        return r
    raise ApiError(404, "not found")


# ------------------------------------------------------------------ payments: every money movement in one place
def payments():
    mi = move_ins()
    money_in = [{"id": m["id"], "resident": m["resident"], "unit": m["unit"], "property": m["property"], "amount": m["deposit"],
                 "status": m["status"], "method": m.get("method"), "receipt": m.get("receipt"), "payment_id": m.get("payment_id"),
                 "paid_at": m.get("paid_at"), "clears_on": m.get("clears_on"), "reason": m.get("return_reason"), "move_in": m["move_in"],
                 "held": m["held"], "plan": m.get("plan"), "offline_ref": m.get("offline_ref")}
                for m in mi if m.get("choice") == "deposit" or m["status"] in ("WAITING", "RETURNED", "PAY_AT_OFFICE")]
    fees = [{"id": m["id"], "resident": m["resident"], "unit": m["unit"], "property": m["property"], "fee": m["zero_fee"]}
            for m in mi if m.get("choice") == "zero"]
    out = []
    for c in all_cases():
        d = detail(c["case_id"])
        p, o = d.get("payout") or {}, d.get("owner") or {}
        out.append({"id": d["id"], "resident": d["resident"], "unit": d["unit"], "property": d["property"], "stage": d["stage"],
                    "deposit": d["deposit"], "refund": d["refund"], "deductions": d["deductions"], "balance_owed": d["balance_owed"],
                    "approved_at": d["approved_at"], "refund_status": p.get("status"), "refund_id": p.get("refund_id"), "refund_error": p.get("error"),
                    "owner": o, "dispute": (d.get("dispute") or {}).get("status") == "open" or (d.get("question") or {}).get("status") == "open"})
    paid_in = sum(x["held"] for x in money_in)
    return {"money_in": money_in, "fees": fees, "cases": out, "gateway": _gw_name(), "as_of": as_of().isoformat(),
            "totals": {"collected": paid_in, "clearing": sum(x["amount"] for x in money_in if x["status"] == "CLEARING"),
                       "at_office": sum(x["amount"] for x in money_in if x["status"] == "RECEIVED_OFFLINE"),
                       "refunded": sum(x["refund"] or 0 for x in out if x["refund_status"] in ("REFUNDED", "REFUND_PENDING")),
                       "owner_paid": sum((x["owner"].get("paid") or {}).get("amount", 0) for x in out) / 100,
                       "on_hold": sum(x["deductions"] or 0 for x in out if x["dispute"] and not x["owner"].get("paid"))}}


def dashboard():
    cs = [summary(c) for c in all_cases()]
    order = {"OVERDUE": 0, "NEEDS_FIX": 1, "SENT_BACK": 1, "DRAFT": 2, "SUBMITTED": 3, "APPROVED": 4, "REFUND_SENT": 5, "SETTLED": 6, "ESCALATED": 6}
    cs.sort(key=lambda s: (order[s["stage"]], s["days_left"] if s["days_left"] is not None else 999))
    import contextlib, io
    with contextlib.redirect_stdout(io.StringIO()):
        reconcile.main()
    bank = list(csv.DictReader(open(DATA / "reconciliation_exceptions.csv")))
    held = sum(float(r["deposit_amount"]) for r in csv.DictReader(open(DATA / "deposits.csv")) if r.get("status", "ACTIVE") != "CLOSED")
    import collections
    hbs = collections.defaultdict(float)
    for r in csv.DictReader(open(DATA / "deposits.csv")):
        if r.get("status") == "HELD":
            hbs[r["state"]] += float(r["deposit_amount"])
    return {"today": all_cases()[0]["today"], "cases": cs, "bank_exceptions": len(bank),
            "held_by_state": [{"state": k, "name": STATE_NAME.get(k, k), "held": round(v, 2)} for k, v in sorted(hbs.items(), key=lambda x: -x[1])],
            "bank_by_type": dict(collections.Counter(b["type"] for b in bank)),
            "bank_gap": round(sum(float(b["difference"] or 0) for b in bank), 2), "held": held,
            "move_ins": move_ins(),
            "kpi": {"move_ins": sum(0 <= m["days_to_move_in"] <= 30 for m in move_ins()),
                    "unpaid": sum(m["status"] in ("WAITING", "RETURNED", "PAY_AT_OFFICE") and m.get("choice") != "zero" for m in move_ins()),
                    "open": sum(s["stage"] not in ("SETTLED", "ESCALATED", "REFUND_SENT") for s in cs),
                    "due7": sum(s["days_left"] is not None and 0 <= s["days_left"] <= 7 and s["stage"] in ("DRAFT", "NEEDS_FIX", "SENT_BACK", "SUBMITTED") for s in cs),
                    "overdue": sum(s["stage"] == "OVERDUE" for s in cs),
                    "approvals": sum(s["stage"] == "SUBMITTED" for s in cs)},
            "live_ai": os.environ.get("PORTAL_LIVE") == "1" and bool(os.environ.get("ANTHROPIC_API_KEY")),
            "max_upload": insp.MAX_VIDEO, "hosted": HOSTED,
            "gateway": _gw_name(), "as_of": as_of().isoformat(), "demo_date": bool(DEMO["as_of"])}


def _gw_name():
    try:
        return "Stripe test mode" if payouts.gateway().name == "stripe-test" else "Offline Stripe stand-in"
    except payouts.PayoutBlocked as e:
        return str(e)


def reset():
    for p in (APPROVALS, OVERRIDES, AUDIT, WORKFLOW, payouts.PAYOUTS, payouts.OfflineGateway.STORE, owner_payouts.DISPUTES, MOVEIN_STATE):
        p.unlink(missing_ok=True)
    insp.STORE.unlink(missing_ok=True)
    if insp.MEDIA.exists() and insp.MEDIA.resolve().parent == DATA.resolve():
        import shutil
        shutil.rmtree(insp.MEDIA)
    DEMO["as_of"] = None
    _cache.clear()
    return {"ok": True}


ACTIONS = {"check": act_check, "save": lambda c, b: act_save(c, b, False), "submit": lambda c, b: act_save(c, b, True),
           "approve": act_approve, "send-back": act_send_back, "escalate": act_escalate, "refund": act_refund,
           "owner-payout": act_owner, "question": act_question, "resolve": act_resolve, "forwarding": act_forwarding}

MI_ACTIONS = {"choose": mi_choose, "pay": mi_pay, "change": mi_change, "remind": mi_remind,
              "pay-next": mi_pay_next, "record": mi_record, "bank-deposit": mi_bank_deposit}


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    def _host_ok(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if HOSTED:
            if not PASSCODE:
                return False
            if host in PUBLIC_HOSTS:
                return True
            # this project's own Vercel addresses: <project>.vercel.app and <project>-<suffix>.vercel.app
            prod = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL", "").lower()
            proj = prod[:-len(".vercel.app")] if prod.endswith(".vercel.app") else ""
            return bool(proj) and host.endswith(".vercel.app") and (host == prod or host.startswith(proj + "-"))
        return host in ALLOWED_HOSTS

    def _wrong_host(self):
        """Hosted: send unknown addresses to the main URL instead of a bare error."""
        prod = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL", "")
        if HOSTED and PASSCODE and prod:
            return self._redirect(f"https://{prod}/")
        return self._send(403, {"error": "local only"})

    def _authed(self):
        if not HOSTED:
            return True
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "pp" and __import__("hmac").compare_digest(v, SESSION):
                return True
        return False

    def _redirect(self, to, cookie=None):
        self.send_response(303)
        self.send_header("Location", to)
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _login(self):
        from urllib.parse import parse_qs
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1024:
            return self._send(413, {"error": "too large"})
        got = (parse_qs(self.rfile.read(n).decode("utf-8", "replace")).get("passcode") or [""])[0]
        if __import__("hmac").compare_digest(got.encode(), PASSCODE.encode()):
            return self._redirect("/", f"pp={SESSION}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=43200")
        __import__("time").sleep(1)                     # slow down guessing
        return self._redirect("/login?e=1")

    def _send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if not self._host_ok():
            return self._wrong_host()
        p = self.path.split("?")[0]
        if HOSTED and p == "/login":
            err = '<div class="e">That passcode didn\'t work.</div>' if "e=1" in self.path else ""
            return self._send(200, LOGIN_PAGE.replace("ERR", err).encode(), "text/html")
        if not self._authed():
            if p.startswith("/api/") or p.startswith("/media/"):
                return self._send(401, {"error": "Sign in again"})
            return self._redirect("/login")
        try:
            if p in ("/", "/index.html"):
                return self._send(200, PAGE.read_bytes(), "text/html")
            if p == "/api/dashboard":
                return self._send(200, dashboard())
            if p == "/api/leaselock":
                return self._send(200, leaselock())
            if p == "/api/payments":
                return self._send(200, payments())
            if p == "/api/agents":
                import agents
                return self._send(200, agents.overview(sys.modules[__name__]))
            m = re.fullmatch(r"/api/agents/([a-z_]+)", p)
            if m:
                import agents
                return self._send(200, agents.run(m.group(1), sys.modules[__name__]))
            if p == "/api/inspections":
                return self._send(200, insp_list())
            m = re.fullmatch(r"/api/inspection/" + RID, p)
            if m:
                return self._send(200, insp_detail(m.group(1)))
            m = re.fullmatch(r"/media/" + RID + r"/([0-9a-f]{12})", p)
            if m:
                return self._media(*insp.media_path(m.group(1), m.group(2)))
            m = re.fullmatch(r"/api/case/(D\d{5})", p)
            if m:
                return self._send(200, detail(m.group(1)))
            m = re.fullmatch(r"/api/move-in/(M\d{4})", p)
            if m:
                mi, stt = move_in(m.group(1))
                return self._send(200, mi_view(mi, stt[mi["id"]]))
        except (ApiError, insp.InspectionError) as e:
            return self._send(e.code, {"error": e.msg})
        self._send(404, {"error": "not found"})

    def _media(self, path, ctype):
        """Serve one stored inspection file. Byte ranges for video (Safari needs them)."""
        size = path.stat().st_size
        rng = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        start, end = 0, size - 1
        if rng and (rng.group(1) or rng.group(2)):
            if rng.group(1):
                start = int(rng.group(1)); end = int(rng.group(2)) if rng.group(2) else size - 1
            else:
                start = max(size - int(rng.group(2)), 0)
            end = min(end, size - 1)
            if start > end:
                self.send_response(416); self.send_header("Content-Range", f"bytes */{size}"); self.end_headers(); return
        with open(path, "rb") as f:
            f.seek(start); chunk = f.read(end - start + 1)
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(chunk)))
        self.send_header("Accept-Ranges", "bytes")
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.send_header("Content-Disposition", "inline")
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        self.wfile.write(chunk)

    def _upload(self, rid):
        from urllib.parse import parse_qs, urlparse
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return self._send(400, {"error": "empty upload"})
        if n > insp.MAX_VIDEO:
            return self._send(413, {"error": f"File too large (max {insp.MAX_VIDEO // 1_000_000} MB)"})
        _insp_db()
        _insp_gate(rid)                                 # refuse before reading the file
        body = self.rfile.read(n)
        with LOCK:
            rep, item = insp.upload(rid, int(q.get("room", -1)), q.get("party", ""), q.get("caption", ""), body)
        return self._send(200, {"report": rep, "item": item})

    def do_POST(self):
        origin = self.headers.get("Origin")
        same = origin in (None, f"http://{self.headers.get('Host')}", f"https://{self.headers.get('Host')}")
        if HOSTED and self.path.split("?")[0] == "/login" and self._host_ok() and same:
            return self._login()
        if not self._host_ok() or self.headers.get("X-Portal") != "1" or not same:
            return self._send(403, {"error": "local portal requests only"})
        if not self._authed():
            return self._send(401, {"error": "Sign in again"})
        mu = re.fullmatch(r"/api/inspection/" + RID + r"/upload", self.path.split("?")[0])
        if mu:
            try:
                return self._upload(mu.group(1))
            except (ApiError, insp.InspectionError) as e:
                return self._send(e.code, {"error": e.msg})
            except ValueError:
                return self._send(400, {"error": "bad room"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > 65536:
            return self._send(413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._send(400, {"error": "body must be a JSON object"})
        p = self.path.split("?")[0]
        try:
            with LOCK:
                if p == "/api/reset":
                    return self._send(200, reset())
                if p == "/api/chat":
                    import assistant
                    return self._send(200, assistant.answer(sys.modules[__name__], body))
                if p == "/api/demo-date":
                    v = body.get("date")
                    DEMO["as_of"] = date.fromisoformat(v) if v else None
                    return self._send(200, {"as_of": as_of().isoformat()})
                m = re.fullmatch(r"/api/inspection/" + RID + r"/([a-z]+)", p)
                if m:
                    return self._send(200, insp_action(m.group(1), m.group(2), body))
                m = re.fullmatch(r"/api/move-in/(M\d{4})/([a-z-]+)", p)
                if m and m.group(2) in MI_ACTIONS:
                    return self._send(200, MI_ACTIONS[m.group(2)](m.group(1), body))
                m = re.fullmatch(r"/api/case/(D\d{5})/([a-z-]+)", p)
                if m and m.group(2) in ACTIONS:
                    return self._send(200, ACTIONS[m.group(2)](m.group(1), body))
        except (ApiError, insp.InspectionError) as e:
            return self._send(e.code, {"error": e.msg})
        except Exception as e:                          # report, don't hang the page
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})
        self._send(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        sys.stderr.write(f"[portal] {fmt % args}\n")


if __name__ == "__main__":
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8600
    print(f"Deposit portal on http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
