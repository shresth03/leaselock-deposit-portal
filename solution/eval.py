"""Evaluation harness: labeled cases the rules engine must get right.
Run: python eval.py   (exit code 0 = all pass)
"""
import sys
from datetime import date
import json, copy
from pathlib import Path
import rules
import ai_statement as ai
import payouts as pay
import alerts as al
import policy_watch as pw
import mock_pms as pms
import owner_payouts as op
import os, tempfile

SAMPLES = {c['case_id']: c for c in json.loads((Path(__file__).parent / 'data' / 'sample_moveouts.json').read_text())}

D = date
dmg = lambda amt, **k: {"item": k.pop("item", "Wall damage"), "amount": amt, "category": k.pop("category", "damage"), **k}

CASES = [
    # (name, function, expected) ; function returns the value compared to expected
    ("TX deposit with no cap is allowed",            lambda: rules.check_deposit_amount("TX", 1500, 3000)[0], True),
    ("CA deposit over 1 month is blocked",           lambda: rules.check_deposit_amount("CA", 2000, 2500)[0], False),
    ("CA deposit at exactly 1 month is allowed",     lambda: rules.check_deposit_amount("CA", 2000, 2000)[0], True),
    ("NJ cap is 1.5 months",                         lambda: rules.max_deposit("NJ", 2000)[0], 3000.0),
    ("Negative deposit is rejected",                 lambda: rules.check_deposit_amount("TX", 1500, -5)[0], False),
    ("Unknown state raises an error",                lambda: _raises(lambda: rules.rule("XX")), True),
    ("TX: clock waits for forwarding address",       lambda: rules.refund_due_date("TX", D(2026, 11, 1))[0], None),
    ("TX: 30 days after forwarding address",         lambda: rules.refund_due_date("TX", D(2026, 11, 1), D(2026, 11, 5))[0], D(2026, 12, 5)),
    ("CA: 21 days after move-out",                   lambda: rules.refund_due_date("CA", D(2026, 11, 1))[0], D(2026, 11, 22)),
    ("NY: 14 days after move-out",                   lambda: rules.refund_due_date("NY", D(2026, 11, 1))[0], D(2026, 11, 15)),
    ("FL: 15 days when nothing is withheld",         lambda: rules.refund_due_date("FL", D(2026, 11, 1), has_deductions=False)[0], D(2026, 11, 16)),
    ("FL: 30 days when claiming deductions",         lambda: rules.refund_due_date("FL", D(2026, 11, 1))[0], D(2026, 12, 1)),
    ("AZ: 14 business days after demand",            lambda: rules.refund_due_date("AZ", D(2026, 11, 2), tenant_demand=D(2026, 11, 2))[0], D(2026, 11, 20)),
    ("NY deposits must stay at an in-state bank",    lambda: rules.holding_model("NY")[0], "OWNER_ESCROW_IN_STATE_BANK"),
    ("TX deposits go to the partner-bank escrow",    lambda: rules.holding_model("TX")[0], "OWNER_ESCROW_PARTNER_BANK"),
    ("CA damage charge without photos is blocked",   lambda: rules.validate_statement("CA", 2000, [dmg(300)], D(2026, 11, 1), D(2026, 11, 5))["ok"], False),
    ("CA damage charge with photos passes",          lambda: rules.validate_statement("CA", 2000, [dmg(300, photos=True)], D(2026, 11, 1), D(2026, 11, 5))["ok"], True),
    ("WA damage without invoice is blocked",         lambda: rules.validate_statement("WA", 1000, [dmg(200)], D(2026, 11, 1), D(2026, 11, 5))["ok"], False),
    ("CO pre-existing damage is blocked",            lambda: rules.validate_statement("CO", 1000, [dmg(200, pre_existing=True)], D(2026, 11, 1), D(2026, 11, 5))["ok"], False),
    ("Deductions over deposit: refund 0, bill rest", lambda: _pick(rules.validate_statement("TX", 1000, [dmg(1250)], D(2026, 11, 1), D(2026, 11, 5), D(2026, 11, 2)), "refund", "balance_owed"), (0.0, 250.0)),
    ("Refund math: 1200 - 150.50 - 49.50 = 1000",    lambda: rules.validate_statement("GA", 1200, [dmg(150.5), dmg(49.5, category="cleaning")], D(2026, 11, 1), D(2026, 11, 5))["refund"], 1000.0),
    ("Past the deadline blocks sending",             lambda: rules.validate_statement("NY", 1000, [dmg(100)], D(2026, 10, 1), D(2026, 11, 1))["ok"], False),
    ("AI returned a non-numeric amount: blocked",    lambda: rules.validate_statement("GA", 1000, [dmg("about $200")], D(2026, 11, 1), D(2026, 11, 5))["ok"], False),
    ("MA wrongful withholding = treble",             lambda: rules.rule("MA").penalty_multiplier, 3.0),
    # ---- AI layer: the code around the model must catch bad drafts ----
    ("AI: invented evidence id is blocked",          lambda: _blocked(_case("D90002"), [_line("Blinds", 85, ["PH-9"])]), True),
    ("AI: amount above the invoice is blocked",      lambda: _blocked(_case("D90002"), [_line("Blinds", 400, ["PH-1", "INV-1"])]), True),
    ("AI: dollar figure in resident message blocked", lambda: _blocked(_case("D90002"), [_line("Blinds", 85, ["PH-1", "INV-1"])], msg="You owe $85."), True),
    ("AI: unpaid rent without ledger is blocked",    lambda: _blocked(_case("D90002"), [_line("Rent", 500, [], cat="unpaid_rent")]), True),
    ("AI: pre-existing damage is blocked (TX)",      lambda: _blocked(_case("D90002"), [_line("Blinds", 85, ["PH-1", "INV-1"], pre=True)]), True),
    ("AI: clean draft passes",                       lambda: _blocked(_case("D90002"), [_line("Blinds", 85, ["PH-1", "INV-1"])]), False),
    ("AI: passed deadline escalates, no AI call",    lambda: ai.run_case(_case("D90005"), _no_call)["status"], "ESCALATE_LEGAL"),
    ("AI: API failure -> NEEDS_HUMAN, not silent",   lambda: ai.run_case(_case("D90001"), _fail)["status"], "NEEDS_HUMAN"),
    ("AI: CA retry drops photo-less line, refund ok", lambda: _pick(ai.run_case(_case("D90001")), "status", "refund"), ("READY_FOR_PM_APPROVAL", 1820.0)),
    ("AI: over-deposit case bills the balance",      lambda: ai.run_case(_case("D90004"))["balance_owed"], 1990.0),
    ("AI: TX case waits for forwarding address",     lambda: ai.run_case(_case("D90002"))["due_date"], None),
    ("AI: same input twice gives the same result",   lambda: ai.run_case(_case("D90003")) == ai.run_case(_case("D90003")), True),
    # ---- Payments: Stripe refund step (offline stand-in, isolated temp files) ----
    ("Pay: no approval -> blocked",                  lambda: _pay_blocked("D90002", None), True),
    ("Pay: numbers don't add up -> blocked",         lambda: _pay_blocked("D90003", {"refund": 1000, "deductions": 220}), True),
    ("Pay: refund above deposit -> blocked",         lambda: _pay_blocked("D90003", {"refund": 1999, "deductions": 0}), True),
    ("Pay: live Stripe key is refused",              lambda: _live_key_refused(), True),
    ("Pay: approved refund is paid",                 lambda: _pay_once("D90003", {"refund": 1280, "deductions": 220})["status"], "REFUNDED"),
    ("Pay: run twice -> one refund at provider",     lambda: _pay_twice("D90003", {"refund": 1280, "deductions": 220}), 1),
    ("Pay: local record lost -> same refund (idempotency key)", lambda: _pay_after_crash("D90003", {"refund": 1280, "deductions": 220}), True),
    ("Pay: $0 refund makes no provider call",        lambda: _pay_zero(), 0),
    # ---- Alerts (detection logic n8n relies on) ----
    ("Alert: overdue NY statement is critical",      lambda: _alert_sev("overdue-D90005"), "critical"),
    ("Alert: TX clock-not-started is info",          lambda: _alert_sev("clock-D90002"), "info"),
    ("Alert: duplicate refund in bank is critical",  lambda: _alert_sev("bank-DUPLICATE_PAYOUT-D00115-B000978"), "critical"),
    ("Alert: approved case raises no deadline alert", lambda: _alert_sev("overdue-D90005", approved=["D90005"]), None),
    ("Alert: preview marks nothing; mark -> not new", lambda: _alert_mark(), (True, False)),
    # ---- Weekly policy check (fake fetcher: tests never touch the internet) ----
    ("Policy: first run saves a baseline, no alert", lambda: _pw([LAW])["baseline"], ["ZZ"]),
    ("Policy: same text twice -> no change",         lambda: _pw([LAW, LAW])["changed"], []),
    ("Policy: page menu change only -> no change",   lambda: _pw([LAW, LAW.replace("<nav>Home</nav>", "<nav>Home | News 2027 2026 2025</nav>")])["changed"], []),
    ("Policy: cap wording changed -> flagged",       lambda: [c["state"] for c in _pw([LAW, LAW.replace("one month", "two months")])["changed"]], ["ZZ"]),
    ("Policy: page lost the law text -> error",      lambda: [e["state"] for e in _pw([LAW, "<html>Page moved</html>"])["errors"]], ["ZZ"]),
    ("Policy: http (not https) source refused",      lambda: _raises_fetch(lambda: pw.http_fetch("http://example.gov/x")), True),
    ("Policy: manual sources are never fetched",     lambda: _pw([], manual=True)["manual"][0]["state"], "ZZ"),
    ("Policy: reviewed clears the flag",             lambda: _pw_review(), (True, False)),
    # ---- Mock PMS (what the UiPath bot types into) ----
    ("PMS: valid entry is accepted",                 lambda: _pms({"amount": "500.00"})[1].startswith("Posted"), True),
    ("PMS: duplicate reference is refused",          lambda: "duplicate" in _pms({"reference": "DUP-1"}, existing="DUP-1")[1], True),
    ("PMS: future date is refused",                  lambda: _pms({"date": "2099-01-01"})[0], None),
    ("PMS: 3-decimal amount is refused",             lambda: _pms({"amount": "10.005"})[0], None),
    ("PMS: unknown lease is refused",                lambda: _pms({}, lease="D99999")[0], None),
    # ---- Owner payout of deductions (offline stand-in, isolated temp files) ----
    ("Owner: blocked until resident refund is sent", lambda: _own(refund=False)["reason"].startswith("resident refund"), True),
    ("Owner: held inside the dispute window",        lambda: _own(as_of=date(2026, 12, 10))["reason"].startswith("in dispute window"), True),
    ("Owner: held while a dispute is open",          lambda: _own(dispute="open")["reason"], "resident dispute open: hold"),
    ("Owner: refund + payout must equal deposit",    lambda: "!= deposit" in _own(refund_amt=1300)["reason"], True),
    ("Owner: eligible case is paid the deductions",  lambda: _own(pay_it=True)["owner_payout"]["amount"], 22000),
    ("Owner: run twice -> one transfer",             lambda: _own(pay_it=2), 1),
    ("Owner: record lost -> same transfer (idempotency key)", lambda: _own(pay_it="crash"), True),
    ("Owner: no connected account -> blocked",       lambda: _own(pay_it=True, acct=""), "blocked"),
]


def _own(refund=True, as_of=date(2026, 12, 20), dispute=None, refund_amt=1280, pay_it=False, acct="acct_off_test"):
    gw = _pay_env("D90003", {"refund": refund_amt, "deductions": 220, "at": "2026-12-03T10:00:00", "by": "t"})
    d = pay.APPROVALS.parent
    op.OWNERS, op.DISPUTES = d / "owners.json", d / "disputes.json"
    pay._save(op.OWNERS, {"dispute_window_days": 14, "owners": {"O": {"stripe_account": acct}}, "cases": {"D90003": "O"}})
    if dispute:
        pay._save(op.DISPUTES, {"D90003": {"status": dispute}})
    if refund and refund_amt == 1280:
        pay.issue_refund("D90003", gw)
    if not pay_it:
        return op.eligibility("D90003", as_of)
    try:
        first = op.pay_owner("D90003", gw, as_of)
    except pay.PayoutBlocked:
        return "blocked"
    if pay_it == 2:
        op.pay_owner("D90003", gw, as_of)
        return len(pay._load(gw.STORE, {})["transfers"])
    if pay_it == "crash":
        recs = pay._load(pay.PAYOUTS, {}); recs["D90003"].pop("owner_payout"); pay._save(pay.PAYOUTS, recs)
        again = op.pay_owner("D90003", gw, as_of)
        return again["owner_payout"]["id"] == first["owner_payout"]["id"] and len(pay._load(gw.STORE, {})["transfers"]) == 1
    return first


def _pms(over, lease="D00001", existing=None):
    db = {"leases": {"D00001": {"entries": [{"reference": existing}] if existing else []}}}
    form = {"entryType": "Deposit refund", "amount": "100.00", "date": "2026-12-01", "reference": "T-1", "memo": "", **over}
    return pms.validate(db, lease, form)

LAW = ("<html><nav>Home</nav><p>A landlord shall not demand a security deposit of more than one month of rent.</p>"
       "<p>The landlord shall return the deposit to the tenant within 14 days after the tenancy ends.</p>"
       "<p>A tenant may recover damages if the landlord wrongfully withholds the deposit.</p></html>")


def _pw(pages, manual=False):
    d = Path(tempfile.mkdtemp())
    pw.SOURCES, pw.SNAPS, pw.CHANGES, pw.STATUS = d / "src.json", d / "snaps", d / "changes", d / "status.json"
    pw.SOURCES.write_text(json.dumps([{"state": "ZZ", "statute": "Test Code 1", "url": "https://law.example.gov/zz",
                                       "method": "manual" if manual else "auto", "reason": "test"}]))
    rep = None
    for page in pages or [None]:
        rep = pw.run(fetch=lambda url, page=page: page, today=date(2026, 12, 3), pause=0)
    return rep


def _pw_review():
    _pw([LAW, LAW.replace("14 days", "21 days")])
    before = pw._load(pw.STATUS, {})["ZZ"].get("needs_review")
    pw.mark_reviewed("ZZ")
    return before, pw._load(pw.STATUS, {})["ZZ"].get("needs_review")


def _raises_fetch(f):
    try:
        f(); return False
    except pw.FetchError:
        return True


def _alert_env(approved=()):
    d = Path(tempfile.mkdtemp())
    al.STATE = d / "alert_state.json"
    real = al._load
    al._load = lambda p, default: ({f"refund-{c}": {"decision": "APPROVED"} for c in approved}
                                   if p.name == "approvals.json" else {} if p.name in ("payouts.json", "case_overrides.json") else real(p, default))
    return real


def _alert_sev(aid, approved=()):
    real = _alert_env(approved)
    try:
        rep = al.collect(date(2026, 12, 3))
    finally:
        al._load = real
    return next((a["severity"] for a in rep["alerts"] if a["id"] == aid), None)


def _alert_mark():
    real = _alert_env()
    try:
        first = al.collect(date(2026, 12, 3)); al.collect(date(2026, 12, 3))
        untouched = not al.STATE.exists()
        al.mark_sent(first)
        again = al.collect(date(2026, 12, 3))
    finally:
        al._load = real
    return untouched, any(a["is_new"] for a in again["alerts"])


def _pay_env(cid, appr):
    d = Path(tempfile.mkdtemp())
    pay.APPROVALS, pay.PAYOUTS, pay.AUDIT = d / "approvals.json", d / "payouts.json", d / "audit.csv"
    pay.OfflineGateway.STORE = d / "offline_stripe.json"
    if appr is not None:
        pay._save(pay.APPROVALS, {f"refund-{cid}": {"decision": "APPROVED", "balance_owed": 0, **appr}})
    return pay.OfflineGateway()


def _pay_blocked(cid, appr):
    gw = _pay_env(cid, appr)
    try:
        pay.issue_refund(cid, gw); return False
    except pay.PayoutBlocked:
        return True


def _live_key_refused():
    old = os.environ.get("STRIPE_SECRET_KEY")
    os.environ["STRIPE_SECRET_KEY"] = "sk_live_example"
    try:
        pay.gateway(); return False
    except pay.PayoutBlocked:
        return True
    finally:
        os.environ.pop("STRIPE_SECRET_KEY") if old is None else os.environ.__setitem__("STRIPE_SECRET_KEY", old)


def _pay_once(cid, appr):
    return pay.issue_refund(cid, _pay_env(cid, appr))


def _pay_twice(cid, appr):
    gw = _pay_env(cid, appr)
    pay.issue_refund(cid, gw); pay.issue_refund(cid, gw)
    return len(pay._load(gw.STORE, {})["refunds"])


def _pay_after_crash(cid, appr):
    gw = _pay_env(cid, appr)
    first = pay.issue_refund(cid, gw)["refund"]["id"]
    pay.PAYOUTS.unlink()                                  # our own record is gone
    again = pay.issue_refund(cid, gw)["refund"]["id"]
    return first == again and len(pay._load(gw.STORE, {})["refunds"]) == 1


def _pay_zero():
    gw = _pay_env("D90004", {"refund": 0, "deductions": 2990, "balance_owed": 1990})
    pay.issue_refund("D90004", gw)
    return len(pay._load(gw.STORE, {"payments": {}})["payments"])


def _case(cid):
    return copy.deepcopy(SAMPLES[cid])


def _line(item, amount, ev, cat="damage", pre=False):
    return {"item": item, "category": cat, "amount": amount, "evidence_ids": ev, "pre_existing": pre, "reasoning": "test"}


def _blocked(case, lines, msg="We listed each charge with its evidence. You may dispute any line."):
    return bool(ai.verify(case, {"deductions": lines, "excluded_items": [], "resident_message": msg})["blocks"])


def _no_call(case, feedback=None):
    raise AssertionError("AI must not be called")


def _fail(case, feedback=None):
    raise ai.DraftError("simulated outage")


def _raises(f):
    try:
        f(); return False
    except ValueError:
        return True


def _pick(d, *keys):
    return tuple(d[k] for k in keys)


def main():
    fails = 0
    print(f"{'#':>2}  {'result':6}  case")
    for i, (name, fn, want) in enumerate(CASES, 1):
        try:
            got = fn()
            ok = got == want
        except Exception as e:      # a crash is a failure, never silent
            got, ok = f"ERROR {e!r}", False
        fails += not ok
        print(f"{i:>2}  {'PASS' if ok else 'FAIL':6}  {name}" + ("" if ok else f"   (want {want!r}, got {got!r})"))
    print(f"\n{len(CASES) - fails}/{len(CASES)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
