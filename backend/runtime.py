"""The AppShare runtime: apps that run inside AppShare and keep their data here.

An app of kind "program" brings its own screens and logic (HTML + JavaScript) and declares its data as collections.
It never stores data, signs people in or decides who sees what: it asks the platform through a small SDK, and the
server enforces one sharing rule per collection on every read and write. So any app behaves correctly when it is
shared, whatever it does.

Rules (who can do what with the records of one collection):
  solo      only the creator (and editors) read and write: a private app or private part of an app
  collect   anyone with access adds records and sees their own; the creator, editors and viewers see everyone's
  shared    everyone with access reads all records and adds; each edits their own; editors edit all
  announce  everyone with access reads; only the creator and editors write

The program's code runs in the browser in a sandboxed frame with no network access (see frontend/run.html); its only
way out is a message to the host page, which calls the API below with the person's own session.
"""
import json
import re
import time

from fastapi import HTTPException

from . import access

RULES = ("solo", "collect", "shared", "announce")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_HTML = 200_000            # characters of program code
MAX_COLLECTIONS = 20
MAX_RECORD = 20_000           # characters of one record's JSON
MAX_RECORDS = 5_000           # records per app

TABLES = """
CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY,
    app_id INTEGER NOT NULL REFERENCES apps(id) ON DELETE CASCADE,
    collection TEXT NOT NULL,
    owner_user INTEGER REFERENCES users(id) ON DELETE SET NULL,
    owner_guest TEXT,                  -- device key of a guest on a public link
    data TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS records_app ON records (app_id, collection, id);
-- the name a guest (no account) gave once; every app on this device shows it
CREATE TABLE IF NOT EXISTS guest_names (
    guest_key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


def init(conn):
    conn.executescript(TABLES)


# --------------------------------------------------------------------------- the program part of a spec

def validate_program(raw):
    """Check the program part of a spec. Returns (clean, errors)."""
    errors = []
    prog = raw.get("program") if isinstance(raw.get("program"), dict) else {}
    html = str(prog.get("html") or "")
    if not html.strip():
        errors.append("program.html is required: the app's screens and logic")
    if len(html) > MAX_HTML:
        errors.append(f"program.html is too long ({len(html)} characters, at most {MAX_HTML})")
    if re.search(r"<script[^>]+\bsrc\s*=", html, re.I) or re.search(r"<link[^>]+\bhref\s*=\s*[\"']?https?:", html, re.I):
        errors.append("program.html may not load outside scripts or styles; everything must be inline")
    data = raw.get("data") if isinstance(raw.get("data"), dict) else {}
    cols = {}
    if len(data) > MAX_COLLECTIONS:
        errors.append(f"at most {MAX_COLLECTIONS} data collections")
    for name, c in list(data.items())[:MAX_COLLECTIONS]:
        c = c if isinstance(c, dict) else {"rule": c}
        if not NAME_RE.match(str(name)):
            errors.append(f"collection name '{name}' must be lowercase letters, digits or _ and start with a letter")
            continue
        rule = str(c.get("rule") or "").lower()
        if rule not in RULES:
            errors.append(f"collection '{name}': rule must be one of {', '.join(RULES)}")
            continue
        cols[name] = {"rule": rule, "about": str(c.get("about") or "")[:200]}
    if not cols:
        errors.append("declare at least one data collection with its sharing rule")
    errors.extend(static_problems(html, cols))
    return {"html": html, "version": int(prog.get("version") or 1)}, cols, errors


# Things the sandbox blocks anyway; refusing them up front gives a clear reason instead of an app that breaks.
FORBIDDEN = [
    (r"\bfetch\s*\(|XMLHttpRequest|WebSocket|EventSource|navigator\.sendBeacon", "the app may not use the network; all data goes through appshare"),
    (r"localStorage|sessionStorage|indexedDB|document\.cookie", "the app may not use browser storage or cookies; save data with appshare.add/update"),
    (r"\beval\s*\(|new\s+Function\s*\(", "eval and new Function are not allowed"),
    (r"<iframe|<object|<embed", "the app may not embed other pages"),
]


def static_problems(html, cols):
    out = []
    for pattern, why in FORBIDDEN:
        if re.search(pattern, html):
            out.append(f"program.html: {why}")
    used = set(re.findall(r"appshare\.(?:list|add|update|remove)\(\s*[\"'`]([^\"'`]+)[\"'`]", html))
    unknown = sorted(u for u in used if u not in cols)
    if unknown and cols:
        out.append(f"program.html uses collections that are not declared: {', '.join(unknown)}")
    return out


# --------------------------------------------------------------------------- the rules

MANAGE = "editor"          # editors (and the owner) manage every record


def _can(rule, role, action, mine):
    """action: read_all | read_own | add | edit (with mine = the record is the person's own)."""
    manager = access.at_least(role, MANAGE)
    if rule == "solo":
        return manager
    if rule == "announce":
        return manager or (action in ("read_all", "read_own"))
    if rule == "collect":
        if action == "read_all":
            return access.at_least(role, "viewer")
        if action == "edit":
            return manager or mine
        return True                     # read_own, add
    if rule == "shared":
        if action == "edit":
            return manager or mine
        return True                     # read_all, read_own, add
    return False


def who(conn, a, user, guest_key):
    """The person's role on this app, or raise. Guests count as submitters on public links."""
    if user:
        role = access.effective_role(conn, a, user["id"])
        if not role and a["link_access"] == "public" and a["status"] != "draft":
            role = "submitter"
    else:
        role = "submitter" if a["link_access"] == "public" and a["status"] != "draft" and guest_key else None
    if not role:
        raise HTTPException(404 if not user else 403, "App not found" if not user else "You don't have access to this app")
    return role


def program_of(a):
    spec = json.loads(a["spec"])
    if spec.get("kind") != "program":
        raise HTTPException(400, "This app doesn't run code")
    return spec


def spec_of(a):
    """The spec of an app that keeps records here: a program or a blueprint app."""
    spec = json.loads(a["spec"])
    if spec.get("kind") not in ("program", "app"):
        raise HTTPException(400, "This app doesn't keep records this way")
    return spec


def collections_of(spec):
    """{collection: sharing rule} for a program or a blueprint app."""
    if spec.get("kind") == "app":
        return {k: v["sharing"] for k, v in spec["blueprint"]["data"].items()}
    return {k: v["rule"] for k, v in (spec.get("data") or {}).items()}


def guest_name(conn, guest_key):
    row = conn.execute("SELECT name FROM guest_names WHERE guest_key = ?", (guest_key,)).fetchone() if guest_key else None
    return row["name"] if row else None


def set_guest_name(conn, guest_key, name):
    name = " ".join(str(name or "").split())[:60]
    if not guest_key or not name:
        raise HTTPException(400, "A name is needed")
    conn.execute("INSERT INTO guest_names (guest_key, name, updated_at) VALUES (?, ?, ?) "
                 "ON CONFLICT(guest_key) DO UPDATE SET name = excluded.name, updated_at = excluded.updated_at", (guest_key, name, time.time()))
    return name


def _mine(r, user, guest_key):
    return (user and r["owner_user"] == user["id"]) or (not user and guest_key and r["owner_guest"] == guest_key)


def _out(conn, r, user, guest_key):
    by = None
    if r["owner_user"]:
        row = conn.execute("SELECT name FROM users WHERE id = ?", (r["owner_user"],)).fetchone()
        by = row["name"] if row else None
    if not by and r["owner_guest"]:
        by = guest_name(conn, r["owner_guest"]) or "Guest"
    return {"id": r["id"], "data": json.loads(r["data"]), "mine": bool(_mine(r, user, guest_key)), "by": by,
            "created": r["created_at"], "updated": r["updated_at"]}


def _collection(spec, name):
    rule = collections_of(spec).get(name)
    if not rule:
        raise HTTPException(404, f"No collection '{name}' in this app")
    return rule


def _clean(data):
    if not isinstance(data, dict):
        raise HTTPException(400, "A record must be an object")
    text = json.dumps(data, ensure_ascii=False)
    if len(text) > MAX_RECORD:
        raise HTTPException(400, f"A record may be at most {MAX_RECORD} characters")
    return text


def meta(conn, a, user, guest_key):
    role = who(conn, a, user, guest_key)
    spec = spec_of(a)
    return {"title": spec["title"], "description": spec.get("description", ""), "version": (spec.get("program") or {}).get("version", 1),
            "me": {"name": user["name"] if user else (guest_name(conn, guest_key) or "Guest"), "role": role, "signed_in": bool(user),
                   "named": bool(user) or bool(guest_name(conn, guest_key))},
            "collections": collections_of(spec)}


def list_records(conn, a, user, guest_key, name):
    role = who(conn, a, user, guest_key)
    rule = _collection(spec_of(a), name)
    rows = conn.execute("SELECT * FROM records WHERE app_id = ? AND collection = ? ORDER BY id", (a["id"], name)).fetchall()
    if _can(rule, role, "read_all", False):
        keep = rows
    elif _can(rule, role, "read_own", True):
        keep = [r for r in rows if _mine(r, user, guest_key)]
    else:
        raise HTTPException(403, "You can't see this data")
    return [_out(conn, r, user, guest_key) for r in keep]


def add_record(conn, a, user, guest_key, name, data):
    role = who(conn, a, user, guest_key)
    rule = _collection(spec_of(a), name)
    if not _can(rule, role, "add", True):
        raise HTTPException(403, "You can't add to this")
    if conn.execute("SELECT COUNT(*) FROM records WHERE app_id = ?", (a["id"],)).fetchone()[0] >= MAX_RECORDS:
        raise HTTPException(400, "This app has reached its storage limit")
    now = time.time()
    cur = conn.execute("INSERT INTO records (app_id, collection, owner_user, owner_guest, data, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (a["id"], name, user["id"] if user else None, None if user else guest_key, _clean(data), now, now))
    r = conn.execute("SELECT * FROM records WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _out(conn, r, user, guest_key)


def _record(conn, a, name, rid):
    r = conn.execute("SELECT * FROM records WHERE id = ? AND app_id = ? AND collection = ?", (rid, a["id"], name)).fetchone()
    if not r:
        raise HTTPException(404, "Record not found")
    return r


def edit_record(conn, a, user, guest_key, name, rid, data):
    role = who(conn, a, user, guest_key)
    rule = _collection(spec_of(a), name)
    r = _record(conn, a, name, rid)
    if not _can(rule, role, "edit", _mine(r, user, guest_key)):
        raise HTTPException(403, "You can't change this record")
    conn.execute("UPDATE records SET data = ?, updated_at = ? WHERE id = ?", (_clean(data), time.time(), rid))
    return _out(conn, _record(conn, a, name, rid), user, guest_key)


def delete_record(conn, a, user, guest_key, name, rid):
    role = who(conn, a, user, guest_key)
    rule = _collection(spec_of(a), name)
    r = _record(conn, a, name, rid)
    if not _can(rule, role, "edit", _mine(r, user, guest_key)):
        raise HTTPException(403, "You can't delete this record")
    conn.execute("DELETE FROM records WHERE id = ?", (rid,))
    return {"ok": True}
