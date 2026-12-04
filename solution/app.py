"""Deposit desk: manager approval screen for move-out statements.

Run:  streamlit run app.py
Every edit the manager makes goes back through the same code checks as the AI draft.
Approve is blocked while any check fails, and approving twice never queues two refunds.
"""
from __future__ import annotations
import csv, json, os
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
import pandas as pd
import streamlit as st
import ai_statement as ai
import owner_payouts
import payouts
import rules

DATA = Path(__file__).resolve().parent / "data"
APPROVALS, OVERRIDES, AUDIT, UPLOADS = DATA / "approvals.json", DATA / "case_overrides.json", DATA / "audit_log.csv", DATA / "uploads"
CAT_LABEL = {"damage": "Damage", "cleaning": "Cleaning", "unpaid_rent": "Unpaid rent", "other": "Other"}
CAT_KEY = {v: k for k, v in CAT_LABEL.items()}
STATE_NAME = {"CA": "California", "TX": "Texas", "CO": "Colorado", "WA": "Washington", "NY": "New York", "FL": "Florida",
              "AZ": "Arizona", "MA": "Massachusetts", "IL": "Illinois", "GA": "Georgia"}

st.set_page_config(page_title="Deposit desk · Move-out approvals", page_icon="🏠", layout="wide")

st.html("""<style>
.block-container{padding-top:2.2rem;padding-bottom:3rem;max-width:1320px}
h1,h2,h3{letter-spacing:-.01em}
.card{background:#fff;border:1px solid #E2E5EA;border-radius:12px;padding:18px 20px;margin-bottom:14px}
.muted{color:#5F6B7A}.small{font-size:.86rem}
.pill{display:inline-block;padding:2px 10px;border-radius:999px;font-size:.78rem;font-weight:600;line-height:1.6;vertical-align:middle}
.p-red{background:#FDECEC;color:#B42318}.p-amber{background:#FEF3E2;color:#9A5B00}.p-blue{background:#E8F0FE;color:#1D4ED8}
.p-green{background:#E7F4EE;color:#1E6B4F}.p-grey{background:#EEF0F3;color:#4B5563}.p-purple{background:#F1ECFB;color:#6B3FB5}
.chip{display:inline-block;font:600 .74rem ui-monospace,Menlo,monospace;background:#EEF0F3;color:#374151;border-radius:6px;padding:1px 7px;margin-right:4px}
.chip.miss{background:#FDECEC;color:#B42318}
.hdr{display:flex;justify-content:space-between;align-items:flex-start;gap:24px}
.hdr .id{font-size:.85rem;color:#5F6B7A;font-weight:600;letter-spacing:.02em}
.hdr .title{font-size:1.55rem;font-weight:700;margin:2px 0 10px;line-height:1.25}
.due{text-align:right;min-width:190px}
.due .big{font-size:1.5rem;font-weight:700;line-height:1.1}
.facts{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-top:14px;padding-top:14px;border-top:1px solid #EEF0F3}
.facts .k{font-size:.75rem;color:#5F6B7A;text-transform:uppercase;letter-spacing:.04em}
.facts .v{font-weight:600;margin-top:2px;overflow-wrap:anywhere}
.split{display:flex;height:14px;border-radius:7px;overflow:hidden;background:#EEF0F3;margin:10px 0 10px}
.split .r{background:#2E8B62}.split .d{background:#E0A43A}
.legend{display:flex;gap:22px;flex-wrap:wrap}.legend .n{font-size:1.25rem;font-weight:700}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px}
.track{display:flex;gap:0;margin-top:4px}
.step{flex:1;position:relative;padding-top:22px;font-size:.82rem;padding-right:8px}
.step:before{content:"";position:absolute;top:7px;left:0;right:0;height:3px;background:#E2E5EA}
.step:first-child:before{left:8px}.step:last-child:before{right:calc(100% - 8px)}
.step .b{position:absolute;top:0;left:0;width:17px;height:17px;border-radius:50%;background:#fff;border:3px solid #C9CED6;box-sizing:border-box}
.step.done .b{background:#2E8B62;border-color:#2E8B62}.step.done:before{background:#2E8B62}
.step.now .b{border-color:#1D4ED8}.step.bad .b{background:#B42318;border-color:#B42318}
.step .t{font-weight:600}.step .s{color:#5F6B7A}
.chk{margin:4px 0;font-size:.9rem}.chk .ok{color:#1E6B4F;font-weight:700}.chk .no{color:#B42318;font-weight:700}
.line{display:flex;justify-content:space-between;gap:12px;padding:10px 0;border-bottom:1px solid #EEF0F3}
.line:last-child{border-bottom:none}.line .amt{font-weight:700;white-space:nowrap}
.why{font-size:.84rem;color:#5F6B7A;margin-top:2px}
.banner-red{background:#FDECEC;border:1px solid #F5C2BE;color:#7A1A12;border-radius:12px;padding:16px 18px;margin-bottom:14px}
/* queue */
[class*="st-key-q-"] button{justify-content:flex-start;text-align:left;border-left:4px solid #C9CED6;padding:10px 12px;min-height:58px}
[class*="st-key-q-"] button p{font-size:.9rem;line-height:1.35}
[class*="st-key-q-red-"] button{border-left-color:#D92D20}[class*="st-key-q-amber-"] button{border-left-color:#E0A43A}
[class*="st-key-q-blue-"] button{border-left-color:#3B6EF5}[class*="st-key-q-green-"] button{border-left-color:#2E8B62}
[class*="st-key-q-purple-"] button{border-left-color:#7C4DCC}
[class*="st-key-q-"][class*="-sel"] button{background:#EEF4FF;border-top-color:#B9CCF9;border-right-color:#B9CCF9;border-bottom-color:#B9CCF9}
[class*="st-key-q-"] button>div,[class*="st-key-q-"] button [data-testid="stMarkdownContainer"]{width:100%;justify-content:flex-start;text-align:left}
[class*="st-key-q-"] button p{text-align:left;margin:0}
.st-key-side{position:sticky;top:1rem}
[data-testid="stHorizontalBlock"]:has(.st-key-side){align-items:flex-start}
.st-key-legal button{background:#B42318;border-color:#B42318}
section[data-testid="stSidebar"] .block-container{padding-top:1.2rem}
</style>""")


# ------------------------------------------------------------------ data helpers (unchanged logic)
def load(path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str))
    tmp.replace(path)                                   # atomic write


def audit(case_id, activity, user, detail=""):
    new = not AUDIT.exists()
    with open(AUDIT, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["case_id", "activity", "timestamp", "resource", "detail"])
        w.writerow([case_id, activity, datetime.now().isoformat(sep=" ", timespec="seconds"), user, detail])


def cases():
    base = json.loads((DATA / "sample_moveouts.json").read_text())
    ov = load(OVERRIDES, {})
    for c in base:
        o = ov.get(c["case_id"], {})
        c["evidence"] = c["evidence"] + o.get("evidence_added", [])
        if o.get("forwarding_address"):
            c["forwarding_address"] = o["forwarding_address"]
    return base


def drafter():
    return ai.draft_with_claude if st.session_state.get("live") else ai.draft_offline


def result_for(case):
    key = json.dumps(case, sort_keys=True) + drafter().__name__ + str(st.session_state.get("redraft", {}).get(case["case_id"], 0))
    cache = st.session_state.setdefault("results", {})
    if key not in cache:
        cache[key] = ai.run_case(case, drafter())
    return cache[key]


def due_for(case, res):
    if res.get("due_date"):
        return date.fromisoformat(res["due_date"])
    d, _ = rules.refund_due_date(case["state"], date.fromisoformat(case["move_out"]),
                                 ai._d(case.get("forwarding_address")), ai._d(case.get("tenant_demand")))
    return d


def days_left(case, res, today):
    d = due_for(case, res)
    return (d - today).days if d else None


def money(x):
    return f"${x:,.2f}"


def nice(d):
    return d.strftime("%b %-d, %Y") if d else "—"


STATUS = {  # status -> (colour, short label)
    "ESCALATE_LEGAL": ("red", "Deadline passed"), "NEEDS_HUMAN": ("amber", "Needs a person"),
    "READY_FOR_PM_APPROVAL": ("blue", "Ready to approve"), "APPROVED": ("green", "Approved"), "ESCALATED": ("purple", "With legal"),
}


def when(dl):
    return "No clock yet" if dl is None else f"{-dl} days overdue" if dl < 0 else f"{dl} days left"


# ------------------------------------------------------------------ sidebar: work queue
approvals = load(APPROVALS, {})
all_cases = cases()
rows = []
for c in all_cases:
    r = result_for(c)
    done = approvals.get(f"refund-{c['case_id']}")
    status = done["decision"] if done else r["status"]
    rank = {"ESCALATE_LEGAL": 0, "NEEDS_HUMAN": 1, "READY_FOR_PM_APPROVAL": 2, "APPROVED": 3, "ESCALATED": 3}[status]
    dl = days_left(c, r, date.fromisoformat(c["today"]))
    rows.append((rank, dl if dl is not None else 999, c, status, dl))
rows.sort(key=lambda x: (x[0], x[1]))
ids = [c["case_id"] for _, _, c, _, _ in rows]
if st.session_state.get("selected") not in ids:
    st.session_state["selected"] = ids[0]


def pick(cid):
    st.session_state["selected"] = cid


with st.sidebar:
    st.markdown("### 🏠 Deposit desk")
    open_n = sum(1 for x in rows if x[0] < 3)
    st.caption(f"{open_n} of {len(rows)} move-outs need action · most urgent first")
    for rank, _, c, s, dl in rows:
        colour, label = STATUS[s]
        sel = "-sel" if c["case_id"] == st.session_state["selected"] else ""
        sub = label if rank == 3 else f"{label} · {when(dl)}"
        st.button(f"**{c['case_id']}** · {STATE_NAME.get(c['state'], c['state'])}  \n{sub}",
                  key=f"q-{colour}-{c['case_id']}{sel}", on_click=pick, args=(c["case_id"],), width="stretch")
    st.divider()
    with st.expander("Settings"):
        user = st.text_input("Signed in as", value="Property manager (demo)")
        live_ok = bool(os.environ.get("ANTHROPIC_API_KEY"))
        st.toggle("Draft with Claude (live)", key="live", disabled=not live_ok,
                  help=None if live_ok else "Set ANTHROPIC_API_KEY to enable. Using the offline stand-in.")
        if st.button("Reset demo", width="stretch"):
            for p in (APPROVALS, OVERRIDES, AUDIT, payouts.PAYOUTS, payouts.OfflineGateway.STORE, DATA / "disputes.json"):
                p.unlink(missing_ok=True)
            st.session_state.clear()
            st.rerun()
    st.caption("Sample data · demo date fixed to the case date")

case = next(c for c in all_cases if c["case_id"] == st.session_state["selected"])
cid = case["case_id"]
res = result_for(case)
today = date.fromisoformat(case["today"])
r = rules.rule(case["state"])
ikey = f"refund-{cid}"
decision = approvals.get(ikey)
status = decision["decision"] if decision else res["status"]
colour, slabel = STATUS[status]
dl = days_left(case, res, today)
due = due_for(case, res)

# ------------------------------------------------------------------ header card
if decision:
    _at = datetime.fromisoformat(decision["at"])
    due_html_override = (f'<div class="muted small">{"Sent to legal" if decision["decision"] == "ESCALATED" else "Statement approved"}</div>'
                         f'<div class="big" style="color:#1E6B4F">{_at.strftime("%b %-d, %Y")}</div>'
                         f'<div class="small muted">{"before" if not due or _at.date() <= due else "after"} the {nice(due)} deadline</div>')
else:
    due_html_override = None
due_col = "#B42318" if dl is not None and dl < 0 else "#9A5B00" if dl is not None and dl <= 3 else "#1B1F24"
due_html = (f'<div class="muted small">Statement due</div><div class="big" style="color:{due_col}">{nice(due)}</div>'
            f'<div class="small" style="color:{due_col}">{when(dl)}</div>') if due else \
           '<div class="muted small">Statement due</div><div class="big">Clock not started</div><div class="small muted">Waiting on forwarding address</div>'
due_html = due_html_override or due_html
st.html(f"""<div class="card"><div class="hdr"><div>
<div class="id">{escape(cid)} · {escape(STATE_NAME.get(case['state'], case['state']))}</div>
<div class="title">{escape((lambda t: t[:1].upper() + t[1:])(case['label'].split(': ', 1)[-1]))}</div>
<span class="pill p-{colour}">{slabel}</span></div><div class="due">{due_html}</div></div>
<div class="facts">
<div><div class="k">Deposit held</div><div class="v">{money(case['deposit'])}</div></div>
<div><div class="k">Moved out</div><div class="v">{nice(date.fromisoformat(case['move_out']))}</div></div>
<div><div class="k">Law</div><div class="v small">{escape(r.statute)}</div></div>
<div><div class="k">If late</div><div class="v">Up to {r.penalty_multiplier:g}× deposit ({money(case['deposit'] * r.penalty_multiplier)})</div></div>
</div></div>""")

# ------------------------------------------------------------------ escalation (no AI draft)
if res["status"] == "ESCALATE_LEGAL":
    st.html(f"""<div class="banner-red"><b>Do not send a statement.</b> {escape(res['reason'])}<br><br>
Exposure: up to <b>{money(case['deposit'] * r.penalty_multiplier)}</b> ({r.penalty_multiplier:g}× the {money(case['deposit'])} deposit).
The AI was not used for this case; legal decides what to send.</div>""")
    if decision:
        st.success(f"Sent to legal by {decision['by']} on {decision['at'].replace('T', ' at ')}.")
    elif st.button("Send to legal review", key="legal", type="primary"):
        approvals[ikey] = {"by": user, "at": datetime.now().isoformat(timespec="seconds"), "decision": "ESCALATED", "refund": 0}
        save(APPROVALS, approvals); audit(cid, "Escalated to Legal", user, res["reason"]); st.rerun()
    st.stop()

draft = res.get("draft")
if not draft:
    st.error(res.get("reason", "No draft available"))
    st.stop()

# ------------------------------------------------------------------ statement editor + checks
left, right = st.columns([7, 5], gap="large")
with left:
    st.markdown("#### Charges")
    ev_ids = [e["id"] for e in case["evidence"]]
    df = pd.DataFrame([{"Charge": True, "Item": d["item"], "Category": CAT_LABEL[d["category"]], "Amount": float(d["amount"]),
                        "Evidence": ", ".join(d["evidence_ids"]), "Why": d["reasoning"], "pre_existing": d["pre_existing"]}
                       for d in draft["deductions"]])
    if df.empty:
        df = pd.DataFrame(columns=["Charge", "Item", "Category", "Amount", "Evidence", "Why", "pre_existing"])
    if decision:                                        # approved: read-only view of what was approved
        edited = df
    else:
      with st.expander("Edit charges", expanded=False):
        st.caption("Change amounts, untick to drop a line, or add a row. Every change is re-checked against the state's rules.")
        edited = st.data_editor(
            df, key=f"ed-{cid}-{st.session_state.get('redraft', {}).get(cid, 0)}",
            num_rows="dynamic", width="stretch", hide_index=True,
            column_order=["Charge", "Item", "Category", "Amount", "Evidence"],
            column_config={
                "Charge": st.column_config.CheckboxColumn("✓", width=40, default=True),
                "Item": st.column_config.TextColumn(width="medium"),
                "Category": st.column_config.SelectboxColumn(options=list(CAT_LABEL.values()), required=True, default="Damage", width=110),
                "Amount": st.column_config.NumberColumn(format="$%.2f", min_value=0.0, step=1.0, required=True, width=100),
                "Evidence": st.column_config.TextColumn(width=110, help="Comma-separated ids: " + ", ".join(ev_ids)),
            })

    lines = []
    for _, row in edited.iterrows():
        if not row.get("Charge", True) or not str(row.get("Item") or "").strip():
            continue
        lines.append({"item": str(row["Item"]), "category": CAT_KEY.get(row["Category"], "other"),
                      "amount": float(row["Amount"]) if pd.notna(row["Amount"]) else -1,
                      "evidence_ids": [x.strip() for x in str(row.get("Evidence") or "").split(",") if x.strip()],
                      "pre_existing": bool(row.get("pre_existing")) if pd.notna(row.get("pre_existing")) else False,
                      "reasoning": str(row.get("Why") or "Added by manager")})

    if lines:
        known = set(ev_ids)
        items = "".join(
            f'<div class="line"><div><div>{escape(l["item"])} <span class="pill p-grey">{CAT_LABEL.get(l["category"], "Other")}</span></div>'
            f'<div class="why">{escape(l["reasoning"])}</div><div style="margin-top:4px">'
            + ("".join(f'<span class="chip{"" if e in known else " miss"}">{escape(e)}</span>' for e in l["evidence_ids"])
               or '<span class="chip miss">no evidence</span>')
            + f'</div></div><div class="amt">{money(max(l["amount"], 0))}</div></div>' for l in lines)
        st.html(f'<div class="card" style="padding:6px 18px">{items}</div>')

    if draft["excluded_items"]:
        st.html('<div class="card"><div class="small muted" style="font-weight:600;margin-bottom:6px">NOT CHARGED</div>'
                + "".join(f'<div class="line"><div>{escape(x["item"])}<div class="why">{escape(x["reason"])}</div></div></div>'
                          for x in draft["excluded_items"]) + "</div>")

    message = st.text_area("Message to resident", draft["resident_message"], height=100, disabled=bool(decision),
                           help="No amounts here; the statement carries the numbers.")
    check = ai.verify(case, {"deductions": lines, "excluded_items": draft["excluded_items"], "resident_message": message})

    # evidence + extra inputs
    st.markdown("#### Evidence")
    st.html('<div class="card" style="padding:8px 18px">' + "".join(
        f'<div class="line"><div><span class="chip">{escape(e["id"])}</span> {escape(e["type"].replace("_", " ").capitalize())}: '
        f'{escape(e["caption"])}</div><div class="amt">{money(e["amount"]) if "amount" in e else ""}</div></div>'
        for e in case["evidence"]) + "</div>")
    if not decision:
        with st.expander("Attach a photo"):
            with st.form(f"add-ev-{cid}", clear_on_submit=True, border=False):
                up = st.file_uploader("Photo", type=["png", "jpg", "jpeg", "heic"])
                cap = st.text_input("Caption", placeholder="e.g. Dirty oven")
                if st.form_submit_button("Attach and redraft") and up and cap.strip():
                    UPLOADS.mkdir(parents=True, exist_ok=True)
                    n = sum(1 for e in case["evidence"] if e["type"] == "photo") + 1
                    eid = f"PH-{n}"
                    (UPLOADS / f"{cid}-{eid}-{Path(up.name).name}").write_bytes(up.getvalue())
                    ov = load(OVERRIDES, {})
                    ov.setdefault(cid, {}).setdefault("evidence_added", []).append({"id": eid, "type": "photo", "caption": cap.strip()})
                    save(OVERRIDES, ov)
                    audit(cid, "Evidence Added", user, f"{eid}: {cap.strip()}")
                    st.rerun()

# ------------------------------------------------------------------ right: money, checks, decision, payments
with right, st.container(key="side"):
    rr = check["rules"] if not decision else {**check["rules"], "refund": decision["refund"],
                                               "deduction_total": decision.get("deductions", 0), "balance_owed": decision.get("balance_owed", 0)}
    dep = case["deposit"]
    keep = min(rr["deduction_total"], dep)
    st.html(f"""<div class="card"><div class="small muted" style="font-weight:600">WHERE THE {money(dep)} DEPOSIT GOES</div>
<div class="split"><div class="r" style="flex:{max(rr['refund'], 0)}"></div><div class="d" style="flex:{keep}"></div></div>
<div class="legend"><div><span class="dot" style="background:#2E8B62"></span><span class="small muted">Back to resident</span><div class="n">{money(rr['refund'])}</div></div>
<div><span class="dot" style="background:#E0A43A"></span><span class="small muted">To owner (deductions)</span><div class="n">{money(keep)}</div></div>
{f'<div><span class="dot" style="background:#B42318"></span><span class="small muted">Bill resident</span><div class="n" style="color:#B42318">{money(rr["balance_owed"])}</div></div>' if rr['balance_owed'] else ''}
</div><div class="small muted" style="margin-top:10px">{escape(rr['deadline_reason'])}</div></div>""")

    if not decision:
        # checks
        pre = [f"State rules loaded ({r.statute})", "Deposit within the legal cap", "Deadline not passed"]
        att = res.get("attempts", [])
        who = "Claude" if st.session_state.get("live") else "Offline drafter"
        ai_line = (f"{who} draft passed the code checks first time" if len(att) <= 1 and att and not att[0]["blocks"]
                   else f"{who} draft corrected on retry (code caught {sum(len(a['blocks']) for a in att[:-1])} problem(s))" if att and not att[-1]["blocks"]
                   else f"{who} draft still has problems; a person must fix them")
        html = "".join(f'<div class="chk"><span class="ok">✓</span> {escape(p)}</div>' for p in pre)
        html += f'<div class="chk"><span class="{"ok" if att and not att[-1]["blocks"] else "no"}">{"✓" if att and not att[-1]["blocks"] else "!"}</span> {escape(ai_line)}</div>'
        if check["blocks"]:
            html += "".join(f'<div class="chk"><span class="no">✕</span> {escape(b)}</div>' for b in check["blocks"])
        else:
            html += '<div class="chk"><span class="ok">✓</span> Your current statement passes every rule</div>'
        html += "".join(f'<div class="chk"><span style="color:#9A5B00;font-weight:700">!</span> {escape(w)}</div>' for w in check["warnings"])
        st.html(f'<div class="card"><div class="small muted" style="font-weight:600;margin-bottom:6px">CHECKS</div>{html}</div>')

        label = f"Approve · send {money(rr['refund'])} refund" if rr["refund"] else "Approve statement (no refund due)"
        if st.button(label, type="primary", width="stretch", disabled=bool(check["blocks"])):
            fresh = load(APPROVALS, {})                 # re-read: another tab may have approved already
            if ikey in fresh:
                st.info("Already approved; no second refund queued.")
            else:
                fresh[ikey] = {"by": user, "at": datetime.now().isoformat(timespec="seconds"), "decision": "APPROVED",
                               "refund": rr["refund"], "deductions": rr["deduction_total"], "balance_owed": rr["balance_owed"],
                               "lines": check["lines"], "resident_message": message, "due_date": rr["due_date"]}
                save(APPROVALS, fresh)
                edits = "edited" if lines != draft["deductions"] or message != draft["resident_message"] else "as drafted"
                audit(cid, "PM Approved Statement", user, f"refund {rr['refund']:.2f}, {edits}")
                st.rerun()
        if check["blocks"]:
            st.caption("Approve unlocks when every check passes.")
        if st.button("Redraft from scratch", width="stretch"):
            st.session_state.setdefault("redraft", {})[cid] = st.session_state.get("redraft", {}).get(cid, 0) + 1
            st.rerun()

        if r.clock_start == "forwarding_address" and not case.get("forwarding_address"):
            with st.container(border=True):
                st.markdown(f"**Refund clock not started.** {STATE_NAME.get(case['state'], case['state'])} starts it when the resident gives a forwarding address.")
                fwd = st.date_input("Forwarding address received on", value=None,
                                    min_value=date.fromisoformat(case["move_out"]), max_value=today)
                if st.button("Record forwarding address") and fwd:
                    ov = load(OVERRIDES, {})
                    ov.setdefault(cid, {})["forwarding_address"] = fwd.isoformat()
                    save(OVERRIDES, ov)
                    audit(cid, "Forwarding Address Received", user, fwd.isoformat())
                    st.rerun()
    else:
        # ---- after approval: the money path
        rec = payouts._load(payouts.PAYOUTS, {}).get(cid, {})
        pst = rec.get("status")
        elig = owner_payouts.eligibility(cid, today)
        window = int(payouts._load(owner_payouts.OWNERS, {}).get("dispute_window_days", 14))
        release = datetime.fromisoformat(decision["at"]).date() + timedelta(days=window)
        refund_done = pst in ("REFUNDED", "REFUND_PENDING", "NO_REFUND_DUE")
        owner_paid = bool(elig.get("paid"))
        steps = [
            ("done", "Approved", datetime.fromisoformat(decision["at"]).strftime("%b %-d")),
            ("done" if refund_done else "bad" if pst == "FAILED" else "now",
             "Resident refund", "No refund due" if pst == "NO_REFUND_DUE" else money(rr["refund"]) + (" sent" if refund_done else " to send")),
            ("done" if today >= release or owner_paid else "now" if refund_done else "",
             "Dispute window", f"until {release.strftime('%b %-d')}"),
            ("done" if owner_paid else "now" if elig["eligible"] else "", "Owner payout",
             money(keep) + (" paid" if owner_paid else "")),
        ]
        st.html('<div class="card"><div class="small muted" style="font-weight:600;margin-bottom:10px">MONEY PATH</div><div class="track">'
                + "".join(f'<div class="step {s}"><span class="b"></span><div class="t">{t}</div><div class="s">{escape(sub)}</div></div>'
                          for s, t, sub in steps) + "</div></div>")

        try:
            gw = payouts.gateway()
            gw_note = "Stripe test mode" if gw.name == "stripe-test" else "Offline Stripe stand-in"
        except payouts.PayoutBlocked as e:
            gw = None; gw_note = str(e)
        if not refund_done:
            if pst == "FAILED":
                st.error(f"Last attempt failed: {rec.get('error')}. Retrying uses the same key, so it can't pay twice.")
            if st.button(f"Send {money(rr['refund'])} refund to resident" if rr["refund"] else "Close: no refund due",
                         type="primary", width="stretch", disabled=gw is None):
                try:
                    payouts.issue_refund(cid, gw)
                except payouts.PayoutBlocked as e:
                    st.error(str(e))
                else:
                    st.rerun()
        elif not owner_paid:
            if elig["eligible"]:
                if st.button(f"Pay {money(keep)} to owner", type="primary", width="stretch"):
                    try:
                        owner_payouts.pay_owner(cid, gw, today)
                    except payouts.PayoutBlocked as e:
                        st.error(str(e))
                    else:
                        st.rerun()
            else:
                st.info(f"Owner payout waits: {elig['reason']}.")
        else:
            st.success(f"Settled. Paid {money(elig['paid']['amount'] / 100)} to {elig['paid']['owner']}.")
        refund_id = (rec.get("refund") or {}).get("id")
        st.caption(f"{gw_note}" + (f" · refund `{refund_id}`" if refund_id else "") + f" · idempotency key `{ikey}`")
        st.caption(f"Approved by {decision['by']} on {decision['at'].replace('T', ' at ')}.")
