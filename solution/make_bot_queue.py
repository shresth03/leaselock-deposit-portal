"""Build the UiPath bot's work queue: data/uipath/queue.csv (fixed content, safe to re-run).

Rows the bot must post into the mock PMS ledger:
  - offline cashier's-check deposits (from the mock portfolio)
  - move-out settlements approved in the app (refund to resident, deduction to owner)
  - three deliberately bad rows, to show exception handling
"""
import csv, json
from pathlib import Path
import ai_statement as ai

DATA = Path(__file__).resolve().parent / "data"
OUT = DATA / "uipath" / "queue.csv"
COLS = ["QueueId", "LeaseId", "EntryType", "Amount", "Date", "Reference", "Memo"]


def main():
    rows = []
    ins = {l["case_id"]: l for l in csv.DictReader(open(DATA / "ledger.csv")) if l["type"] == "DEPOSIT_IN"}
    checks = [d for d in csv.DictReader(open(DATA / "deposits.csv")) if d["payment_method"] == "CHECK" and d["case_id"] in ins][:6]
    for i, d in enumerate(checks, 1):
        rows.append({"LeaseId": d["case_id"], "EntryType": "Deposit received", "Amount": f"{float(d['deposit_amount']):.2f}",
                     "Date": ins[d["case_id"]]["date"], "Reference": f"CHK-{d['case_id']}", "Memo": f"Cashier's check #{40210 + i}"})
    for c in json.loads((DATA / "sample_moveouts.json").read_text()):
        r = ai.run_case(c)
        if r["status"] != "READY_FOR_PM_APPROVAL":
            continue
        if r["refund"] > 0:
            rows.append({"LeaseId": c["case_id"], "EntryType": "Deposit refund", "Amount": f"{r['refund']:.2f}", "Date": "2026-12-02",
                         "Reference": f"RF-{c['case_id']}", "Memo": f"Move-out refund - Stripe key refund-{c['case_id']}"})
        kept = min(r["deduction_total"], c["deposit"])
        if kept > 0:
            rows.append({"LeaseId": c["case_id"], "EntryType": "Deduction to owner", "Amount": f"{kept:.2f}", "Date": "2026-12-02",
                         "Reference": f"DED-{c['case_id']}", "Memo": "Move-out deductions per approved statement"})
    # deliberately bad rows
    rows.append({"LeaseId": "D99999", "EntryType": "Deposit received", "Amount": "900.00", "Date": "2026-12-01",
                 "Reference": "CHK-D99999", "Memo": "Lease id typo (does not exist)"})
    rows.append({"LeaseId": checks[0]["case_id"], "EntryType": "Deposit refund", "Amount": "-50.00", "Date": "2026-12-01",
                 "Reference": "RF-NEG-1", "Memo": "Negative amount (bad source data)"})
    rows.append({**rows[0], "Memo": rows[0]["Memo"] + " (same check scanned twice)"})
    for i, r in enumerate(rows, 1):
        r["QueueId"] = f"Q{i:03d}"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS); w.writeheader(); w.writerows(rows)
    print(f"{len(rows)} queue rows -> {OUT}")


if __name__ == "__main__":
    main()
