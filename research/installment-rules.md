# Paying a security deposit in installments: state and city rules

Checked December 6, 2026. Not legal advice. The portal enforces the Washington rule (`INSTALLMENT_LAW` and `installment_plan` in `solution/rules.py`). The city rules below are recorded for reference; none of the sample properties is in those cities, and Philadelphia and Cincinnati still need checking against the ordinance text.

## Where the tenant has a legal right to installments

| Where | Rule | Who it covers | Source |
| --- | --- | --- | --- |
| **Washington (statewide)** | On written request, deposits, nonrefundable fees and last month's rent in **3 equal monthly payments** (leases of 3+ months), otherwise 2. No fees or interest. Schedule in writing, signed by both. Not required if deposit + fees are 25% of the first month's rent or less and no last month's rent is charged. Penalty for refusing: one month's rent plus attorney's fees. | All landlords | [RCW 59.18.610](https://app.leg.wa.gov/RCW/default.aspx?cite=59.18.610) |
| **Seattle, WA** | **6 equal monthly payments** for leases of 6+ months; 4 for 30 days to 6 months; 2 for month-to-month; pet deposits in 3. Landlord can't refuse or charge interest. | All landlords in Seattle | [Seattle SMC 7.24.035, Renting in Seattle](https://www.seattle.gov/rentinginseattle/renters/moving-in/installment-payments) |
| **SeaTac, WA** | 6 equal monthly payments for tenancies of 6+ months, 2 otherwise, when deposit + fees exceed 25% of the first month's rent and last month's rent is required. | All landlords in SeaTac | [SeaTac SMC 4.05.050](https://seatacwa.gov/home/showpublisheddocument/35062/638200121317000000) |
| **Philadelphia, PA** | For deposits above one month's rent, the amount above one month can be paid in **3 equal monthly payments** after move-in. Effective Dec 2, 2025 for new leases and renewals. | Landlords with 3+ units | [Bill 250044-A summary (RentSpree)](https://www.rentspree.com/blog/landlords-and-renters-heres-what-philadelphias-new-security-deposit-law-means-for-you) — confirm against the bill text |
| **Cincinnati, OH** | Landlord must offer an alternative on request and picks one: rental security insurance, a deposit of no more than 50% of monthly rent, or the full deposit in **at least 6 monthly payments**. | Landlords with 25+ units | [Cincinnati Mun. Code ch. 871 (KMK Law summary)](https://www.kmklaw.com/real-estate/navigating-cincinnati-new-security-deposit-legislation) |
| **Connecticut (public housing only)** | Housing authorities must allow installments reasonable for the tenant's income, over **at least 12 months**. Installments count as the security deposit; interest starts once paid in full. Does **not** apply to private landlords. | Certain public housing | [Conn. Gen. Stat. § 47a-22a](https://law.justia.com/codes/connecticut/2022/title-47a/chapter-831/section-47a-22a/), [§ 47a-21](https://www.cga.ct.gov/2021/pub/chap_831.htm) |

## Proposed but not law (watch with the policy tracker)

| Where | Status | Source |
| --- | --- | --- |
| New York | Bills would require offering at least 6 equal monthly payments (2025–26 session, A1431; earlier A440, S180). Not enacted as of this check. | [A1431 (2025)](https://legislation.nysenate.gov/pdf/bills/2025/A1431) |
| Colorado | The introduced HB25-1249 would have required at least 6 monthly payments; the **enacted** law (effective Jan 1, 2026) does not create an installment right. | [HB25-1249 as introduced](https://content.leg.colorado.gov/sites/default/files/documents/2025A/bills/2025a_1249_h_bus_01.pdf), [summary of enacted law](https://www.recordinglaw.com/us-laws/landlord-tenant/colorado-landlord-tenant-laws/) |

## Everywhere else

No statewide right to installments was found. In the demo, properties elsewhere offer the same 3-part plan as a policy.

## Related: fees instead of a deposit (Zero Deposit)

Washington also regulates monthly fees paid instead of a deposit ([RCW 59.18.670](https://app.leg.wa.gov/RCW/default.aspx?cite=59.18.670)): the fee must be strictly optional, the tenant may pay a full deposit instead, the disclosure must compare the total monthly fees with the one-time deposit and mention installments, and a tenant can stop the fee by paying the full deposit. The portal's choice screen follows this pattern everywhere.

## How the portal applies it

- Washington: 3 monthly parts (2 on leases under 3 months), not required when the deposit is 25% of rent or less. Elsewhere: 3 parts as a property policy.
- The first part is due at signing; the rest come with rent. Parts are equal, and the first absorbs rounding. No fees or interest.
- Each part can be paid by bank, card, cash at a store or cheque. Only parts that have cleared count as received. Keys are released once the first part clears.
- A missed installment shows up in the payment exceptions agent.
