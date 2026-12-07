"""Generate a realistic mock dataset for the cash-deposit platform.

Outputs (data/):
  properties.csv          one row per property (state, owner, holding model, escrow account)
  deposits.csv            one row per deposit (case table for Celonis / Power BI)
  event_log.csv           case_id, activity, timestamp, resource  -> Celonis process mining
  ledger.csv              what LeaseLock's books say should have moved
  bank_transactions.csv   what the escrow bank statement shows (with injected errors)
Same seed -> same files, so the script is safe to re-run.
"""
from __future__ import annotations
import csv, random
from datetime import date, datetime, timedelta
from pathlib import Path
import rules

SEED, N_DEPOSITS, TODAY = 42, 600, date(2026, 12, 3)
OUT = Path(__file__).resolve().parent / "data"
rng = random.Random(SEED)

STATES = {"TX": 0.24, "CA": 0.18, "FL": 0.12, "NY": 0.10, "GA": 0.08, "IL": 0.07, "WA": 0.07, "MA": 0.05, "AZ": 0.05, "CO": 0.04}
OWNERS = ["Grey Oak Holdings LLC", "Lone Star Living LP", "Bayview Homes LLC", "Peachtree Residential", "Summit Apartments LP"]
SLOW_PM = "P07"      # one property manager sits on approvals: the bottleneck Celonis should find


def ts(d: date, hour_lo=8, hour_hi=19) -> datetime:
    return datetime.combine(d, datetime.min.time()) + timedelta(hours=rng.randint(hour_lo, hour_hi), minutes=rng.randint(0, 59))


def build_properties():
    props = []
    for i in range(1, 31):
        st = rng.choices(list(STATES), weights=STATES.values())[0] if i != 7 else "CA"
        model, _ = rules.holding_model(st)
        props.append({"property_id": f"P{i:02d}", "name": f"Demo Apartments {i}", "state": st,
                      "owner": rng.choice(OWNERS), "units": rng.choice([120, 180, 240, 300, 360]),
                      "rent_avg": rng.choice([1100, 1300, 1500, 1800, 2200, 2600]),
                      "holding_model": model,
                      "escrow_account": f"ESC-{st}-{i:02d}" + ("-LOCAL" if "IN_STATE" in model else "-PARTNER")})
    return props


def main():
    OUT.mkdir(exist_ok=True)
    props = build_properties()
    deposits, events, ledger, bank = [], [], [], []

    def ev(case, act, when, who, **extra):
        events.append({"case_id": case, "activity": act, "timestamp": when.isoformat(sep=" "), "resource": who, **extra})

    for n in range(1, N_DEPOSITS + 1):
        p = rng.choice(props)
        st, cid = p["state"], f"D{n:05d}"
        rent = p["rent_avg"] + rng.choice([-200, -100, 0, 100, 200])
        amount = rng.choice([500, 750, 1000, 1200, rent, rent * 1.5])
        if rng.random() < 0.03:                         # leasing agent quotes too much
            amount = rent * 2.5
        amount = round(amount, 2)
        start = TODAY - timedelta(days=rng.randint(40, 700))
        t = ts(start - timedelta(days=rng.randint(5, 20)))
        row = {"case_id": cid, "property_id": p["property_id"], "state": st, "monthly_rent": rent, "deposit_amount": amount,
               "holding_model": p["holding_model"], "payment_method": "", "lease_start": start.isoformat(),
               "move_out": "", "forwarding_address": "", "deduction_total": "", "refund_amount": "",
               "refund_due": "", "refund_sent": "", "days_margin": "", "deadline_breached": "", "status": ""}
        ev(cid, "Cash Deposit Offered", t, "system", property_id=p["property_id"], state=st, amount=amount)
        t += timedelta(hours=rng.randint(1, 72))
        ev(cid, "Resident Chose Cash Deposit", t, "resident", property_id=p["property_id"], state=st, amount=amount)
        ok, _ = rules.check_deposit_amount(st, rent, amount)
        if not ok:
            ev(cid, "Blocked: Over State Cap", t + timedelta(seconds=2), "rules_engine", property_id=p["property_id"], state=st, amount=amount)
            cap, _ = rules.max_deposit(st, rent)
            amount = row["deposit_amount"] = cap
            t += timedelta(hours=rng.randint(2, 30))
            ev(cid, "Deposit Amount Corrected", t, "property_manager", property_id=p["property_id"], state=st, amount=amount)
        method = rng.choices(["ACH", "CARD", "CHECK"], [0.7, 0.22, 0.08])[0]
        row["payment_method"] = method
        t += timedelta(hours=rng.randint(1, 48))
        ev(cid, "Payment Initiated", t, "resident", property_id=p["property_id"], state=st, amount=amount)
        if method == "ACH" and rng.random() < 0.06:
            t += timedelta(days=rng.randint(2, 4))
            ev(cid, "Payment Failed (ACH Return R01)", t, "bank", property_id=p["property_id"], state=st, amount=amount)
            t += timedelta(days=rng.randint(1, 5))
            ev(cid, "Payment Retried", t, "resident", property_id=p["property_id"], state=st, amount=amount)
        settle = {"ACH": 3, "CARD": 2, "CHECK": 6}[method]
        t += timedelta(days=settle, hours=rng.randint(0, 20))
        ev(cid, "Funds Received in Escrow", t, "bank", property_id=p["property_id"], state=st, amount=amount)
        ledger.append({"ref": f"{cid}-IN", "case_id": cid, "account": p["escrow_account"], "date": t.date().isoformat(), "type": "DEPOSIT_IN", "amount": amount})
        bank.append({"bank_txn_id": f"B{len(bank)+1:06d}", "account": p["escrow_account"], "date": (t.date() + timedelta(days=rng.choice([0, 0, 1]))).isoformat(), "description": f"DEP {cid}", "amount": amount})
        ev(cid, "Receipt Sent to Resident", t + timedelta(minutes=rng.randint(1, 30)), "system", property_id=p["property_id"], state=st, amount=amount)

        lease_end = start + timedelta(days=365)
        if lease_end > TODAY - timedelta(days=5) or rng.random() < 0.15:
            row["status"] = "HELD"
            deposits.append(row)
            continue
        move_out = lease_end + timedelta(days=rng.randint(-10, 20))
        ev(cid, "Move-Out Notice Received", ts(move_out - timedelta(days=rng.randint(30, 60))), "resident", property_id=p["property_id"], state=st, amount=amount)
        ev(cid, "Resident Moved Out", ts(move_out), "property_manager", property_id=p["property_id"], state=st, amount=amount)
        fwd = None
        if rng.random() < 0.9:
            fwd = move_out + timedelta(days=rng.choice([0, 0, 1, 3, 8]))
            ev(cid, "Forwarding Address Received", ts(fwd), "resident", property_id=p["property_id"], state=st, amount=amount)
        demand = move_out + timedelta(days=2) if rules.rule(st).clock_start == "tenant_demand" else None
        insp = move_out + timedelta(days=rng.randint(1, 4))
        ev(cid, "Move-Out Inspection Completed", ts(insp), "property_manager", property_id=p["property_id"], state=st, amount=amount)
        ded = rng.choices([0, round(amount * rng.uniform(0.1, 0.6), 2), round(amount * rng.uniform(1.0, 1.4), 2)], [0.45, 0.48, 0.07])[0]
        t = ts(insp) + timedelta(hours=rng.randint(1, 6))
        ev(cid, "Deductions Drafted (AI)", t, "ai_model", property_id=p["property_id"], state=st, amount=ded)
        ev(cid, "Rules Check Passed", t + timedelta(seconds=3), "rules_engine", property_id=p["property_id"], state=st, amount=ded)
        t += timedelta(minutes=rng.randint(5, 90))
        ev(cid, "Statement Sent for PM Approval", t, "system", property_id=p["property_id"], state=st, amount=ded)
        skipped = rng.random() < 0.04                    # conformance problem for Celonis to catch
        if not skipped:
            wait = rng.uniform(14, 40) if p["property_id"] == SLOW_PM else rng.expovariate(1 / 1.5)
            t += timedelta(days=wait)
            ev(cid, "PM Approved Statement", t, "property_manager", property_id=p["property_id"], state=st, amount=ded)
        t += timedelta(hours=rng.randint(1, 8))
        ev(cid, "Statement Sent to Resident", t, "system", property_id=p["property_id"], state=st, amount=ded)
        refund = max(0.0, round(amount - ded, 2))
        if refund > 0:
            t += timedelta(hours=rng.randint(1, 30))
            ev(cid, "Refund Initiated", t, "system", property_id=p["property_id"], state=st, amount=refund)
            ledger.append({"ref": f"{cid}-OUT", "case_id": cid, "account": p["escrow_account"], "date": t.date().isoformat(), "type": "REFUND_OUT", "amount": -refund})
            bank.append({"bank_txn_id": f"B{len(bank)+1:06d}", "account": p["escrow_account"], "date": (t.date() + timedelta(days=1)).isoformat(), "description": f"REFUND {cid}", "amount": -refund})
            if rng.random() < 0.05:
                t += timedelta(days=rng.randint(2, 4))
                ev(cid, "Refund Bounced (Closed Account)", t, "bank", property_id=p["property_id"], state=st, amount=refund)
                bank.append({"bank_txn_id": f"B{len(bank)+1:06d}", "account": p["escrow_account"], "date": t.date().isoformat(), "description": f"RETURN REFUND {cid}", "amount": refund})
                ledger.append({"ref": f"{cid}-RET", "case_id": cid, "account": p["escrow_account"], "date": t.date().isoformat(), "type": "REFUND_RETURNED", "amount": refund})
                t += timedelta(days=rng.randint(1, 6))
                ev(cid, "Refund Reissued", t, "system", property_id=p["property_id"], state=st, amount=refund)
                ledger.append({"ref": f"{cid}-OUT2", "case_id": cid, "account": p["escrow_account"], "date": t.date().isoformat(), "type": "REFUND_OUT", "amount": -refund})
                bank.append({"bank_txn_id": f"B{len(bank)+1:06d}", "account": p["escrow_account"], "date": (t.date() + timedelta(days=1)).isoformat(), "description": f"REFUND {cid}", "amount": -refund})
            ev(cid, "Refund Completed", t + timedelta(days=1), "bank", property_id=p["property_id"], state=st, amount=refund)
        if ded > 0:
            ledger.append({"ref": f"{cid}-DED", "case_id": cid, "account": p["escrow_account"], "date": t.date().isoformat(), "type": "DEDUCTION_TO_OWNER", "amount": -min(ded, amount)})
            bank.append({"bank_txn_id": f"B{len(bank)+1:06d}", "account": p["escrow_account"], "date": (t.date() + timedelta(days=1)).isoformat(), "description": f"OWNER XFER {cid}", "amount": -min(ded, amount)})
        if ded > 0 and rng.random() < 0.12:
            t += timedelta(days=rng.randint(2, 10))
            ev(cid, "Dispute Opened", t, "resident", property_id=p["property_id"], state=st, amount=ded)
            t += timedelta(days=rng.randint(3, 20))
            ev(cid, "Dispute Resolved", t, "property_manager", property_id=p["property_id"], state=st, amount=ded)
        t += timedelta(hours=2)
        ev(cid, "Case Closed", t, "system", property_id=p["property_id"], state=st, amount=0)

        due, _ = rules.refund_due_date(st, move_out, fwd, demand, has_deductions=ded > 0)
        sent = datetime.fromisoformat(next(e["timestamp"] for e in reversed(events) if e["case_id"] == cid and e["activity"] == "Statement Sent to Resident")).date()
        row.update(move_out=move_out.isoformat(), forwarding_address=fwd.isoformat() if fwd else "",
                   deduction_total=ded, refund_amount=refund, refund_due=due.isoformat() if due else "",
                   refund_sent=sent.isoformat(), days_margin=(due - sent).days if due else "",
                   deadline_breached=bool(due and sent > due), status="CLOSED",
                   approval_skipped=skipped)
        deposits.append(row)

    # ---- inject bank-side problems for reconciliation to find ----
    ins = [b for b in bank if b["description"].startswith("DEP ")]
    for b in rng.sample(ins, 4):
        bank.remove(b)                                                   # money never arrived
    for b in rng.sample([b for b in bank if b["description"].startswith("DEP ")], 3):
        b["amount"] = round(b["amount"] - rng.choice([25, 50, 100]), 2)  # short / fee taken
    dup = rng.choice([b for b in bank if b["description"].startswith("REFUND ")])
    bank.append({**dup, "bank_txn_id": f"B{len(bank)+1:06d}"})          # duplicate refund paid
    bank.append({"bank_txn_id": f"B{len(bank)+1:06d}", "account": props[0]["escrow_account"], "date": "2026-11-14", "description": "DEP UNKNOWN WIRE", "amount": 850.0})

    # ---- nothing after "today": a lease whose move-out process isn't finished yet is still in progress ----
    late = {d["case_id"] for d in deposits if d["status"] == "CLOSED"
            and any(e["case_id"] == d["case_id"] and e["timestamp"][:10] > TODAY.isoformat() for e in events)}
    for d in deposits:
        if d["case_id"] in late:
            keep_move_out = d["move_out"] if d["move_out"] <= TODAY.isoformat() else ""
            d.update(status="HELD", move_out=keep_move_out, forwarding_address="", deduction_total="", refund_amount="",
                     refund_due="", refund_sent="", days_margin="", deadline_breached="", approval_skipped="")
    events[:] = [e for e in events if not (e["case_id"] in late and e["timestamp"][:10] > TODAY.isoformat())]
    ledger[:] = [l for l in ledger if not (l["case_id"] in late and l["type"] != "DEPOSIT_IN")]        # money still in escrow
    bank[:] = [b for b in bank if not (b["description"].split(" ")[-1] in late and not b["description"].startswith("DEP "))]

    def write(name, rows):
        keys = list(dict.fromkeys(k for r in rows for k in r))
        with open(OUT / name, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(rows)
    events.sort(key=lambda e: (e["case_id"], e["timestamp"]))
    write("properties.csv", props); write("deposits.csv", deposits); write("event_log.csv", events)
    write("ledger.csv", ledger); write("bank_transactions.csv", bank)
    closed = [d for d in deposits if d["status"] == "CLOSED"]
    print(f"{len(props)} properties, {len(deposits)} deposits ({len(closed)} closed), {len(events)} events, "
          f"{len(ledger)} ledger rows, {len(bank)} bank rows; "
          f"breached deadlines: {sum(d['deadline_breached'] is True for d in closed)}; "
          f"approval skipped: {sum(bool(d.get('approval_skipped')) for d in closed)}")


if __name__ == "__main__":
    main()
