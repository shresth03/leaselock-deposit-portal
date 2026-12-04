# UiPath bot: post offline payments and settlements into the PMS

**Status:** `project.json` and `Main.xaml` were written on a Mac, without UiPath Studio. The XML is valid and every selector matches the mock PMS. **It has not been opened or run in Studio.** The mock PMS, the work queue and the expected results *are* tested (by `reference_bot.py`, a Python stand-in running the same steps). If Studio complains, use the fallback in section 5. The whole bot is about 15 activities.

## 1. What the bot does (the RPA story)
Many property-management systems (Yardi, RealPage, Entrata) have no API for posting **offline payments**. Staff re-type cashier's checks and move-out settlements by hand. The bot does that typing:

```
queue.csv ──► for each row:
   1. validate in code  ── bad data ──────────────► BusinessException (no screen action)
   2. open the lease ledger ── lease not found ───► BusinessException + screenshot
   3. reference already on the ledger? ── yes ────► SkippedDuplicate (never posts twice)
   4. select type, type amount/date/reference/memo, click Post
   5. read the result message ── "Posted: …" ─────► Posted
                               └─ anything else ──► BusinessException + screenshot
   any crash in a row ─────────────────────────────► SystemException + screenshot, then next row
results.csv (QueueId, Status, Detail)   screenshots/<QueueId>.png
```

## 2. Setup on Windows (about 10 minutes)
1. Copy the whole `solution` folder to the Windows PC. Keep the folder structure: the bot reads `..\..\data\uipath\queue.csv`.
2. Install Python 3.10+ and start the mock PMS:
   ```
   cd solution
   python mock_pms.py
   ```
   Then open http://127.0.0.1:8770 in Chrome to check it's up.
3. Install the **UiPath extension for Chrome**: Studio → Home → Tools → UiPath Extensions → Chrome.
4. In Studio, choose **Open** and pick `uipath\LeaseLockPmsPoster\project.json`.
5. If Studio says packages are missing, open **Manage Packages** and install the versions it offers for:
   - `UiPath.System.Activities`
   - `UiPath.UIAutomation.Activities`
   - `UiPath.Excel.Activities`

   The version numbers in `project.json` are a best guess.

## 3. Run and check
1. Reset the PMS so the run starts clean:
   ```
   curl -X POST http://127.0.0.1:8770/api/reset
   ```
   Or just restart `mock_pms.py` after deleting `data\mock_pms.json`.
2. In Studio, click **Run** (F5). Chrome opens, and the bot works through 16 rows (about 1–2 minutes).
3. Compare with the expected results:
   ```
   python reference_bot.py --compare data\uipath\results.csv
   ```
   The expected output is `16/16 rows match`.

| Expected | Rows |
|---|---|
| **Posted** | Q001–Q013 (6 cashier's checks and 7 move-out settlement entries) |
| **BusinessException** | Q014 (lease D99999 doesn't exist, with a screenshot) and Q015 (negative amount, caught before touching the screen) |
| **SkippedDuplicate** | Q016 (same check scanned twice) |

4. Run it a **second time** without resetting. Every row that posted is now a SkippedDuplicate, so nothing is posted twice.

## 4. Demo script (60 seconds)
1. Show `queue.csv`: 16 rows, including three bad ones.
2. Press Run. The audience watches the bot fill the form in Chrome.
3. Open lease **D90001** in the PMS: deposit $2,000 → refund $1,820 → deduction $180. The balance is $0.
4. Show `results.csv` and the screenshot for Q014.
5. Run again: every row is skipped as a duplicate. The bot is safe to re-run.

## 5. Fallback: rebuild by hand in Studio (about 20 minutes)
Create a new **Process** (Windows, VB) and add these variables:

| Variable | Type | Default |
|---|---|---|
| `baseUrl` | String | `"http://127.0.0.1:8770"` |
| `queueFile` | String | `"..\..\data\uipath\queue.csv"` |
| `resultsFile` | String | `"..\..\data\uipath\results.csv"` |
| `shotDir` | String | `"..\..\data\uipath\screenshots"` |
| `queue` | DataTable | |
| `validationError` | String | |
| `amount` | Double | |
| `leaseFound` | Boolean | |
| `alreadyPosted` | Boolean | |
| `resultText` | String | |
| `shot` | Image | |

Import namespaces: `System.Globalization`, `System.Text.RegularExpressions`.

1. **Create Folder**: `shotDir`.
2. **Read CSV**: `queueFile` → `queue` (has headers).
3. **Write Text File**: `resultsFile`, text `"QueueId,Status,Detail"`.
4. **Open Browser** (Chrome, `baseUrl`). Inside it, add **For Each Row in Data Table** (`queue`, item `row`), and inside that a **Try Catch**.
   - **Try:**
     1. **Assign** `validationError`:
        ```vb
        If(Not Regex.IsMatch(row("LeaseId").ToString, "^D\d{5}$"), "Lease id format invalid",
         If(Not {"Deposit received","Deposit refund","Deduction to owner"}.Contains(row("EntryType").ToString), "Unknown entry type",
         If(Not Double.TryParse(row("Amount").ToString, NumberStyles.Number, CultureInfo.InvariantCulture, CDbl(0)), "Amount is not a number",
         If(Double.Parse(row("Amount").ToString, CultureInfo.InvariantCulture) <= 0, "Amount must be positive",
         If(Not DateTime.TryParseExact(row("Date").ToString, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, New DateTime()), "Date is not YYYY-MM-DD", "")))))
        ```
     2. **If** `validationError <> ""`, then **Append Line** to `resultsFile`:
        ```vb
        row("QueueId").ToString + ",BusinessException," + validationError
        ```
     3. **Else:**
        1. **Assign** `amount = Double.Parse(row("Amount").ToString, CultureInfo.InvariantCulture)`.
        2. **Navigate To**:
           ```vb
           baseUrl + "/ledger?lease=" + Uri.EscapeDataString(row("LeaseId").ToString)
           ```
        3. **Element Exists** `<webctrl id='leaseTitle' tag='H1' />` (timeout 5000) → `leaseFound`.
        4. If `Not leaseFound`: **Take Screenshot** → `shot`, **Save Image** to `Path.Combine(shotDir, row("QueueId").ToString + ".png")`, and append a `BusinessException` line.
        5. Else, **Element Exists** with this selector expression (timeout 2000) → `alreadyPosted`:
           ```vb
           "<webctrl id='ref-" + row("Reference").ToString + "' tag='TR' />"
           ```
        6. If `alreadyPosted`, append a `SkippedDuplicate` line.
        7. Else, fill and post the form using the selectors in the table below:
           - **Select Item** `entryType` = `row("EntryType")`
           - **Type Into** (empty field first) `amount` = `amount.ToString("0.00", CultureInfo.InvariantCulture)`
           - **Type Into** `date`, `reference` and `memo` from the row
           - **Click** `btnPost`
           - **Get Text** `result` → `resultText` (timeout 10000)
        8. If `resultText.Trim.StartsWith("Posted")`, append a `Posted` line. Otherwise take and save a screenshot, then append a `BusinessException` line.
   - **Catch** `Exception`: screenshot (wrapped in its own Try Catch), then append:
     ```vb
     row("QueueId").ToString + ",SystemException," + exception.Message.Replace(",", ";")
     ```

**Selectors** (stable ids in the mock PMS):

| Element | Selector |
|---|---|
| Lease title | `<webctrl id='leaseTitle' tag='H1' />` |
| Ledger row for a reference | `<webctrl id='ref-REFERENCE' tag='TR' />` |
| Entry type | `<webctrl id='entryType' tag='SELECT' />` |
| Amount, Date, Reference, Memo | `<webctrl id='amount' tag='INPUT' />` (and `date`, `reference`, `memo`) |
| Post button | `<webctrl id='btnPost' tag='BUTTON' />` |
| Result message | `<webctrl id='result' tag='DIV' />` |

## 6. Safety
- **The mock PMS runs on 127.0.0.1 only**, with no logins or passwords, and uses sample data. It refuses requests with a non-local Host header.
- **The PMS validates server-side too:** amounts, dates, references and duplicates. A mistyped or repeated entry is rejected even if the bot misses it.
- **The bot never moves money.** It only records entries that were already paid (Stripe) or received (checks).
- **Re-running is safe:** the duplicate check plus the PMS's unique-reference rule mean nothing posts twice.
- **Files:** `queue.csv` is built by `python make_bot_queue.py`, and `expected_results.csv` by `python reference_bot.py`.
