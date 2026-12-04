# Payment Providers for LeaseLock's Deposit Cash-Management Platform: Options & Costs

*Researched Dec 2, 2026. Prices are published US list prices from each provider's own pricing page, as of that date, unless marked otherwise. Enterprise or volume pricing would be lower. This builds on [50-state-deposit-regulations.md](50-state-deposit-regulations.md).*

## TL;DR recommendation

**Use Stripe to collect deposits and send refunds, and keep the money in an escrow account that matches each state's rules, rather than in Stripe's own balance.**

1. **Collect: Stripe Payments** (ACH Direct Debit as the default, card as an option). This gives the best tenant checkout, Link, bank verification, and no monthly fee.
2. **Hold: the property owner's own designated escrow account** (a Stripe Connect connected account whose payout bank is the owner's escrow account). The money then sits in the right state, at the right kind of bank, in the owner's name. This handles the in-state-bank states (CT, DC, FL, MA, MD, NJ, NY, NC, NH, OK, WA) and likely keeps LeaseLock out of money-transmitter licensing, because it never holds the funds itself.
3. **Refund: Stripe Global Payouts or a bank API** (ACH $0.50, RTP $2.50) funded from the escrow account, with the amount, deductions and deadline set by the rules engine.
4. **Phase 2:** for states with no holding rules (29 states, including TX), offer an optional **LeaseLock-held FBO account** at a bank-API partner (Increase / Column via Modern Treasury). This lets LeaseLock earn interest on the money it holds (the float). That could pay for most of the processing costs (see §4).

Expected cost: **about $7 per deposit lifecycle (collection + refund) if the tenant pays by ACH**, or **about $31 by card**. There's **no fixed monthly fee on Stripe**. Bank-API partners (Increase, Column, Modern Treasury, Dwolla plans) quote custom monthly minimums.

> Note on Sudip's "$5,000/month" example: Stripe has no monthly platform fee for this. Fixed costs only appear with bank-API/FBO partners (custom quotes) or Stripe enterprise contracts. At the volumes below, the variable costs dominate.

---

## 1. What the product needs from a provider

| Need | Why (from the meeting and the state research) |
|---|---|
| Collect $500–$1,500 deposits by ACH and card | Sudip's mock-up: "bank account, debit card, credit card" |
| Verify bank accounts | Cut ACH returns (a failed deposit = the tenant gets keys without paying) |
| Hold funds **separately, per state, sometimes at an in-state bank, sometimes interest-bearing** | 22 states + DC have holding rules (see state research) |
| A per-tenant sub-ledger + interest accrual | Prove that 100% can be refunded; 14 jurisdictions require interest |
| Fast, cheap refunds with an audit trail | Deadlines as short as 10–14 days; penalties of 2–3x |
| Partial refunds + itemized deductions | The move-out flow from the meeting |
| Licensing coverage | Holding or moving other people's money can trigger state money-transmitter licenses |

---

## 2. Provider comparison (published US prices)

### Collecting the deposit

| Provider | ACH debit | Card | Bank verification | Returns / disputes | Fixed fees |
|---|---|---|---|---|---|
| **Stripe Payments** | **0.8%, capped at $5** | 2.9% + 30¢ (+0.5% manually entered, +1.5% intl) | Financial Connections: **$1.50** per instant verification (micro-deposits free) | Card dispute $15; failed ACH ≈ $4 *(third-party figure; not on Stripe's page)* | None |
| Stripe Instant Bank Payments | 2.6% + 30¢ | n/a | included | n/a | None |
| **Dwolla** (ACH only) | 0.5%, min 5¢, max $5 *(NerdWallet; Dwolla now quotes custom)* | none | uses Plaid / micro-deposits | n/a | Plans reportedly from $250/mo; custom |
| **Increase** (bank API) | ACH origination **$0.50** next-day / **$2.00** same-day | none | needs Plaid or similar | ACH return **$5**; unauthorized return **$15** | Custom monthly fee for platforms |
| **Column** (bank API) | ACH **$0.50** *(from search snippet; page didn't load)* | none | needs Plaid | admin return $2 *(snippet)* | First 10 accounts free; then per account |
| **Plaid** (verification add-on) | Transfer: custom only | n/a | Auth ≈ $1.00–1.25 per connection *(third-party estimate)* | n/a | Custom plans |

### Holding the funds

| Option | How it works | Fits the state rules? | Cost |
|---|---|---|---|
| **Owner's escrow account as the Stripe Connect payout destination** | Each property = a connected account; payouts go to the owner's designated escrow/trust bank account | ✅ Works in **all** states, including the in-state-bank ones. The owner chooses a compliant bank. LeaseLock never holds the money | Stripe Connect: **$0** if "Stripe handles pricing"; or **$2 per active account per month + 0.25% + 25¢ per payout** if LeaseLock sets pricing |
| **Stripe Treasury / Financial Accounts** | An FDIC-eligible account per connected account, held through Stripe's partner banks; Stripe Payments Company is the licensed money transmitter | ⚠️ Fine in the no-rule and regulated-institution states. **Fails in the in-state-bank states** (Stripe's partner banks aren't local) | "No minimums or monthly fees"; per-feature pricing; platforms may share the interest on balances |
| **LeaseLock FBO at a bank-API partner** (Increase, Column; Modern Treasury as the ledger and orchestration layer) | One "for benefit of" account per state or per owner, plus per-tenant virtual accounts | ✅ For no-rule and most regulated-institution states; ⚠️ not for in-state-bank states (Column is federally chartered, which may satisfy NJ's "federally chartered" option) | Increase: first 10 account numbers free, then custom; Column: first 10 free; Modern Treasury: usage-based quote |
| **Surety bond instead of escrow** | LeaseLock or the owner posts a bond | ✅ FL, GA, MI, NH, NC, PA | Bond premium, typically a % of the bonded amount (get an insurer quote) |

### Sending refunds

| Provider | ACH next-day | ACH same-day | RTP / FedNow (instant) | Wire | Other |
|---|---|---|---|---|---|
| **Stripe Global Payouts** | **$0.50** | $1.00 | **$2.50** | $25 | First 50 payouts/month free; +0.05% of payout volume over $1M/month |
| Stripe Connect payouts (to connected accounts) | free (Stripe-priced) / 0.25% + 25¢ (platform-priced) | — | Instant Payouts **1%** | — | Account debits 1.5% |
| **Increase** | **$0.50** | $2.00 | RTP **$2.50**, FedNow **$2.50** | $15 | Check $3 |
| Dwolla | within 0.5%/$5 | plan add-on | plan add-on | — | — |

---

## 3. Cost model

**Assumptions** (change these in a spreadsheet):
- Scale: **100,000 units** with the feature (LeaseLock covers about 500K units today)
- 50% annual turnover → 50,000 move-ins/yr
- **20% choose a traditional deposit** (Sudip: 70–90% take zero-deposit) → **10,000 deposits/yr**
- Average deposit **$1,000** (Sudip: "$750, $1,000, $1,200"); average refund $800
- Payment mix: 70% ACH, 30% card

### Per deposit lifecycle (collect → hold → refund)

| Step | Stripe-only | Stripe collect + Increase payout | Bank API (Increase/Column) + Plaid |
|---|---|---|---|
| Bank verification | $1.50 | $1.50 | ~$1.25 (Plaid, est.) |
| Collect by ACH ($1,000) | $5.00 | $5.00 | $0.50 |
| Refund by ACH | $0.50 | $0.50 | $0.50 |
| **ACH lifecycle total** | **$7.00** | **$7.00** | **~$2.25** |
| Collect by card instead | $29.30 | $29.30 | not supported |
| **Card lifecycle total** | **$31.30** | **$31.30** | — |
| Refund by RTP instead of ACH | +$2.00 | +$2.00 | +$2.00 |

### Annual cost at 10,000 deposits

| | Stripe-only | Bank API + Plaid (ACH only) |
|---|---|---|
| 7,000 ACH deposits | $49,000 | $15,750 |
| 3,000 card deposits | $93,900 | n/a (would need Stripe anyway) |
| ACH returns (≈1.5% × $4–5) | ~$500 | ~$500 |
| Free payout allowance (600/yr) | −$300 | — |
| Fixed / platform fees | $0 | custom minimum (quote) + engineering + compliance |
| **Total** | **≈ $143K/yr (≈ $14.30 per deposit)** | **≈ $16K/yr + minimums** |
| **ACH-only scenario** | **≈ $70K/yr ($7 per deposit)** | |

**What drives the cost:** card payments are **about 65% of the cost while being 30% of the volume**. Ways to cut it:
- Make ACH the default and show the card fee to the tenant. Passing card fees on is limited by state surcharge laws and card-network rules: no surcharging on debit cards, and some states ban credit surcharges.
- Negotiate Stripe custom/IC+ pricing at volume.
- Use Stripe's 0.8% ACH cap: at $1,000 or more, the ACH cost is a flat $5.

---

## 4. Upside: interest on deposits LeaseLock holds (the float)

Deposits sit for about 12 months. With 10,000 deposits at $1,000, **about $10M is held at any time**. At an assumed 3% yield, that's **about $300K/yr** of interest. That would **more than cover the ≈ $143K processing cost**.

The catch is that, by state law:
- **The interest belongs to the tenant** in states that require interest (CT, DC, MA, MN, NJ, ND, OH, PA, …).
- **The landlord keeps it** in MO and IA (first 5 years), and the law is silent in the 29 no-rule states.
- In in-state-bank states, the money can't sit in a LeaseLock FBO at all.
→ The rules engine decides where each deposit can be held and who gets the interest. LeaseLock's share of the interest is a revenue line worth negotiating with owners. Stripe Treasury explicitly offers balance revenue to qualifying platforms.

---

## 5. Recommended architecture

```
Tenant ──(Stripe Checkout: ACH default / card)──► Stripe Payments
                                                   │
                         rules engine: state, cap, holding tier, interest
                                                   │
        ┌──────────────────────────────┬───────────┴───────────────────────┐
  In-state-bank & escrow states   Regulated-institution states        No-rule states (29)
  (CT DC FL MA MD NJ NY NC NH OK WA, (IA KY ME MI MO TN, AK)          (TX, CA, CO, …)
   + DE GA ND PA)                        │                                  │
        │                               │                                  │
  Connect payout → OWNER's in-state  Owner escrow OR LeaseLock FBO    LeaseLock FBO (phase 2)
  escrow/trust acct (or surety bond)  at insured bank, deposits-only   → earns interest on float
        │                               │                                  │
        └────────────── per-tenant ledger (Modern Treasury or in-house) ────┘
                                                   │
Move-out: inspection → itemized statement (FAS) → refund via ACH ($0.50) / RTP ($2.50)
          deadline clock from the rules engine (10–60 days)
```

### Why not put everything in one provider?
- **Stripe-only** can't hold funds in a Massachusetts bank or a Florida banking institution, so it fails roughly 11 jurisdictions on the holding rules.
- **Bank-API-only** has no card acceptance and a weaker checkout, and it means building KYC, ledgers and licensing yourself.
- **Dwolla:** ACH-only, and its pricing has become custom. It's a reasonable ACH alternative, but it doesn't solve holding.

---

## 6. Open questions for Sudip / LeaseLock
1. **Custody model:** does LeaseLock want to *hold* deposits (float revenue, but state money-transmitter licensing or a partner's license) or *orchestrate* them in owners' accounts (simpler, compliant everywhere)? This is the biggest decision.
2. Does LeaseLock already have a Stripe or bank relationship for its $20–30/month product? Re-using it would cut integration cost and might unlock volume pricing.
3. Who pays card fees: the tenant, the owner, or LeaseLock?
4. Do owners expect LeaseLock to post the deposits into their property-management software (Yardi, RealPage, Entrata), and in real time?

## Sources
- Stripe pricing: https://stripe.com/pricing
- Stripe Connect pricing: https://stripe.com/connect/pricing
- Stripe Financial Accounts / Treasury for platforms: https://stripe.com/financial-accounts/platforms ; https://docs.stripe.com/treasury/connect/how-financial-accounts-for-platforms-works
- Increase fees: https://increase.com/fees
- Column pricing: https://column.com/pricing (page didn't render; figures from a search snippet)
- Modern Treasury: https://www.moderntreasury.com/compare/modern-treasury-vs-increase
- Dwolla (third-party): https://www.nerdwallet.com/business/software/learn/dwolla
- Plaid billing: https://plaid.com/docs/account/billing/ ; estimate: https://www.vendr.com/marketplace/plaid
- Stripe failed-ACH fee (third-party): https://www.swipesum.com/insights/guide-to-stripe-fees-rates-for-2025
- Baselane on lacking trust/escrow accounts: https://www.baselane.com/resources/escrow-management-for-property-owners
