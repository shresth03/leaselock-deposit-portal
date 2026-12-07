"""State rules engine for cash security deposits.

Reads research/state-deposit-rules.json (free-text research) and turns it into
structured, checkable rules. Every decision returns the rule it came from, so the
UI can say *why*. No AI here: this layer is the guard the AI output must pass.
"""
from __future__ import annotations
import json, re
from dataclasses import dataclass, asdict
from datetime import date, timedelta
from pathlib import Path

RULES_JSON = Path(__file__).resolve().parent.parent / "research" / "state-deposit-rules.json"

# Hand-checked values where the free text is too nuanced to parse.
# cap = months of rent for a standard 12-month lease (None = no state cap).
CAP_OVERRIDE = {"AK": 2, "AR": 2, "CA": 1, "CT": 2, "DE": 1, "KS": 1, "ME": 2, "MD": 1,
                "NC": 2, "ND": 1, "NE": 1, "NH": 1, "NM": None, "PA": 2, "RI": 1, "SD": 1}
DAYS_OVERRIDE = {"AZ": 14, "FL": 30, "IL": 30, "LA": 30, "MT": 30, "TN": None, "WV": 45, "ME": 30}
DAYS_NO_DEDUCTIONS = {"FL": 15, "MT": 10}           # shorter clock when nothing is withheld
BUSINESS_DAYS = {"AZ"}
LATER_OF_FORWARDING = {"CT": 15}                    # deadline is the later of the normal clock and N days after forwarding
CLOCK_START = {"TX": "forwarding_address", "IA": "forwarding_address", "RI": "forwarding_address",
               "AZ": "tenant_demand", "OK": "tenant_demand", "SC": "tenant_demand"}
PHOTOS_REQUIRED = {"CA"}                            # AB 2801: photos for repair/cleaning deductions
DOCS_REQUIRED = {"WA"}                              # estimates/invoices for damages
NO_PREEXISTING = {"CO"}                             # no deductions for pre-existing damage


@dataclass(frozen=True)
class StateRule:
    state: str
    cap_months: float | None
    return_days: int | None
    return_days_no_deductions: int | None
    business_days: bool
    clock_start: str                 # vacate | forwarding_address | tenant_demand
    holding_tier: str
    in_state_bank: bool
    interest_required: str           # yes | conditional | no
    penalty_multiplier: float
    photos_required: bool
    docs_required: bool
    statute: str
    verify: bool


def _cap(text: str) -> float | None:
    if text.lower().startswith("no state cap"):
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*months?'?s?\s*rent", text)
    return float(m.group(1)) if m else None


def _days(text: str) -> int | None:
    m = re.search(r"(\d+)\s*(?:business\s+)?days", text)
    return int(m.group(1)) if m else None


def _penalty(text: str) -> float:
    t = text.lower()
    if re.search(r"treble|3x", t): return 3.0
    if re.search(r"2x|double", t): return 2.0
    if "1.5x" in t: return 1.5
    return 1.0


def load_rules(path: Path = RULES_JSON) -> dict[str, StateRule]:
    rows = json.loads(path.read_text())
    out = {}
    for r in rows:
        s = r["state"]
        cap = CAP_OVERRIDE[s] if s in CAP_OVERRIDE else _cap(r["max_deposit"])
        days = DAYS_OVERRIDE[s] if s in DAYS_OVERRIDE else _days(r["return_deadline"])
        ir = r["interest_required"].lower()
        out[s] = StateRule(
            state=s, cap_months=cap, return_days=days,
            return_days_no_deductions=DAYS_NO_DEDUCTIONS.get(s, days),
            business_days=s in BUSINESS_DAYS, clock_start=CLOCK_START.get(s, "vacate"),
            holding_tier=r["holding_tier"], in_state_bank=r["in_state_bank"].lower().startswith("yes"),
            interest_required="yes" if ir.startswith("yes") else "conditional" if ir.startswith("conditional") else "no",
            penalty_multiplier=_penalty(r["wrongful_withholding_penalty"]),
            photos_required=s in PHOTOS_REQUIRED, docs_required=s in DOCS_REQUIRED,
            statute=r["statute"], verify=r["verify_flag"] == "Y")
    assert len(out) == 51, f"expected 50 states + DC, got {len(out)}"
    return out


RULES = load_rules()


def rule(state: str) -> StateRule:
    if state not in RULES:
        raise ValueError(f"Unknown state code: {state!r}")
    return RULES[state]


# ---------- decisions (each returns a reason string citing the rule) ----------

def max_deposit(state: str, monthly_rent: float) -> tuple[float | None, str]:
    r = rule(state)
    if r.cap_months is None:
        return None, f"{state}: no state cap ({r.statute})"
    return round(r.cap_months * monthly_rent, 2), f"{state}: cap {r.cap_months:g} month(s) rent ({r.statute})"


def check_deposit_amount(state: str, monthly_rent: float, amount: float) -> tuple[bool, str]:
    if amount <= 0:
        return False, "Deposit amount must be positive"
    cap, why = max_deposit(state, monthly_rent)
    if cap is not None and amount > cap + 0.005:
        return False, f"Blocked: ${amount:,.2f} exceeds {why} = ${cap:,.2f}"
    return True, f"OK: {why}"


def holding_model(state: str) -> tuple[str, str]:
    """Option D: owner-titled escrow everywhere; where the bank must be."""
    r = rule(state)
    if r.in_state_bank:
        return "OWNER_ESCROW_IN_STATE_BANK", f"{state} requires an in-state bank/institution"
    if r.holding_tier != "NONE":
        return "OWNER_ESCROW_PARTNER_BANK", f"{state} requires a separate {r.holding_tier.lower().replace('_', ' ')} account"
    return "OWNER_ESCROW_PARTNER_BANK", f"{state} has no holding rule; owner escrow for one model everywhere"


# Tenant installment rights for the deposit. Only rules confirmed from the statute text are enforced.
# WA RCW 59.18.610: on written request, deposits + nonrefundable fees + last month's rent in 3 equal
# consecutive monthly installments (2 if the term is under 3 months), due with rent, no fee or interest.
# Not required when deposits + fees are 25% or less of the first month's rent and no last month's rent is due.
INSTALLMENT_LAW = {"WA": "RCW 59.18.610"}
# Local rules reported but not confirmed from the code text (Philadelphia, Cincinnati): not enforced.


def installment_plan(state: str, deposit: float, rent: float, lease_months: int) -> dict:
    """How a deposit may be split. Elsewhere the property offers the same 3-part plan as a policy."""
    law = INSTALLMENT_LAW.get(state)
    if law:
        if deposit <= 0.25 * rent:
            return {"offered": False, "required": False, "parts": 1,
                    "reason": f"{state}: installments not required when the deposit is 25% of rent or less ({law})"}
        parts = 3 if lease_months >= 3 else 2
        return {"offered": True, "required": True, "parts": parts,
                "reason": f"{state} law gives you the right to pay in {parts} monthly installments, with no fee or interest ({law})"}
    return {"offered": True, "required": False, "parts": 3,
            "reason": f"Offered by the property (not required by {state} law); no fee or interest"}


def split(amount: float, parts: int) -> list[float]:
    cents = round(amount * 100)
    base = cents // parts
    out = [base] * parts
    out[0] += cents - base * parts                        # the remainder goes on the first installment
    return [c / 100 for c in out]


def _add_days(start: date, n: int, business: bool) -> date:
    if not business:
        return start + timedelta(days=n)
    d = start
    while n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def refund_due_date(state: str, move_out: date, forwarding_address: date | None = None,
                    tenant_demand: date | None = None, has_deductions: bool = True) -> tuple[date | None, str]:
    r = rule(state)
    days = r.return_days if has_deductions else r.return_days_no_deductions
    if days is None:
        return None, f"{state}: no fixed statutory deadline; send notice promptly ({r.statute})"
    start, label = move_out, "move-out"
    if r.clock_start == "forwarding_address":
        if forwarding_address is None:
            return None, f"{state}: clock not started; waiting for the resident's written forwarding address ({r.statute})"
        start, label = max(move_out, forwarding_address), "forwarding address"
    elif r.clock_start == "tenant_demand":
        if tenant_demand is None:
            return None, f"{state}: clock not started; waiting for the resident's written demand ({r.statute})"
        start, label = max(move_out, tenant_demand), "written demand"
    due = _add_days(start, days, r.business_days)
    unit = "business days" if r.business_days else "days"
    alt = LATER_OF_FORWARDING.get(state)
    if alt and forwarding_address is not None:      # e.g. CT: 21 days after move-out or 15 after forwarding, whichever later
        due2 = forwarding_address + timedelta(days=alt)
        if due2 > due:
            return due2, f"{state}: {alt} days after forwarding address (later than {days} after move-out) -> due {due2.isoformat()} ({r.statute})"
    return due, f"{state}: {days} {unit} after {label} -> due {due.isoformat()} ({r.statute})"


def validate_statement(state: str, deposit: float, deductions: list[dict], move_out: date,
                       today: date, forwarding_address: date | None = None,
                       tenant_demand: date | None = None) -> dict:
    """Guard for the AI-drafted move-out statement. Returns blocks (must fix) and warnings.

    deductions: [{"item": str, "amount": float, "category": "damage|cleaning|rent|other",
                  "photos": bool, "invoice": bool, "pre_existing": bool}]
    """
    r = rule(state)
    blocks, warnings = [], []
    for i, d in enumerate(deductions):
        amt = d.get("amount")
        if not isinstance(amt, (int, float)) or amt < 0:
            blocks.append(f"Line {i+1} ({d.get('item','?')}): amount must be a non-negative number")
            continue
        if r.photos_required and d.get("category") in ("damage", "cleaning") and not d.get("photos"):
            blocks.append(f"Line {i+1} ({d['item']}): {state} requires photos for repair/cleaning deductions ({r.statute})")
        if r.docs_required and d.get("category") == "damage" and not d.get("invoice"):
            blocks.append(f"Line {i+1} ({d['item']}): {state} requires an estimate or invoice for damage ({r.statute})")
        if state in NO_PREEXISTING and d.get("pre_existing"):
            blocks.append(f"Line {i+1} ({d['item']}): {state} bars deductions for pre-existing damage")
    total = round(sum(d["amount"] for d in deductions if isinstance(d.get("amount"), (int, float))), 2)
    refund = round(deposit - total, 2)
    balance_owed = 0.0
    if refund < 0:
        balance_owed, refund = -refund, 0.0
        warnings.append(f"Deductions exceed deposit by ${balance_owed:,.2f}: refund $0, bill the balance separately")
    due, why = refund_due_date(state, move_out, forwarding_address, tenant_demand, has_deductions=total > 0)
    if due is not None and today > due:
        if total > 0:                                   # late: the right to withhold is at risk; only a full refund goes out
            blocks.append(f"Deadline passed ({why}); deductions can no longer be taken. Refund the full deposit now "
                          f"(exposure up to {r.penalty_multiplier:g}x the amount withheld)")
        else:
            warnings.append(f"Late: deadline passed ({why}). Sending the full deposit now limits the penalty")
    elif due is not None and (due - today).days <= 3:
        warnings.append(f"Due in {(due - today).days} day(s): {why}")
    return {"ok": not blocks, "blocks": blocks, "warnings": warnings, "deduction_total": total,
            "refund": refund, "balance_owed": balance_owed, "due_date": due.isoformat() if due else None,
            "deadline_reason": why, "penalty_multiplier": r.penalty_multiplier}


if __name__ == "__main__":
    import csv, sys
    w = csv.DictWriter(sys.stdout, fieldnames=list(asdict(next(iter(RULES.values())))))
    w.writeheader()
    for r in RULES.values():
        w.writerow(asdict(r))
