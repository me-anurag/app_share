"""The app blueprint: one structured description of an app, made of the five parts every app has.

    data       collections of records: fields, types, links between collections, and who sees what (sharing rule)
    rules      what must always hold and what is calculated: checks, limits, states with who may change them,
               computed values (totals, counts, averages, per-person figures), and opening times (when people
               may add or change records: from / until a date and time)
    screens    what each kind of person sees and does, built from standard parts (form, list, table, summary,
               chart, board, calendar, text) or, where nothing standard fits, a custom part (sandboxed code)
    sharing    who the app is for (set when sharing) and which roles see which screens
    schedules  what happens on its own: every day/week, at the deadline, or when something is added/changed

Agents write the sections; this module checks each section and the links between them; the platform runs the
result. Rules and calculations are structured data, not code, so the server can enforce them for any app.
"""
import re
from datetime import datetime

from .runtime import RULES as SHARING_RULES

NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
ROLES = ("owner", "editor", "viewer", "submitter", "guest")
FIELD_TYPES = ("text", "long_text", "number", "money", "date", "time", "datetime", "choice", "multi_choice",
               "yes_no", "rating", "email", "phone", "url", "person", "link")
AGGREGATES = ("count", "sum", "avg", "min", "max")
PERIODS = ("day", "week", "month", "year")
COMPARE = ("=", "!=", ">", ">=", "<", "<=", "in", "contains", "empty", "not_empty")
PART_TYPES = ("form", "list", "table", "summary", "chart", "board", "calendar", "text", "custom")
CHARTS = ("bar", "line", "pie")
EVERY = ("day", "week", "month")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
ACTIONS = ("notify",)
NOTIFY_WHO = ("owner", "editors", "members", "record_owner", "not_yet_added")
DT = "%Y-%m-%dT%H:%M"
LIMITS = {"collections": 20, "fields": 40, "screens": 12, "parts": 20, "rules": 60, "schedules": 20, "options": 60}


class _Errors(list):
    def at(self, where, msg):
        self.append(f"{where}: {msg}")


def _name(e, where, n):
    if not isinstance(n, str) or not NAME.match(n):
        e.at(where, f"'{n}' must be lowercase letters, digits or _, starting with a letter")
        return False
    return True


# --------------------------------------------------------------------------- data

def _field(e, where, f, collections):
    if not isinstance(f, dict):
        e.at(where, "must be an object")
        return None
    t = f.get("type")
    if t not in FIELD_TYPES:
        e.at(where, f"type '{t}' is not one of {', '.join(FIELD_TYPES)}")
        return None
    out = {"type": t, "label": str(f.get("label") or "").strip()[:120], "required": bool(f.get("required"))}
    if not out["label"]:
        e.at(where, "needs a label people will read")
    if t in ("choice", "multi_choice"):
        opts = [str(o).strip()[:80] for o in f.get("options") or [] if str(o).strip()]
        if not opts:
            e.at(where, "a choice needs options")
        elif len(set(o.lower() for o in opts)) != len(opts):
            e.at(where, "options must be different")
        out["options"] = opts[:LIMITS["options"]]
    if t in ("number", "money", "rating"):
        for k in ("min", "max"):
            if f.get(k) is not None:
                if not isinstance(f[k], (int, float)):
                    e.at(where, f"{k} must be a number")
                else:
                    out[k] = f[k]
        if "min" in out and "max" in out and out["min"] > out["max"]:
            e.at(where, "min is larger than max")
        if t == "rating":
            out.setdefault("min", 1)
            out.setdefault("max", 5)
    if t == "link":
        target = f.get("to")
        if target not in collections:
            e.at(where, f"links to '{target}', which is not a collection of this app")
        out["to"] = target
    if "default" in f:
        out["default"] = f["default"]
    return out


def _data(e, raw):
    # input: {"collections": {...}}; a blueprint already validated stores the collections directly: accept both
    cols_raw = (raw.get("collections") if "collections" in raw else raw) if isinstance(raw, dict) else None
    if not isinstance(cols_raw, dict) or not cols_raw:
        e.at("data", "declare at least one collection")
        return {}
    if len(cols_raw) > LIMITS["collections"]:
        e.at("data", f"at most {LIMITS['collections']} collections")
    names = [n for n in cols_raw if isinstance(n, str)]
    out = {}
    for name, c in list(cols_raw.items())[:LIMITS["collections"]]:
        where = f"data.{name}"
        if not _name(e, where, name):
            continue
        if name == "collections":
            e.at(where, "'collections' is a reserved name; choose another")
            continue
        if not isinstance(c, dict):
            e.at(where, "must be an object")
            continue
        sharing = c.get("sharing")
        if sharing not in SHARING_RULES:
            e.at(where, f"sharing must be one of {', '.join(SHARING_RULES)} (who sees and changes these records)")
        fields_raw = c.get("fields")
        if not isinstance(fields_raw, dict) or not fields_raw:
            e.at(where, "needs at least one field")
            fields_raw = {}
        if len(fields_raw) > LIMITS["fields"]:
            e.at(where, f"at most {LIMITS['fields']} fields")
        fields = {}
        for fname, f in list(fields_raw.items())[:LIMITS["fields"]]:
            if _name(e, f"{where}.{fname}", fname):
                clean = _field(e, f"{where}.{fname}", f, names)
                if clean:
                    fields[fname] = clean
        out[name] = {"about": str(c.get("about") or "")[:200], "sharing": sharing, "fields": fields}
    return out


# --------------------------------------------------------------------------- rules

def _cond(e, where, c, fields):
    """A condition on one record: {"field", "op", "value"} or {"all": [...]} / {"any": [...]}."""
    if not isinstance(c, dict):
        e.at(where, "a condition must be an object")
        return None
    for k in ("all", "any"):
        if k in c:
            parts = c[k] if isinstance(c[k], list) else []
            if not parts:
                e.at(where, f"'{k}' needs a list of conditions")
            return {k: [x for x in (_cond(e, f"{where}.{k}[{i}]", p, fields) for i, p in enumerate(parts)) if x]}
    f, op = c.get("field"), c.get("op")
    if f not in fields and f not in ("_by", "_created"):
        e.at(where, f"field '{f}' doesn't exist here")
    if op not in COMPARE:
        e.at(where, f"op '{op}' is not one of {', '.join(COMPARE)}")
    if "other" in c:                                   # compare with another field of the same record ("to" >= "from")
        o = c["other"]
        if o not in fields:
            e.at(where, f"other field '{o}' doesn't exist here")
        elif f in fields and _kind(fields[f]["type"]) != _kind(fields[o]["type"]):
            e.at(where, f"'{f}' ({fields[f]['type']}) and '{o}' ({fields[o]['type']}) can't be compared")
        if op not in ("=", "!=", ">", ">=", "<", "<="):
            e.at(where, "comparing two fields needs = != > >= < or <=")
        return {"field": f, "op": op, "other": o}
    if op not in ("empty", "not_empty") and "value" not in c:
        e.at(where, f"op '{op}' needs a value (or other: a field to compare with)")
    return {k: c[k] for k in ("field", "op", "value") if k in c}


def _kind(t):
    return "number" if t in ("number", "money", "rating") else "date" if t in ("date", "datetime") else t


def _computed(e, where, c, data):
    if not isinstance(c, dict):
        e.at(where, "must be an object")
        return None
    col = c.get("collection")
    if col not in data:
        e.at(where, f"collection '{col}' doesn't exist")
        return None
    fields = data[col]["fields"]
    agg = c.get("aggregate")
    if agg not in AGGREGATES:
        e.at(where, f"aggregate must be one of {', '.join(AGGREGATES)}")
    out = {"collection": col, "aggregate": agg, "label": str(c.get("label") or "").strip()[:80]}
    if not out["label"]:
        e.at(where, "needs a label people will read")
    if agg != "count":
        fld = c.get("field")
        if fld not in fields or fields[fld]["type"] not in ("number", "money", "rating"):
            e.at(where, f"'{agg}' needs a number, money or rating field of '{col}'")
        out["field"] = fld
    if c.get("group_by") is not None:
        g = c["group_by"]
        if g not in ("_by", "_created") and g not in fields:
            e.at(where, f"group_by '{g}' must be a field of '{col}', _by (who added the record) or _created")
        out["group_by"] = g
        if c.get("period") is not None:                 # totals per day / week / month / year of a date
            if c["period"] not in PERIODS:
                e.at(where, f"period must be one of {', '.join(PERIODS)}")
            elif g != "_created" and (g not in fields or fields[g]["type"] not in ("date", "datetime")):
                e.at(where, "period needs group_by to be a date or datetime field (or _created)")
            out["period"] = c["period"]
    if c.get("where") is not None:
        out["where"] = _cond(e, f"{where}.where", c["where"], fields)
    return out


def _rules(e, raw, data):
    raw = raw if isinstance(raw, dict) else {}
    out = {"computed": {}, "checks": [], "limits": [], "states": [], "windows": []}
    total = 0
    for name, c in (raw.get("computed") or {}).items():
        total += 1
        if _name(e, f"rules.computed.{name}", name):
            got = _computed(e, f"rules.computed.{name}", c, data)
            if got:
                out["computed"][name] = got
    for i, c in enumerate(raw.get("checks") or []):
        total += 1
        where = f"rules.checks[{i}]"
        col = c.get("collection") if isinstance(c, dict) else None
        if col not in data:
            e.at(where, f"collection '{col}' doesn't exist")
            continue
        msg = str(c.get("message") or "").strip()[:200]
        if not msg:
            e.at(where, "needs a message shown when the check fails")
        cond = _cond(e, f"{where}.must", c.get("must"), data[col]["fields"])
        if cond:
            out["checks"].append({"collection": col, "must": cond, "message": msg})
    for i, c in enumerate(raw.get("limits") or []):
        total += 1
        where = f"rules.limits[{i}]"
        col = c.get("collection") if isinstance(c, dict) else None
        if col not in data:
            e.at(where, f"collection '{col}' doesn't exist")
            continue
        lim = {"collection": col}
        for k in ("max_total", "max_per_person"):
            if c.get(k) is not None:
                if not isinstance(c[k], int) or c[k] < 1:
                    e.at(where, f"{k} must be a whole number of at least 1")
                else:
                    lim[k] = c[k]
        if c.get("per_option"):
            po = c["per_option"]
            fld = po.get("field") if isinstance(po, dict) else None
            f = data[col]["fields"].get(fld)
            if not f or f["type"] != "choice":
                e.at(where, "per_option needs a choice field")
            else:
                places = po.get("places") or {}
                bad = [o for o in places if o not in f["options"]]
                if bad:
                    e.at(where, f"places for options that don't exist: {', '.join(map(str, bad))}")
                if any(not isinstance(v, int) or v < 1 for v in places.values()):
                    e.at(where, "places must be whole numbers of at least 1")
                lim["per_option"] = {"field": fld, "places": places}
        if len(lim) == 1:
            e.at(where, "set max_total, max_per_person or per_option")
        out["limits"].append(lim)
    for i, s in enumerate(raw.get("states") or []):
        total += 1
        where = f"rules.states[{i}]"
        col = s.get("collection") if isinstance(s, dict) else None
        if col not in data:
            e.at(where, f"collection '{col}' doesn't exist")
            continue
        fld = s.get("field")
        f = data[col]["fields"].get(fld)
        if not f or f["type"] != "choice":
            e.at(where, "a state needs a choice field holding the state")
            continue
        start = s.get("start")
        if start not in f["options"]:
            e.at(where, f"start '{start}' is not one of the field's options")
        moves = []
        for j, m in enumerate(s.get("moves") or []):
            mw = f"{where}.moves[{j}]"
            if not isinstance(m, dict):
                e.at(mw, "must be an object")
                continue
            if m.get("from") not in f["options"] or m.get("to") not in f["options"]:
                e.at(mw, "from and to must be options of the field")
            who = m.get("who")
            if who not in ROLES and who != "record_owner":
                e.at(mw, f"who must be one of {', '.join(ROLES + ('record_owner',))}")
            moves.append({"from": m.get("from"), "to": m.get("to"), "who": who})
        if not moves:
            e.at(where, "needs at least one allowed move")
        out["states"].append({"collection": col, "field": fld, "start": start, "moves": moves})
    for i, w in enumerate(raw.get("windows") or []):
        total += 1
        where = f"rules.windows[{i}]"
        col = w.get("collection") if isinstance(w, dict) else None
        if col not in data:
            e.at(where, f"collection '{col}' doesn't exist")
            continue
        if any(x["collection"] == col for x in out["windows"]):
            e.at(where, f"'{col}' already has opening times: one window per collection")
            continue
        win = {"collection": col}
        for k in ("opens_at", "closes_at"):
            if w.get(k):
                try:
                    win[k] = datetime.strptime(str(w[k])[:16], DT).strftime(DT)
                except ValueError:
                    e.at(where, f"{k} must look like 2026-12-31T23:59")
        if len(win) == 1:
            e.at(where, "set opens_at, closes_at or both")
        elif win.get("opens_at") and win.get("closes_at") and win["opens_at"] >= win["closes_at"]:
            e.at(where, "opens_at must be before closes_at")
        out["windows"].append(win)
    if total > LIMITS["rules"]:
        e.at("rules", f"at most {LIMITS['rules']} rules")
    return out


# --------------------------------------------------------------------------- screens

def _part(e, where, p, data, computed):
    if not isinstance(p, dict) or p.get("type") not in PART_TYPES:
        e.at(where, f"type must be one of {', '.join(PART_TYPES)}")
        return None
    t = p["type"]
    out = {"type": t}
    if p.get("title"):
        out["title"] = str(p["title"])[:120]
    if t == "text":
        out["text"] = str(p.get("text") or "")[:2000]
        if not out["text"].strip():
            e.at(where, "a text part needs text")
        return out
    if t == "summary":
        names = p.get("computed") or []
        bad = [n for n in names if n not in computed]
        if not names:
            e.at(where, "a summary shows computed values: list them")
        if bad:
            e.at(where, f"computed values that don't exist: {', '.join(map(str, bad))}")
        out["computed"] = names
        return out
    if t == "chart":
        if p.get("computed") not in computed:
            e.at(where, f"a chart shows one computed value; '{p.get('computed')}' doesn't exist")
        elif "group_by" not in computed[p["computed"]]:
            e.at(where, "a chart needs a computed value with group_by (one bar/slice per group)")
        if p.get("chart", "bar") not in CHARTS:
            e.at(where, f"chart must be one of {', '.join(CHARTS)}")
        out.update(computed=p.get("computed"), chart=p.get("chart", "bar"))
        return out
    if t == "custom":
        code = str(p.get("code") or "")
        if not code.strip():
            e.at(where, "a custom part needs its code")
        out["code"] = code
        out["uses"] = [c for c in p.get("uses") or [] if c in data]
        missing = [c for c in p.get("uses") or [] if c not in data]
        if missing:
            e.at(where, f"uses collections that don't exist: {', '.join(map(str, missing))}")
        return out
    col = p.get("collection")
    if col not in data:
        e.at(where, f"collection '{col}' doesn't exist")
        return None
    fields = data[col]["fields"]
    out["collection"] = col
    shown = p.get("fields") or list(fields)
    bad = [f for f in shown if f not in fields and f not in ("_by", "_created")]
    if bad:
        e.at(where, f"fields that don't exist in '{col}': {', '.join(map(str, bad))}")
    out["fields"] = [f for f in shown if f in fields or f in ("_by", "_created")]
    if t == "board":
        g = p.get("group_by")
        if g not in fields or fields[g]["type"] != "choice":
            e.at(where, "a board groups cards by a choice field (group_by)")
        out["group_by"] = g
    if t == "calendar":
        d = p.get("date_field")
        if d not in fields or fields[d]["type"] not in ("date", "datetime"):
            e.at(where, "a calendar needs a date or datetime field (date_field)")
        out["date_field"] = d
    if t in ("list", "table", "board", "calendar"):
        if p.get("where") is not None:
            out["where"] = _cond(e, f"{where}.where", p["where"], fields)
        if p.get("sort"):
            s = p["sort"]
            if s.get("field") not in fields and s.get("field") not in ("_created",):
                e.at(where, f"sort field '{s.get('field')}' doesn't exist")
            out["sort"] = {"field": s.get("field"), "desc": bool(s.get("desc"))}
        out["can_edit"] = bool(p.get("can_edit", True))
    if t == "form" and p.get("button"):
        out["button"] = str(p["button"]).strip()[:30] or "Add"
    return out


def _screens(e, raw, data, computed):
    if not isinstance(raw, list) or not raw:
        e.at("screens", "the app needs at least one screen")
        return []
    if len(raw) > LIMITS["screens"]:
        e.at("screens", f"at most {LIMITS['screens']} screens")
    out, ids = [], set()
    for i, s in enumerate(raw[:LIMITS["screens"]]):
        where = f"screens[{i}]"
        if not isinstance(s, dict):
            e.at(where, "must be an object")
            continue
        sid = s.get("id")
        if _name(e, f"{where}.id", sid):
            if sid in ids:
                e.at(where, f"id '{sid}' is used twice")
            ids.add(sid)
        title = str(s.get("title") or "").strip()[:80]
        if not title:
            e.at(where, "needs a title")
        roles = s.get("for") or list(ROLES)
        bad = [r for r in roles if r not in ROLES]
        if bad:
            e.at(where, f"for: unknown roles {', '.join(map(str, bad))}")
        parts_raw = s.get("parts") or []
        if not parts_raw:
            e.at(where, "needs at least one part")
        parts = [x for x in (_part(e, f"{where}.parts[{j}]", p, data, computed) for j, p in enumerate(parts_raw[:LIMITS["parts"]])) if x]
        for p in parts:                      # a form that writes to an announce collection only makes sense for managers
            if p["type"] == "form" and data.get(p.get("collection"), {}).get("sharing") == "announce" and \
                    any(r in roles for r in ("viewer", "submitter", "guest")):
                e.at(where, f"a form adding to '{p['collection']}' (announce: only the owner and editors write) "
                            "is shown to people who can't write there; limit the screen to owner/editor")
            if p["type"] == "form" and data.get(p.get("collection"), {}).get("sharing") == "solo" and \
                    any(r in roles for r in ("viewer", "submitter", "guest")):
                e.at(where, f"'{p['collection']}' is solo (only the owner and editors), but this screen is for others")
        out.append({"id": sid, "title": title, "for": [r for r in roles if r in ROLES], "parts": parts})
    return out


# --------------------------------------------------------------------------- schedules

def _schedules(e, raw, data, rules=None):
    out = []
    closes = {w["collection"]: w["closes_at"] for w in (rules or {}).get("windows", []) if w.get("closes_at")}
    for i, s in enumerate((raw or [])[:LIMITS["schedules"]]):
        where = f"schedules[{i}]"
        if not isinstance(s, dict):
            e.at(where, "must be an object")
            continue
        when = s.get("when") or {}
        w = {}
        if when.get("every"):
            if when["every"] not in EVERY:
                e.at(where, f"every must be one of {', '.join(EVERY)}")
            w["every"] = when["every"]
            at = str(when.get("at") or "09:00")
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", at):
                e.at(where, "at must be HH:MM")
            w["at"] = at
            if when["every"] == "week":
                if when.get("day") not in WEEKDAYS:
                    e.at(where, f"a weekly schedule needs day: {', '.join(WEEKDAYS)}")
                w["day"] = when.get("day")
        elif when.get("on") in ("added", "changed"):
            col = when.get("collection")
            if col not in data:
                e.at(where, f"collection '{col}' doesn't exist")
                continue
            w.update(on=when["on"], collection=col)
            if when.get("if") is not None:
                w["if"] = _cond(e, f"{where}.when.if", when["if"], data[col]["fields"])
        elif when.get("before_close") is not None:
            col = when.get("collection")
            h = when["before_close"]
            if col not in closes:
                e.at(where, f"before_close needs a collection with a closing time in rules.windows ('{col}' has none)")
                continue
            if not isinstance(h, (int, float)) or not 0 < h <= 24 * 14:
                e.at(where, "before_close is a number of hours, more than 0 and at most 336 (two weeks)")
                continue
            w.update(before_close=h, collection=col)
        else:
            e.at(where, "when needs every (day/week/month), on (added/changed) with a collection, or before_close (hours) with a collection")
            continue
        do = s.get("do") or {}
        if do.get("action") not in ACTIONS:
            e.at(where, f"action must be one of {', '.join(ACTIONS)}")
        who = do.get("who")
        if who not in NOTIFY_WHO:
            e.at(where, f"who must be one of {', '.join(NOTIFY_WHO)}")
        if who == "record_owner" and "on" not in w:
            e.at(where, "record_owner only makes sense when something is added or changed")
        if who == "not_yet_added" and not do.get("collection") in data:
            e.at(where, "not_yet_added needs the collection people haven't added to")
        msg = str(do.get("message") or "").strip()[:300]
        if not msg:
            e.at(where, "needs a message")
        out.append({"when": w, "do": {"action": do.get("action"), "who": who, "message": msg,
                                      **({"collection": do["collection"]} if do.get("collection") else {})}})
    return out


# --------------------------------------------------------------------------- the whole blueprint

def validate(raw):
    """Return (clean_blueprint, errors). errors are written for the agent that will fix them."""
    e = _Errors()
    if not isinstance(raw, dict):
        return None, ["the blueprint must be an object"]
    title = str(raw.get("title") or "").strip()[:120]
    if not title:
        e.at("title", "required")
    data = _data(e, raw.get("data"))
    rules = _rules(e, raw.get("rules"), data)
    screens = _screens(e, raw.get("screens"), data, rules["computed"])
    schedules = _schedules(e, raw.get("schedules"), data, rules)
    # every collection should be reachable from some screen, or it can never be filled in or seen
    used = {p.get("collection") for s in screens for p in s["parts"]} | {c for s in screens for p in s["parts"] for c in p.get("uses", [])}
    used |= {c["collection"] for c in rules["computed"].values()}
    for name in data:
        if name not in used:
            e.at(f"data.{name}", "no screen or computed value uses this collection")
    adders = {p["collection"] for s in screens for p in s["parts"] if p["type"] == "form"} | \
             {c for s in screens for p in s["parts"] if p["type"] == "custom" for c in p.get("uses", [])}
    for name in data:
        if name in used and name not in adders:
            e.at(f"data.{name}", "nothing adds records to it: add a form (or a custom part that uses it)")
    clean = {"title": title, "description": str(raw.get("description") or "").strip()[:1000], "data": data, "rules": rules,
             "screens": screens, "schedules": schedules, "theme_color": raw.get("theme_color") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(raw.get("theme_color") or "")) else "#c4471a"}
    return clean, list(e)


# --------------------------------------------------------------------------- versions and safe changes

TABLES = """
CREATE TABLE IF NOT EXISTS app_versions (
    id INTEGER PRIMARY KEY,
    app_id INTEGER NOT NULL REFERENCES apps(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    spec TEXT NOT NULL,
    note TEXT,
    by_user INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (app_id, version)
);
"""


def init(conn):
    conn.executescript(TABLES)


def save_version(conn, app_id, spec_text, user_id=None, note=""):
    """Record a version of an app's spec. Returns its number."""
    n = (conn.execute("SELECT MAX(version) FROM app_versions WHERE app_id = ?", (app_id,)).fetchone()[0] or 0) + 1
    conn.execute("INSERT INTO app_versions (app_id, version, spec, note, by_user) VALUES (?, ?, ?, ?, ?)",
                 (app_id, n, spec_text, str(note or "")[:300], user_id))
    return n


def versions(conn, app_id):
    return [dict(r) for r in conn.execute("SELECT version, note, by_user, created_at FROM app_versions WHERE app_id = ? ORDER BY version DESC", (app_id,))]


def restore(conn, app_id, version, user_id=None):
    """Make an earlier version current again, as a NEW version (history is never rewritten). Returns (spec_text, new_number)."""
    row = conn.execute("SELECT spec FROM app_versions WHERE app_id = ? AND version = ?", (app_id, version)).fetchone()
    if not row:
        raise LookupError(f"Version {version} doesn't exist")
    conn.execute("UPDATE apps SET spec = ?, updated_at = datetime('now','localtime') WHERE id = ?", (row[0], app_id))
    return row[0], save_version(conn, app_id, row[0], user_id, f"restored version {version}")


def data_changes(old, new, counts=None):
    """What a new blueprint would do to records already saved. counts: {(collection, field) or collection: records}.
    Returns [{"change", "collection", "field", "records", "safe"}]; unsafe changes need the person's confirmation."""
    counts = counts or {}
    out = []
    od, nd = (old or {}).get("data") or {}, (new or {}).get("data") or {}
    for c, oc in od.items():
        n = counts.get(c, 0)
        if c not in nd:
            out.append({"change": "collection removed", "collection": c, "field": None, "records": n, "safe": n == 0})
            continue
        nf = nd[c]["fields"]
        for f, of in oc["fields"].items():
            had = counts.get((c, f), n)
            if f not in nf:
                out.append({"change": "field removed", "collection": c, "field": f, "records": had, "safe": had == 0})
            elif nf[f]["type"] != of["type"]:
                widening = (of["type"], nf[f]["type"]) in {("text", "long_text"), ("number", "money"), ("choice", "multi_choice")}
                out.append({"change": f"type {of['type']} → {nf[f]['type']}", "collection": c, "field": f, "records": had,
                            "safe": had == 0 or widening})
            elif of["type"] in ("choice", "multi_choice"):
                gone = [o for o in of.get("options", []) if o not in nf[f].get("options", [])]
                if gone:
                    out.append({"change": f"options removed: {', '.join(gone)}", "collection": c, "field": f, "records": had,
                                "safe": had == 0})
        if oc.get("sharing") != nd[c].get("sharing"):
            out.append({"change": f"sharing {oc.get('sharing')} → {nd[c].get('sharing')}", "collection": c, "field": None,
                        "records": n, "safe": n == 0})
    for c, ncol in nd.items():
        for f, nf in ncol["fields"].items():
            if c in od and f not in od[c]["fields"] and nf.get("required") and "default" not in nf and counts.get(c, 0):
                out.append({"change": "new required field without a default", "collection": c, "field": f,
                            "records": counts.get(c, 0), "safe": False})
    return out
