"""Alert detection for the deposit platform (n8n only schedules and delivers).

Checks:
  deadline   statement overdue (critical), due within 3 days (high), clock not started (info)
  review     AI draft needs a person (high)
  payment    refund failed/bounced (critical), owner payout failed (high), refund pending > 5 days (medium)
  bank       reconciliation exceptions: missing deposit, duplicate refund (critical); short amount, unknown item (high)
  policy     a state's law page changed since last week (high); page couldn't be checked (medium)

Each alert has a stable id, so a re-run doesn't repeat it as "new". The state lives in data/alert_state.json.
`collect()` is read-only; `mark_sent()` records what was delivered.

Usage:  python alerts.py            # print alerts JSON (preview, nothing marked)
        python alerts.py --mark     # print and mark as sent
"""
from __future__ import annotations
import contextlib, csv, io, json, sys
from datetime import date, datetime
from pathlib import Path
import ai_statement as ai
import reconcile
import rules

DATA = Path(__file__).resolve().parent / "data"
STATE = DATA / "alert_state.json"
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "info": 3}


def _load(p, default):
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _cases():
    ov = _load(DATA / "case_overrides.json", {})
    out = []
    for c in json.loads((DATA / "sample_moveouts.json").read_text()):
        o = ov.get(c["case_id"], {})
        c["evidence"] = c["evidence"] + o.get("evidence_added", [])
        if o.get("forwarding_address"):
            c["forwarding_address"] = o["forwarding_address"]
        out.append(c)
    return out


def _alert(aid, sev, kind, case_id, title, action, **extra):
    return {"id": aid, "severity": sev, "type": kind, "case_id": case_id, "title": title, "action": action, **extra}


def deadline_alerts(today: date) -> list[dict]:
    decided = _load(DATA / "approvals.json", {})
    alerts = []
    for c in _cases():
        cid = c["case_id"]
        if f"refund-{cid}" in decided:
            continue                                       # approved or escalated: no longer a deadline risk
        r = rules.rule(c["state"])
        due, why = rules.refund_due_date(c["state"], date.fromisoformat(c["move_out"]),
                                         ai._d(c.get("forwarding_address")), ai._d(c.get("tenant_demand")))
        if due is None:
            alerts.append(_alert(f"clock-{cid}", "info", "deadline", cid, f"{cid} ({c['state']}): refund clock not started",
                                 "Ask the resident for a written forwarding address", reason=why))
            continue
        left = (due - today).days
        exposure = round(c["deposit"] * r.penalty_multiplier, 2)
        if left < 0:
            alerts.append(_alert(f"overdue-{cid}", "critical", "deadline", cid,
                                 f"{cid} ({c['state']}): statement {-left} day(s) overdue",
                                 "Escalate to legal today", due=due.isoformat(), exposure=exposure, reason=why))
        elif left <= 3:
            alerts.append(_alert(f"due3-{cid}-{due}", "high", "deadline", cid,
                                 f"{cid} ({c['state']}): statement due in {left} day(s)",
                                 "Review and approve in the approval screen", due=due.isoformat(), exposure=exposure, reason=why))
        res = ai.run_case(c)                               # offline drafter: deterministic, no API spend
        if res["status"] == "NEEDS_HUMAN":
            alerts.append(_alert(f"review-{cid}", "high", "review", cid, f"{cid}: AI draft needs a person",
                                 "Fix the flagged lines in the approval screen", reason=res.get("reason", "")))
    return alerts


def payment_alerts(today: date) -> list[dict]:
    alerts = []
    for cid, rec in _load(DATA / "payouts.json", {}).items():
        st = rec.get("status", "")
        if st == "FAILED" or st in ("REFUND_FAILED", "REFUND_CANCELED"):
            alerts.append(_alert(f"payfail-{cid}", "critical", "payment", cid, f"{cid}: refund failed",
                                 "Get updated bank/card details from the resident, then resend (same key, no double pay)",
                                 reason=rec.get("error") or (rec.get("refund") or {}).get("failure_reason") or st))
        if rec.get("owner_payout_error"):
            alerts.append(_alert(f"ownerfail-{cid}", "high", "payment", cid, f"{cid}: owner payout of deductions failed",
                                 "Check the owner's connected account, then re-run `python owner_payouts.py` (same key, no double pay)",
                                 reason=rec["owner_payout_error"]))
        if st == "REFUND_PENDING" and rec.get("at"):
            age = (today - datetime.fromisoformat(rec["at"]).date()).days
            if age > 5:
                alerts.append(_alert(f"paypend-{cid}", "medium", "payment", cid, f"{cid}: refund pending {age} days",
                                     "Run `python payouts.py status`; contact the payment provider if still pending"))
    return alerts


def bank_alerts() -> list[dict]:
    with contextlib.redirect_stdout(io.StringIO()):
        reconcile.main()                                   # read-only; rewrites the exceptions CSV
    alerts = []
    with open(DATA / "reconciliation_exceptions.csv") as f:
        for e in csv.DictReader(f):
            sev = "critical" if e["type"] in ("MISSING_IN_BANK", "DUPLICATE_PAYOUT") else "high"
            amt = e["difference"]
            alerts.append(_alert(f"bank-{e['type']}-{e['case_id']}-{e['bank_txn_id'] or 'none'}", sev, "bank", e["case_id"],
                                 f"{e['type'].replace('_', ' ').title()}: {e['case_id'] or 'unknown'} on {e['account']} ({float(amt):+,.2f})",
                                 e["action"]))
    return alerts


def policy_alerts(today: date) -> list[dict]:
    """From the weekly policy check (policy_watch.py): law pages that changed or can't be read."""
    alerts = []
    for st, e in _load(DATA / "policy_status.json", {}).items():
        if e.get("needs_review"):
            alerts.append(_alert(f"policy-{st}-{e.get('changed_on')}", "high", "policy", "",
                                 f"{st} deposit law page changed ({e.get('statute')}): +{e.get('added', 0)}/-{e.get('removed', 0)} sentences",
                                 f"Read {e.get('diff_file')}, update rules.py / research if needed, then run: python policy_watch.py reviewed {st}"))
        elif e.get("last_error"):
            alerts.append(_alert(f"policyerr-{st}-{e.get('last_error_on')}", "medium", "policy", "",
                                 f"{st} law page could not be checked", f"Check the source manually: {e['last_error'][:120]}"))
    return alerts


def collect(today: date | None = None) -> dict:
    today = today or date.today()
    alerts = deadline_alerts(today) + payment_alerts(today) + bank_alerts() + policy_alerts(today)
    seen = _load(STATE, {})
    for a in alerts:
        a["is_new"] = a["id"] not in seen
    alerts.sort(key=lambda a: (SEV_ORDER[a["severity"]], not a["is_new"], a["id"]))
    counts = {s: sum(a["severity"] == s for a in alerts) for s in SEV_ORDER}
    return {"generated_at": datetime.now().isoformat(timespec="seconds"), "today": today.isoformat(),
            "total": len(alerts), "new": sum(a["is_new"] for a in alerts), "counts": counts, "alerts": alerts}


def mark_sent(report: dict) -> None:
    seen = _load(STATE, {})
    for a in report["alerts"]:
        seen.setdefault(a["id"], report["generated_at"])
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(seen, indent=1))
    tmp.replace(STATE)


if __name__ == "__main__":
    rep = collect()
    if "--mark" in sys.argv:
        mark_sent(rep)
    print(json.dumps(rep, indent=1))
