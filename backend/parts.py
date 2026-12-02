"""The parts store: apps that worked become starting points for the next similar request. Plain code, no AI.

Two kinds of part, both kept per workspace and only ever read by the build team:
  app      the blueprint of a shared app whose current version passed the Tester (structure only: collections,
           fields, rules, schedules, screens — never records, people or who it's shared with)
  custom   a custom screen part the Code agent wrote, which passed its browser test, with the data shape it needs

The Planner looks here first (find_parts). If a stored app fits, it starts from it and briefs only the agents whose
part must change; the Screens agent reuses a stored custom part instead of asking the Code agent for a new one.
Either way the result goes through the Validator and the Tester again before it is saved. A part is removed with
its app, and is refreshed when the app is changed.
"""
import copy
import json
import math
import re
import time

TABLES = """
CREATE TABLE IF NOT EXISTS parts (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,                       -- app | custom
    title TEXT NOT NULL,
    about TEXT NOT NULL DEFAULT '',
    words TEXT NOT NULL,                      -- what it is searched by
    body TEXT NOT NULL,                       -- the blueprint, or {code, uses, shapes}
    source_app INTEGER REFERENCES apps(id) ON DELETE CASCADE,
    checks INTEGER NOT NULL DEFAULT 0,        -- the Tester's checks (app) or 1 (custom: passed the browser test)
    uses INTEGER NOT NULL DEFAULT 0,          -- times it was a starting point
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE (kind, source_app, title)
);
"""

STOP = set("""a an and are as at be by for from has have i in is it its me my of on or our so that the their them this to
up us we what when where which who will with you your app apps want need make let lets can should would like each every
some any all one two also just get people person""".split())


def init(conn):
    conn.executescript(TABLES)


def _words(text):
    out = []
    for w in re.findall(r"[a-z][a-z0-9]+", str(text).lower()):
        if len(w) < 3 or w in STOP:
            continue
        for suf in ("ing", "es", "s"):                 # a light stem: "tasks" ~ "task", "bookings" ~ "book"
            if w.endswith(suf) and len(w) - len(suf) >= 3:
                w = w[: -len(suf)]
                break
        out.append(w)
    return out


def _app_text(bp):
    bits = [bp.get("title", ""), bp.get("description", "")]
    for name, c in bp["data"].items():
        bits += [name, c.get("about", "")] + [f.get("label", "") for f in c["fields"].values()]
        bits += [o for f in c["fields"].values() for o in f.get("options", [])][:30]
    bits += [c.get("label", "") for c in bp["rules"]["computed"].values()]
    bits += [s["title"] for s in bp["screens"]]
    return " ".join(bits)


def summary(bp):
    """What the Planner reads about a stored app: enough to judge the fit."""
    r = bp["rules"]
    return {"collections": {n: {"sharing": c["sharing"], "fields": [f"{f['label']} ({f['type']})" for f in c["fields"].values()][:15]}
                            for n, c in bp["data"].items()},
            "rules": {k: len(v) for k, v in r.items() if v},
            "schedules": len(bp["schedules"]), "screens": [f"{s['title']} (for {', '.join(s['for'])})" for s in bp["screens"]]}


def offer(conn, app_id):
    """Add or refresh the parts an app provides: when it is shared and its current version passed the Tester."""
    from . import tester
    a = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
    if not a or a["status"] == "draft":
        return 0
    spec = json.loads(a["spec"])
    if spec.get("kind") != "app":
        return 0
    rep = tester.latest(conn, app_id)
    if not rep or not rep["passed"]:
        return 0
    bp = spec["blueprint"]
    now = time.time()
    n = 0

    def put(kind, title, about, words, body, checks):
        conn.execute("""INSERT INTO parts (kind, title, about, words, body, source_app, checks, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(kind, source_app, title) DO UPDATE SET about = excluded.about, words = excluded.words,
                        body = excluded.body, checks = excluded.checks, updated_at = excluded.updated_at""",
                     (kind, title, about, " ".join(_words(words)), json.dumps(body, ensure_ascii=False), app_id, checks, now, now))

    conn.execute("DELETE FROM parts WHERE source_app = ? AND kind = 'app' AND title != ?", (app_id, bp["title"]))
    put("app", bp["title"], bp.get("description", ""), _app_text(bp), bp, rep["checks"])
    n += 1
    for s in bp["screens"]:
        for p in s["parts"]:
            if p["type"] == "custom" and p.get("code"):
                shapes = {c: {"sharing": bp["data"][c]["sharing"], "fields": {k: f["type"] for k, f in bp["data"][c]["fields"].items()}}
                          for c in p.get("uses", []) if c in bp["data"]}
                title = p.get("title") or "Custom part"
                put("custom", title, f"in “{bp['title']}”", f"{title} {' '.join(shapes)} {' '.join(k for s_ in shapes.values() for k in s_['fields'])}",
                    {"code": p["code"], "uses": p.get("uses", []), "shapes": shapes}, 1)
                n += 1
    return n


def search(conn, need, kind="app", k=3, exclude_app=None):
    """The stored parts closest to a need, best first: word overlap weighted by how rare each word is."""
    rows = conn.execute("SELECT * FROM parts WHERE kind = ?", (kind,)).fetchall()
    if not rows:
        return []
    docs = [(r, set(r["words"].split())) for r in rows if r["source_app"] != exclude_app]
    df = {}
    for _, ws in docs:
        for w in ws:
            df[w] = df.get(w, 0) + 1
    q = set(_words(need))
    scored = []
    for r, ws in docs:
        hit = q & ws
        score = sum(math.log(1 + len(docs) / df[w]) for w in hit)
        if hit:
            scored.append((score, len(hit), r))
    scored.sort(key=lambda x: (-x[0], -x[2]["uses"], -x[2]["updated_at"]))
    return [(s, h, r) for s, h, r in scored[:k]]


def find_apps(conn, need, exclude_app=None):
    out = []
    for score, hits, r in search(conn, need, "app", 3, exclude_app):
        bp = json.loads(r["body"])
        out.append({"part_id": r["id"], "title": r["title"], "about": r["about"], "matched_words": hits, "used": r["uses"],
                    "tested": f"{r['checks']} checks passed", **summary(bp)})
    return out


def start_from(conn, part_id):
    """A stored app's sections, ready to be the draft. Opening times and reminders before closing are left out:
    their dates belonged to the other app."""
    r = conn.execute("SELECT * FROM parts WHERE id = ? AND kind = 'app'", (part_id,)).fetchone()
    if not r:
        return None, None
    bp = copy.deepcopy(json.loads(r["body"]))
    dropped = bool(bp["rules"].get("windows")) or any("before_close" in s["when"] for s in bp["schedules"])
    bp["rules"]["windows"] = []
    bp["schedules"] = [s for s in bp["schedules"] if "before_close" not in s["when"]]
    return {"data": {"collections": bp["data"]}, "rules": bp["rules"], "schedules": bp["schedules"], "screens": bp["screens"],
            "title": bp["title"], "dropped_dates": dropped}, r


def used(conn, part_id):
    conn.execute("UPDATE parts SET uses = uses + 1 WHERE id = ?", (part_id,))


def find_custom(conn, need, data):
    """Stored custom parts whose data shape the draft has (same collection and field names and types), best first."""
    cols = (data or {}).get("collections") or data or {}
    out = []
    for score, hits, r in search(conn, need, "custom", 8):
        body = json.loads(r["body"])
        fits = all(c in cols and all(cols[c]["fields"].get(f, {}).get("type") == t for f, t in sh["fields"].items())
                   for c, sh in body["shapes"].items())
        if fits:
            out.append({"part_id": r["id"], "title": r["title"], "about": r["about"], "uses": body["uses"], "used": r["uses"]})
    return out[:3]


def custom_code(conn, part_id):
    r = conn.execute("SELECT * FROM parts WHERE id = ? AND kind = 'custom'", (part_id,)).fetchone()
    return json.loads(r["body"]) if r else None
