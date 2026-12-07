# LeaseLock deposit portal (BUAN 6385 hackathon)

The cash-deposit path to sit alongside LeaseLock's zero-deposit product: move-in deposits, joint move-in/move-out inspections, state-law-checked move-out statements, refunds and owner payouts, plus a LeaseLock operations view.

- `solution/` — the app, rules engine, evals, UiPath bot and n8n flows. Start with [solution/README.md](solution/README.md).
- `research/` — state deposit rules the engine reads, plus research notes.
- `deploy/` — the Vercel bundle, built by `python solution/build_vercel.py`.

All data is fictional sample data. Payments run in test mode (an offline Stripe stand-in) and no real money moves.

## Demo mode
Click **▶ Run demo** (top right) for a guided tour from resident to property to LeaseLock. Each step says who owns it, highlights what to look at, and can perform the action for you. Four use cases: two move-ins (Jordan pays by bank in Texas; Hana pays cash at a store, plus a cheque and Washington installments) and two move-outs (Maya disputes a charge in California; Leo's New York deadline passed, so the portal forces a full refund). Every tour starts from fresh sample data.

Deposits can be paid by bank transfer, card, cash at a store (a payment code, PayNearMe/MoneyGram style; simulated, no partner agreement) or cheque at the leasing office, in one payment or in installments where Washington law requires them or the property offers them ([research/installment-rules.md](research/installment-rules.md)). Cash and cheques go straight into the owner's escrow account and count as received only once they clear.

Run locally: `cd solution && python3 portal_server.py`, then open http://127.0.0.1:8600

## Agents and assistant (v3 UI)

- **Layout:** view switcher (Resident / Property management / LeaseLock) in the top ribbon, profile at top right (click it to switch between Alex Morgan, leasing agent, and Priya Shah, community manager), and a collapsible left menu (☰).
- **Overview dashboard:** welcome banner, five tiles you can click to change the chart, a "Needs action now" list, then the move-in and move-out lists, money held and the agents summary.
- **Agents** (`solution/agents.py`, `GET /api/agents` and `/api/agents/<id>`): compliance guard, statement drafting, reconciliation and policy change (core), plus payment exception, dispute review, resident assistant and move-out coordinator (roadmap). They only suggest. A person signs off, and no agent moves money or changes a record.
- **Assistant** (`solution/assistant.py`, `POST /api/chat`): a read-only chatbot that answers from the portal's own data. Staff use it under Assistant; residents use it under "Ask about my deposit".
- **Inspection photos** are strongly recommended but optional. Signing without them takes an explicit choice plus a written reason, and both are saved on the report.
