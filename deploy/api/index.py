"""Vercel entry point. Copies the bundled app to /tmp (the only writable place) and serves it in hosted mode."""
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
