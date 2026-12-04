# Cash-Deposit Management: Feature Comparison vs. Competitors

*Researched Dec 2, 2026. Compares the feature the UTD team would design for LeaseLock (a "traditional deposit" path: move-in → holding → move-out → communication) with products already on the market. Most competitor info comes from vendor marketing and press releases. Claims aren't independently verified.*

Legend: ✅ = vendor says it does this · ⚠️ = partly / with limits · ❌ = no · ❓ = not stated in public sources

## The field

| Product | Who | Type | Notes |
|---|---|---|---|
| **Roost** | Independent | Cash-deposit automation ("security deposits as a service") | Most feature-rich standalone; resident-facing extras |
| **Rentable** | Built into **Rent Manager** software | Cash-deposit automation inside the property-management software | "No-cost," "all 50 states"; only for Rent Manager customers |
| **DepositCloud** | **ResidentRadius** | Cash-deposit management, integrates with Rent Manager | ⚠️ **LeaseLock announced a partnership with DepositCloud (June 2024)**. The current scope is unknown; see "Ask Sudip" |
| **Deposify** | Bought by **Rhino** (2022); Assurant-branded page | Escrow + zero-deposit combo | Joint escrow accounts that pay interest. Rhino = deposit alternative *and* cash deposit in one platform, the closest match to what LeaseLock wants |
| **Obligo** | Independent; Yardi partner (2024) | Deposit alternative + **Electronic Deposit Refund** | Refunds cash deposits electronically, even ones Obligo didn't collect |
| **ZDeposit** | **Leader Bank** (MA) | Bank-run escrow software | Online deposit accounts, tenant e-signs a W-9; a bank, so it can satisfy the MA in-state bank rule |
| Yardi / RealPage / Entrata / AppFolio | Property-management software suites | Deposit tracking inside the suite; RealPage DepositIQ and Yardi ResidentShield are *surety-bond alternatives* | Rankings say they're shallow on state rules and on deciding which account the money goes to |

## Feature matrix

| Capability | **UTD/LeaseLock proposed** | Roost | Rentable | DepositCloud | Deposify (Rhino) | Obligo | ZDeposit |
|---|---|---|---|---|---|---|---|
| **MOVE-IN** | | | | | | | |
| Zero-deposit offered first, cash deposit as fallback | ✅ (core idea) | ❌ cash only | ❌ cash only | ⚠️ via LeaseLock partnership | ✅ (Rhino bond) | ✅ (Obligo alternative) | ❌ |
| ACH / card / bank-verified collection | ✅ Stripe | ✅ incl. "Certified Express" (replaces money orders) | ✅ ACH | ✅ | ❓ | ✅ | ✅ |
| Installments (split deposit over months) | 💡 opportunity | ❓ | ✅ 3/6/12 months, guaranteed to the owner | ⚠️ "flexible options" | ❓ | n/a | ❌ |
| Roommates pay their own share | 💡 opportunity | ✅ | ❓ | ❓ | ❓ | ❓ | ❓ |
| Deposit-cap check per state | ✅ rules engine | ❓ | ⚠️ "per-state rules automated" | ⚠️ | ❓ | ❓ | ❌ |
| Required disclosures/receipts (MA, NJ, FL…) | ✅ rules engine | ⚠️ "jurisdiction compliance" | ⚠️ | ⚠️ | ⚠️ | ❓ | ⚠️ W-9 only |
| **HOLDING** | | | | | | | |
| Escrow account type chosen per state | ✅ holding tiers | ✅ "banking/escrow" | ✅ "opens the correct escrow account for your state automatically" | ⚠️ "every state and local aspect" (marketing) | ✅ joint escrow | ❌ | ✅ (one MA bank) |
| In-state bank where required (11 jurisdictions) | ✅ owner's escrow as payout destination | ❓ | ❓ (FBO accounts, bank not named) | ❓ | ❓ (originally People's United Bank, CT) | ❌ | ⚠️ MA only |
| Per-tenant sub-accounts / sub-ledger | ✅ | ❓ | ✅ "individual sub-accounts" (NY/NJ/MA) | ❓ | ❓ | ❌ | ✅ |
| Interest calculated + paid by state rules | ✅ | ✅ + "interest rewards" to renters | ✅ posts to the tenant's account | ❓ | ✅ | ❌ | ✅ |
| Float revenue for the platform | ✅ phase 2 | ❓ | ❓ | ❓ | ❓ | ❌ | bank keeps it |
| Deposit advance (emergency loan against the deposit) | — | ✅ | ❌ | ❓ | ❓ | ❌ | ❌ |
| **MOVE-OUT** | | | | | | | |
| State deadline clock (10–60 days, forwarding address/demand rules) | ✅ rules engine | ✅ | ✅ "state-specific deadlines" | ⚠️ | ❓ | ❓ | ❌ |
| Itemized statement / Final Account Statement | ✅ | ✅ mails statements | ✅ deduction statements | ✅ | ❓ | ⚠️ | ❌ |
| Photo/document evidence for deductions (CA, WA, CO) | 💡 add | ❓ | ❓ | ❓ | ❓ | ⚠️ proof-of-damage process | ❌ |
| Partial refunds | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Refund delivery choice | ✅ ACH / instant (RTP) | ✅ ACH, instant to card, check | ✅ ACH | ✅ | ❓ | ✅ electronic | ❓ |
| Refunds split between roommates | 💡 opportunity | ✅ | ❓ | ❓ | ❓ | ❓ | ❓ |
| Unclaimed refunds / turning them over to the state | 💡 add | ✅ unclaimed property tracking | ✅ "escheatment tracking" | ❓ | ❓ | ❓ | ❓ |
| **COMMUNICATION** (Sudip's 4th element) | | | | | | | |
| AI chatbot for "where's my deposit?" | ✅ proposed | ⚠️ refund status tracking | ❓ | ❓ | ❓ | ❓ | ❌ |
| Structured dispute flow | ✅ proposed (not one-click) | ❓ | ❓ | ❓ | ❓ | ✅ residents can defer repayment while disputing | ❌ |
| **PLATFORM** | | | | | | | |
| Property-manager dashboard / rent-roll view | ✅ | ✅ | ✅ (inside Rent Manager) | ✅ | ✅ | ✅ | ⚠️ |
| Integrates with property-management software | ✅ needed (Yardi, RealPage, Entrata) | ✅ "popular PMS" | Rent Manager only | Rent Manager | ❓ | ✅ Yardi | ❓ |
| Extras | — | Rent reporting for credit (Roost Credit) | — | — | — | — | — |
| **Pricing** | ~$7/deposit by ACH (our model) | Not published; "up to 80% lower in-house cost" | "No-cost" for Rent Manager users | Not published | Not published | Not published | Bank account (free/low) |

## What this means for the project

**Where LeaseLock would be behind:** Roost and Rentable already claim most of the "cash deposit" basics: escrow chosen per state, interest, deadlines, itemized statements, and tracking of unclaimed refunds. A plain clone won't stand out.

**Where LeaseLock can win, in priority order:**
1. **One flow for both choices: zero-deposit first, cash deposit as the fallback.** Only Rhino/Deposify and Obligo combine an alternative with cash handling. Neither has LeaseLock's whole-property insurance model or its existing 500K-unit footprint. The pitch to owners: *"Whatever the resident picks, LeaseLock handles it."*
2. **Nudging tenants from cash to zero-deposit.** At move-out, or when the lease renews, offer cash-deposit tenants a switch to zero-deposit and release their cash early. No competitor markets this, and it feeds LeaseLock's main product.
3. **Works with every property-management system.** Rentable and DepositCloud are tied to Rent Manager. LeaseLock's customers run Yardi, RealPage and Entrata.
4. **Compliance proof by the rules engine:** an audit trail for every deposit's state rule. That covers the 2–3x penalties, CA photo evidence, CO's bar on charging for pre-existing conditions, and the 2026 SD deadline. It also answers the NCLC report's criticism with transparency.
5. **Copy the table stakes:** installments (Rentable), roommate splits and instant-to-card refunds (Roost), unclaimed-refund tracking (both), photo evidence (required in CA).

## Ask Sudip
- **DepositCloud:** LeaseLock announced a partnership with ResidentRadius/DepositCloud in June 2024 to "fully remove the burden of deposits." Is it still active? Is this project meant to *replace* it with an in-house feature? That changes what the team builds. (The press release wouldn't load: [LeaseLock + ResidentRadius, June 2024](https://www.financialcontent.com/article/bizwire-2024-6-5-residentradius-and-leaselock-zero-deposit-join-forces-to-eliminate-deposits-for-good).)
- Does LeaseLock want to *hold* the money (like Roost/Rentable FBO accounts) or only *direct* it into owners' accounts?
- Which property-management systems do its owners use most?

## Sources
- Roost: [OMNIA Partners listing](https://www.omniapartners.com/suppliers/roost/real-estate), [interest rewards](https://www.einpresswire.com/article/621988515/roost-pays-interest-rewards-to-renters-on-their-security-deposit-balance), [roommate features](https://www.einpresswire.com/article/616779718/roost-tackles-roommate-money-issues-for-renters-with-first-of-their-kind-deposit-refund-features), [Roost Credit](https://ffnews.com/newsarticle/fintech/roost-adds-roost-credit-rent-reporting-to-cash-security-deposit-automation-platform/), [Tech Nest podcast](https://technest.transistor.fm/episodes/security-deposits-as-a-service-with-chanin-ballance-ceo-of-roost)
- Rentable / Rent Manager: [rentmanager.com/security-deposits](https://www.rentmanager.com/security-deposits/), [SourceForge](https://sourceforge.net/software/product/Rentable/)
- DepositCloud: [G2](https://www.g2.com/products/depositcloud/discuss), [Revyse](https://revyse.com/vendors/deposit-cloud), [LeaseLock partnership (2024)](https://www.financialcontent.com/article/bizwire-2024-6-5-residentradius-and-leaselock-zero-deposit-join-forces-to-eliminate-deposits-for-good)
- Deposify / Rhino: [Assurant Deposify](https://www.assurant.com/partner-with-us/multifamily-housing/deposify), [GlobeSt: Rhino buys Deposify](https://www.globest.com/2022/11/18/rhino-buys-deposify-for-multifamily-end-to-end-deposit-management), [PYMNTS: banking partner](https://www.pymnts.com/?p=348369)
- Obligo: [Electronic refunds](https://help.myobligo.com/en/articles/6415424-how-do-i-refund-renters-who-paid-a-cash-deposit), [PR Newswire launch](https://www.prnewswire.com/news-releases/obligo-launches-solution-for-property-owners--managers-to-return-security-deposits-electronically-301318692), [disputes](https://intercom.help/obligo/en/articles/6415397-does-obligo-require-proof-of-damage-before-approving-charges-how-are-disputes-handled), [Yardi partnership](https://www.yardi.com/news/press-releases/yardi-simplifies-security-deposit-process-for-property-managers-residents/)
- ZDeposit: [Leader Bank](https://www.leaderbank.com/zdeposit-automated-security-deposit-software), [American Banker](https://www.americanbanker.com/news/why-leader-bank-ventured-into-the-landlord-tenant-war-zone)
- Suites: [RealPage DepositIQ](https://depositiq.realpage.com/products.html), [Yardi ResidentShield](https://resources.yardi.com/documents/residentshield-deposit), [Gitnux ranking](https://gitnux.org/best/deposit-management-software/)
- Criticism: [NCLC report, May 2026](https://www.nclc.org/resources/tenant-insecurity-how-security-deposit-alternatives-raise-tenants-costs-and-erode-their-protections/), [NCLC state policy brief, Aug 2026](https://www.nclc.org/wp-content/uploads/2026/08/2026.08_What-States-Can-Do_Security-Deposit-Alternative-Products.pdf)
