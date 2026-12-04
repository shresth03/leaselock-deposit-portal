# 50-State Security Deposit Regulations: Research for LeaseLock's Cash Management Platform

*Compiled Dec 2, 2026. Residential leases only. 50 states + DC.*
Data files: `state-deposit-rules.csv` (for spreadsheets) and `state-deposit-rules.json` (to seed the rules engine).

> **Sources and confidence.** The baseline is the Akerman LLP / Thomson Reuters Practical Law *Security Deposit Laws (Residential Lease): State Comparison Chart* (2020). It's attorney-written, but six years old. I updated it with law changes since 2020 that I confirmed against legislature or government sources: CA AB 12 and AB 2801, MD HB 693, CO HB25-1249, CT PA 23-207, WA HB 1074, SD SB 4 (2026), and FL § 83.491. Penalties come from 2026 secondary compilations, which disagree in places. **Rows with `verify_flag = Y` need a statute check before anything is coded.** This is research, not legal advice. LeaseLock's counsel should sign off.

---

## 1. Why this matters for the product

Sudip said deposits "cannot be put in an account which is co-mingled with the rent in many states" and that LeaseLock must "showcase … the capability of refunding 100%" and track interest. The research confirms this and gives it a shape: **every state falls into one of four holding tiers**, and the tier decides how money must move.

| Tier | States | What the platform must do |
|---|---|---|
| **NONE**: no holding rule (29) | AL, AZ, AR, CA, CO, HI, ID, IL*, IN, KS, LA, MN, MS, MT, NE, NV, NM, OH, OR, RI, SC, SD, TX, UT, VT, VA, WV, WI, WY | Can pool with operating funds. Best practice is still a dedicated FBO account, because CA and DE give tenants priority over creditors. *Chicago requires a segregated account. |
| **REGULATED_INSTITUTION**: dedicated account at a regulated bank (6) | IA, KY, ME, MI, MO, TN | Separate account used only for deposits, at an insured or regulated bank. KY, ME and TN also require disclosing the bank and/or account number to the tenant. |
| **TRUST_ACCOUNT**: held in trust (3) | AK, NH, WA | Trust account. NH and WA require an **in-state** institution. Per-tenant ledger required. |
| **SEPARATE_ESCROW**: escrow, often in-state and/or interest-bearing (13) | CT, DE, DC, FL, GA, MD, MA, NJ, NY, NC, ND, OK, PA | Separate escrow, often at an **in-state bank** (CT, DC, FL, MD, MA, NJ, NY, NC, OK). Most of these also require interest, receipts or notices. |

**Design implication:** one national pooled account won't work. The cash management layer needs **at least one escrow/FBO account per state for the in-state-bank states**, plus a per-tenant sub-ledger everywhere, so LeaseLock can prove 100% of every tenant's deposit is refundable on demand.

### States that require an in-state bank
CT, DC, FL, MA, MD, NJ (NJ or federally chartered), NY (6+ units), NC (unless bonded), NH (unless bonded), OK, WA; also Chicago (IL).
→ When comparing payment providers, check whether the provider's partner bank (e.g., Stripe Treasury's partner banks) counts as "in-state." In most cases it won't. LeaseLock may need local bank partners or a **surety-bond route** where the state allows it.

### States that allow a bond instead of holding the cash
FL, GA, MI, NH, NC, PA (bond in place of escrow); NV and VA (surety or insurance in place of the deposit itself); FL § 83.491 (a fee in place of the deposit, with required disclosures, and the tenant can switch to a deposit at any time).
→ This matters strategically: in bond states LeaseLock could post a bond and avoid a separate escrow account in each state. The FL, NV and VA rules also directly govern LeaseLock's *core* zero-deposit product.

---

## 2. Interest: who must pay it

| State | Rule |
|---|---|
| CT | Rate set yearly by the Banking Commissioner; paid on each anniversary and at move-out |
| DC | Passbook rate, paid at move-out |
| FL | Only if held in an interest-bearing account or bonded: 75% of the account rate, or 5% simple |
| IL | Buildings with 25+ units (all units in Chicago) |
| MD | Statutory rate, paid at move-out |
| MA | 5% or the actual bank rate; annual + at move-out |
| MN | 1% simple, at move-out |
| NH | If held ≥ 1 year: the account's rate |
| NJ | Actual account interest; annual + at move-out |
| NM | Only if the deposit is > 1 month's rent on a 1-yr+ lease |
| NY | 6+ units: interest minus a 1%/yr admin fee |
| ND | At move-out (leases ≥ 9 months) |
| OH | 5% on the part over the greater of $50 or 1 month's rent, if the tenancy is ≥ 6 months |
| PA | After year 2: annual, minus a 1% admin fee |

Plus **local ordinances**: San Francisco, Los Angeles, Berkeley, Seattle and others.
→ The rules engine needs an `interest_calculator(state, city, units_in_building, lease_months, deposit, rent)` that accrues per tenant and posts on the anniversary or at move-out.

---

## 3. Move-out: deadlines and itemization (drives the refund workflow)

| Deadline | States |
|---|---|
| **10–14 days** | MT (10 if no deductions), AK (14 with proper notice), AZ (14 *business* days), HI, NE, NY, VT, FL (15 if no claim) |
| **20–21 days** | DE, RI (20); CA, CT, ID, MN, SD (2026), WI (21) |
| **30–31 days** | most states, including TX, CO (30 since 2026), WA (30 since 2023), OR (31) |
| **45 days** | DC, IN, MD, MS, OK, VA; IL refund (itemization due in 30) |
| **60 days** | AL, AR, WV (or 45 after the next tenant moves in) |
| **No fixed deadline** | TN (refund notice; tenant has 60 days to claim) |

**Things that change the clock** (the rules engine must model these, not just a number of days):
- **Forwarding address:** TX (no duty until one is given), CT, WY (15 days after it arrives), IA, MI (tenant must give it within 4 days), RI.
- **Tenant demand required:** AZ, MS, OK (forfeited if no written demand within 6 months), SC.
- **Separate itemization deadline:** IL (30 itemization / 45 refund), FL (30-day certified-mail notice, then 15 days for the tenant to object), SD (45-day accounting on request).
- **Evidence:** CA requires photos for repair and cleaning deductions (AB 2801, 2025); WA requires estimates or invoices; CO bars deductions for pre-existing conditions (2026).
- **Emergency:** NJ (5 days if displaced by fire or flood), MN (5 days if the building is condemned), CO (72 hours for gas hazards).

**Penalties are steep and often automatic:** treble damages in MA (strict liability), TX (bad faith + $100), CO, GA, SC, MD; double in NJ (mandatory), CA, MI, OH, and others. Many states (AZ, DE, FL, IA, MT, NY, OK, PA, SD, UT, WI…) **take away the landlord's right to keep any of the deposit** if the deadline or itemization is missed.
→ This is the strongest selling point for the move-out feature: automated deadline tracking for each state. Missing one deadline can cost the owner 2–3x the deposit.

---

## 4. Move-in: deposit caps (drives the deposit-amount screen)

- **No state cap (23):** CO, FL, GA, ID, IL, IN, KY, LA, MN, MS, MT, OH, OK, OR, SC, TN, TX, UT, VT, WA, WV, WI, WY (NM: none for leases of 1 year or more).
- **1 month:** AL, CA (2 for small landlords), DC, DE (1-yr+ leases), HI, MD (since Oct 2024), MA, NE, NY, ND, RI, SD; KS (unfurnished).
- **1.5 months:** AZ, MI, NJ, KS (furnished), NC (month-to-month).
- **2 months:** AK, AR, CT (1 if tenant is 62+), IA, ME, MO, NC (longer leases), PA (year 1), VA.
- **3 months:** NV.
- Watch for **pet deposits counting toward the cap** (MD) versus separate allowances (AK +1 month, DE +1, KS +½, NE +¼).
→ The deposit screen should validate `deposit ≤ cap(state, rent, furnished, tenant_age, lease_term, pet)`, and block or warn the property manager if the deposit is over the cap.

---

## 5. Disclosure and receipt requirements (needed in the move-in emails)
- **MA:** receipt within 30 days naming the bank, account number and amount. Also a statement of condition.
- **NJ:** within 30 days, notice of the bank name, account type, interest rate and amount.
- **FL:** the lease must say where and how the deposit is held, plus the § 83.49 statutory notice.
- **GA, KY, NC, TN, WA, NY:** tell the tenant where the deposit is held.
- **ME:** bank and account number on request.
- **WA:** a written move-in checklist is required before any deposit can be collected.
- **Many states:** a move-in condition report (needed anyway for the move-out comparison Sudip described).

---

## 6. Suggested rules-engine schema (from the JSON)

```
StateRule {
  state, max_deposit (formula inputs: rent, furnished, lease_term, tenant_age, pet),
  holding_tier: NONE | REGULATED_INSTITUTION | TRUST_ACCOUNT | SEPARATE_ESCROW,
  in_state_bank: bool, bond_alternative: bool,
  interest: { required: bool | conditional, rate_source, payout: annual | end, admin_fee },
  move_out: { days, trigger: termination | possession | forwarding_address | demand,
              itemization_days, evidence_required, certified_mail },
  disclosures: [ ... ], penalty, statute, recent_change, verify_flag,
  local_overrides: [ city rules: Chicago, SF, LA, Seattle, NYC ... ]
}
```

## 7. Still to research (beyond the 50 state statutes)
1. **City and county overrides:** Chicago RLTO, SF/LA/Berkeley interest rates, Seattle, Montgomery County MD, NYC rent stabilization.
2. **Dispute timelines** (Sudip didn't know them): most states don't require a landlord dispute process. Disputes go to small claims (statute of limitations of 2–6 years depending on the state).
3. **Money-transmitter licensing:** whether LeaseLock holding or moving deposits for landlords triggers state money-transmitter or escrow-agent licenses (AK and WA mention "licensed escrow agent"). Big compliance question for the payment-provider recommendation.
4. **Unclaimed property:** what happens when a refund isn't cashed (VA sends it to the state Treasurer after 1 year; others follow general escheat rules).
5. **The 8 rows marked `verify_flag = Y`:** check the current statute text (CO, CT, KY, LA, MD, SD, TN, WV).

### Sources
- Akerman LLP / Practical Law, Security Deposit Laws (Residential Lease) State Comparison Chart (2020): https://www.akerman.com/a/web/65441/Security-Deposit-Laws-Residential-Lease-State-Comparison-Chart.pdf
- CA Civ. Code § 1950.5 (AB 12, AB 2801)
- Maryland HB 693 (2024), Ch. 124: https://mgaleg.maryland.gov/2024RS/Chapters_noln/CH_124_hb0693e.pdf ; Montgomery County DHCA: https://montgomerycountymd.gov/DHCA/housing/landlordtenant/security_deposits.html
- Colorado HB25-1249: https://leg.colorado.gov/bills/hb25-1249 ; Otten Johnson summary: https://ottenjohnson.com/news/changes-to-the-colorado-security-deposit-statute-to-take-effect-january-1-2026/
- Washington RCW 59.18.280 / HB 1074 (2023): https://app.leg.wa.gov/RCW/default.aspx?cite=59.18.280
- Connecticut § 47a-21 / PA 23-207: https://www.cga.ct.gov/current/pub/chap_831.htm ; CT Dept. of Banking: https://portal.ct.gov/dob/rental-security-deposits/rental-security-deposits/rental-security-deposits
- South Dakota SB 4 (2026): https://legiscan.com/SD/text/SB4/2026
- Florida § 83.491: https://www.flsenate.gov/Laws/Statutes/2024/0083.491
- Penalty cross-checks: https://www.depositdeadline.com/security-deposit-laws-by-state , https://www.rentercalc.com/state-laws.html
