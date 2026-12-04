# LeaseLock deposit portal (BUAN 6385 hackathon)

The cash-deposit path to sit alongside LeaseLock's zero-deposit product: move-in deposits, joint move-in/move-out inspections, state-law-checked move-out statements, refunds and owner payouts, plus a LeaseLock operations view.

- `solution/` — the app, rules engine, evals, UiPath bot and n8n flows. Start with [solution/README.md](solution/README.md).
- `research/` — state deposit rules the engine reads, plus research notes.
- `deploy/` — the Vercel bundle, built by `python solution/build_vercel.py`.

All data is fictional sample data. Payments run in test mode (an offline Stripe stand-in) and no real money moves.

Run locally: `cd solution && python3 portal_server.py`, then open http://127.0.0.1:8600
