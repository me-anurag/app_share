"""Runs app blueprints (backend/blueprint.py) on the server.

Every write is checked here, whoever makes it (a standard screen, a custom part's code, an agent): the field types,
the rules (checks, limits, places per option, state moves by role) and the sharing rule of the collection. Computed
values are calculated over the records the person may see. Schedules fire on events (a record added or changed)
and on time (every day/week/month), as plain code with no AI, and can only notify people.
"""
import json
import re
import threading
import time
from datetime import datetime, timedelta

from fastapi import HTTPException

from . import access, runtime

TEXT_MAX = {"text": 500, "long_text": 5000}
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE = re.compile(r"^\+?[0-9 ()-]{6,20}$")

TABLES = """
CREATE TABLE IF NOT EXISTS schedule_log (
    app_id INTEGER NOT NULL REFERENCES apps(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    period TEXT NOT NULL,
    ran_at REAL NOT NULL,
    PRIMARY KEY (app_id, idx, period)
);
"""


def init(conn):
    conn.executescript(TABLES)


def blueprint_of(a):
    spec = json.loads(a["spec"])
    if spec.get("kind") != "app":
        raise HTTPException(400, "This app isn't built from a blueprint")
    return spec["blueprint"]


# --------------------------------------------------------------------------- values

def _bad(label, why):
    raise HTTPException(400, f"{label}: {why}")


def _value(conn, a, f, v, user, guest):
    """Check and normalise one field value. Returns the stored value (None when empty)."""
    t, label = f["type"], f["label"]
    if v is None or v == "" or v == []:
        return None
    if t in ("text", "long_text"):
        v = str(v).strip()
        if len(v) > TEXT_MAX[t]:
            _bad(label, f"at most {TEXT_MAX[t]} characters")
        return v or None
    if t in ("number", "money", "rating"):
        try:
            n = float(v)
        except (TypeError, ValueError):
            _bad(label, "must be a number")
        if t == "rating" or (t == "number" and n.is_integer()):
            n = int(n) if n.is_integer() else n
        if t == "rating" and not float(n).is_integer():
            _bad(label, "must be a whole number")
        if t == "money":
            n = round(n, 2)
        if f.get("min") is not None and n < f["min"]:
            _bad(label, f"must be at least {f['min']}")
        if f.get("max") is not None and n > f["max"]:
            _bad(label, f"must be at most {f['max']}")
        return n
    if t in ("date", "time", "datetime"):
        fmt = {"date": "%Y-%m-%d", "time": "%H:%M", "datetime": "%Y-%m-%dT%H:%M"}[t]
        try:
            datetime.strptime(str(v)[:16 if t == "datetime" else 10 if t == "date" else 5], fmt)
        except ValueError:
            _bad(label, f"must be a {t}")
        return str(v)[:16 if t == "datetime" else 10 if t == "date" else 5]
    if t == "choice":
        if v not in f["options"]:
            _bad(label, f"choose one of: {', '.join(f['options'])}")
        return v
    if t == "multi_choice":
        vals = v if isinstance(v, list) else [v]
        bad = [x for x in vals if x not in f["options"]]
        if bad:
            _bad(label, f"not an option: {', '.join(map(str, bad))}")
        return list(dict.fromkeys(vals))
    if t == "yes_no":
        if not isinstance(v, bool):
            _bad(label, "must be yes or no")
        return v
    if t == "email":
        if not EMAIL.match(str(v)):
            _bad(label, "must be an email address")
        return str(v).strip()
    if t == "phone":
        if not PHONE.match(str(v)):
            _bad(label, "must be a phone number")
        return str(v).strip()
    if t == "url":
        if not re.match(r"^https?://\S+$", str(v)):
            _bad(label, "must be a link starting with http:// or https://")
        return str(v)
    if t == "person":
        ids = {p["id"] for p in people(conn, a)}
        try:
            pid = int(v)
        except (TypeError, ValueError):
            _bad(label, "must be one of the people in this app")
        if pid not in ids:
            _bad(label, "must be one of the people in this app")
        return pid
    if t == "link":
        try:
            rid = int(v)
        except (TypeError, ValueError):
            _bad(label, "must be one of the records it links to")
        visible = {r["id"] for r in runtime.list_records(conn, a, user, guest, f["to"])}
        if rid not in visible:
            _bad(label, "must be one of the records it links to")
        return rid
    return v


def clean_record(conn, a, col, data, user, guest, old=None):
    """Field-by-field check of a record. old: the record's current data on an edit (unchanged fields kept)."""
    if not isinstance(data, dict):
        raise HTTPException(400, "A record must be an object")
    fields = blueprint_of(a)["data"][col]["fields"]
    unknown = [k for k in data if k not in fields]
    if unknown:
        raise HTTPException(400, f"Unknown fields: {', '.join(unknown)}")
    out = dict(old or {})
    for name, f in fields.items():
        if name in data:
            out[name] = _value(conn, a, f, data[name], user, guest)
        elif old is None and "default" in f:
            out[name] = _value(conn, a, f, f["default"], user, guest)
        if f.get("required") and out.get(name) in (None, "", []):
            _bad(f["label"], "is required")
    return {k: v for k, v in out.items() if v is not None}


# --------------------------------------------------------------------------- conditions and computed values

def _cmp(value, op, target):
    if op == "empty":
        return value in (None, "", [])
    if op == "not_empty":
        return value not in (None, "", [])
    if value is None:
        return op == "!="
    if op == "contains":
        return target in value if isinstance(value, (list, str)) else False
    if op == "in":
        return value in (target or [])
    try:
        if op in (">", ">=", "<", "<=") and isinstance(target, (int, float)):
            value = float(value)
        return {"=": value == target, "!=": value != target, ">": value > target, ">=": value >= target,
                "<": value < target, "<=": value <= target}[op]
    except (TypeError, ValueError, KeyError):
        return False


def holds(cond, record, by=None, created=None):
    if not cond:
        return True
    if "all" in cond:
        return all(holds(c, record, by, created) for c in cond["all"])
    if "any" in cond:
        return any(holds(c, record, by, created) for c in cond["any"])
    f = cond["field"]
    v = by if f == "_by" else created if f == "_created" else record.get(f)
    if "other" in cond:                              # two fields of the record; nothing to compare if either is empty
        o = record.get(cond["other"])
        if v in (None, "") or o in (None, ""):
            return True
        return _cmp(v, cond["op"], o)
    return _cmp(v, cond["op"], cond.get("value"))


def period_key(value, period):
    """The day / week / month / year a date (YYYY-MM-DD…) or a timestamp falls in, as a readable sortable key."""
    if value in (None, ""):
        return None
    try:
        d = datetime.fromtimestamp(value) if isinstance(value, (int, float)) else datetime.strptime(str(value)[:10], "%Y-%m-%d")
    except (ValueError, OSError):
        return None
    return {"day": d.strftime("%Y-%m-%d"), "week": d.strftime("%G-W%V"), "month": d.strftime("%Y-%m"), "year": d.strftime("%Y")}[period]


def computed(conn, a, user, guest):
    """Every computed value of the app, over the records this person may see."""
    bp = blueprint_of(a)
    cache, out = {}, {}
    for name, c in bp["rules"]["computed"].items():
        col = c["collection"]
        if col not in cache:
            try:
                cache[col] = runtime.list_records(conn, a, user, guest, col)
            except HTTPException:
                cache[col] = []
        rows = [r for r in cache[col] if holds(c.get("where"), r["data"], r["by"], r["created"])]

        def agg(rs):
            if c["aggregate"] == "count":
                return len(rs)
            vals = [float(r["data"][c["field"]]) for r in rs if isinstance(r["data"].get(c["field"]), (int, float))]
            if not vals:
                return None if c["aggregate"] != "sum" else 0
            v = {"sum": sum, "avg": lambda x: sum(x) / len(x), "min": min, "max": max}[c["aggregate"]](vals)
            return round(v, 2)
        if c.get("group_by"):
            groups = {}
            for r in rows:
                key = r["by"] if c["group_by"] == "_by" else r["created"] if c["group_by"] == "_created" else r["data"].get(c["group_by"])
                if c.get("period"):
                    key = period_key(key, c["period"])
                if isinstance(key, list):
                    for k in key:
                        groups.setdefault(str(k), []).append(r)
                elif key not in (None, ""):
                    groups.setdefault(str(key), []).append(r)
            out[name] = {"label": c["label"], "groups": {k: agg(v) for k, v in groups.items()}}
        else:
            out[name] = {"label": c["label"], "value": agg(rows)}
    return out


# --------------------------------------------------------------------------- the rules on every write

def window_state(win, now=None):
    """'open', ('not_yet', opens_at) or ('closed', closes_at) for one opening-times rule."""
    now = (now or datetime.now()).strftime("%Y-%m-%dT%H:%M")
    if win.get("opens_at") and now < win["opens_at"]:
        return ("not_yet", win["opens_at"])
    if win.get("closes_at") and now >= win["closes_at"]:
        return ("closed", win["closes_at"])
    return "open"


def _nice(dt):
    return datetime.strptime(dt, "%Y-%m-%dT%H:%M").strftime("%a %d %b %Y, %H:%M")


def _rules_on_write(conn, a, col, rec, role, user, guest, old=None, record_id=None, record_mine=True):
    bp = blueprint_of(a)
    rules = bp["rules"]
    if not access.at_least(role if role != "guest" else "submitter", "editor"):       # the owner and editors may always fix things
        for win in rules.get("windows", []):
            if win["collection"] == col:
                st = window_state(win)
                if st != "open":
                    raise HTTPException(400, f"This opens on {_nice(st[1])}" if st[0] == "not_yet" else f"This closed on {_nice(st[1])}")
    for st in rules["states"]:
        if st["collection"] != col:
            continue
        f = st["field"]
        if old is None:
            rec[f] = st["start"]                            # every new record starts in the start state
        elif rec.get(f) != old.get(f):
            matching = [m for m in st["moves"] if m["from"] == old.get(f) and m["to"] == rec.get(f)]
            if not matching:
                raise HTTPException(400, f"{bp['data'][col]['fields'][f]['label']} can't change from {old.get(f)} to {rec.get(f)}")
            # the same move may be listed for several kinds of people: any one of them that fits allows it
            ok = any(record_mine if m["who"] == "record_owner" else role == "owner" if m["who"] == "owner"
                     else True if m["who"] == "guest" else access.at_least(role if role != "guest" else "submitter", m["who"]) for m in matching)
            if not ok:
                raise HTTPException(403, f"You can't move this from {old.get(f)} to {rec.get(f)}")
    for chk in rules["checks"]:
        if chk["collection"] == col and not holds(chk["must"], rec):
            raise HTTPException(400, chk["message"])
    rows = None
    for lim in rules["limits"]:
        if lim["collection"] != col:
            continue
        if rows is None:
            rows = conn.execute("SELECT id, owner_user, owner_guest, data FROM records WHERE app_id = ? AND collection = ?", (a["id"], col)).fetchall()
        others = [r for r in rows if r["id"] != record_id]
        if old is None and lim.get("max_total") and len(others) >= lim["max_total"]:
            raise HTTPException(400, "This is full: no more places")
        if old is None and lim.get("max_per_person"):
            mine = [r for r in others if (user and r["owner_user"] == user["id"]) or (not user and r["owner_guest"] == guest)]
            if len(mine) >= lim["max_per_person"]:
                raise HTTPException(400, f"You can add at most {lim['max_per_person']}")
        po = lim.get("per_option")
        if po:
            choice = rec.get(po["field"])
            places = po["places"].get(choice)
            if places and (old is None or old.get(po["field"]) != choice):
                taken = sum(1 for r in others if json.loads(r["data"]).get(po["field"]) == choice)
                if taken >= places:
                    raise HTTPException(400, f"{choice} is full")
    return rec


def add(conn, a, user, guest, col, data):
    role = runtime.who(conn, a, user, guest)
    rule = runtime._collection(runtime.spec_of(a), col)
    if not runtime._can(rule, role, "add", True):
        raise HTTPException(403, "You can't add to this")
    rec = clean_record(conn, a, col, data, user, guest)
    rec = _rules_on_write(conn, a, col, rec, role, user, guest)
    out = runtime.add_record(conn, a, user, guest, col, rec)
    fire(conn, a, "added", col, out, user, guest)
    return out


def edit(conn, a, user, guest, col, rid, data):
    role = runtime.who(conn, a, user, guest)
    rule = runtime._collection(runtime.spec_of(a), col)
    r = runtime._record(conn, a, col, rid)
    mine = bool(runtime._mine(r, user, guest))
    old = json.loads(r["data"])
    # who may change a record: its sharing rule, or (for a state move) the state's own rule
    can_edit = runtime._can(rule, role, "edit", mine)
    rec = clean_record(conn, a, col, data, user, guest, old=old)
    state_fields = {s["field"] for s in blueprint_of(a)["rules"]["states"] if s["collection"] == col}
    only_state = set(k for k in rec if rec.get(k) != old.get(k)) <= state_fields and any(rec.get(f) != old.get(f) for f in state_fields)
    if not can_edit and not only_state:
        raise HTTPException(403, "You can't change this record")
    rec = _rules_on_write(conn, a, col, rec, role, user, guest, old=old, record_id=rid, record_mine=mine)
    conn.execute("UPDATE records SET data = ?, updated_at = ? WHERE id = ?", (runtime._clean(rec), time.time(), rid))
    out = runtime._out(conn, runtime._record(conn, a, col, rid), user, guest)
    fire(conn, a, "changed", col, out, user, guest)
    return out


def remove(conn, a, user, guest, col, rid):
    return runtime.delete_record(conn, a, user, guest, col, rid)


# --------------------------------------------------------------------------- people and schedules

def people(conn, a):
    """People who can take part: the owner and everyone the app is shared with (directly or through a group)."""
    rows = conn.execute("""
        SELECT u.id, u.name FROM users u WHERE u.id = ?
        UNION SELECT u.id, u.name FROM permissions p JOIN users u ON u.id = p.principal_id WHERE p.app_id = ? AND p.principal_type = 'user'
        UNION SELECT u.id, u.name FROM permissions p JOIN group_members gm ON gm.group_id = p.principal_id JOIN users u ON u.id = gm.user_id
              WHERE p.app_id = ? AND p.principal_type = 'group' ORDER BY 2""", (a["owner_id"], a["id"], a["id"])).fetchall()
    return [dict(r) for r in rows]


def _recipients(conn, a, who, record=None, collection=None):
    if who == "owner":
        return {a["owner_id"]}
    if who == "editors":
        ids = {a["owner_id"]}
        for p in people(conn, a):
            if access.at_least(access.effective_role(conn, a, p["id"]), "editor"):
                ids.add(p["id"])
        return ids
    if who == "members":
        return {p["id"] for p in people(conn, a)}
    if who == "record_owner":
        if not record:
            return set()
        row = conn.execute("SELECT owner_user FROM records WHERE id = ?", (record["id"],)).fetchone()
        return {row["owner_user"]} if row and row["owner_user"] else set()
    if who == "not_yet_added":                          # the people it's for who haven't added anything (not the owner)
        added = {r["owner_user"] for r in conn.execute("SELECT owner_user FROM records WHERE app_id = ? AND collection = ?", (a["id"], collection))}
        return {p["id"] for p in people(conn, a)} - added - {a["owner_id"]}
    return set()


def _notify(conn, a, ids, message):
    title = json.loads(a["spec"])["blueprint"]["title"]
    for uid in ids:
        conn.execute("INSERT INTO notifications (user_id, app_id, kind, title, body) VALUES (?, ?, 'app', ?, ?)", (uid, a["id"], title, message))
    return len(ids)


def fire(conn, a, event, col, record, user, guest):
    """Schedules that react to a record being added or changed."""
    if a["status"] == "draft":
        return 0
    sent = 0
    for s in blueprint_of(a)["schedules"]:
        w = s["when"]
        if w.get("on") == event and w.get("collection") == col and holds(w.get("if"), record["data"]):
            ids = _recipients(conn, a, s["do"]["who"], record, s["do"].get("collection"))
            if user:
                ids.discard(user["id"])                  # don't notify people about their own action
            sent += _notify(conn, a, ids, s["do"]["message"])
    return sent


def _period(w, now):
    """The current period key for a timed schedule, or None if it isn't due yet today."""
    hh, mm = map(int, w["at"].split(":"))
    if (now.hour, now.minute) < (hh, mm):
        return None
    if w["every"] == "day":
        return now.strftime("%Y-%m-%d")
    if w["every"] == "week":
        if now.strftime("%A").lower() != w["day"]:
            return None
        return now.strftime("%G-W%V")
    return now.strftime("%Y-%m")                         # month: on the first day it's due


def _before_close(bp, w, now):
    """Due once, from `before_close` hours before the collection closes until it closes."""
    closes = next((x.get("closes_at") for x in bp["rules"].get("windows", []) if x["collection"] == w["collection"]), None)
    if not closes:
        return None
    end = datetime.strptime(closes, "%Y-%m-%dT%H:%M")
    if end - timedelta(hours=w["before_close"]) <= now < end:
        return f"before-close:{closes}"
    return None


def run_due(conn, now=None):
    """Timed schedules of published blueprint apps, each at most once per period. Returns what was sent."""
    now = now or datetime.now()
    done = []
    for a in conn.execute("SELECT * FROM apps WHERE status = 'published'").fetchall():
        spec = json.loads(a["spec"])
        if spec.get("kind") != "app":
            continue
        for i, s in enumerate(spec["blueprint"]["schedules"]):
            w = s["when"]
            if "before_close" in w:
                period = _before_close(spec["blueprint"], w, now)
            elif "every" not in w:
                continue
            else:
                period = _period(w, now)
            if not period:
                continue
            if conn.execute("SELECT 1 FROM schedule_log WHERE app_id = ? AND idx = ? AND period = ?", (a["id"], i, period)).fetchone():
                continue
            conn.execute("INSERT INTO schedule_log (app_id, idx, period, ran_at) VALUES (?, ?, ?, ?)", (a["id"], i, period, time.time()))
            n = _notify(conn, a, _recipients(conn, a, s["do"]["who"], None, s["do"].get("collection")), s["do"]["message"])
            done.append((a["id"], i, period, n))
            from . import monitor
            monitor.bump("schedule_runs")
    conn.commit()
    return done


def start_scheduler(get_conn):
    def loop():
        while True:
            time.sleep(60)
            try:
                conn = get_conn()
                try:
                    run_due(conn)
                finally:
                    conn.close()
            except Exception as e:  # noqa: BLE001  the scheduler must never die
                print("app schedules:", e)
    threading.Thread(target=loop, daemon=True, name="app-schedules").start()
