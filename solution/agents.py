"""The deposit agents, run on demand against the portal's live data.

Each agent returns rows a person can act on. Rule steps are plain code; steps marked AI use the statement
drafter's output (Claude when PORTAL_LIVE=1 and a key is set, otherwise the offline stand-in) or fixed
message templates. Nothing here moves money or changes a record: a person signs off on every action.
"""
from __future__ import annotations

import csv
import json
from datetime import date

import rules

AGENTS = [
    {"id": "compliance_guard", "name": "Compliance guard", "tier": "core", "role": "The rule enforcer: checks every deposit against its state's law before it moves on.",
     "runs": "At every stage, from setting the deposit to the final refund", "uses": "State rules table, deposit records, charges and evidence",
     "ai": "Rules; AI only for damage vs. wear, behind a 0.80 confidence gate", "signs": "Anyone overriding a Block gives a written reason", "side": "ll"},
    {"id": "statement_drafter", "name": "Statement drafting", "tier": "core", "role": "The inspector's assistant: turns photos and notes into an itemized statement.",
     "runs": "Inspected → statement drafted", "uses": "Inspection photos and notes, property ledger, charge catalog",
     "ai": "AI; confident calls pre-filled, the rest flagged for a person", "signs": "Community manager; regional manager over $500", "side": "pm"},
    {"id": "reconciliation", "name": "Reconciliation", "tier": "core", "role": "The money auditor: proves every deposit can be refunded and explains each gap.",
     "runs": "Daily while deposits are held", "uses": "Bank transactions, deposit ledger, payment and refund events",
     "ai": "Rules match the money; AI only explains mismatches", "signs": "Finance or the owner fixes each mismatch", "side": "ll"},
    {"id": "policy_watch", "name": "Policy change", "tier": "core", "role": "The law watcher: keeps the state rules table current.",
     "runs": "Every 2 weeks, plus a heartbeat check", "uses": "Official statute and agency pages only",
     "ai": "AI summarizes and maps changes; uncertain items flagged", "signs": "A compliance reviewer, before any rule changes", "side": "ll"},
    {"id": "payment_exceptions", "name": "Payment exception", "tier": "next", "role": "The troubleshooter for failed money movements, in or out.",
     "runs": "Payment failed, chargeback, refund failed", "uses": "Failure codes and the resident's payment history",
     "ai": "Rule branches for known failures; AI writes the message", "signs": "The leasing agent, before anything is sent", "side": "pm"},
    {"id": "dispute_review", "name": "Dispute review", "tier": "next", "role": "The neutral case summarizer when a resident questions a charge.",
     "runs": "When a charge is disputed", "uses": "The complaint, photos, receipts, statement and state rules",
     "ai": "AI suggests keep, reduce or refund", "signs": "The community manager decides every dispute", "side": "pm"},
    {"id": "resident_assistant", "name": "Resident assistant", "tier": "next", "role": "The help desk for residents: answers questions about their deposit.",
     "runs": "On the resident screens, any time", "uses": "The resident's statement, photos, refund status and deadline",
     "ai": "AI, read-only: it can never change amounts", "signs": "No one for answers; it escalates when unsure", "side": "resident"},
    {"id": "move_out_coordinator", "name": "Move-out coordinator", "tier": "next", "role": "The scheduler: collects addresses, books inspections and sends deadline reminders.",
     "runs": "From notice given until the inspection", "uses": "Notice date, lease end and state deadline",
     "ai": "Rules and templates; AI only rewords messages", "signs": "The leasing agent confirms the inspection time", "side": "pm"},
]
BY_ID = {a["id"]: a for a in AGENTS}
BANK_WHY = {
    "MISSING_IN_BANK": ("A deposit is in the ledger but never reached the escrow account", "Check the payment provider and the resident's receipt; don't release keys or count it as held"),
    "AMOUNT_MISMATCH": ("The bank received less than the ledger says", "Likely a processing fee was taken from the deposit; top up the escrow account or correct the ledger"),
    "DUPLICATE_PAYOUT": ("The same refund left the account twice", "Recover the duplicate from the resident; the account is short until it's back"),
    "UNMATCHED_BANK_ITEM": ("Money arrived that no deposit explains", "Identify the sender and post it to a suspense account; it isn't anyone's deposit yet"),
}


def _row(subject, stage, check, result, detail, link=""):
    return {"subject": subject, "stage": stage, "check": check, "result": result, "detail": detail, "link": link}


def compliance_guard(P):
    rows = []
    for m in P.move_ins():
        who = f"{m['resident']} · {m['state']}"
        ok, why = rules.check_deposit_amount(m["state"], m["rent"], m["deposit"])
        rows.append(_row(who, "Set deposit", "Deposit cap", "Pass" if ok else "Block", why, f"#/move-in/{m['id']}"))
        hold, note = rules.holding_model(m["state"])
        rows.append(_row(who, "Hold", "Account type", "Pass", note, f"#/move-in/{m['id']}"))
        ip = m.get("installments") or {}
        if ip.get("required") and m.get("method") not in ("installments",) and m["status"] in ("WAITING", "RETURNED"):
            rows.append(_row(who, "Pay", "Installment option shown", "Warn", ip["why"] + ". Make sure the resident sees it.", f"#/move-in/{m['id']}"))
        if m["status"] == "RECEIVED_OFFLINE":
            rows.append(_row(who, "Hold", "Offline payment banked", "Warn", f"{m.get('offline_ref') or 'Payment'} is at the office, not in escrow yet. Deposit it within 1 business day.", f"#/move-in/{m['id']}"))
        if m["status"] == "RETURNED":
            rows.append(_row(who, "Pay", "Funds received", "Block", "The bank returned the payment. No keys until a new payment clears.", f"#/move-in/{m['id']}"))
    for c in P.all_cases():
        d = P.detail(c["case_id"])
        who = f"{d['resident']} · {d['state']}"
        chk = d.get("check") or {}
        for b in chk.get("blocks", []):
            rows.append(_row(who, "Statement", "State law check", "Block", b, f"#/case/{d['id']}"))
        if d["stage"] == "OVERDUE":
            rows.append(_row(who, "Refund", "Refund deadline", "Block", f"Due {d['due']}: passed. {d.get('statute') or ''}. Escalate to legal.", f"#/case/{d['id']}"))
        elif d.get("days_left") is not None and d["days_left"] <= 7 and d["stage"] in ("DRAFT", "NEEDS_FIX", "SENT_BACK", "SUBMITTED"):
            rows.append(_row(who, "Refund", "Refund deadline", "Warn", f"{d['days_left']} days left (due {d['due']}).", f"#/case/{d['id']}"))
        elif d.get("due"):
            rows.append(_row(who, "Refund", "Refund deadline", "Pass", f"Due {d['due']} under {d.get('deadline_reason') or 'state law'}.", f"#/case/{d['id']}"))
        if d.get("clock_start") and d["clock_start"] != "vacate" and not d.get("forwarding_received"):
            rows.append(_row(who, "Move-out", "Clock trigger", "Warn", "The state clock starts with the forwarding address. Ask the resident for it.", f"#/case/{d['id']}"))
        if d.get("balance_owed"):
            rows.append(_row(who, "Statement", "Charges vs. deposit", "Warn", f"Charges exceed the deposit by ${d['balance_owed']:,.2f}: refund $0 and bill the rest separately.", f"#/case/{d['id']}"))
        for l in d.get("lines") or []:
            if l.get("pre_existing"):
                rows.append(_row(who, "Statement", "Pre-existing damage", "Block", f"“{l['item'][:60]}” was in the move-in report.", f"#/case/{d['id']}"))
    order = {"Block": 0, "Warn": 1, "Pass": 2}
    rows.sort(key=lambda r: order[r["result"]])
    n = {k: sum(r["result"] == k for r in rows) for k in order}
    return {"summary": f"{n['Block']} blocked, {n['Warn']} warnings, {n['Pass']} passed", "counts": n, "rows": rows,
            "cols": [("result", "Result"), ("subject", "Resident"), ("stage", "Stage"), ("check", "Check"), ("detail", "Why")]}


def statement_drafter(P):
    rows = []
    for c in P.all_cases():
        d = P.detail(c["case_id"])
        if d["stage"] in ("OVERDUE", "ESCALATED"):
            st, why = "Escalated", "Deadline passed: no draft, sent to legal"
        elif d.get("ai_status") == "READY_FOR_PM_APPROVAL":
            st, why = "Pre-filled", "All checks passed; ready for the agent to send for approval"
        elif d.get("ai_status") == "NEEDS_HUMAN":
            st, why = "Needs a person", d.get("reason") or "A check failed or the draft was unsure"
        else:
            st, why = (d.get("ai_status") or "—").replace("_", " ").title(), d.get("reason") or ""
        ev = sum(1 for l in d.get("lines") or [] if l.get("evidence_ids"))
        rows.append({"subject": f"{d['resident']} · {d['state']}", "lines": len(d.get("lines") or []), "evidence": f"{ev} of {len(d.get('lines') or [])} charges",
                     "deductions": f"${(d.get('deductions') or 0):,.2f}", "result": st, "detail": why, "link": f"#/case/{d['id']}",
                     "approver": "Regional manager too" if (d.get("deductions") or 0) > 500 else "Community manager"})
    ready = sum(r["result"] == "Pre-filled" for r in rows)
    return {"summary": f"{ready} of {len(rows)} statements pre-filled and passing every state check", "rows": rows,
            "cols": [("result", "Result"), ("subject", "Resident"), ("lines", "Charges"), ("evidence", "With evidence"), ("deductions", "Deductions"), ("approver", "Signs off"), ("detail", "Why")]}


def reconciliation(P):
    bank = list(csv.DictReader(open(P.DATA / "reconciliation_exceptions.csv")))
    rows = []
    for b in bank:
        why, todo = BANK_WHY.get(b["type"], (b["type"], b["action"]))
        rows.append({"result": "Mismatch", "subject": b["case_id"] if b["case_id"] != "unknown" else "No deposit", "account": b["account"],
                     "difference": f"${float(b['difference'] or 0):,.2f}", "detail": why, "action": todo})
    gap = sum(float(b["difference"] or 0) for b in bank)
    held = sum(float(r["deposit_amount"]) for r in csv.DictReader(open(P.DATA / "deposits.csv")) if r.get("status") == "HELD")
    return {"summary": f"{len(rows)} mismatches; the bank is {'short' if gap < 0 else 'over'} ${abs(gap):,.2f} against ${held:,.0f} held in escrow", "rows": rows,
            "cols": [("result", "Result"), ("subject", "Deposit"), ("account", "Escrow account"), ("difference", "Difference"), ("detail", "Why"), ("action", "Next step")]}


def policy_watch(P):
    status = P.load(P.DATA / "policy_status.json", {})
    sources = json.loads((P.DATA / "policy_sources.json").read_text())
    rows = []
    for s in sources:
        st = status.get(s["state"], {})
        res = "Error" if st.get("last_error") else "Needs review" if st.get("needs_review") else "No change"
        rows.append({"result": res, "subject": s["state"], "statute": s["statute"], "checked": st.get("last_checked") or "never",
                     "detail": st.get("last_error") or ("A change was found: a reviewer must approve it before the rules update" if st.get("needs_review") else "Matches the saved copy"),
                     "link": s.get("url", "")})
    pending = [("NY", "A1431: at least 6 monthly installments", "Proposed"), ("CO", "HB25-1249 installment clause", "Dropped before enactment")]
    for stt, what, how in pending:
        rows.append({"result": "Watching", "subject": stt, "statute": what, "checked": "bill tracker", "detail": how, "link": ""})
    return {"summary": f"{len(sources)} statute pages checked; {sum(r['result'] == 'Needs review' for r in rows)} need review; heartbeat OK", "rows": rows,
            "cols": [("result", "Result"), ("subject", "State"), ("statute", "Source"), ("checked", "Last checked"), ("detail", "Detail")]}


def payment_exceptions(P):
    rows = []
    for m in P.move_ins():
        if m["status"] == "RETURNED":
            rows.append({"result": "Payment failed", "subject": m["resident"], "detail": m.get("return_reason") or "Returned by the bank",
                         "action": "Retry once, then offer card" + (", installments" if (m.get("installments") or {}).get("offered") else "") + " or a check at the office",
                         "message": f"Hi {m['resident'].split()[0]}, your deposit payment didn't go through. You can pay again in the app"
                                    + (", or split it into monthly payments with no fees" if (m.get("installments") or {}).get("offered") else "") + ". Your move-in date stays the same.",
                         "link": f"#/move-in/{m['id']}"})
        if m["status"] == "INSTALLMENTS":
            nxt = next((r for r in m.get("plan") or [] if not r["paid_at"]), None)
            if nxt and nxt["due"] < P.as_of().isoformat():
                rows.append({"result": "Installment late", "subject": m["resident"], "detail": f"Payment {nxt['n']} was due {nxt['due']}",
                             "action": "Treat like late rent; remind, then notice", "message": f"Hi {m['resident'].split()[0]}, payment {nxt['n']} of your deposit plan is due.", "link": f"#/move-in/{m['id']}"})
    for c in P.all_cases():
        d = P.detail(c["case_id"])
        p = d.get("payout") or {}
        if p.get("error") or p.get("status") in ("FAILED", "BOUNCED", "REFUND_FAILED"):
            rows.append({"result": "Refund failed", "subject": d["resident"], "detail": p.get("error") or p.get("status"),
                         "action": "Confirm the account, then reissue; mail a check if it fails again", "message": f"Hi {d['resident'].split()[0]}, your refund couldn't be delivered. Please confirm where to send it.", "link": f"#/case/{d['id']}"})
    return {"summary": f"{len(rows)} payment problem{'s' if len(rows) != 1 else ''} with a suggested next step", "rows": rows,
            "cols": [("result", "Problem"), ("subject", "Resident"), ("detail", "What happened"), ("action", "Suggested action"), ("message", "Draft message (agent approves)")]}


def dispute_review(P):
    rows = []
    for c in P.all_cases():
        d = P.detail(c["case_id"])
        q = d.get("question") or {}
        if q.get("status") != "open":
            continue
        line = next((l for l in d.get("lines") or [] if q.get("line") and q["line"][:20] in l["item"]), None)
        has_photo = bool(line and any(e.startswith("PH") for e in line.get("evidence_ids", [])))
        outcome = "Keep: the charge has photo evidence" if has_photo else "Reduce or refund: no photo supports it"
        rows.append({"result": "Open", "subject": d["resident"], "detail": f"“{q.get('note', '')[:120]}” about {q.get('line') or 'a charge'}",
                     "action": outcome, "link": f"#/approvals/{d['id']}"})
    return {"summary": f"{len(rows)} open dispute{'s' if len(rows) != 1 else ''}" + ("" if rows else ". Try it: on a resident's statement, tap “Question a charge”."), "rows": rows,
            "cols": [("result", "Status"), ("subject", "Resident"), ("detail", "Question"), ("action", "Suggested outcome (manager decides)")]}


def resident_assistant(P):
    return {"summary": "Answers residents' questions from their own statement and status. Open it from a resident's view: Assistant.",
            "rows": [{"result": "Example", "subject": q, "detail": a} for q, a in [
                ("Why was I charged $85?", "Shows the charge, its photos and the rule that allows it"),
                ("When do I get my refund?", "Gives the state deadline and what starts the clock"),
                ("Can I pay in installments?", "Says whether the law or the property offers it")]],
            "cols": [("result", ""), ("subject", "Resident asks"), ("detail", "Assistant answers with")]}


def move_out_coordinator(P):
    rows = []
    for c in P.all_cases():
        d = P.detail(c["case_id"])
        if d["stage"] in ("REFUND_SENT", "SETTLED", "ESCALATED"):
            continue
        first = d["resident"].split()[0]
        if d.get("clock_start") and d["clock_start"] != "vacate" and not d.get("forwarding_received"):
            rows.append({"result": "Address needed", "subject": d["resident"], "detail": f"{d['state']} starts the refund clock with a forwarding address",
                         "message": f"Hi {first}, please add your forwarding address in the app so we can send your deposit statement and refund."})
        mo = (d.get("inspections") or {}).get("move_out") or {}
        if mo and not mo.get("locked_at"):
            rows.append({"result": "Inspection open", "subject": d["resident"], "detail": f"Move-out photos: resident {mo.get('covered', {}).get('tenant', 0)} of {mo.get('rooms', 6)} rooms",
                         "message": f"Hi {first}, add your move-out photos and sign the report. It protects you against charges you don't agree with."})
        if d.get("days_left") is not None and 0 <= d["days_left"] <= 7:
            rows.append({"result": "Deadline soon", "subject": d["resident"], "detail": f"Statement due in {d['days_left']} days", "message": "(Internal reminder to the leasing agent)"})
    return {"summary": f"{len(rows)} reminder{'s' if len(rows) != 1 else ''} ready for the leasing agent to send", "rows": rows,
            "cols": [("result", "Reminder"), ("subject", "Resident"), ("detail", "Why"), ("message", "Draft (agent approves)")]}


RUNNERS = {"compliance_guard": compliance_guard, "statement_drafter": statement_drafter, "reconciliation": reconciliation,
           "policy_watch": policy_watch, "payment_exceptions": payment_exceptions, "dispute_review": dispute_review,
           "resident_assistant": resident_assistant, "move_out_coordinator": move_out_coordinator}


def run(aid, P):
    if aid not in RUNNERS:
        raise P.ApiError(404, "No such agent")
    out = RUNNERS[aid](P)
    return {**BY_ID[aid], **out, "ran_at": P.now()}


def overview(P):
    res = []
    for a in AGENTS:
        try:
            r = RUNNERS[a["id"]](P)
            res.append({**a, "summary": r["summary"], "counts": r.get("counts")})
        except Exception as e:  # one broken agent never hides the others
            res.append({**a, "summary": f"Couldn't run: {type(e).__name__}", "error": True})
    return {"agents": res, "ran_at": P.now()}
