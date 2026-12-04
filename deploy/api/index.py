"""Vercel entry point. Copies the bundled app to /tmp (the only writable place) and serves it in hosted mode."""
import os, shutil, sys
from pathlib import Path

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
    pass
