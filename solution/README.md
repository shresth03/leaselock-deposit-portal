# LeaseLock Cash-Deposit Platform: Hackathon Build

## Which tool does which job

| Part of the solution | Best tool | Why | Alternatives (and why not) | Use it? |
|---|---|---|---|---|
| **Rules engine, mock data, eval harness** (the core) | **Python** (`rules.py`, `generate_mock_data.py`, `eval.py`) | The rubric rewards guards in code, safe re-runs and a runnable eval; Python does all three and every other tool reads its CSVs | Colab is fine for exploring, but keep the source in `.py` files so `python eval.py` runs live | **Must** |
| **Process mining**: bottlenecks, deadline near-misses, skipped approvals | **Celonis** (free Academic Alliance access) | `data/event_log.csv` is already in Celonis format (case, activity, timestamp, resource) | Power BI process maps are weaker; Disco/ProM are less known to judges | **Yes**: strongest "insight" moment |
| **Robotic process automation** (the course is RPA) | **UiPath** (Community edition, free) | **Built:** a bot that posts offline payments and settlements into the property-management system (`uipath/`) | Power Automate Desktop works if the team knows it | **Yes**: confirm the requirement with Prof. Shekhar |
| **Bank reconciliation** | **Python** (`reconcile.py`) | Already done, testable, 0.1 s | **Alteryx**: same job drag-and-drop. Use it only if a teammate knows it; otherwise it duplicates `reconcile.py` | Python; Alteryx optional |
| **Alerts and policy-change tracking** | **n8n** (free self-hosted) | Cron + webhooks: "statement due in 3 days", "refund bounced", "reconciliation exception", weekly check of state statute pages | Zapier (paid limits); UiPath Orchestrator triggers | **Yes**: small |
| **AI layer**: read inspection notes, draft deductions and resident messages | **Claude API** | Output must pass `rules.validate_statement()` before anyone sees it | n/a | **Yes** |
| **Payments** | **Stripe test mode** | Real API with no real money; idempotency keys for safe retries | Plaid/Increase sandboxes | **Yes** |
| **Manager dashboard** | Celonis views, or **Power BI** | Celonis already shows the key charts; Power BI only if you want a separate polished dashboard | Tableau ≈ Power BI | Optional |

**Rule of thumb:** each tool gets one job and reads Python's output files. Don't build the same logic twice (for example, reconciliation in both Alteryx and Python).

## Demo story (5 minutes)
1. **Python generates the data**: 30 properties, 600 deposits, about 6,100 events (`python generate_mock_data.py`).
2. **Rules engine blocks the illegal action live**: a CA deposit of 2.5× rent is blocked and cites the statute; a TX refund clock waits for the forwarding address.
3. **AI drafts a move-out statement → code checks it**: "Can't send: CA requires photos for the cleaning charge."
4. **Reconciliation finds the money problems**: 4 missing deposits, 3 short payments, 1 duplicate refund and 1 unknown wire, adding up to the $5,750 gap between ledger and bank.
5. **Celonis finds the slow step**: property P07's manager sits on approvals for 2–6 weeks; 14 refunds skipped approval.
6. **n8n alert** fires for the next deposit near its deadline. **UiPath bot** enters an offline check in the property-management system.
7. **`python eval.py`**: 70/70 labeled cases pass, run on request.

## Run it
```bash
cd solution
python3 generate_mock_data.py   # rebuilds data/ (fixed seed: identical every run)
python3 reconcile.py            # writes data/reconciliation_exceptions.csv; exit 1 if exceptions
python3 ai_statement.py         # AI step on 5 sample move-outs (offline stand-in, no key needed)
.venv/bin/python ai_statement.py --live   # same, with Claude (needs ANTHROPIC_API_KEY)
python3 eval.py                 # 70 labeled cases (24 rules + 12 AI + 8 payments + 5 alerts + 8 policy + 5 PMS + 8 owner payout); exit 0 = all pass
python3 e2e_check.py            # 55-step end-to-end workflow against the running portal (add URL + passcode for the hosted demo)
python3 rules.py > data/state_rules_structured.csv
```
No installs needed for offline mode (standard-library Python 3.10+). Live Claude / Stripe: use the project venv (`.venv/bin/pip install anthropic stripe streamlit pandas`; already installed) and run `.venv/bin/streamlit run app.py`.

## Files in `data/`
| File | Rows | Feeds |
|---|---|---|
| `event_log.csv` | ~6,100 events | **Celonis** activity table (case_id, activity, timestamp, resource, property_id, state, amount) |
| `deposits.csv` | 600 | **Celonis** case table / Power BI: amount, holding model, refund due, days of margin, breached? |
| `properties.csv` | 30 | Join table: state → holding model → escrow account |
| `ledger.csv` / `bank_transactions.csv` | ~980 each | **Reconciliation** (Python or Alteryx); 9 planted errors |
| `reconciliation_exceptions.csv` | 9 | **n8n** alerts / manager work queue |
| `state_rules_structured.csv` | 51 | Structured rules: cap months, deadline days, clock trigger, holding tier, penalty multiplier |

## Planted problems (so each tool has something to find)
- Property **P07** (California, 21-day deadline): the property manager takes 14–40 days to approve. Expect the deadline breaches and near-misses there.
- About 4% of cases **skip "PM Approved Statement"**, a conformance violation for Celonis.
- About 3% of quotes are **over the state cap** → "Blocked: Over State Cap" → corrected.
- About 6% of ACH payments **fail (R01)** and are retried; about 5% of refunds **bounce** and are reissued; about 12% of cases with deductions are **disputed**.
- Bank side: 4 missing deposits, 3 short amounts, 1 duplicate refund, 1 unknown wire.

## AI step (`ai_statement.py`)
```
[code] pre-check   state known, deposit legal, deadline not already passed (else ESCALATE_LEGAL, no AI call)
[AI]   draft       Claude (claude-opus-5-5, JSON schema output) proposes deduction lines + resident message
[code] verify      evidence ids exist · amount <= invoice · no pre-existing damage · rent needs ledger ·
                   no numbers in the message · state rules (photos CA, invoices WA, pre-existing CO, deadline)
[AI]   one retry   with the exact failures as feedback
[code] final       READY_FOR_PM_APPROVAL | NEEDS_HUMAN | ESCALATE_LEGAL; code computes totals, refund, due date
```
- Results go to `data/statements/<case>.json`. Live drafts are cached in `data/ai_cache/` by input hash, so a re-run never pays twice.
- API failures, refusals, cut-off output or invalid JSON → `NEEDS_HUMAN` with the reason. Never silent.
- Safety declines fall back to another model automatically (`fallbacks: "default"`).
- The offline stand-in is deliberately naive, so the guards have something to catch in the demo.

## Manager approval screen (`app.py`)
```bash
streamlit run app.py        # opens http://localhost:8501
```
- **Queue** sorted by urgency: 🔴 deadline passed · 🟠 needs a person · 🔵 ready · ✅ approved · ⚖️ with legal, with days left or overdue.
- **Header:** state, deposit, move-out date, statement due date, and the penalty if it's late.
- **"How this draft was checked":** each AI attempt and what the code blocked.
- **Editable deductions table** and resident message. Every edit re-runs the same checks; **Approve is disabled while anything fails**.
- Code computes the deductions, refund and balance to bill. Each warning is shown, e.g. "no invoice: AI estimate".
- **Attach a photo → redraft** (e.g. the California oven line comes back once a photo exists). **Record the forwarding address** (the Texas clock starts).
- **Approve** writes `data/approvals.json` keyed `refund-<case>`. It re-reads the file first, so a second click or a second tab never queues a second refund.
- **Every action** is appended to `data/audit_log.csv` (case, activity, timestamp, who). This is the same format as the Celonis event log.
- Deadline-passed cases show the dollar exposure and offer only **Send to legal review**.
- The sidebar's **Reset demo** clears approvals, uploads and the log.

## Refund step (`payouts.py`)
```bash
python3 payouts.py                                   # pay every approved, unpaid refund (offline stand-in)
STRIPE_SECRET_KEY=sk_test_... .venv/bin/python payouts.py   # real Stripe TEST mode
python3 payouts.py status                            # poll pending refunds (bank refunds settle later)
```
Also available as **Send refund now** on an approved case in the app.
- A **refund on the original deposit charge** (`refunds.create(payment_intent=..., amount=...)`), so the money returns the way it came. The demo first simulates that charge with Stripe's test card `pm_card_visa`.
- The idempotency key `refund-<case>` is sent on every attempt, and the SDK retries network errors (`max_network_retries=3`). A crash, re-run or double click can't pay twice, even if our own record is lost.
- **Guards in code:**
  - test keys only (`sk_live_` is refused)
  - manager approval required
  - deposit − deductions must equal the refund
  - the refund must be ≤ the deposit
  - a different amount can't replace a refund already sent
  - $0 refunds make no Stripe call; they are logged "bill the balance"
- Results go to `data/payouts.json`. Events (Refund Initiated / Completed / Bounced / No Refund Due) go to `data/audit_log.csv`.
- **Not built yet:** sending the deduction share to the owner (Stripe Connect transfer), and Stripe webhooks instead of polling.

## Alerts flow (`alerts.py`, `alerts_server.py`, `n8n/deposit-alerts.json`)
```bash
python3 alerts.py              # preview today's alerts as JSON (marks nothing)
python3 alerts_server.py       # local service for n8n on 127.0.0.1:8765
```
Then in n8n, use **Import from file** → `n8n/deposit-alerts.json`, and click **Run now**.

**What gets flagged:**
- 🔴 statement overdue (with $ exposure)
- 🟠 due within 3 days
- 🟠 AI draft needs a person
- 🔴 refund failed
- 🟡 refund pending over 5 days
- 🔴 missing deposit or duplicate refund in the bank
- 🟠 short amount or unknown bank item
- ℹ️ refund clock not started

**How the workflow runs:**
- Daily 8 AM, or **Run now** → POST `/alerts/run` (retries 3×) → one formatted message → webhook.
- Critical alerts repeat every run until fixed; others are sent once.
- If the service is down, a 🚨 "alerts could not run" message is sent instead of nothing.

**Safety:**
- The service listens on **127.0.0.1 only**. It refuses browser requests (any `Origin` header) and non-loopback `Host` headers (DNS rebinding), and caps request size.
- **Alerts never move money.** They read data and record which alerts were sent (`data/alert_state.json`); `GET /alerts` marks nothing.
- The default destination is a **local demo inbox** (`GET http://127.0.0.1:8765/demo-inbox`). Nothing leaves the machine until you paste a Slack incoming-webhook URL into **Alert settings**.
- Messages carry case ids, amounts and actions only, with no resident names or contact details.
- The workflow imports **inactive**. Detection logic lives in Python and is covered by `eval.py`.

## Weekly policy-change check (`policy_watch.py`, `n8n/policy-watch.json`)
```bash
python3 policy_watch.py               # check law pages (first run saves a baseline)
python3 policy_watch.py reviewed AZ   # clear a flagged change after reviewing it
```
In n8n, import `n8n/policy-watch.json`. It runs every Monday at 7 AM via `POST /policy/run` on `alerts_server.py`.

**How it works:**
1. It fetches each **auto** source in `data/policy_sources.json` and keeps only the legal sentences (deposit / landlord / tenant / days).
2. It compares them with last week's snapshot (`data/policy_snapshots/`).
3. On a change, it saves a sentence-level diff to `data/policy_changes/<date>-<STATE>.diff`.
4. It flags the state; the daily alerts show 🟠 until someone runs `reviewed`.

**Coverage today:**
- **Automatic (4):** FL, WA, MA, AZ.
- **Manual (6), with the reason in the sources file:**
  - CA, NY, GA: the sites block automated requests. This isn't worked around.
  - TX: the text loads by JavaScript.
  - IL: the server's certificate chain is incomplete, and checks aren't disabled.
  - CO: the official text is a yearly whole-title PDF.

To add a state, add one line to the sources file.

**Safety:**
- Fetches go only to the allowlisted https URLs, with certificate checks on.
- Redirects to another site aren't followed.
- Each page is capped at 2 MB, with a 20 s timeout and 1 request per second.
- The user-agent is generic.
- **It never edits `rules.py` or the research data**; a person decides.
- Year menus and page layout changes are ignored, so they don't cause false alarms.
- **Known quirk:** Florida's page header names the edition year, so each new annual edition flags Florida once for review.

## Deposit portal (the main UI): `portal_server.py` + `portal/index.html`
Styled after the team's portal mocks. Three views, switched from the top bar: **Resident**, **Property management** and **LeaseLock** (operations across every property: money held, on-time rate, alerts, law watch, per-state rules, property issues, bank reconciliation). **Resident journey:** every resident screen shows the same five steps: choose zero deposit or a deposit → pay → move-in inspection → move-out inspection → statement and refund. The move-in inspection is step 3 of move-in and opens only once the deposit is received (a bank transfer must clear) or zero deposit is active; the server refuses uploads before then. **Payments:** one page (Property management → Payments) for all money: move-in deposits coming in (card, bank transfer clearing, returned), zero-deposit fees, refunds to residents, and deductions paid to owners after the dispute window, with the send and pay buttons right on each row. **Inspections:** at move-in and move-out, the property manager and the resident each photograph or video every room (2 photos or 1 video per room). Each side signs; once both sign, the report locks. Files are checked by their bytes, stored under random names, timestamped and SHA-256 fingerprinted, and location data is removed from JPEG and PNG photos (HEIC, WebP and video are stored as uploaded). At move-out, the manager records findings next to the move-in photos: damage visible at move-in can't be charged. Chargeable findings become lines on the move-out statement. If the resident disputes one, the manager upholds or waives it, and the statement can't be submitted until every dispute is decided. A statement can only be submitted once the move-out inspection is signed by both sides; after submission, findings and responses are closed. Property management side: **Dashboard** (deadlines, bank items), **Move-outs** (the leasing agent finishes the AI-drafted statement: ledger charges, inspection charges with evidence, live summary and checks), **Approvals** (the community manager approves and sends the refund, or sends it back with a note; then follows the money to the owner payout). Resident side: **move-in** (choose zero deposit or a deposit, pay by bank transfer or test card, receipt with clearing and keys status) and a phone view of the move-out statement with **Question a charge**, which holds the owner payout until the community manager answers it (one open question at a time; history kept). Move-in payments are test-only: card payments use Stripe test mode or the offline stand-in, bank transfers are simulated (clear in 3 business days), and the portal never collects real bank or card numbers. Deposits are checked against the state's legal cap before payment.

```bash
python3 portal_server.py            # http://127.0.0.1:8600 ; switch roles from the avatar menu (top right)
```
Enforced server-side: every edit re-checked against the state's rules; failing statements can't be submitted or approved; only the community manager approves, and not their own submission; approving twice never sends two refunds; local-only (127.0.0.1, same-origin POSTs with a custom header). The older Streamlit screen (`app.py`) still works but is superseded.

## Background agents (`agent_runner.py`)
The four core agents run on their own schedule, without anyone pressing a button. Each run is logged in `data/agent_runs.json` and shown on the Agents page (status, last run, next run, run log).

| Agent | Every | What a run does |
|---|---|---|
| Compliance guard | 15 min (and inline at every step) | Sweeps every deposit and statement against its state's law |
| Statement drafting | 15 min | Drafts any move-out statement without a draft; the guard re-checks it |
| Reconciliation | 24 h | Re-runs `reconcile.py` (ledger vs. escrow bank) and explains each gap |
| Policy watch | 14 days | Runs `policy_watch.py` against the official statute pages and flags changes |

Local: `portal_server.py` starts the runner thread (`--no-agents` turns it off). Hosted on Vercel: a daily cron calls `/api/agents/tick` (only with the project's `CRON_SECRET` env var as a Bearer token; without it the call is refused), and page loads catch up the three fast agents when overdue. By hand: `python3 agent_runner.py [--all]`. No run moves money or changes a deposit record.

## UiPath bot (`uipath/`, `mock_pms.py`)
The bot posts offline cashier's-check deposits and approved move-out settlements into a **mock property-management system** (a local web page standing in for Yardi/RealPage, which often lack an API for this). It types into the form, never posts twice, and records an exception plus a screenshot for bad rows. See `uipath/README.md` for Windows setup, a demo script and a hand-build fallback.

```bash
python3 mock_pms.py                 # mock PMS on http://127.0.0.1:8770
python3 make_bot_queue.py           # data/uipath/queue.csv (16 rows, 3 deliberately bad)
python3 reference_bot.py            # Python stand-in: same steps over HTTP -> expected_results.csv
python3 reference_bot.py --compare data/uipath/results.csv   # check the UiPath run: expect 16/16
```

**Status:** the UiPath files (`uipath/LeaseLockPmsPoster/project.json`, `Main.xaml`) were written without Studio and are **not yet opened or run in UiPath**. The page, queue and expected results are tested.

## Owner payout of deductions (`owner_payouts.py`)
After a move-out, the deposit splits two ways: the refund to the resident, and the approved deductions to the property owner. The owner is paid by a **Stripe Connect transfer** to their connected account (`data/owner_accounts.json`), tied to the original deposit charge.

Guards, all in code:
- Statement approved, and refund + owner payout = deposit, to the cent.
- **Resident first:** the owner is not paid until the resident refund is sent (or none is due).
- **Dispute window:** 14 days after approval, and no payout while a resident dispute is open.
- Owner and connected account on file; Stripe test keys only.
- Idempotency key `owner-payout-<case>`: re-runs and retries never pay twice. The provider also refuses refunds + transfers above the deposit charge.

```bash
python3 owner_payouts.py                      # pay every eligible case (shows why others wait)
python3 owner_payouts.py --as-of 2026-12-20   # demo: jump past the dispute window
python3 owner_payouts.py dispute D90003       # hold a payout; `resolve D90003` releases it
```

For Stripe test mode, create test connected accounts in the Stripe dashboard and put their `acct_` ids in `data/owner_accounts.json`. **Not yet run against live Stripe test mode** (no key set); the offline stand-in enforces the same rules.

## Next to build
- Add more states to `data/policy_sources.json` as reliable official pages are found.
- Stripe webhooks (refund/transfer status updates without polling).

## Rules the portal enforces (after the QA review)

- **One clock.** The demo runs on a fixed date (the sample data's "today", Dec 3, 2026). Every deadline, clearing date and dispute window uses it, and the demo-date control moves all of them together.
- **Money moves only on finished evidence.** Submit and approve need the move-out inspection signed by both sides and every disputed finding decided. The leasing agent submits; the community manager approves (never the same person).
- **Late statements.** After the deadline no deductions can be taken: the agent sends a full-refund statement and the manager approves it. "Also tell legal" records the escalation without blocking the refund.
- **Statement checks.** Every charge needs evidence. One invoice can't be charged more than its total across lines. The resident message can't contain amounts.
- **Washington.** The move-in checklist must be signed before a deposit is collected (RCW 59.18.260), so the inspection opens first there.
- **Connecticut.** The deadline is the later of 21 days after move-out or 15 days after the forwarding address.

Known simplifications (not modelled): cap exceptions (CT tenants 62+, CA small landlords, MD), the PA cap dropping to one month after year one, MI's 4-day forwarding-address condition, KY's 60-day extension when deductions are disputed, and penalties written as "up to" are shown as the maximum. On Vercel, demo state lives in one server instance's temporary storage, so it resets when Vercel starts a new instance.


## Payment options

| Method | How it works in the portal | Where the money goes |
|---|---|---|
| Bank transfer | Test account; clears in 1–3 business days | Owner's escrow account |
| Card | Test card through the payment gateway (test mode) | Owner's escrow account |
| Cash at a store | Resident gets a payment code and pays at a participating store. A retail cash network confirms the payment and settles it the next business day. This follows the PayNearMe and MoneyGram bill-pay model. **Simulated: no partner agreement exists.** | Owner's escrow account; no cash is handled at the office |
| Cheque | Resident hands it in at the leasing office; staff click **Record cheque**, which models a same-day remote deposit; it clears in 2 business days | Owner's escrow account |

**Installments.** Every deposit can be split into 3 monthly payments: the first at signing, the rest with rent, with no fee or interest. Keys unlock after the first payment clears.

- **Washington:** this is a legal right under RCW 59.18.610, checked against the statute text. The portal labels it as required. It isn't required when the deposit is 25% of rent or less.
- **Other states:** the plan is offered as property policy.
- **Not confirmed:** reports of local installment rules in Philadelphia and Cincinnati could not be checked against the code text, so they are not enforced.
- **Confirmed absent:** Delaware (25 Del. C. § 5514) and New York (GOL § 7-108) have no installment right.

## Guided demo (▶ Demo)

The **▶ Demo** button runs four scripted use cases. Each one resets the demo data first. On every step, the panel shows who owns the step (Resident, Property management, Payment network or LeaseLock), and the main button performs the step.

1. **Move-in 1:** Jordan (TX) pays by bank, the transfer clears, and both sides do the move-in inspection.
2. **Move-in 2:** Hana (CA) pays cash at a store, Nia's cheque is recorded, and Tomás (WA) pays in installments.
3. **Move-out 1:** Maya (CA) does her move-out photos, then:
   - the manager records a finding, Maya disputes it, and the manager upholds it;
   - the leasing agent submits the statement and the community manager approves it, which sends the refund;
   - the owner is paid after the dispute window.
4. **Move-out 2:** Leo's (NY) deadline has passed, so deductions are blocked; the full refund is approved and sent.

On each step the part of the screen the audience should look at is scrolled into view and outlined in yellow (table rows get a yellow band). The panel's picker screen also has a "Who owns each step" table for the presentation.

The sample residents start at different steps:

- invited and undecided
- zero deposit
- paid by card
- bank payment returned
- bank transfer clearing
- paying in installments
- cheque expected

## Hosted: shared demo state (kvsync.py)

Vercel can run the portal on several server instances at once, and each one has its own temporary disk. Without a shared store, a demo session can lose its changes partway through.

`kvsync.py` keeps the demo state in one Upstash Redis store:

- **What's shared:** the state files, the demo date and uploaded photos.
- **When it syncs:** each request pulls the latest version before running. It pushes its changes before the response is sent, so the next request sees them on any instance.
- **Writes:** a request that writes holds a short lock in the store, so two instances never write at once.
- **When it's on:** only when `KV_REST_API_URL` and `KV_REST_API_TOKEN` are set. Vercel's Upstash integration sets both; `UPSTASH_REDIS_REST_URL` / `UPSTASH_REDIS_REST_TOKEN` also work. Locally neither is set, so nothing changes.
- **How it was tested:** two instances behind a proxy that sends every request to the other instance. The end-to-end check passed 55/55 in three runs, the regression checks passed 35/35, and all four demo use cases ran clean.

### Demo copies: several people at once

Each browser works on its own copy of the sample data, so two people can run ▶ Demo at the same time without resetting each other.

- **How:** the page stores a random copy ID in a `copy` cookie, and the store keeps each copy under its own keys (`ll:<copy>:…`). An instance loads the right copy's files before each request. A new copy starts from the seed data.
- **Sharing:** the profile menu shows the copy ID and has **Copy link to share this copy** (`/?copy=<id>`). Anyone who opens that link sees and changes the same copy, for example to watch a teammate's demo. **Start a fresh copy** gives a new one.
- **Scripts:** clients without the cookie, such as `e2e_check.py`, share the `main` copy.
- **Clean-up:** a copy nobody uses for 2 days expires from the store.
- **Tested:** the end-to-end check passed 55/55 on `main` while another copy kept resetting and paying. Two headless browsers ran all four use cases at the same time, each in its own copy, with no errors.
