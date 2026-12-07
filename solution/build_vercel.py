"""Build ../deploy: the minimum the hosted portal needs, nothing else (no .venv, uploads, n8n, UiPath, keys).

  python build_vercel.py          then commit deploy/ and push to main: the Vercel project (root directory "deploy")
                                  builds every push. Don't run `vercel deploy` from the repo root (it would upload everything).
"""
import shutil, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "deploy"
CODE = ["portal_server.py", "ai_statement.py", "inspections.py", "owner_payouts.py", "payouts.py", "reconcile.py", "rules.py", "alerts.py", "kvsync.py", "agents.py", "assistant.py", "agent_runner.py", "policy_watch.py"]
SKIP_DATA = {"inspection_media", "uipath", "mock_pms.json", "demo_inbox.jsonl", "alert_state.json"}

WRAPPER = '''"""Vercel entry point. Copies the bundled app to /tmp (the only writable place) and serves it in hosted mode."""
import os, shutil, sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

SRC = Path(__file__).resolve().parent.parent / "app"
DST = Path("/tmp/leaselock")
if not (DST / "solution" / "portal_server.py").exists():
    shutil.copytree(SRC, DST, dirs_exist_ok=True)
os.environ["PORTAL_HOSTED"] = "1"
os.environ.setdefault("PORTAL_MAX_UPLOAD", "4000000")      # Vercel caps request bodies at 4.5 MB
for k in ("STRIPE_SECRET_KEY", "PORTAL_LIVE", "ANTHROPIC_API_KEY"):
    os.environ.pop(k, None)                                 # hosted demo: offline payments and offline drafter only
sys.path.insert(0, str(DST / "solution"))
import portal_server  # noqa: E402


class handler(portal_server.Handler):
    def parse_request(self):
        """vercel.json rewrites every path to /api/index?__p=<original path>; put the original path back."""
        ok = super().parse_request()
        if ok:
            u = urlsplit(self.path)
            q = parse_qsl(u.query, keep_blank_values=True)
            orig = next((v for k, v in q if k == "__p"), None)
            if orig is not None:
                rest = [(k, v) for k, v in q if k != "__p"]
                self.path = ("/" + orig.lstrip("/")) + ("?" + urlencode(rest) if rest else "")
        return ok
'''

VERCEL_JSON = '''{
  "functions": {"api/index.py": {"includeFiles": "app/**", "maxDuration": 60}},
  "crons": [{"path": "/api/agents/tick", "schedule": "0 11 * * *"}],
  "rewrites": [{"source": "/:path*", "destination": "/api/index?__p=/:path*"}],
  "headers": [{"source": "/(.*)", "headers": [
    {"key": "Referrer-Policy", "value": "same-origin"},
    {"key": "Strict-Transport-Security", "value": "max-age=31536000"}]}]
}
'''


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    app = OUT / "app" / "solution"
    (app / "portal").mkdir(parents=True)
    for f in CODE:
        shutil.copy2(HERE / f, app / f)
    shutil.copy2(HERE / "portal" / "index.html", app / "portal" / "index.html")
    shutil.copytree(HERE / "data", app / "data", ignore=lambda d, names: [n for n in names if n in SKIP_DATA and Path(d) == HERE / "data"])
    (OUT / "app" / "research").mkdir()
    shutil.copy2(HERE.parent / "research" / "state-deposit-rules.json", OUT / "app" / "research" / "state-deposit-rules.json")
    # start from a clean demo state
    subprocess.run([sys.executable, "-c", "import portal_server as p, contextlib, io\nwith contextlib.redirect_stdout(io.StringIO()): p.reset()"],
                   cwd=app, check=True)
    for p in app.rglob("__pycache__"):
        shutil.rmtree(p)
    (OUT / "api").mkdir()
    (OUT / "api" / "index.py").write_text(WRAPPER)
    (OUT / "vercel.json").write_text(VERCEL_JSON)
    (OUT / "requirements.txt").write_text("# standard library only\n")
    (OUT / ".vercelignore").write_text("__pycache__\n*.pyc\n.env*\n")
    files = [p for p in OUT.rglob("*") if p.is_file()]
    print(f"Built {OUT}: {len(files)} files, {sum(p.stat().st_size for p in files) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
