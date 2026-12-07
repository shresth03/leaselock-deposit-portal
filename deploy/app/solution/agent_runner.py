"""Background runs for the four core agents: the ones the deck marks "Running".

  compliance_guard   every 15 min    sweeps every deposit and statement against its state's law
  statement_drafter  every 15 min    drafts any move-out statement that has no draft yet, then the guard re-checks it
  reconciliation     every 24 hours  re-matches the ledger to the escrow bank (reconcile.py), then explains each gap
  policy_watch       every 14 days   fetches the official statute pages (policy_watch.py) and flags any change

Each run is appended to data/agent_runs.json (newest first, last 200 kept): when, how it was started, how long it
took, what it found. Like the agents themselves, a run never moves money or changes a deposit record; it only
writes its own findings (the run log, the reconciliation exceptions, the policy-watch status) for a person to act on.

Where the runs come from:
  local portal   a daemon thread in portal_server.py checks every minute and runs whatever is due
  hosted demo    no always-on process on Vercel, so a Vercel cron calls /api/agents/tick each morning, and any
                 page load catches up the fast agents (the first three) when they are overdue. Policy watch fetches
                 government websites, so on the hosted demo it runs only from the cron, never inside a page load.
  by hand        python3 agent_runner.py            run whatever is due now
                 python3 agent_runner.py --all      run all four now
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import time
from collections import Counter

import agents

SCHEDULE = {  # agent id -> (seconds between runs, how the page describes it)
    "compliance_guard": (15 * 60, "Every 15 minutes, plus at every step"),
    "statement_drafter": (15 * 60, "Every 15 minutes"),
    "reconciliation": (24 * 3600, "Every morning"),
    "policy_watch": (14 * 24 * 3600, "Every 2 weeks"),
}
FAST = ("compliance_guard", "statement_drafter", "reconciliation")      # quick and local: safe inside a page load
KEEP = 200


def _log_path(P):
    return P.DATA / "agent_runs.json"


def log(P):
    return P.load(_log_path(P), [])


def last_runs(P):
    """agent id -> its newest run entry."""
    out = {}
    for e in log(P):
        out.setdefault(e["agent"], e)
    return out


def due(P, now=None, only=None):
    now = now or time.time()
    last = last_runs(P)
    return [aid for aid, (every, _) in SCHEDULE.items()
            if (only is None or aid in only) and now - last.get(aid, {}).get("t", 0) >= every]


def _refresh(aid):
    """The part of a background run that does work before the agent reads the results."""
    if aid == "reconciliation":
        import reconcile
        with contextlib.redirect_stdout(io.StringIO()):
            reconcile.main()                    # rewrites data/reconciliation_exceptions.csv from ledger + bank
    elif aid == "policy_watch":
        import policy_watch
        rep = policy_watch.run(pause=0.5)
        return {"fetched": len(rep["checked"]), "changed": len(rep["changed"]), "errors": len(rep["errors"])}
    return {}


def run_one(P, aid, trigger="schedule"):
    t0 = time.time()
    entry = {"agent": aid, "name": agents.BY_ID[aid]["name"], "t": int(t0), "ran_at": P.now(), "trigger": trigger}
    try:
        extra = _refresh(aid)
        out = agents.RUNNERS[aid](P)            # statement_drafter drafts any case without a draft as it reads them
        entry.update(ok=True, summary=out["summary"], found=dict(Counter(r.get("result", "") for r in out["rows"])), **extra)
    except Exception as e:                      # one failed run is logged, never fatal to the portal
        entry.update(ok=False, summary=f"Run failed: {type(e).__name__}: {str(e)[:160]}", found={})
    entry["ms"] = int((time.time() - t0) * 1000)
    with P.LOCK:
        runs = [entry] + log(P)
        P.save(_log_path(P), runs[:KEEP])
    return entry


def run_due(P, only=None, trigger="schedule"):
    return [run_one(P, aid, trigger) for aid in due(P, only=only)]


def status(P, now=None):
    """Per core agent: schedule, last run and when the next one is due (for the Agents page)."""
    now = now or time.time()
    last = last_runs(P)
    res = {}
    for aid, (every, text) in SCHEDULE.items():
        e = last.get(aid)
        res[aid] = {"schedule": text, "last": e, "next_in": max(0, int(e["t"] + every - now)) if e else 0}
    return res


def start_thread(P, every=60):
    """Local portal only: check once a minute and run whatever is due."""
    import threading

    def loop():
        while True:
            try:
                with P.LOCK:
                    run_due(P, only=FAST)
                run_due(P, only=("policy_watch",))      # slow web fetches: don't hold the portal's lock meanwhile
            except Exception as e:
                sys.stderr.write(f"[agents] background run error: {type(e).__name__}: {e}\n")
            time.sleep(every)

    th = threading.Thread(target=loop, name="agent-runner", daemon=True)
    th.start()
    return th


if __name__ == "__main__":
    import portal_server as P
    ran = [run_one(P, a, "manual") for a in SCHEDULE] if "--all" in sys.argv else run_due(P, trigger="manual")
    for e in ran:
        print(f"{e['name']:<20} {'ok ' if e['ok'] else 'ERR'} {e['ms']:>6} ms  {e['summary']}")
    if not ran:
        print("Nothing due. Use --all to run all four now.")
