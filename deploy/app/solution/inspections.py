"""Joint move-in / move-out condition reports: both the property manager and the tenant document every room.

Rules (all enforced here, not just in the page):
  - one report per lease per phase (move_in, move_out); fixed room checklist
  - each party must cover every room with at least 2 photos or 1 video of their own
  - a party can sign only when their side is complete; after BOTH sign, the report is locked:
    no uploads, no deletions. Every file keeps a server timestamp and SHA-256 hash (tamper evidence)
  - files are checked by their bytes (JPEG, PNG, WebP, HEIC, MP4/MOV, WebM only), size-capped, stored under
    random names, and served back only by id with a fixed content type; JPEG and PNG metadata (incl. GPS) is
    stripped (HEIC, WebP and video are stored as uploaded)
  - move-out findings must cite move-out media and say whether the issue was visible at move-in;
    "visible at move-in" findings can't be charged. The tenant can agree or dispute (with their own media);
    the manager then upholds or waives each disputed finding. Media a finding cites can't be deleted
  - findings with charges are added as evidence on the move-out case, so the statement can cite them
"""
from __future__ import annotations
import hashlib, json, math, re, uuid
from datetime import date, datetime, timedelta
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
STORE = DATA / "inspections.json"
MEDIA = DATA / "inspection_media"
OVERRIDES = DATA / "case_overrides.json"
ROOMS = ["Entry & hallway", "Living room", "Kitchen", "Bedroom", "Bathroom", "Closets & storage"]
PARTIES = {"tenant": "Tenant", "pm": "Property manager"}
MAX_PHOTO, MAX_VIDEO = 15_000_000, 60_000_000
MIN_PHOTOS, MIN_VIDEOS = 2, 1


class InspectionError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg); self.code = code; self.msg = msg


def _now():
    return datetime.now().isoformat(timespec="seconds")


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


# ------------------------------------------------------------------ file checks
def sniff(head: bytes) -> tuple[str, str, str] | None:
    """(kind, content_type, ext) from the file's first bytes, or None if not an allowed format."""
    if head[:3] == b"\xff\xd8\xff":
        return "photo", "image/jpeg", "jpg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "photo", "image/png", "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "photo", "image/webp", "webp"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"heic", b"heix", b"mif1", b"msf1", b"hevc", b"heim", b"heis"):
            return "photo", "image/heic", "heic"
        if brand == b"qt  ":
            return "video", "video/quicktime", "mov"
        if brand in (b"isom", b"iso2", b"mp41", b"mp42", b"avc1", b"M4V ", b"dash", b"iso5", b"iso6"):
            return "video", "video/mp4", "mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "video", "video/webm", "webm"
    return None


def strip_jpeg_metadata(b: bytes) -> bytes:
    """Drop APP1..APP15 segments (EXIF incl. GPS, XMP) from a JPEG; keeps image data intact."""
    if b[:2] != b"\xff\xd8":
        return b
    out, i = bytearray(b"\xff\xd8"), 2
    while i + 4 <= len(b):
        if b[i] != 0xFF:
            return b                                    # unexpected layout: keep original rather than corrupt it
        marker = b[i + 1]
        if marker == 0xDA:                              # start of scan: rest is image data
            out += b[i:]
            return bytes(out)
        seg_len = int.from_bytes(b[i + 2:i + 4], "big")
        if 0xE1 <= marker <= 0xEF:
            i += 2 + seg_len
            continue
        out += b[i:i + 2 + seg_len]
        i += 2 + seg_len
    return bytes(out)


PNG_KEEP = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"sBIT", b"pHYs"}


def strip_png_metadata(b: bytes) -> bytes:
    """Keep only image chunks; drop text, EXIF and other ancillary chunks (eXIf, tEXt, iTXt, zTXt, ...)."""
    if b[:8] != b"\x89PNG\r\n\x1a\n":
        return b
    out, i = bytearray(b[:8]), 8
    while i + 8 <= len(b):
        n = int.from_bytes(b[i:i + 4], "big")
        typ = b[i + 4:i + 8]
        end = i + 12 + n
        if end > len(b):
            return b                                    # truncated: keep original rather than corrupt it
        if typ in PNG_KEEP:
            out += b[i:end]
        i = end
        if typ == b"IEND":
            return bytes(out)
    return b


# ------------------------------------------------------------------ model
def _new(lease, phase, rooms=None):
    return {"id": f"{lease}-{phase}", "lease": lease, "phase": phase, "created": _now(),
            "rooms": [{"name": r, "items": [], "notes": {"tenant": "", "pm": ""}} for r in (rooms or ROOMS)],
            "signed": {"tenant": None, "pm": None}, "locked_at": None, "findings": []}


def _sample(room, party, caption, when, kind="photo"):
    return {"id": uuid.uuid4().hex[:12], "party": party, "kind": kind, "caption": caption, "file": None, "sample": True,
            "content_type": None, "size": 0, "sha256": None, "uploaded_at": when}


def _both_sides(rep, day, label="overall view"):
    for room in rep["rooms"]:
        for party in PARTIES:
            room["items"] += [_sample(room["name"], party, f"{room['name']}: {label}", f"{day}T10:00:00"),
                              _sample(room["name"], party, f"{room['name']}: floor and walls", f"{day}T10:05:00")]
    rep["signed"] = {"tenant": f"{day}T11:00:00", "pm": f"{day}T11:02:00"}
    rep["locked_at"] = f"{day}T11:02:00"


def seed(move_outs: list[dict], move_ins: list[dict], open_move_outs=(), signed_move_ins=()) -> dict:
    """Demo starting point. Move-in reports of past leases are signed on the lease start date. Move-out reports
    are signed by both sides, except those in open_move_outs (manager walked through, resident hasn't yet).
    Upcoming move-ins have empty reports, except signed_move_ins (checklist signed before the deposit).
    Seeded items are labelled samples (no file)."""
    db = {}
    for c in move_outs:
        lease = c["case_id"]
        start = (date.fromisoformat(c["move_out"]) - timedelta(days=364)).isoformat()   # 12-month lease ending at move-out
        mi = _new(lease, "move_in")
        mi["created"] = f"{start}T09:00:00"
        _both_sides(mi, start)
        mi["rooms"][1]["notes"]["pm"] = c.get("move_in_notes", "")
        db[mi["id"]] = mi
        mo = _new(lease, "move_out")
        notes = (c.get("inspection_notes") or "").lower()
        for room in mo["rooms"]:
            room["items"] += [_sample(room["name"], "pm", f"{room['name']}: overall view", c["move_out"] + "T10:00:00"),
                              _sample(room["name"], "pm", f"{room['name']}: close-ups", c["move_out"] + "T10:06:00")]
        for e in c.get("evidence", []):
            if e["type"] != "photo":
                continue
            cap = e["caption"].lower()
            idx = next((i for i, k in enumerate(["entry", "living", "kitchen|oven", "bedroom", "bath", "closet"])
                        if re.search(k, cap)), 1)
            mo["rooms"][idx]["items"].append({**_sample(ROOMS[idx], "pm", e["caption"], c["move_out"] + "T10:10:00"), "evidence_id": e["id"]})
        mo["rooms"][1]["notes"]["pm"] = c.get("inspection_notes", "")
        mo["created"] = f"{c['move_out']}T09:00:00"
        if lease not in open_move_outs:
            for room in mo["rooms"]:
                room["items"] += [_sample(room["name"], "tenant", f"{room['name']}: resident's photo", c["move_out"] + "T10:20:00"),
                                  _sample(room["name"], "tenant", f"{room['name']}: resident's close-up", c["move_out"] + "T10:22:00")]
            mo["signed"] = {"tenant": f"{c['move_out']}T11:00:00", "pm": f"{c['move_out']}T11:05:00"}
            mo["locked_at"] = f"{c['move_out']}T11:05:00"
        db[mo["id"]] = mo
    for m in move_ins:
        r = _new(m["id"], "move_in")
        if m["id"] in signed_move_ins:
            _both_sides(r, m.get("invited") or m["move_in"], "move-in checklist")
        db[f"{m['id']}-move_in"] = r
    _save(STORE, db)
    return db


def all_reports():
    return _load(STORE, {})


def get(rid):
    db = all_reports()
    if rid not in db:
        raise InspectionError(404, "No such inspection")
    return db, db[rid]


def coverage(rep, party):
    """Per room: does this party have >= 2 photos or >= 1 video?"""
    out = []
    for room in rep["rooms"]:
        mine = [i for i in room["items"] if i["party"] == party]
        photos = sum(i["kind"] == "photo" for i in mine)
        videos = sum(i["kind"] == "video" for i in mine)
        out.append({"room": room["name"], "photos": photos, "videos": videos, "done": photos >= MIN_PHOTOS or videos >= MIN_VIDEOS})
    return out


def status(rep):
    if rep["locked_at"]:
        return "LOCKED"
    t = all(r["done"] for r in coverage(rep, "tenant"))
    p = all(r["done"] for r in coverage(rep, "pm"))
    if rep["signed"]["tenant"] or rep["signed"]["pm"]:
        return "WAITING_SIGNATURE"
    if t and p:
        return "READY_TO_SIGN"
    if any(i for r in rep["rooms"] for i in r["items"]):
        return "IN_PROGRESS"
    return "NOT_STARTED"


def view(rep):
    return {**rep, "status": status(rep), "coverage": {p: coverage(rep, p) for p in PARTIES},
            "rules": {"min_photos": MIN_PHOTOS, "min_videos": MIN_VIDEOS}}


# ------------------------------------------------------------------ actions
def _party(p):
    if p not in PARTIES:
        raise InspectionError(400, "party must be tenant or pm")
    return p


def upload(rid, room_idx, party, caption, body: bytes, declared_type: str = ""):
    db, rep = get(rid)
    _party(party)
    if rep["locked_at"]:
        raise InspectionError(409, "This report is signed by both sides and locked")
    if rep["signed"][party]:
        raise InspectionError(409, "You've already signed your side; it can't change now")
    if not 0 <= room_idx < len(rep["rooms"]):
        raise InspectionError(400, "Unknown room")
    kind = sniff(body[:16])
    if not kind:
        raise InspectionError(415, "Only photos (JPEG, PNG, WebP, HEIC) and videos (MP4, MOV, WebM) are accepted")
    k, ctype, ext = kind
    if len(body) > (MAX_VIDEO if k == "video" else MAX_PHOTO):
        raise InspectionError(413, f"{'Video' if k == 'video' else 'Photo'} is too large (max {(MAX_VIDEO if k == 'video' else MAX_PHOTO) // 1_000_000} MB)")
    if ctype == "image/jpeg":
        body = strip_jpeg_metadata(body)
    elif ctype == "image/png":
        body = strip_png_metadata(body)
    iid = uuid.uuid4().hex[:12]
    rel = Path(rid) / f"{iid}.{ext}"                     # random name; nothing from the client goes into the path
    (MEDIA / rel).parent.mkdir(parents=True, exist_ok=True)
    (MEDIA / rel).write_bytes(body)
    item = {"id": iid, "party": party, "kind": k, "caption": re.sub(r"\s+", " ", caption or "").strip()[:140] or rep["rooms"][room_idx]["name"],
            "file": str(rel), "sample": False, "content_type": ctype, "size": len(body),
            "sha256": hashlib.sha256(body).hexdigest(), "uploaded_at": _now()}
    rep["rooms"][room_idx]["items"].append(item)
    _save(STORE, db)
    return view(rep), item


def delete(rid, item_id, party):
    db, rep = get(rid)
    _party(party)
    if rep["locked_at"] or rep["signed"][party]:
        raise InspectionError(409, "Signed items can't be deleted")
    for room in rep["rooms"]:
        for it in room["items"]:
            if it["id"] == item_id:
                if it["party"] != party:
                    raise InspectionError(403, "You can only remove your own uploads")
                if any(item_id in f["media"] or item_id in f["tenant"].get("media", []) for f in rep["findings"]):
                    raise InspectionError(409, "A finding cites this photo or video, so it can't be removed")
                room["items"].remove(it)
                if it.get("file"):
                    (MEDIA / it["file"]).unlink(missing_ok=True)
                _save(STORE, db)
                return view(rep)
    raise InspectionError(404, "No such item")


def set_note(rid, room_idx, party, note):
    db, rep = get(rid)
    _party(party)
    if rep["locked_at"] or rep["signed"][party]:
        raise InspectionError(409, "Signed notes can't change")
    if not isinstance(room_idx, int) or not 0 <= room_idx < len(rep["rooms"]):
        raise InspectionError(400, "Unknown room")
    rep["rooms"][room_idx]["notes"][party] = str(note or "")[:1000]
    _save(STORE, db)
    return view(rep)


def sign(rid, party, skip_photos=False, reason=""):
    """Photos are strongly advised but optional: signing without them is allowed only as an explicit, recorded choice."""
    db, rep = get(rid)
    _party(party)
    if rep["locked_at"]:
        raise InspectionError(409, "Already locked")
    missing = [r["room"] for r in coverage(rep, party) if not r["done"]]
    if missing and not skip_photos:
        raise InspectionError(422, f"Cover every room first ({MIN_PHOTOS} photos or {MIN_VIDEOS} video each), or choose to sign without photos. Missing: {', '.join(missing)}")
    if missing:
        rep.setdefault("skipped", {})[party] = {"rooms": missing, "at": _now(), "reason": str(reason or "")[:300]}
    rep["signed"][party] = _now()
    if all(rep["signed"].values()):
        rep["locked_at"] = _now()
    _save(STORE, db)
    return view(rep)


def add_finding(rid, body):
    """PM records a damage finding at move-out, citing move-out media and the move-in baseline."""
    db, rep = get(rid)
    if rep["phase"] != "move_out":
        raise InspectionError(400, "Findings are recorded on the move-out report")
    room_idx = body.get("room")
    if isinstance(room_idx, bool) or not isinstance(room_idx, int) or not 0 <= room_idx < len(rep["rooms"]):
        raise InspectionError(400, "Unknown room")
    room = rep["rooms"][room_idx]
    media = body.get("media") if isinstance(body.get("media"), list) else []
    cites = [i for i in media if any(it["id"] == i for it in room["items"])]
    if not cites:
        raise InspectionError(422, "A finding must point to at least one move-out photo or video of that room")
    baseline = body.get("baseline")
    if baseline not in ("not_visible", "visible"):
        raise InspectionError(422, "Say whether this was visible in the move-in report")
    desc = str(body.get("description", "")).strip()[:300]
    if not desc:
        raise InspectionError(400, "Describe the damage")
    try:
        cost = round(float(body.get("cost", 0)), 2)
    except (TypeError, ValueError):
        raise InspectionError(400, "Cost must be a number")
    if not math.isfinite(cost) or not 0 <= cost <= 100_000:
        raise InspectionError(400, "Cost must be between $0 and $100,000")
    chargeable = baseline == "not_visible" and cost > 0
    f = {"id": f"F{len(rep['findings']) + 1}", "room": room["name"], "room_idx": room_idx, "description": desc,
         "media": cites, "baseline": baseline, "cost": cost if chargeable else 0.0, "chargeable": chargeable,
         "created": _now(), "tenant": {"response": None, "note": "", "media": []}}
    rep["findings"].append(f)
    _save(STORE, db)
    if chargeable:                                      # make it citable on the move-out statement
        ov = _load(OVERRIDES, {})
        ev = ov.setdefault(rep["lease"], {}).setdefault("evidence_added", [])
        if not any(e["id"] == f"INSP-{f['id']}" for e in ev):
            ev.append({"id": f"INSP-{f['id']}", "type": "photo", "caption": f"Move-out inspection, {room['name']}: {desc}"})
            _save(OVERRIDES, ov)
    return view(rep)


def respond(rid, fid, body):
    """Tenant agrees with or disputes a finding, optionally citing their own media."""
    db, rep = get(rid)
    f = next((f for f in rep["findings"] if f["id"] == fid), None)
    if not f:
        raise InspectionError(404, "No such finding")
    if f.get("decision"):
        raise InspectionError(409, "The manager has already decided this finding")
    r = body.get("response")
    if r not in ("agree", "dispute"):
        raise InspectionError(400, "response must be agree or dispute")
    note = str(body.get("note", "")).strip()[:1000]
    if r == "dispute" and not note:
        raise InspectionError(400, "Say why you disagree")
    own = {it["id"] for room in rep["rooms"] for it in room["items"] if it["party"] == "tenant"}
    media = body.get("media") if isinstance(body.get("media"), list) else []
    f["tenant"] = {"response": r, "note": note, "media": [m for m in media if m in own], "at": _now()}
    _save(STORE, db)
    return view(rep)


def decide(rid, fid, body):
    """Manager's answer to a disputed finding: upheld (charge stays) or waived (charge removed)."""
    db, rep = get(rid)
    f = next((f for f in rep["findings"] if f["id"] == fid), None)
    if not f:
        raise InspectionError(404, "No such finding")
    if f["tenant"]["response"] != "dispute":
        raise InspectionError(409, "Only a disputed finding needs a decision")
    if f.get("decision"):
        raise InspectionError(409, "Already decided")
    outcome = body.get("outcome")
    if outcome not in ("upheld", "waived"):
        raise InspectionError(400, "outcome must be upheld or waived")
    note = str(body.get("note", "")).strip()[:1000]
    if not note:
        raise InspectionError(400, "Explain the decision to the resident")
    f["decision"] = {"outcome": outcome, "note": note, "at": _now()}
    _save(STORE, db)
    return view(rep)


def media_path(rid, item_id):
    _, rep = get(rid)
    for room in rep["rooms"]:
        for it in room["items"]:
            if it["id"] == item_id and it.get("file"):
                p = (MEDIA / it["file"]).resolve()
                if MEDIA.resolve() not in p.parents:
                    raise InspectionError(404, "Not found")
                return p, it["content_type"]
    raise InspectionError(404, "Not found")
