"""Shared demo state for the hosted portal (several Vercel instances, one Upstash Redis store).

Off unless KV_REST_API_URL + KV_REST_API_TOKEN (Vercel's Upstash integration) or UPSTASH_REDIS_REST_URL +
UPSTASH_REDIS_REST_TOKEN are set. Locally nothing changes: state stays in solution/data.

How it works: every instance keeps working on its own files. Before a request it pulls the latest state
from the store if the store's version moved; after a request it pushes the state files that changed.
Writers take a short lock in the store, so two instances never interleave a read-modify-write.
Uploaded photos are stored once each (base64) and fetched only when an instance needs to serve them.

Demo copies: each browser works on its own copy (keys "ll:<copy>:..."), so two people can run demos at once
without resetting each other. An instance swaps its local files to the copy a request belongs to; a copy
that doesn't exist yet starts from the seed data. Copies nobody touches for TTL seconds expire.
"""
from __future__ import annotations
import base64, hashlib, json, os, time, uuid
import urllib.request
from pathlib import Path

PREFIX = "ll:"
TTL = 2 * 24 * 3600                 # an unused demo copy disappears after 2 days


class KV:
    """Minimal Upstash Redis REST client (stdlib only)."""

    def __init__(self, url: str, token: str):
        self.url, self.token = url.rstrip("/"), token

    def _post(self, path: str, body) -> object:
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())

    def cmd(self, *args):
        out = self._post("", list(args))
        if isinstance(out, dict) and out.get("error"):
            raise RuntimeError("store error: " + str(out["error"])[:120])
        return out["result"]

    def pipe(self, cmds: list[list]):
        if not cmds:
            return []
        out = self._post("/pipeline", cmds)
        for o in out:
            if o.get("error"):
                raise RuntimeError("store error: " + str(o["error"])[:120])
        return [o["result"] for o in out]


def from_env() -> KV | None:
    for u, t in (("KV_REST_API_URL", "KV_REST_API_TOKEN"), ("UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN")):
        if os.environ.get(u) and os.environ.get(t):
            return KV(os.environ[u], os.environ[t])
    return None


class Sync:
    def __init__(self, kv: KV, files: list[Path], media: Path, get_extra, set_extra, on_change, on_empty):
        self.kv, self.files, self.media = kv, files, media
        self.get_extra, self.set_extra, self.on_change, self.on_empty = get_extra, set_extra, on_change, on_empty
        self.ver = None                    # store version this instance last matched
        self.index: list[str] = []         # media paths in the store
        self.token = None
        self.copy = None                   # demo copy whose state is in the local files
        self.p = PREFIX + "main:"

    def use(self, copy: str):
        """Point at one demo copy. The next pull reloads the local files if they hold another copy."""
        if copy != self.copy:
            self.p, self.ver = f"{PREFIX}{copy}:", None

    # ---------- local snapshot
    def _hashes(self) -> dict[str, str | None]:
        out = {}
        for f in self.files:
            try:
                out[f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
            except FileNotFoundError:
                out[f.name] = None
        out["__extra"] = hashlib.sha256(json.dumps(self.get_extra(), sort_keys=True).encode()).hexdigest()
        return out

    def _media_list(self) -> set[str]:
        if not self.media.exists():
            return set()
        return {str(p.relative_to(self.media)) for p in self.media.rglob("*") if p.is_file()}

    # ---------- lock
    def lock(self, wait: float = 12.0):
        self.token = uuid.uuid4().hex
        end = time.time() + wait
        while time.time() < end:
            if self.kv.cmd("SET", self.p + "lock", self.token, "NX", "PX", "20000") == "OK":
                return True
            time.sleep(0.08)
        raise RuntimeError("The demo is busy; try again in a moment")

    def unlock(self):
        try:
            if self.kv.cmd("GET", self.p + "lock") == self.token:
                self.kv.cmd("DEL", self.p + "lock")
        finally:
            self.token = None

    # ---------- pull / push
    def pull(self):
        copy = self.p[len(PREFIX):-1]
        ver = self.kv.cmd("GET", self.p + "ver")
        if ver is not None and ver == self.ver and copy == self.copy:
            return
        blob = self.kv.cmd("GET", self.p + "state") if ver is not None else None
        if blob is None:                                # new (or expired) copy: start from the seed data
            if copy != self.copy:
                self.on_empty()
                self.index, self.copy, self.ver = [], copy, None
            return
        st = json.loads(blob)
        for f in self.files:
            body = st["files"].get(f.name)
            if body is None:
                f.unlink(missing_ok=True)
            else:
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(body)
        self.set_extra(st.get("extra") or {})
        self.index = st.get("media", [])
        self.ver, self.copy = ver, copy
        self.on_change()

    def begin(self):
        """Snapshot taken after pull, before the request runs."""
        return self._hashes(), self._media_list()

    def push(self, before, reset=False):
        hashes0, media0 = before
        hashes1, media1 = self._hashes(), self._media_list()
        added, removed = media1 - media0, media0 - media1
        if hashes1 == hashes0 and not added and not removed and not reset:
            return False
        cmds = []
        if reset:                                       # a reset removes every stored photo, not just this instance's
            removed |= set(self.index)
            self.index = []
        for rel in sorted(added):
            cmds.append(["SET", self.p + "m:" + rel, base64.b64encode((self.media / rel).read_bytes()).decode(), "EX", str(TTL)])
        for rel in sorted(removed):
            cmds.append(["DEL", self.p + "m:" + rel])
        self.index = sorted((set(self.index) | added) - removed)
        files = {}
        for f in self.files:
            try:
                files[f.name] = f.read_text()
            except FileNotFoundError:
                files[f.name] = None
        cmds.append(["SET", self.p + "state", json.dumps({"files": files, "extra": self.get_extra(), "media": self.index}), "EX", str(TTL)])
        cmds += [["EXPIRE", self.p + "m:" + rel, str(TTL)] for rel in self.index if rel not in added]
        for i in range(0, len(cmds), 8):               # keep each request well under the store's size limit
            self.kv.pipe(cmds[i:i + 8])
        ver, _ = self.kv.pipe([["INCR", self.p + "ver"], ["EXPIRE", self.p + "ver", str(TTL)]])
        self.ver, self.copy = str(ver), self.p[len(PREFIX):-1]
        return True

    def ensure_media(self, rid: str, iid: str):
        """Fetch a stored photo this instance hasn't seen yet."""
        rel = next((r for r in self.index if r.startswith(f"{rid}/{iid}.")), None)
        if not rel or (self.media / rel).exists():
            return
        data = self.kv.cmd("GET", self.p + "m:" + rel)
        if data:
            (self.media / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.media / rel).write_bytes(base64.b64decode(data))
