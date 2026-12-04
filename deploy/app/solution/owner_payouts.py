"""Pay move-out deductions to the property owner (Stripe Connect transfer), after the checks below.

Order of money for a closed lease (Option D: the deposit belongs in the owner's escrow until settled):
  1. resident refund (payouts.py)  ->  2. dispute window passes  ->  3. deductions to the owner (this file)

Guards (all in code):
  - statement APPROVED by a manager; refund + owner payout must equal the deposit exactly
  - resident refund must already be done (REFUNDED / pending / NO_REFUND_DUE): resident money goes first
  - no payout during the dispute window (default 14 days after approval) or while a dispute is open
  - owner and connected account must be on file; Stripe test keys only (inherited from payouts.gateway)
  - idempotency key owner-payout-<case>: retries, re-runs and double clicks never pay twice
  - the payment provider also refuses refunds + transfers above the original deposit charge

Usage:
  python owner_payouts.py                       # pay every eligible case
  python owner_payouts.py --as-of 2026-12-20    # demo: pretend it is a later date (dispute window)
  python owner_payouts.py dispute D90001        # resident disputes: hold the payout
  python owner_payouts.py resolve D90001        # dispute settled as approved: payout can proceed
"""
from __future__ import annotations
import json, sys
from datetime import date, datetime, timedelta
from pathlib import Path
import payouts as pay

DATA = Path(__file__).resolve().parent / "data"
OWNERS = DATA / "owner_accounts.json"
DISPUTES = DATA / "disputes.json"


def owner_for(case_id: str) -> tuple[str, str]:
    cfg = pay._load(OWNERS, {})
    name = cfg.get("cases", {}).get(case_id)
    if not name:
        raise pay.PayoutBlocked(f"{case_id}: no property owner on file")
    acct = cfg.get("owners", {}).get(name, {}).get("stripe_account", "")
    if not acct.startswith("acct_"):
        raise pay.PayoutBlocked(f"{case_id}: owner {name} has no Stripe connected account on file")
    return name, acct


def eligibility(case_id: str, as_of: date | None = None) -> dict:
    """Read-only: can this case's deductions be paid to the owner now? Never raises for 'not yet'."""
    as_of = as_of or date.today()
    a = pay._load(pay.APPROVALS, {}).get(f"refund-{case_id}")
    rec = pay._load(pay.PAYOUTS, {}).get(case_id, {})
    out = {"case_id": case_id, "eligible": False, "amount": 0.0, "reason": ""}
    if (rec.get("owner_payout") or {}).get("id"):
        return {**out, "reason": "already paid", "paid": rec["owner_payout"]}
    if not a or a.get("decision") != "APPROVED":
        return {**out, "reason": "no approved statement"}
    case = pay._case(case_id)
    dep_c, ref_c = pay.cents(case["deposit"]), pay.cents(a["refund"])
    keep_c = min(pay.cents(a.get("deductions", 0)), dep_c)
    out["amount"] = keep_c / 100
    if keep_c == 0:
        return {**out, "reason": "no deductions to pay"}
    if ref_c + keep_c != dep_c:
        return {**out, "reason": f"refund ${ref_c/100:,.2f} + deductions ${keep_c/100:,.2f} != deposit ${dep_c/100:,.2f}; re-approve"}
    if rec.get("status") not in ("REFUNDED", "REFUND_PENDING", "NO_REFUND_DUE"):
        return {**out, "reason": "resident refund not sent yet (resident is paid first)"}
    if pay._load(DISPUTES, {}).get(case_id, {}).get("status") == "open":
        return {**out, "reason": "resident dispute open: hold"}
    window = int(pay._load(OWNERS, {}).get("dispute_window_days", 14))
    approved_on = datetime.fromisoformat(a["at"]).date()
    release = approved_on + timedelta(days=window)
    out["release_on"] = release.isoformat()
    if as_of < release:
        return {**out, "reason": f"in dispute window until {release.isoformat()}"}
    return {**out, "eligible": True, "reason": "ok"}


def pay_owner(case_id: str, gw=None, as_of: date | None = None) -> dict:
    gw = gw or pay.gateway()
    e = eligibility(case_id, as_of)
    if e.get("paid"):
        return {"case_id": case_id, "status": "OWNER_PAID", "owner_payout": e["paid"], "note": "already paid; no new transfer"}
    if not e["eligible"]:
        raise pay.PayoutBlocked(f"{case_id}: {e['reason']}")
    name, acct = owner_for(case_id)
    payouts = pay._load(pay.PAYOUTS, {})
    rec = payouts[case_id]
    if not rec.get("deposit_payment"):                  # $0-refund cases never charged in the demo: seed it now
        rec["deposit_payment"] = gw.charge_deposit(case_id, pay.cents(pay._case(case_id)["deposit"]))
        rec["deposit_payment"]["note"] = "simulated original deposit charge (test card)"
    key = f"owner-payout-{case_id}"
    amount_c = pay.cents(e["amount"])
    try:
        t = gw.transfer(case_id, acct, rec["deposit_payment"]["id"], amount_c, key)
    except gw.errors() as err:
        rec["owner_payout_error"] = str(err)[:300]
        payouts[case_id] = rec; pay._save(pay.PAYOUTS, payouts)
        pay._audit(case_id, "Owner Payout Failed", str(err)[:200])
        raise pay.PayoutBlocked(f"{case_id}: payment provider error: {str(err)[:200]}") from err
    rec.update(owner_payout={**t, "owner": name, "idempotency_key": key, "at": datetime.now().isoformat(timespec="seconds")},
               owner_payout_error=None)
    payouts[case_id] = rec; pay._save(pay.PAYOUTS, payouts)
    pay._audit(case_id, "Owner Payout Sent", f"{amount_c/100:.2f} to {name} ({acct}) {t['id']}")
    return {"case_id": case_id, "status": "OWNER_PAID", "owner_payout": rec["owner_payout"]}


def set_dispute(case_id: str, status: str) -> None:
    d = pay._load(DISPUTES, {})
    d[case_id] = {"status": status, "at": datetime.now().isoformat(timespec="seconds")}
    pay._save(DISPUTES, d)
    pay._audit(case_id, "Dispute Opened" if status == "open" else "Dispute Resolved", "owner payout " + ("held" if status == "open" else "released"))


def main(argv):
    if argv[:1] in (["dispute"], ["resolve"]):
        for cid in argv[1:]:
            set_dispute(cid, "open" if argv[0] == "dispute" else "resolved")
            print(f"{cid}: dispute {'opened (payout held)' if argv[0] == 'dispute' else 'resolved'}")
        return 0
    as_of = date.fromisoformat(argv[argv.index("--as-of") + 1]) if "--as-of" in argv else None
    gw = pay.gateway()
    print(f"Gateway: {gw.name}" + (f" | as of {as_of} (simulated)" if as_of else "") + "\n")
    rc = 0
    for key in sorted(pay._load(pay.APPROVALS, {})):
        cid = key.removeprefix("refund-")
        e = eligibility(cid, as_of)
        if e.get("paid"):
            print(f"{cid}: already paid ${e['paid']['amount']/100:,.2f} to {e['paid']['owner']} ({e['paid']['id']})")
            continue
        if not e["eligible"]:
            print(f"{cid}: waiting - {e['reason']}")
            continue
        try:
            r = pay_owner(cid, gw, as_of)
            p = r["owner_payout"]
            print(f"{cid}: PAID ${p['amount']/100:,.2f} to {p['owner']} ({p['destination']}) {p['id']}")
        except pay.PayoutBlocked as err:
            rc = 1
            print(f"{cid}: BLOCKED - {err}")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
