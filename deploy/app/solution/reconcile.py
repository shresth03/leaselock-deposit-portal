"""Daily reconciliation: LeaseLock ledger vs. escrow bank statement.

Matches on (account, case reference, direction, amount) with a 3-day date window.
Writes data/reconciliation_exceptions.csv and prints a summary. Read-only: it
never moves money, so it is safe to run as often as you like.
"""
import csv, re, sys
from collections import defaultdict
from datetime import date
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
KIND = {"DEP": "DEPOSIT_IN", "REFUND": "REFUND_OUT", "RETURN": "REFUND_RETURNED", "OWNER": "DEDUCTION_TO_OWNER"}


def load(name):
    with open(DATA / name) as f:
        return list(csv.DictReader(f))


def key_of_bank(b):
    m = re.search(r"\b(D\d{5})\b", b["description"])
    return (b["account"], m.group(1) if m else None, KIND.get(b["description"].split()[0]))


def main():
    ledger, bank = load("ledger.csv"), load("bank_transactions.csv")
    pool = defaultdict(list)
    for b in bank:
        pool[key_of_bank(b)].append(b)
    exceptions, matched = [], 0
    for l in ledger:
        cands = pool.get((l["account"], l["case_id"], l["type"]), [])
        amt = float(l["amount"])
        exact = [b for b in cands if abs(float(b["amount"]) - amt) < 0.005
                 and abs((date.fromisoformat(b["date"]) - date.fromisoformat(l["date"])).days) <= 3]
        if exact:
            cands.remove(exact[0]); matched += 1
        elif cands:
            b = cands.pop(0)
            exceptions.append({"type": "AMOUNT_MISMATCH", "case_id": l["case_id"], "account": l["account"],
                               "ledger_amount": amt, "bank_amount": float(b["amount"]), "difference": round(float(b["amount"]) - amt, 2),
                               "bank_txn_id": b["bank_txn_id"], "action": "Investigate short payment / fee; do not refund until resolved"})
        else:
            exceptions.append({"type": "MISSING_IN_BANK", "case_id": l["case_id"], "account": l["account"],
                               "ledger_amount": amt, "bank_amount": "", "difference": -amt, "bank_txn_id": "",
                               "action": "Funds not received: hold receipt, check payment provider" if amt > 0 else "Refund not posted: check payout status"})
    for (acct, case, kind), rest in pool.items():
        for b in rest:
            t = "DUPLICATE_PAYOUT" if kind == "REFUND_OUT" else "UNMATCHED_BANK_ITEM"
            exceptions.append({"type": t, "case_id": case or "", "account": acct, "ledger_amount": "",
                               "bank_amount": float(b["amount"]), "difference": float(b["amount"]), "bank_txn_id": b["bank_txn_id"],
                               "action": "Recover duplicate refund from resident" if t == "DUPLICATE_PAYOUT" else "Identify sender; post to suspense account"})
    with open(DATA / "reconciliation_exceptions.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["type", "case_id", "account", "ledger_amount", "bank_amount", "difference", "bank_txn_id", "action"])
        w.writeheader(); w.writerows(exceptions)
    ledger_bal = round(sum(float(l["amount"]) for l in ledger), 2)
    bank_bal = round(sum(float(b["amount"]) for b in bank), 2)
    print(f"Ledger rows {len(ledger)}, bank rows {len(bank)}, matched {matched}")
    print(f"Ledger balance ${ledger_bal:,.2f} vs bank ${bank_bal:,.2f} -> difference ${bank_bal - ledger_bal:,.2f}")
    by = defaultdict(int)
    for e in exceptions: by[e["type"]] += 1
    print("Exceptions:", dict(by) or "none")
    return 1 if exceptions else 0


if __name__ == "__main__":
    sys.exit(main())
