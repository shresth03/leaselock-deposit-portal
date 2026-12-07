"""Deposit assistant: answers questions from the portal's own data.

Offline it matches the question to a known intent and builds the answer from live records, so every number it
gives can be traced. It is read-only: it never changes an amount, a status or a record, and it says so when it
doesn't know. (With PORTAL_LIVE=1 the same intents would be phrased by Claude; the data and limits stay the same.)
"""
from __future__ import annotations

import re

import rules


def _money(x):
    return f"${x:,.0f}" if float(x).is_integer() else f"${x:,.2f}"


def _state_in(q, P):
    for code, name in P.STATE_NAME.items():
        if re.search(rf"\b{re.escape(name.lower())}\b", q) or re.search(rf"\b{code.lower()}\b", q.replace("ca ", "ca ").lower()):
            if code.lower() in ("in", "or", "me", "ok", "hi", "de", "pa", "co", "al") and not re.search(rf"\b{re.escape(name.lower())}\b", q):
                continue  # 'in', 'or', 'me'… are common words: need the full state name
            return code
    return None


def _resident_ctx(P, rid):
    if not rid:
        return None
    if rid.startswith("D"):
        try:
            return ("case", P.detail(rid))
        except Exception:
            return None
    m = next((x for x in P.move_ins() if x["id"] == rid), None)
    return ("move_in", m) if m else None


SUGGEST_PM = ["Which deposits are unpaid?", "What's due this week?", "How much are we holding by state?",
              "Any bank mismatches?", "What are the rules in Washington?", "Who can pay in installments?"]
SUGGEST_RES = ["What am I being charged for?", "When will I get my refund?", "Can I pay in installments?", "How do I pay by check or cash?"]


def answer(P, body):
    q = str(body.get("q", "")).strip()
    ql = q.lower()
    view = body.get("view") or "pm"
    ctx = _resident_ctx(P, body.get("resident"))
    if not q:
        return {"text": "Ask me about deposits, deadlines, state rules or money held.", "followups": SUGGEST_RES if view == "resident" else SUGGEST_PM}

    if view == "resident":
        return _resident(P, ql, ctx)

    has = lambda *w: any(x in ql for x in w)
    st = _state_in(ql, P)

    if has("unpaid", "not paid", "haven't paid", "owe", "waiting on", "outstanding"):
        ms = [m for m in P.move_ins() if (m["status"] in ("WAITING", "RETURNED", "AWAITING_CASH", "AWAITING_CHECK", "CLEARING") or (m.get("plan") and m["received"] < m["deposit"])) and m.get("choice") != "zero"]
        lab = {"WAITING": "Not paid yet", "RETURNED": "Payment returned", "AWAITING_CASH": "Paying cash at a store", "AWAITING_CHECK": "Cheque expected", "CLEARING": "Clearing", "PAID": "On installments"}
        rows = [[m["resident"], m["property"], _money(m["deposit"]), lab[m["status"]], m["move_in"]] for m in ms]
        return {"text": f"{len(ms)} move-in deposits aren't fully in escrow yet." + (" One payment was returned by the bank: start there." if any(m['status'] == 'RETURNED' for m in ms) else ""),
                "table": {"cols": ["Resident", "Property", "Deposit", "Status", "Move-in"], "rows": rows},
                "followups": ["Who can pay in installments?", "What's due this week?"]}

    if has("due", "deadline", "this week", "overdue", "late", "legal"):
        cs = [P.summary(c) for c in P.all_cases()]
        cs = [c for c in cs if c["stage"] not in ("SETTLED", "REFUND_SENT", "ESCALATED")]
        cs.sort(key=lambda c: c["days_left"] if c["days_left"] is not None else 999)
        rows = [[c["resident"], c["state"], c["due"] or "—", "Overdue" if c["stage"] == "OVERDUE" else f"{c['days_left']} days" if c["days_left"] is not None else "Clock not started", c["stage"].replace("_", " ").title()] for c in cs]
        od = [c for c in cs if c["stage"] == "OVERDUE"]
        lead = f"{len(od)} statement{'s are' if len(od) != 1 else ' is'} past the state deadline: the full deposit goes back. " if od else ""
        return {"text": lead + f"{len(cs)} move-out statements are open, soonest first.",
                "table": {"cols": ["Resident", "State", "Due", "Time left", "Stage"], "rows": rows},
                "followups": ["What needs my approval?", "What are the rules in New York?"]}

    if has("approv", "sign off", "signoff"):
        cs = [P.summary(c) for c in P.all_cases() if P.summary(c)["stage"] == "SUBMITTED"]
        return {"text": f"{len(cs)} statement{'s are' if len(cs) != 1 else ' is'} waiting for the community manager." if cs else "Nothing is waiting for approval right now.",
                "table": {"cols": ["Resident", "State", "Due"], "rows": [[c["resident"], c["state"], c["due"]] for c in cs]} if cs else None,
                "followups": ["What's due this week?"]}

    if has("held", "holding", "escrow", "how much money", "balance"):
        d = P.dashboard()
        rows = [[h["name"], _money(h["held"])] for h in d["held_by_state"]]
        return {"text": f"{_money(d['held'])} is held in owner-named escrow accounts across {len(rows)} states. Each state's money stays in an account that meets that state's rule.",
                "table": {"cols": ["State", "Held"], "rows": rows}, "followups": ["Any bank mismatches?", "Which states need an in-state bank?"]}

    if has("in-state bank", "in state bank", "separate account", "which states"):
        ins = sorted(s for s, r in rules.RULES.items() if r.in_state_bank)
        sep = sorted(s for s, r in rules.RULES.items() if r.holding_tier != "NONE" and not r.in_state_bank)
        return {"text": f"In-state bank required: {', '.join(ins)}. Separate account required: {', '.join(sep)}. Everywhere else has no statewide rule, but we still use one owner-named escrow account per state so the process is the same everywhere.",
                "followups": ["What are the rules in Florida?", "How much are we holding by state?"]}

    if has("mismatch", "reconcil", "bank", "gap", "exception"):
        import agents
        r = agents.reconciliation(P)
        return {"text": r["summary"] + ". Each line needs a person to fix it; I can only explain it.",
                "table": {"cols": ["Deposit", "Account", "Difference", "Why"], "rows": [[x["subject"], x["account"], x["difference"], x["detail"]] for x in r["rows"]]},
                "followups": ["How much are we holding by state?"]}

    if has("installment", "payment plan", "split", "monthly"):
        rows = [["Washington (statewide)", "3 payments (2 on leases under 3 months)", "RCW 59.18.610: no fee or interest; not required if the deposit is 25% of rent or less"]]
        who = [m["resident"] for m in P.move_ins() if (m.get("installments") or {}).get("required")]
        return {"text": "Washington requires landlords to let residents split the deposit. Elsewhere the property offers the same 3-part plan as a policy." + (f" Right now that applies to: {', '.join(who)}." if who else ""),
                "table": {"cols": ["Where", "Up to", "Rule"], "rows": rows}, "followups": ["What are the rules in Washington?", "Which deposits are unpaid?"]}

    if has("agent", "automation", "bot"):
        import agents
        o = agents.overview(P)
        return {"text": "Eight agents: four core ones running now and four on the roadmap. A person signs off on everything they suggest.",
                "table": {"cols": ["Agent", "Type", "Latest"], "rows": [[a["name"], "Core" if a["tier"] == "core" else "Roadmap", a["summary"]] for a in o["agents"]]},
                "followups": ["Any bank mismatches?", "What's due this week?"]}

    if st or has("rule", "law", "cap", "statute"):
        if not st:
            return {"text": "Which state? For example: “What are the rules in Texas?”", "followups": ["What are the rules in California?", "What are the rules in Washington?"]}
        r = rules.rule(st)
        name = P.STATE_NAME.get(st, st)
        rows = [["Deposit cap", f"{r.cap_months:g} month(s) of rent" if r.cap_months else "No state cap"],
                ["Refund deadline", f"{r.return_days} {'business ' if r.business_days else ''}days" if r.return_days else "Not set by statute"],
                ["Clock starts", {"vacate": "When the resident moves out", "forwarding_address": "When the resident gives a forwarding address", "tenant_demand": "When the resident asks"}.get(r.clock_start, r.clock_start)],
                ["Where to hold it", rules.holding_model(st)[1]],
                ["Interest", {"yes": "Required", "conditional": "Required in some cases", "no": "Not required"}.get(r.interest_required, r.interest_required)],
                ["Penalty if late", f"Up to {r.penalty_multiplier:g}× the deposit" if r.penalty_multiplier else "Not set"],
                ["Source", r.statute]]
        return {"text": f"{name}'s deposit rules:" + (" Some details need a lawyer's check." if r.verify else ""),
                "table": {"cols": ["Rule", name], "rows": rows}, "followups": ["Which states need an in-state bank?", "Who can pay in installments?"]}

    return {"text": "I can answer questions about unpaid deposits, deadlines, approvals, money held, bank mismatches, state rules and installments. I can't change any record.",
            "followups": SUGGEST_PM}


def _resident(P, ql, ctx):
    has = lambda *w: any(x in ql for x in w)
    if has("installment", "split", "plan", "monthly"):
        if ctx and ctx[0] == "move_in":
            ip = ctx[1].get("installments") or {}
            return {"text": (f"Yes. {ip.get('reason')}. You can choose it on your payment screen; there are no fees or interest." if ip.get("offered")
                             else "Your property doesn't offer a payment plan, and your state doesn't require one. You can still pay by bank, card, cheque or cash at a store."),
                    "followups": SUGGEST_RES}
        return {"text": "That depends on your state and property. Open your move-in to see your options.", "followups": SUGGEST_RES}
    if has("check", "cash", "cheque", "office"):
        return {"text": "Two ways. Cash: pick \"Cash at a store\" to get a payment code, then pay at a participating store; the network sends it to escrow. Cheque: make it payable to the property, not a person, and hand it in at the leasing office; staff deposit it straight into the owner's escrow account.",
                "followups": SUGGEST_RES}
    if not ctx or ctx[0] != "case":
        if ctx and ctx[0] == "move_in":
            m = ctx[1]
            return {"text": f"Your deposit is {_money(m['deposit'])} for {m['property']}, unit {m['unit']}. Status: {m['status'].replace('_', ' ').lower()}. It's held in an escrow account in the property owner's name, not spent.",
                    "followups": SUGGEST_RES}
        return {"text": "Pick a resident at the top of the page and I'll answer about their deposit.", "followups": SUGGEST_RES}
    d = ctx[1]
    if has("charge", "why", "deduct", "pay for", "fee"):
        rows = [[l["item"], l["category"].replace("_", " "), _money(l["amount"]), "Yes" if l.get("evidence_ids") else "No"] for l in d.get("lines") or []]
        return {"text": f"There {'is' if len(rows) == 1 else 'are'} {len(rows)} charge{'' if len(rows) == 1 else 's'} totaling {_money(d.get('deductions') or 0)}. Each one shows the photos behind it. If you disagree, tap “Question a charge”; the community manager reviews it." if rows else "There are no charges on your statement.",
                "table": {"cols": ["Charge", "Type", "Amount", "Photo"], "rows": rows} if rows else None, "followups": ["When will I get my refund?"]}
    if has("refund", "when", "deadline", "money back"):
        due = d.get("due")
        owed = f" The charges are more than your deposit, so there's no refund and {_money(d['balance_owed'])} is billed separately." if d.get("balance_owed") else ""
        return {"text": (f"Your refund of {_money(d.get('refund') or 0)} must be sent by {due} under {d.get('statute') or 'state law'}.{owed}" if due
                         else "The deadline starts when you give your forwarding address. Add it on your move-out page.") + f" It goes to {(d.get('profile') or {}).get('refund_to') or 'the account on file'}.",
                "followups": ["What am I being charged for?"]}
    return {"text": "I can tell you about your charges, your refund date, and how to pay. For anything else, message the leasing office.", "followups": SUGGEST_RES}
