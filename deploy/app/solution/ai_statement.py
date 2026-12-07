"""AI step: draft the move-out statement, sandwiched between code checks.

    [code] pre-check  -> state known, deposit valid, deadline not already passed
    [AI]   draft      -> Claude reads inspection notes + evidence list, proposes deduction lines
    [code] verify     -> evidence exists, amounts <= invoices, no pre-existing damage,
                         no numbers in the resident message, state rules (rules.validate_statement)
    [AI]   one retry  -> if a fixable check failed, Claude gets the exact failures back
    [code] final      -> READY_FOR_PM_APPROVAL | NEEDS_HUMAN | ESCALATE_LEGAL

The model never decides the money. Code computes totals, refund and the due date, and
every line carries the rule it was checked against.

Usage:
    python ai_statement.py                 # offline stand-in drafter (no API key needed)
    python ai_statement.py --live          # Claude (needs ANTHROPIC_API_KEY; uses .venv)
    python ai_statement.py --live D90001   # one case
"""
from __future__ import annotations
import hashlib, json, re, sys
from datetime import date
from pathlib import Path
import rules

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
CACHE = DATA / "ai_cache"
OUT = DATA / "statements"
MODEL = "claude-opus-5-5"
CATEGORIES = ["damage", "cleaning", "unpaid_rent", "other"]

SCHEMA = {
    "type": "object",
    "properties": {
        "deductions": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "item": {"type": "string"},
                "category": {"type": "string", "enum": CATEGORIES},
                "amount": {"type": "number"},
                "evidence_ids": {"type": "array", "items": {"type": "string"}},
                "pre_existing": {"type": "boolean"},
                "reasoning": {"type": "string"},
            },
            "required": ["item", "category", "amount", "evidence_ids", "pre_existing", "reasoning"],
            "additionalProperties": False}},
        "excluded_items": {"type": "array", "items": {
            "type": "object",
            "properties": {"item": {"type": "string"}, "reason": {"type": "string"}},
            "required": ["item", "reason"], "additionalProperties": False}},
        "resident_message": {"type": "string"},
    },
    "required": ["deductions", "excluded_items", "resident_message"],
    "additionalProperties": False,
}

SYSTEM = """You draft security-deposit move-out statements for a property manager to review.

From the inspection notes, move-in notes and evidence list, propose deduction lines.
- Charge only for damage beyond normal wear and tear, cleaning beyond normal use, and unpaid rent.
- Never charge for anything already recorded in the move-in notes. List it under excluded_items instead.
- Normal wear and tear (small nail holes, light scuffs, faded paint) goes under excluded_items.
- evidence_ids may only contain ids from the evidence list. Never invent an id.
- When an invoice or rent ledger entry covers a line, use its exact amount. With no invoice, give a
  conservative estimate and start the reasoning with "Estimate:".
- Do not mention laws, deadlines or totals. The system adds those.
- resident_message: 2-4 plain, polite sentences to the resident explaining what was charged and why,
  and that they can dispute any line. Do not include any dollar amounts or numbers."""


class DraftError(Exception):
    """The AI step could not produce a usable draft (refusal, API failure, bad output)."""


# ------------------------------------------------------------------ drafters

def draft_with_claude(case: dict, feedback: list[str] | None = None) -> dict:
    """Live drafter. Cached by input hash, so re-running never pays twice for the same input."""
    payload = {k: case[k] for k in ("state", "deposit", "move_in_notes", "inspection_notes", "evidence")}
    prompt = "Case:\n" + json.dumps(payload, indent=1, sort_keys=True)
    if feedback:
        prompt += ("\n\nYour previous draft failed these checks. Fix them: remove or correct the "
                   "affected lines; do not work around the checks.\n- " + "\n- ".join(feedback))
    key = hashlib.sha256((MODEL + SYSTEM + prompt).encode()).hexdigest()[:20]
    cached = CACHE / f"{key}.json"
    if cached.exists():
        return json.loads(cached.read_text())

    import anthropic  # imported here so offline mode needs no install
    client = anthropic.Anthropic(max_retries=4)
    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",                      # a safety decline re-runs on a fallback model
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.AuthenticationError as e:
        raise DraftError("No valid Anthropic credentials (set ANTHROPIC_API_KEY)") from e
    except anthropic.RateLimitError as e:
        raise DraftError("Anthropic rate limit after retries; try again later") from e
    except anthropic.APIStatusError as e:
        raise DraftError(f"Anthropic API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise DraftError("Network error reaching the Anthropic API") from e
    except TypeError as e:  # the SDK raises this when no credentials can be resolved
        if "authentication" not in str(e):
            raise
        raise DraftError("No Anthropic credentials found (set ANTHROPIC_API_KEY)") from e
    if resp.stop_reason == "refusal":
        raise DraftError("The model declined to draft this statement")
    if resp.stop_reason == "max_tokens":
        raise DraftError("Draft was cut off (max_tokens)")
    text = next((b.text for b in resp.content if b.type == "text"), None)
    if text is None:
        raise DraftError("Model returned no text block")
    try:
        draft = json.loads(text)
    except json.JSONDecodeError as e:
        raise DraftError("Model returned invalid JSON") from e
    CACHE.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps(draft, indent=1))
    return draft


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", s.lower()) if len(w) > 3}


def draft_offline(case: dict, feedback: list[str] | None = None) -> dict:
    """Deterministic stand-in for Claude, for demos and tests without an API key.
    It is deliberately naive (it charges without checking evidence rules) so the code guards
    have something to catch, and on retry it drops the lines named in the feedback."""
    dropped = {int(m) for f in (feedback or []) for m in re.findall(r"^Line (\d+)", f)}
    movein = _words(case["move_in_notes"])
    lines, excluded = [], []
    for sent in [s.strip() for s in re.split(r"(?<=\.)\s+", case["inspection_notes"]) if s.strip()]:
        low = sent.lower()
        if "normal" in low or "same as move-in" in low or "otherwise clean" in low:
            excluded.append({"item": sent, "reason": "Normal wear and tear or matches move-in"})
            continue
        cat = "unpaid_rent" if "rent" in low else "cleaning" if ("clean" in low or "dirty" in low) else "damage"
        ev = [e for e in case["evidence"] if _words(e["caption"]) & _words(sent)]
        priced = [e for e in ev if "amount" in e]
        amount = priced[0]["amount"] if priced else 75.0
        pre = len(_words(sent) & movein) >= 2
        lines.append({"item": sent.rstrip("."), "category": cat, "amount": float(amount),
                      "evidence_ids": [e["id"] for e in ev], "pre_existing": pre,
                      "reasoning": ("Invoice amount" if priced else "Estimate: no invoice provided")})
    kept = [l for i, l in enumerate(lines, 1) if i not in dropped]
    for i in sorted(dropped):
        if i <= len(lines):
            excluded.append({"item": lines[i - 1]["item"], "reason": "Removed after verification failed"})
    msg = ("Thank you for living with us. We inspected the unit after you moved out and listed each "
           "charge below with the photo or invoice behind it. You can dispute any line by replying to this message.")
    return {"deductions": kept, "excluded_items": excluded, "resident_message": msg}


# ------------------------------------------------------------------ code checks

def precheck(case: dict) -> tuple[str | None, str]:
    """Runs before any AI call. Returns (stop_status, reason)."""
    rules.rule(case["state"])                                   # raises on unknown state
    if not isinstance(case.get("deposit"), (int, float)) or case["deposit"] <= 0:
        return "NEEDS_HUMAN", "Deposit amount missing or invalid"
    ok, why = rules.check_deposit_amount(case["state"], case["monthly_rent"], case["deposit"])
    if not ok:
        return "NEEDS_HUMAN", f"Deposit on file is over the legal cap: {why}"
    due, why = rules.refund_due_date(case["state"], date.fromisoformat(case["move_out"]),
                                     _d(case.get("forwarding_address")), _d(case.get("tenant_demand")),
                                     has_deductions=False)  # shortest clock: the earliest the refund could be due
    today = date.fromisoformat(case["today"])
    if due and today > due:
        due_ded, why_ded = rules.refund_due_date(case["state"], date.fromisoformat(case["move_out"]),
                                                 _d(case.get("forwarding_address")), _d(case.get("tenant_demand")))
        if due_ded and today > due_ded:
            return "ESCALATE_LEGAL", f"Deadline already passed ({why_ded}). Penalty exposure up to {rules.rule(case['state']).penalty_multiplier:g}x; no AI draft"
    return None, "ok"


def _d(s):
    return date.fromisoformat(s) if s else None


def verify(case: dict, draft: dict) -> dict:
    """Checks the AI draft. Every failure is a line the UI shows; nothing is silently fixed."""
    blocks, warnings = [], []
    ev = {e["id"]: e for e in case["evidence"]}
    clean, used = [], {}
    for i, d in enumerate(draft.get("deductions", []), 1):
        item = str(d.get("item", "?"))
        amt = d.get("amount")
        if d.get("category") not in CATEGORIES or not isinstance(amt, (int, float)) or amt < 0:
            blocks.append(f"Line {i} ({item}): malformed line (category or amount)")
            continue
        unknown = [x for x in d.get("evidence_ids", []) if x not in ev]
        if unknown:
            blocks.append(f"Line {i} ({item}): cites evidence that does not exist: {', '.join(unknown)}")
        linked = [ev[x] for x in dict.fromkeys(d.get("evidence_ids", [])) if x in ev]
        priced = [e for e in linked if "amount" in e]
        cap = sum(e["amount"] for e in priced)
        if priced and amt > cap + 0.005:
            blocks.append(f"Line {i} ({item}): ${amt:,.2f} is more than the linked invoice/ledger total ${cap:,.2f}")
        for e in priced:                                 # one invoice can't pay for more than its total across lines
            used[e["id"]] = used.get(e["id"], 0) + amt * (e["amount"] / cap if cap else 0)
        if not linked and amt > 0:
            blocks.append(f"Line {i} ({item}): no evidence; every charge needs a photo, invoice or ledger entry")
        elif not priced and amt > 0:
            warnings.append(f"Line {i} ({item}): no invoice; ${amt:,.2f} is an estimate the manager must confirm")
        if d.get("pre_existing") and case["state"] not in rules.NO_PREEXISTING:
            blocks.append(f"Line {i} ({item}): marked pre-existing (on the move-in report); policy never charges it")
        if d["category"] == "unpaid_rent" and not any(e["type"] == "rent_ledger" for e in linked):
            blocks.append(f"Line {i} ({item}): unpaid rent needs a rent-ledger entry as evidence")
        clean.append({"item": item, "amount": round(float(amt), 2),
                      "category": {"unpaid_rent": "rent"}.get(d["category"], d["category"]),
                      "photos": any(e["type"] == "photo" for e in linked),
                      "invoice": any(e["type"] in ("invoice", "rent_ledger") for e in linked),
                      "pre_existing": bool(d.get("pre_existing")),
                      "evidence_ids": d.get("evidence_ids", []), "reasoning": d.get("reasoning", "")})
    for eid, total in used.items():
        if total > ev[eid]["amount"] + 0.005:
            blocks.append(f"{eid} (${ev[eid]['amount']:,.2f}) is charged ${total:,.2f} across lines; an invoice can only be charged once")
    msg = draft.get("resident_message", "")
    if re.search(r"\$|\bUSD\b|\bdollars?\b|\b\d[\d,]*\.\d\d\b|\b\d{1,3}(,\d{3})+\b|\b\d{3,}\b", msg, re.I):
        blocks.append("Resident message contains numbers; amounts must come only from the computed statement")
    if not msg.strip():
        blocks.append("Resident message is empty")
    r = rules.validate_statement(case["state"], case["deposit"], clean, date.fromisoformat(case["move_out"]),
                                 date.fromisoformat(case["today"]), _d(case.get("forwarding_address")),
                                 _d(case.get("tenant_demand")))
    blocks += r["blocks"]
    warnings += r["warnings"]
    if r["due_date"] is None:
        warnings.append(r["deadline_reason"])
    return {"blocks": blocks, "warnings": warnings, "lines": clean, "rules": r}


# ------------------------------------------------------------------ pipeline

def run_case(case: dict, drafter=draft_offline, max_attempts: int = 2) -> dict:
    result = {"case_id": case["case_id"], "state": case["state"], "deposit": case["deposit"],
              "drafter": drafter.__name__, "attempts": [], "status": None}
    stop, why = precheck(case)
    if stop:
        result.update(status=stop, reason=why)
        return result
    feedback = None
    for attempt in range(1, max_attempts + 1):
        try:
            draft = drafter(case, feedback)
        except DraftError as e:
            result.update(status="NEEDS_HUMAN", reason=f"AI step failed: {e}")
            return result
        v = verify(case, draft)
        result["draft"] = draft
        result["attempts"].append({"attempt": attempt, "blocks": v["blocks"], "warnings": v["warnings"]})
        if not v["blocks"]:
            r = v["rules"]
            statute = rules.rule(case["state"]).statute
            result.update(status="READY_FOR_PM_APPROVAL", reason="All checks passed",
                          lines=v["lines"], excluded=draft["excluded_items"],
                          deduction_total=r["deduction_total"], refund=r["refund"], balance_owed=r["balance_owed"],
                          due_date=r["due_date"], deadline_reason=r["deadline_reason"], statute=statute,
                          warnings=v["warnings"], resident_message=draft["resident_message"],
                          idempotency_key=f"refund-{case['case_id']}")
            return result
        feedback = v["blocks"]
        if any("Deadline passed" in b for b in feedback):
            break                                    # not something a redraft can fix
    result.update(status="NEEDS_HUMAN", reason="Draft still failed checks after retry", blocks=feedback)
    return result


def render(res: dict) -> str:
    out = [f"== {res['case_id']} ({res['state']}, deposit ${res['deposit']:,.2f}) -> {res['status']}"]
    for a in res["attempts"]:
        out.append(f"   attempt {a['attempt']}: {len(a['blocks'])} block(s)" + "".join(f"\n      x {b}" for b in a["blocks"]))
    if res["status"] != "READY_FOR_PM_APPROVAL":
        out.append(f"   {res.get('reason')}")
        return "\n".join(out)
    for l in res["lines"]:
        ev = ", ".join(l["evidence_ids"]) or "no evidence"
        out.append(f"   - {l['item'][:55]:55} ${l['amount']:>9,.2f}  [{ev}]")
    out.append(f"   Deductions ${res['deduction_total']:,.2f} | refund ${res['refund']:,.2f}"
               + (f" | bill resident ${res['balance_owed']:,.2f}" if res["balance_owed"] else ""))
    out.append(f"   Due: {res['due_date'] or 'not yet'}  ({res['deadline_reason']})")
    for w in res["warnings"]:
        out.append(f"   ! {w}")
    out.append(f"   Message: {res['resident_message']}")
    return "\n".join(out)


def main(argv):
    live = "--live" in argv
    ids = [a for a in argv if not a.startswith("--")]
    cases = json.loads((DATA / "sample_moveouts.json").read_text())
    if ids:
        cases = [c for c in cases if c["case_id"] in ids]
    drafter = draft_with_claude if live else draft_offline
    print(f"Drafter: {'Claude ' + MODEL if live else 'offline stand-in (use --live for Claude)'}\n")
    OUT.mkdir(parents=True, exist_ok=True)
    for c in cases:
        res = run_case(c, drafter)
        (OUT / f"{c['case_id']}.json").write_text(json.dumps(res, indent=1, default=str))
        print(f"[{c['label']}]")
        print(render(res) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
