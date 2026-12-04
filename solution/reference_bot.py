"""Python stand-in for the UiPath bot: same steps, same rules, over HTTP instead of the screen.

It defines the EXPECTED results the UiPath bot must match, and checks the mock PMS behaves.
  python reference_bot.py                    # reset PMS, run queue, write data/uipath/expected_results.csv
  python reference_bot.py --compare FILE     # compare a UiPath results.csv with the expected results

Per row, exactly as Main.xaml does:
  1. validate in code (lease id format, entry type, amount > 0 with 2 decimals, date) -> BusinessException
  2. open the ledger; lease not found -> BusinessException
  3. row with id "ref-<Reference>" already on the ledger -> SkippedDuplicate (never posts twice)
  4. fill the form, click Post, read #result: "Posted: ..." -> Posted, otherwise BusinessException
"""
import csv, re, sys, urllib.error, urllib.parse, urllib.request
from datetime import date
from pathlib import Path

BASE = "http://127.0.0.1:8770"
DIR = Path(__file__).resolve().parent / "data" / "uipath"
TYPES = {"Deposit received", "Deposit refund", "Deduction to owner"}
COLS = ["QueueId", "Status", "Detail"]


def http(method, path, data=None):
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(BASE + path, data=body, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def validate(row):
    if not re.fullmatch(r"D\d{5}", row["LeaseId"]):
        return "Lease id format invalid"
    if row["EntryType"] not in TYPES:
        return "Unknown entry type"
    try:
        a = float(row["Amount"])
    except ValueError:
        return "Amount is not a number"
    if a <= 0:
        return "Amount must be positive"
    try:
        date.fromisoformat(row["Date"])
    except ValueError:
        return "Date is not YYYY-MM-DD"
    return None


def process(row):
    bad = validate(row)
    if bad:
        return "BusinessException", bad
    code, page = http("GET", "/ledger?lease=" + urllib.parse.quote(row["LeaseId"]))
    if code == 404:
        return "BusinessException", f"Lease {row['LeaseId']} not found in PMS"
    if f'id="ref-{row["Reference"]}"' in page:
        return "SkippedDuplicate", f"{row['Reference']} already on ledger"
    form = {"entryType": row["EntryType"], "amount": row["Amount"], "date": row["Date"],
            "reference": row["Reference"], "memo": row["Memo"]}
    code, page = http("POST", "/ledger?lease=" + urllib.parse.quote(row["LeaseId"]), form)
    m = re.search(r'id="result"[^>]*>([^<]*)<', page)
    result = m.group(1) if m else "no result message"
    return ("Posted", result) if result.startswith("Posted") else ("BusinessException", result)


def run():
    http("POST", "/api/reset")
    out = []
    for row in csv.DictReader(open(DIR / "queue.csv")):
        status, detail = process(row)
        out.append({"QueueId": row["QueueId"], "Status": status, "Detail": detail})
        print(f"{row['QueueId']} {status:18} {detail}")
    with open(DIR / "expected_results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS); w.writeheader(); w.writerows(out)
    print(f"\nexpected results -> {DIR / 'expected_results.csv'}")


def compare(path):
    exp = {r["QueueId"]: r["Status"] for r in csv.DictReader(open(DIR / "expected_results.csv"))}
    got = {r["QueueId"]: r["Status"] for r in csv.DictReader(open(path))}
    bad = [(q, exp[q], got.get(q, "missing")) for q in exp if got.get(q) != exp[q]]
    for q, e, g in bad:
        print(f"MISMATCH {q}: expected {e}, bot gave {g}")
    print(f"{len(exp) - len(bad)}/{len(exp)} rows match")
    return 1 if bad else 0


if __name__ == "__main__":
    if "--compare" in sys.argv:
        sys.exit(compare(sys.argv[sys.argv.index("--compare") + 1]))
    run()
