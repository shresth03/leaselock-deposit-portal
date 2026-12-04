"""Refunds through Stripe TEST MODE, only for statements a manager approved.

    approvals.json (from app.py) --[code checks]--> Stripe refund on the original deposit charge
                                                    (idempotency key refund-<case>)

Guards (all in code):
  - only a test key (sk_test_...) is ever used; a live key is refused
  - the case must be APPROVED, and its numbers must add up: deposit - deductions = refund
  - the refund can't exceed what was collected, and a different amount can't replace a paid refund
  - the same idempotency key on every retry, so a crash, re-run or double click never pays twice
  - $0 refunds (deductions >= deposit) make no Stripe call

Modes:
  STRIPE_SECRET_KEY=sk_test_...  -> real Stripe test mode (no real money)
  no key                          -> offline stand-in with the same idempotency and amount rules

Usage:
  python payouts.py            # pay every approved, unpaid refund
  python payouts.py status     # refresh refund statuses (pending -> succeeded/failed)
"""
from __future__ import annotations
import csv, json, os, sys, uuid
from datetime import datetime
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
APPROVALS, PAYOUTS, AUDIT = DATA / "approvals.json", DATA / "payouts.json", DATA / "audit_log.csv"
CASES = DATA / "sample_moveouts.json"


class PayoutBlocked(Exception):
    """A code check stopped the refund. Message is shown to the manager as-is."""


def _load(p, default):
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _save(p, obj):
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str))
    tmp.replace(p)


def _audit(case_id, activity, detail=""):
    new = not AUDIT.exists()
    with open(AUDIT, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["case_id", "activity", "timestamp", "resource", "detail"])
        w.writerow([case_id, activity, datetime.now().isoformat(sep=" ", timespec="seconds"), "payments", detail])


def cents(x: float) -> int:
    return int(round(x * 100))


# ------------------------------------------------------------------ gateways

class StripeTestGateway:
    name = "stripe-test"

    def __init__(self, key: str):
        if not key.startswith(("sk_test_", "rk_test_")):
            raise PayoutBlocked("Refusing to run: STRIPE_SECRET_KEY is not a test-mode key (sk_test_...)")
        import stripe
        self.stripe = stripe
        self.client = stripe.StripeClient(key, max_network_retries=3)   # safe: every call carries an idempotency key

    def charge_deposit(self, case_id: str, amount_cents: int) -> dict:
        """Demo only: simulates the resident's original deposit payment with Stripe's test card."""
        pi = self.client.v1.payment_intents.create(
            params={"amount": amount_cents, "currency": "usd", "payment_method": "pm_card_visa", "confirm": True,
                    "automatic_payment_methods": {"enabled": True, "allow_redirects": "never"},
                    "description": f"Security deposit {case_id} (demo)", "metadata": {"case_id": case_id}},
            options={"idempotency_key": f"deposit-{case_id}"})
        return {"id": pi.id, "status": pi.status, "amount": pi.amount}

    def refund(self, case_id: str, payment_id: str, amount_cents: int, key: str) -> dict:
        r = self.client.v1.refunds.create(
            params={"payment_intent": payment_id, "amount": amount_cents, "reason": "requested_by_customer",
                    "metadata": {"case_id": case_id, "type": "security_deposit_return"}},
            options={"idempotency_key": key})
        return {"id": r.id, "status": r.status, "amount": r.amount, "failure_reason": getattr(r, "failure_reason", None)}

    def transfer(self, case_id: str, destination: str, payment_id: str, amount_cents: int, key: str) -> dict:
        """Stripe Connect transfer to the owner's connected account, funded by the deposit charge itself."""
        pi = self.client.v1.payment_intents.retrieve(payment_id)
        t = self.client.v1.transfers.create(
            params={"amount": amount_cents, "currency": "usd", "destination": destination,
                    "source_transaction": pi.latest_charge, "transfer_group": f"deposit-{case_id}",
                    "description": f"Move-out deductions {case_id}",
                    "metadata": {"case_id": case_id, "type": "deposit_deductions_to_owner"}},
            options={"idempotency_key": key})
        return {"id": t.id, "amount": t.amount, "destination": destination, "status": "paid"}

    def refund_status(self, refund_id: str) -> dict:
        r = self.client.v1.refunds.retrieve(refund_id)
        return {"id": r.id, "status": r.status, "amount": r.amount, "failure_reason": getattr(r, "failure_reason", None)}

    def errors(self):
        e = self.stripe.error
        return e.CardError, e.InvalidRequestError, e.IdempotencyError, e.AuthenticationError, e.RateLimitError, e.APIConnectionError, e.StripeError


class OfflineGateway:
    """Same rules as Stripe for what this demo touches: idempotent keys, refund <= charge. Stored on disk."""
    name = "offline-stand-in"
    STORE = DATA / "offline_stripe.json"

    class Error(Exception):
        pass

    def _db(self):
        return _load(self.STORE, {"keys": {}, "payments": {}, "refunds": {}})

    def _idem(self, key, params, make):
        db = self._db()
        if key in db["keys"]:
            prev = db["keys"][key]
            if prev["params"] != params:
                raise self.Error(f"Idempotency key {key} was already used with different parameters")
            return prev["result"]
        result = make(db)
        db["keys"][key] = {"params": params, "result": result}
        _save(self.STORE, db)
        return result

    def charge_deposit(self, case_id, amount_cents):
        def make(db):
            pid = "pi_off_" + uuid.uuid4().hex[:14]
            db["payments"][pid] = {"amount": amount_cents, "refunded": 0}
            return {"id": pid, "status": "succeeded", "amount": amount_cents}
        return self._idem(f"deposit-{case_id}", {"amount": amount_cents}, make)

    def refund(self, case_id, payment_id, amount_cents, key):
        def make(db):
            p = db["payments"].get(payment_id)
            if not p:
                raise self.Error(f"No such payment: {payment_id}")
            if p["refunded"] + amount_cents > p["amount"]:
                raise self.Error("Refund is greater than the unrefunded amount on the charge")
            p["refunded"] += amount_cents
            rid = "re_off_" + uuid.uuid4().hex[:14]
            db["refunds"][rid] = {"amount": amount_cents, "status": "succeeded"}
            return {"id": rid, "status": "succeeded", "amount": amount_cents, "failure_reason": None}
        return self._idem(key, {"payment": payment_id, "amount": amount_cents}, make)

    def transfer(self, case_id, destination, payment_id, amount_cents, key):
        def make(db):
            p = db["payments"].get(payment_id)
            if not p:
                raise self.Error(f"No such payment: {payment_id}")
            if not destination.startswith("acct_"):
                raise self.Error(f"Invalid destination account: {destination}")
            if p["refunded"] + p.get("transferred", 0) + amount_cents > p["amount"]:
                raise self.Error("Transfer would exceed what is left of the deposit charge")
            p["transferred"] = p.get("transferred", 0) + amount_cents
            tid = "tr_off_" + uuid.uuid4().hex[:14]
            db.setdefault("transfers", {})[tid] = {"amount": amount_cents, "destination": destination}
            return {"id": tid, "amount": amount_cents, "destination": destination, "status": "paid"}
        return self._idem(key, {"payment": payment_id, "amount": amount_cents, "destination": destination}, make)

    def refund_status(self, refund_id):
        r = self._db()["refunds"][refund_id]
        return {"id": refund_id, "status": r["status"], "amount": r["amount"], "failure_reason": None}

    def errors(self):
        return (self.Error,)


def gateway():
    key = os.environ.get("STRIPE_SECRET_KEY", "")
    return StripeTestGateway(key) if key else OfflineGateway()


# ------------------------------------------------------------------ the refund step

def _case(case_id):
    for c in json.loads(CASES.read_text()):
        if c["case_id"] == case_id:
            return c
    raise PayoutBlocked(f"Unknown case {case_id}")


def issue_refund(case_id: str, gw=None) -> dict:
    """Pays one approved refund. Safe to call any number of times."""
    gw = gw or gateway()
    key = f"refund-{case_id}"
    approvals, payouts = _load(APPROVALS, {}), _load(PAYOUTS, {})
    rec = payouts.get(case_id, {})

    # ---- code checks before any money moves ----
    a = approvals.get(key)
    if not a or a.get("decision") != "APPROVED":
        raise PayoutBlocked(f"{case_id}: no manager approval on file; nothing is paid without one")
    case = _case(case_id)
    deposit_c, refund_c = cents(case["deposit"]), cents(a["refund"])
    ded_c, owed_c = cents(a.get("deductions", 0)), cents(a.get("balance_owed", 0))
    if refund_c < 0 or refund_c > deposit_c:
        raise PayoutBlocked(f"{case_id}: refund ${a['refund']:,.2f} is outside 0..deposit ${case['deposit']:,.2f}")
    if refund_c != max(0, deposit_c - ded_c) or (owed_c and refund_c):
        raise PayoutBlocked(f"{case_id}: approval numbers don't add up (deposit - deductions != refund); re-approve")
    if rec.get("refund") and rec["refund"]["amount"] != refund_c:
        raise PayoutBlocked(f"{case_id}: a refund of ${rec['refund']['amount']/100:,.2f} was already sent; "
                            f"the approval now says ${refund_c/100:,.2f}. Handle the difference manually")
    if (rec.get("refund") or {}).get("status") in ("succeeded", "pending"):
        return {**rec, "note": "already paid; no new Stripe call"}
    if rec.get("status") == "NO_REFUND_DUE" and refund_c == 0:
        return rec

    if refund_c == 0:
        rec.update(case_id=case_id, gateway=gw.name, refund=None, status="NO_REFUND_DUE",
                   note=f"Deductions cover the deposit; bill the resident ${owed_c/100:,.2f} separately")
        payouts[case_id] = rec; _save(PAYOUTS, payouts)
        _audit(case_id, "No Refund Due", rec["note"])
        return rec

    try:
        if not rec.get("deposit_payment"):
            rec["deposit_payment"] = gw.charge_deposit(case_id, deposit_c)   # demo seeding of the original charge
            rec["deposit_payment"]["note"] = "simulated original deposit charge (test card)"
        _audit(case_id, "Refund Initiated", f"{refund_c/100:.2f} via {gw.name}, key {key}")
        rec["refund"] = gw.refund(case_id, rec["deposit_payment"]["id"], refund_c, key)
    except gw.errors() as e:
        rec.update(case_id=case_id, gateway=gw.name, status="FAILED", error=str(e)[:300])
        payouts[case_id] = rec; _save(PAYOUTS, payouts)
        _audit(case_id, "Refund Failed", str(e)[:200])
        raise PayoutBlocked(f"{case_id}: payment provider error: {str(e)[:200]}") from e

    st = rec["refund"]["status"]
    rec.update(case_id=case_id, gateway=gw.name, idempotency_key=key, error=None,
               status={"succeeded": "REFUNDED", "pending": "REFUND_PENDING"}.get(st, "REFUND_" + st.upper()),
               at=datetime.now().isoformat(timespec="seconds"))
    payouts[case_id] = rec; _save(PAYOUTS, payouts)
    if st == "succeeded":
        _audit(case_id, "Refund Completed", rec["refund"]["id"])
    elif st in ("failed", "canceled"):
        _audit(case_id, "Refund Bounced", rec["refund"].get("failure_reason") or st)
    return rec


def refresh_statuses(gw=None) -> list[dict]:
    """Pending refunds settle later (bank transfers); poll and log the change."""
    gw = gw or gateway()
    payouts, changed = _load(PAYOUTS, {}), []
    for cid, rec in payouts.items():
        r = rec.get("refund")
        if r and r["status"] == "pending":
            new = gw.refund_status(r["id"])
            if new["status"] != r["status"]:
                rec["refund"] = new
                rec["status"] = {"succeeded": "REFUNDED"}.get(new["status"], "REFUND_" + new["status"].upper())
                _audit(cid, "Refund Completed" if new["status"] == "succeeded" else "Refund Bounced", new["id"])
                changed.append(rec)
    _save(PAYOUTS, payouts)
    return changed


def main(argv):
    gw = gateway()
    print(f"Gateway: {gw.name}\n")
    if argv[:1] == ["status"]:
        for rec in refresh_statuses(gw):
            print(f"{rec['case_id']}: {rec['status']}")
        return 0
    rc = 0
    for key, a in sorted(_load(APPROVALS, {}).items()):
        cid = key.removeprefix("refund-")
        if a.get("decision") != "APPROVED":
            print(f"{cid}: skipped ({a.get('decision')})")
            continue
        try:
            rec = issue_refund(cid, gw)
            amt = f"${rec['refund']['amount']/100:,.2f} {rec['refund']['id']}" if rec.get("refund") else ""
            print(f"{cid}: {rec['status']} {amt} {rec.get('note', '')}".rstrip())
        except PayoutBlocked as e:
            rc = 1
            print(f"{cid}: BLOCKED - {e}")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
