"""Weekly policy-change check: has a state's security-deposit law page changed since last time?

For each "auto" source in data/policy_sources.json:
  fetch (allowlisted https URL only, same-site redirects only, 2 MB cap, 20 s timeout, 1 s between requests)
  -> keep the legal sentences (those mentioning deposit / landlord / tenant / days)
  -> compare with last week's snapshot -> on change, save a diff and flag the state for review

It never edits rules.py or the research data. A person reads the diff, updates the rule if needed,
then runs `python policy_watch.py reviewed FL` to clear the flag.

Usage:
  python policy_watch.py               # run the check (first run saves a baseline)
  python policy_watch.py reviewed FL   # mark a flagged change as reviewed
"""
from __future__ import annotations
import difflib, hashlib, html, json, re, sys, time, urllib.request
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

DATA = Path(__file__).resolve().parent / "data"
SOURCES = DATA / "policy_sources.json"
SNAPS = DATA / "policy_snapshots"
CHANGES = DATA / "policy_changes"
STATUS = DATA / "policy_status.json"
MAX_BYTES = 2_000_000
USER_AGENT = "deposit-policy-watch/1.0"          # generic: no personal or project details
KEYWORDS = re.compile(r"deposit|landlord|tenant|lessor|lessee|\bdays?\b", re.I)


class FetchError(Exception):
    pass


def _site(host: str) -> str:
    return ".".join(host.lower().split(".")[-2:])


def http_fetch(url: str) -> str:
    """Real fetcher. Refuses non-https and cross-site redirects; never disables certificate checks."""
    if urlparse(url).scheme != "https":
        raise FetchError("only https sources are allowed")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            final = r.geturl()
            if urlparse(final).scheme != "https" or _site(urlparse(final).hostname or "") != _site(urlparse(url).hostname or ""):
                raise FetchError(f"redirected off-site to {final[:80]}; not followed")
            body = r.read(MAX_BYTES + 1)
    except FetchError:
        raise
    except Exception as e:                        # HTTP errors, TLS failures, timeouts
        raise FetchError(f"{type(e).__name__}: {str(e)[:150]}") from e
    if len(body) > MAX_BYTES:
        raise FetchError("page larger than 2 MB; not processed")
    return body.decode("utf-8", "ignore")


def legal_sentences(page: str) -> list[str]:
    t = re.sub(r"(?is)<(script|style|nav|header|footer|noscript)\b.*?</\1>", " ", page)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"(?:\b(?:19|20)\d\d\b[\s,|]*){3,}", " ", t)     # year pickers / archive menus (change every January)
    sents = [s.strip() for s in re.split(r"(?<=[.;:])\s+", t)]
    return [s for s in sents if 25 <= len(s) <= 2000 and KEYWORDS.search(s)]


def _show(p: Path) -> str:
    """Path relative to the project when inside it (shorter in messages), absolute otherwise."""
    try:
        return str(p.relative_to(DATA.parent))
    except ValueError:
        return str(p)


def _load(p, default):
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1))
    tmp.replace(p)


def run(fetch=http_fetch, today: date | None = None, pause: float = 1.0) -> dict:
    today = today or date.today()
    sources = json.loads(SOURCES.read_text())
    status = _load(STATUS, {})
    report = {"run_at": datetime.now().isoformat(timespec="seconds"), "checked": [], "changed": [],
              "baseline": [], "errors": [], "manual": []}
    for i, src in enumerate(sources):
        st = src["state"]
        if src.get("method") != "auto":
            report["manual"].append({"state": st, "statute": src["statute"], "url": src["url"], "reason": src.get("reason", "")})
            continue
        if i and pause:
            time.sleep(pause)                          # be polite to state websites
        entry = status.get(st, {})
        try:
            sents = legal_sentences(fetch(src["url"]))
            if len(sents) < 3 or not any(re.search("deposit", s, re.I) for s in sents):
                raise FetchError("page no longer contains deposit-law text (moved or redesigned?)")
        except FetchError as e:
            entry.update(state=st, statute=src["statute"], last_error=str(e), last_error_on=today.isoformat())
            status[st] = entry
            report["errors"].append({"state": st, "statute": src["statute"], "error": str(e)})
            continue
        h = hashlib.sha256("\n".join(sents).encode()).hexdigest()
        snap_path = SNAPS / f"{st}.json"
        prev = _load(snap_path, None)
        entry.update(state=st, statute=src["statute"], url=src["url"], last_checked=today.isoformat(), last_error=None)
        if prev is None:
            report["baseline"].append(st)
        elif prev["hash"] != h:
            diff = list(difflib.unified_diff(prev["sentences"], sents, f"{st} {prev['fetched_on']}", f"{st} {today}", lineterm="", n=1))
            CHANGES.mkdir(parents=True, exist_ok=True)
            dpath = CHANGES / f"{today}-{st}.diff"
            dpath.write_text("\n".join(diff) + "\n")
            added = sum(1 for l in diff if l.startswith("+") and not l.startswith("+++"))
            removed = sum(1 for l in diff if l.startswith("-") and not l.startswith("---"))
            entry.update(needs_review=True, changed_on=today.isoformat(), diff_file=_show(dpath),
                         added=added, removed=removed)
            report["changed"].append({"state": st, "statute": src["statute"], "added": added, "removed": removed,
                                      "diff_file": entry["diff_file"], "url": src["url"]})
        if prev is None or prev["hash"] != h:
            _save(snap_path, {"state": st, "url": src["url"], "hash": h, "fetched_on": today.isoformat(), "sentences": sents})
        report["checked"].append(st)
        status[st] = entry
    _save(STATUS, status)
    report["needs_review"] = sorted(s for s, e in status.items() if e.get("needs_review"))
    return report


def mark_reviewed(state: str) -> bool:
    status = _load(STATUS, {})
    if not status.get(state, {}).get("needs_review"):
        return False
    status[state].update(needs_review=False, reviewed_on=date.today().isoformat())
    _save(STATUS, status)
    return True


if __name__ == "__main__":
    if sys.argv[1:2] == ["reviewed"]:
        for s in sys.argv[2:]:
            print(f"{s}: {'marked reviewed' if mark_reviewed(s.upper()) else 'nothing to review'}")
        sys.exit(0)
    rep = run()
    print(f"Checked {len(rep['checked'])} | baseline saved {rep['baseline'] or '-'} | changed {[c['state'] for c in rep['changed']] or '-'}"
          f" | errors {[e['state'] for e in rep['errors']] or '-'} | manual {[m['state'] for m in rep['manual']]}")
    for c in rep["changed"]:
        print(f"  CHANGED {c['state']} {c['statute']}: +{c['added']} / -{c['removed']} sentences -> {c['diff_file']}")
    for e in rep["errors"]:
        print(f"  ERROR {e['state']}: {e['error']}")
    print(f"Needs review: {rep['needs_review'] or 'none'}")
