"""The Tester: checks a blueprint app as the people who will use it, before anyone relies on it.

It builds a private test copy of the app (an in-memory database with pretend people: the creator, an editor, two
members and a guest) and runs checks DERIVED FROM THE BLUEPRINT ITSELF — nothing is written per app:
  sharing     for every collection, each person can see, add and change exactly what its sharing rule allows
  rules       a normal record can be saved; values outside a field's type or range are refused; checks hold;
              limits and places stop extra entries; a new record starts in its state; every state move works for
              the people it names and no one else
  computed    every computed value equals an independent recount over what that person may see
  windows     outside its opening times members can't add, while the creator still can
  schedules   events (added / changed) notify the people the schedule names, and not the person who acted;
              a reminder before closing reaches the people it names
Each failure says which part it belongs to, so the Planner can send it back to the agent that owns it.
Plain code: no AI, no cost.
"""
import copy
import json
import sqlite3
import time
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from . import access, appruntime, runtime
from .blueprint import TABLES as BP_TABLES
from .db import SCHEMA

PEOPLE = [("owner", "Owner Test", "owner"), ("editor", "Editor Test", "editor"), ("member_a", "Member A", "submitter"),
          ("member_b", "Member B", "submitter"), ("viewer", "Viewer Test", "viewer")]


class World:
    """A private, throwaway copy of the app with pretend people."""

    def __init__(self, bp, public=True):
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA + runtime.TABLES + appruntime.TABLES + BP_TABLES)
        self.users = {}
        for key, name, _ in PEOPLE:
            uid = self.conn.execute("INSERT INTO users (email, name) VALUES (?, ?)", (f"{key}@test.local", name)).lastrowid
            self.users[key] = {"id": uid, "name": name, "email": f"{key}@test.local"}
        spec = {"title": bp["title"], "description": bp.get("description", ""), "kind": "app", "blueprint": bp}
        self.app_id = self.conn.execute("INSERT INTO apps (slug, owner_id, title, spec, status, link_access) VALUES ('test', ?, ?, ?, 'published', ?)",
                                        (self.users["owner"]["id"], bp["title"], json.dumps(spec), "public" if public else "restricted")).lastrowid
        for key, _, role in PEOPLE[1:]:
            self.conn.execute("INSERT INTO permissions (app_id, principal_type, principal_id, role) VALUES (?, 'user', ?, ?)",
                              (self.app_id, self.users[key]["id"], role))
        self.public = public

    def app(self):
        return self.conn.execute("SELECT * FROM apps WHERE id = ?", (self.app_id,)).fetchone()

    def who(self, key):
        """(user, guest_key) for a pretend person."""
        return (None, "guest-device") if key == "guest" else (self.users[key], None)

    def notes(self, key):
        return self.conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ?", (self.users[key]["id"],)).fetchone()[0]


# --------------------------------------------------------------------------- sample values

def _sample(f, n, world, links):
    t = f["type"]
    lo, hi = f.get("min"), f.get("max")
    if t in ("number", "money"):
        v = lo if lo is not None else 10
        v = v + n if hi is None or v + n <= hi else v
        return round(float(v), 2) if t == "money" else v
    if t == "rating":
        return max(f.get("min", 1), min(f.get("max", 5), 3))
    if t == "text":
        return f"Sample {n}"
    if t == "long_text":
        return f"A longer sample text number {n}."
    if t == "date":
        return date(2030, 1, 10 + n % 15).isoformat()
    if t == "time":
        return "10:30"
    if t == "datetime":
        return f"2030-01-{10 + n % 15:02d}T10:30"
    if t == "choice":
        return f["options"][n % len(f["options"])]
    if t == "multi_choice":
        return f["options"][: 1 + n % len(f["options"])]
    if t == "yes_no":
        return n % 2 == 0
    if t == "email":
        return f"person{n}@example.com"
    if t == "phone":
        return "+91 98765 43210"
    if t == "url":
        return "https://example.com"
    if t == "person":
        return world.users["member_a"]["id"]
    if t == "link":
        return links.get(f["to"])
    return None


def _satisfy(cond, rec, fields):
    """Adjust a sample so a simple condition holds (best effort; returns False if it can't)."""
    if not cond:
        return True
    if "all" in cond:
        return all(_satisfy(c, rec, fields) for c in cond["all"])
    if "any" in cond:
        return any(_satisfy(c, rec, fields) for c in cond["any"])
    f, op, v = cond["field"], cond["op"], cond.get("value")
    if f not in fields:
        return True
    if "other" in cond:                              # make the two fields agree with the comparison
        o = rec.get(cond["other"])
        if o is None:
            return True
        if op in ("=", ">=", "<="):
            rec[f] = o
        elif isinstance(o, (int, float)):
            rec[f] = o + 1 if op in (">", "!=") else o - 1
        elif isinstance(o, str) and len(o) >= 10:
            from datetime import datetime as _dt, timedelta as _td
            d = _dt.strptime(o[:10], "%Y-%m-%d") + _td(days=1 if op in (">", "!=") else -1)
            rec[f] = d.strftime("%Y-%m-%d") + o[10:]
        return appruntime.holds(cond, rec)
    if op in ("not_empty",) and rec.get(f) in (None, "", []):
        rec[f] = "Sample"
    elif op == "empty":
        rec.pop(f, None)
    elif op == "=":
        rec[f] = v
    elif op == "in" and v:
        rec[f] = v[0]
    elif op in (">", ">=") and isinstance(v, (int, float)):
        rec[f] = v + 1 if op == ">" else v
    elif op in ("<", "<=") and isinstance(v, (int, float)):
        rec[f] = v - 1 if op == "<" else v
    elif op == "!=" and rec.get(f) == v:
        opts = fields[f].get("options") or []
        other = next((o for o in opts if o != v), None)
        rec[f] = other if other is not None else (f"{v}x" if isinstance(v, str) else (v or 0) + 1)
    elif op == "contains" and isinstance(rec.get(f), list):
        rec[f] = list(dict.fromkeys(rec[f] + [v]))
    return appruntime.holds(cond, rec)


def _record(bp, col, n, world, links):
    fields = bp["data"][col]["fields"]
    rec = {k: _sample(f, n, world, links) for k, f in fields.items()}
    rec = {k: v for k, v in rec.items() if v is not None}
    for chk in bp["rules"]["checks"]:
        if chk["collection"] == col:
            _satisfy(chk["must"], rec, fields)
    return rec


# --------------------------------------------------------------------------- the checks

class Report:
    def __init__(self):
        self.items = []

    def check(self, part, name, ok, detail=""):
        self.items.append({"part": part, "check": name, "passed": bool(ok), "detail": "" if ok else str(detail)[:300]})
        return ok

    def summary(self):
        failed = [i for i in self.items if not i["passed"]]
        return {"passed": not failed, "checks": len(self.items), "failed": len(failed), "items": self.items}


def _try(fn):
    try:
        return True, fn()
    except HTTPException as e:
        return False, e.detail


def _can_see(world, key, col, rid):
    u, g = world.who(key)
    ok, rows = _try(lambda: runtime.list_records(world.conn, world.app(), u, g, col))
    return ok and any(r["id"] == rid for r in rows)


EXPECT = {   # rule -> person -> (may add, sees others' records, may change others' records)
    "solo": {"owner": (1, 1, 1), "editor": (1, 1, 1), "member_a": (0, 0, 0), "viewer": (0, 0, 0), "guest": (0, 0, 0)},
    "collect": {"owner": (1, 1, 1), "editor": (1, 1, 1), "member_a": (1, 0, 0), "viewer": (1, 1, 0), "guest": (1, 0, 0)},
    "shared": {"owner": (1, 1, 1), "editor": (1, 1, 1), "member_a": (1, 1, 0), "viewer": (1, 1, 0), "guest": (1, 1, 0)},
    "announce": {"owner": (1, 1, 1), "editor": (1, 1, 1), "member_a": (0, 1, 0), "viewer": (0, 1, 0), "guest": (0, 1, 0)},
}


def run(bp, public=True):
    """Test a validated blueprint. Returns the report summary."""
    rep = Report()
    order = _link_order(bp)
    people = ["owner", "editor", "member_a", "viewer"] + (["guest"] if public else [])

    # ---- screens: people allowed to add have a screen to do it
    for col, d in bp["data"].items():
        if d["sharing"] in ("collect", "shared"):
            ways = [s["title"] for s in bp["screens"] if "submitter" in s["for"] and any(
                (p["type"] == "form" and p.get("collection") == col) or (p["type"] == "custom" and col in p.get("uses", [])) for p in s["parts"])]
            rep.check("screens", f"{col}: members have a screen to add to it", bool(ways),
                      f"'{col}' is {d['sharing']} (members add), but no screen for members (submitter) has a form or custom part for it")

    # ---- rules: a normal record can be saved, by someone allowed to add
    w = World(copy.deepcopy(_without_limits(bp)), public)      # limits are tested on their own below
    links = {}
    for col in order:
        rule = bp["data"][col]["sharing"]
        adder = "owner" if rule in ("solo", "announce") else "member_a"
        u, g = w.who(adder)
        rec = _record(bp, col, 1, w, links)
        ok, out = _try(lambda: appruntime.add(w.conn, w.app(), u, g, col, rec))
        rep.check("rules" if bp["rules"]["checks"] else "data", f"{col}: a normal record can be saved", ok,
                  f"a valid sample was refused: {out}. A check or a field rule may make every record impossible.")
        if ok:
            links[col] = out["id"]

    # ---- data: field types and ranges are enforced
    for col in order:
        fields = bp["data"][col]["fields"]
        u, g = w.who("owner")
        for name, f in fields.items():
            bad = {"number": "abc", "money": "abc", "rating": 99, "date": "31/12/2030", "time": "25:99", "datetime": "soon",
                   "choice": "Not an option", "multi_choice": ["Not an option"], "yes_no": "maybe", "email": "not-an-email",
                   "url": "ftp://x", "person": 999999, "link": 999999}.get(f["type"])
            if bad is None:
                continue
            rec = _record(bp, col, 2, w, links)
            rec[name] = bad
            ok, _ = _try(lambda: appruntime.add(w.conn, w.app(), u, g, col, rec))
            rep.check("data", f"{col}.{name}: a wrong {f['type']} value is refused", not ok, "an invalid value was accepted")
            if f["type"] in ("number", "money") and f.get("max") is not None:
                rec[name] = f["max"] + 1
                ok, _ = _try(lambda: appruntime.add(w.conn, w.app(), u, g, col, rec))
                rep.check("data", f"{col}.{name}: a value above the maximum is refused", not ok, "a value above max was accepted")
        req = [k for k, f in fields.items() if f.get("required")]
        if req:
            rec = _record(bp, col, 3, w, links)
            rec.pop(req[0], None)
            ok, _ = _try(lambda: appruntime.add(w.conn, w.app(), u, g, col, rec))
            rep.check("data", f"{col}: a record missing '{req[0]}' (required) is refused", not ok, "a record without a required field was accepted")

    # ---- sharing: each person sees and changes exactly what the rule allows
    for col in order:
        rule = bp["data"][col]["sharing"]
        sw = World(copy.deepcopy(_without_limits(bp)), public)
        slinks = _seed_links(bp, sw, col)
        author = "owner" if rule in ("solo", "announce") else "member_b"
        u, g = sw.who(author)
        ok, theirs = _try(lambda: appruntime.add(sw.conn, sw.app(), u, g, col, _record(bp, col, 4, sw, slinks)))
        if not ok:
            rep.check("data", f"{col}: sharing could be tested", False, f"couldn't add a record as {author}: {theirs}")
            continue
        for key in people:
            may_add, sees, edits = EXPECT[rule][key]
            pu, pg = sw.who(key)
            ok_add, _ = _try(lambda: appruntime.add(sw.conn, sw.app(), pu, pg, col, _record(bp, col, 5, sw, slinks)))
            rep.check("sharing", f"{col} ({rule}): {key.replace('_', ' ')} {'can' if may_add else 'cannot'} add", ok_add == bool(may_add),
                      f"{key} {'could' if ok_add else 'could not'} add")
            seen = _can_see(sw, key, col, theirs["id"])
            expect_seen = bool(sees) or key == author
            rep.check("sharing", f"{col} ({rule}): {key.replace('_', ' ')} {'sees' if expect_seen else 'does not see'} others' records", seen == expect_seen,
                      f"{key} {'saw' if seen else 'did not see'} a record by {author}")
            if key != author:
                editable = {k: v for k, v in theirs["data"].items() if k not in _state_fields(bp, col)}
                ok_edit, _ = _try(lambda: appruntime.edit(sw.conn, sw.app(), pu, pg, col, theirs["id"], editable))
                rep.check("sharing", f"{col} ({rule}): {key.replace('_', ' ')} {'can' if edits else 'cannot'} change others' records",
                          ok_edit == bool(edits), f"{key} {'could' if ok_edit else 'could not'} change {author}'s record")

    # ---- states: start state and who may move
    for st in bp["rules"]["states"]:
        col, field = st["collection"], st["field"]
        pairs = list(dict.fromkeys((x["from"], x["to"]) for x in st["moves"]))       # a move may be listed for several kinds of people
        for frm, to in pairs:
            m = {"from": frm, "to": to}
            whos = [x["who"] for x in st["moves"] if x["from"] == frm and x["to"] == to]
            mw = World(copy.deepcopy(_without_limits(bp)), public)
            mlinks = _seed_links(bp, mw, col)
            rule = bp["data"][col]["sharing"]
            author = "owner" if rule in ("solo", "announce") else "member_a"
            u, g = mw.who(author)
            rec = _record(bp, col, 6, mw, mlinks)
            rec[field] = m["to"]                               # whatever the client sends, a new record starts at "start"
            ok, r = _try(lambda: appruntime.add(mw.conn, mw.app(), u, g, col, rec))
            if not ok:
                rep.check("rules", f"{col}: state test record", False, r)
                continue
            rep.check("rules", f"{col}: a new record starts as '{st['start']}'", r["data"].get(field) == st["start"], f"started as {r['data'].get(field)}")
            if st["start"] != m["from"]:
                path = _path(st, st["start"], m["from"])
                for a, b in zip(path, path[1:]):              # bring it to the move's "from" as the owner (or its owner)
                    for key in ("owner", author):
                        ku, kg = mw.who(key)
                        if _try(lambda: appruntime.edit(mw.conn, mw.app(), ku, kg, col, r["id"], {field: b}))[0]:
                            break
                cur = json.loads(mw.conn.execute("SELECT data FROM records WHERE id = ?", (r["id"],)).fetchone()[0]).get(field)
                if cur != m["from"]:
                    rep.check("rules", f"{col}: '{m['from']}' can be reached", False, f"no allowed path from {st['start']} to {m['from']}")
                    continue
            for key in people:
                pu, pg = mw.who(key)
                allowed = any((key == author) if w == "record_owner" else (key == "owner") if w == "owner" else
                              True if w == "guest" else access.at_least(_role(key), w) for w in whos)
                snapshot = mw.conn.execute("SELECT data FROM records WHERE id = ?", (r["id"],)).fetchone()[0]
                ok_move, why = _try(lambda: appruntime.edit(mw.conn, mw.app(), pu, pg, col, r["id"], {field: m["to"]}))
                rep.check("rules", f"{col}: {key.replace('_', ' ')} {'can' if allowed else 'cannot'} move {m['from']} → {m['to']}",
                          ok_move == allowed, why if not ok_move else "the move was allowed")
                mw.conn.execute("UPDATE records SET data = ? WHERE id = ?", (snapshot, r["id"]))   # back to 'from' for the next person

    # ---- limits
    for lim in bp["rules"]["limits"]:
        col = lim["collection"]
        lw = World(copy.deepcopy(bp), public)
        llinks = _seed_links(bp, lw, col)
        rule = bp["data"][col]["sharing"]
        key = "owner" if rule in ("solo", "announce") else "member_a"
        u, g = lw.who(key)
        if lim.get("max_per_person"):
            n = lim["max_per_person"]
            oks = [_try(lambda i=i: appruntime.add(lw.conn, lw.app(), u, g, col, _record(bp, col, 20 + i, lw, llinks)))[0] for i in range(n + 1)]
            rep.check("rules", f"{col}: at most {n} per person", all(oks[:n]) and not oks[n], f"results: {oks}")
        if lim.get("max_total"):
            n = lim["max_total"]
            keys = ["owner", "editor", "member_a", "member_b", "viewer"]
            oks = []
            for i in range(n + 1):
                ku, kg = lw.who(keys[i % len(keys)]) if rule not in ("solo", "announce") else lw.who("owner")
                oks.append(_try(lambda i=i: appruntime.add(lw.conn, lw.app(), ku, kg, col, _record(bp, col, 40 + i, lw, llinks)))[0])
            rep.check("rules", f"{col}: at most {n} in total", oks[n] is False and sum(oks) <= n, f"results: {oks}")
        po = lim.get("per_option")
        if po:
            for opt, places in po["places"].items():
                pw = World(copy.deepcopy(_only_limit(bp, lim)), public)
                plinks = _seed_links(bp, pw, col)
                keys = ["owner", "editor", "member_a", "member_b", "viewer"]
                oks = []
                for i in range(places + 1):
                    ku, kg = pw.who(keys[i % len(keys)]) if rule not in ("solo", "announce") else pw.who("owner")
                    rec = _record(bp, col, 60 + i, pw, plinks)
                    rec[po["field"]] = opt
                    oks.append(_try(lambda: appruntime.add(pw.conn, pw.app(), ku, kg, col, rec))[0])
                rep.check("rules", f"{col}: '{opt}' has {places} place(s)", all(oks[:places]) and not oks[places], f"results: {oks}")

    # ---- computed values equal an independent recount, for each person
    if bp["rules"]["computed"]:
        cw = World(copy.deepcopy(_without_limits(bp)), public)
        clinks = {}
        for col in order:
            rule = bp["data"][col]["sharing"]
            authors = ["owner"] if rule in ("solo", "announce") else ["member_a", "member_b", "owner"]
            for i, key in enumerate(authors):
                u, g = cw.who(key)
                ok, out = _try(lambda: appruntime.add(cw.conn, cw.app(), u, g, col, _record(bp, col, 80 + i, cw, clinks)))
                if ok:
                    clinks.setdefault(col, out["id"])
        for key in ["owner", "member_a"] + (["guest"] if public else []):
            u, g = cw.who(key)
            got = appruntime.computed(cw.conn, cw.app(), u, g)
            for name, c in bp["rules"]["computed"].items():
                ok, rows = _try(lambda: runtime.list_records(cw.conn, cw.app(), u, g, c["collection"]))
                rows = rows if ok else []
                want = _recount(c, rows)
                have = got.get(name, {}).get("groups" if c.get("group_by") else "value")
                rep.check("computed", f"{name} for {key.replace('_', ' ')}", _same(have, want), f"got {have}, a recount gives {want}")

    # ---- opening times: closed (or not yet open) for members; the creator can always add
    fmt = lambda d: d.strftime("%Y-%m-%dT%H:%M")      # noqa: E731
    now = datetime.now()
    for win in bp["rules"].get("windows", []):
        col = win["collection"]
        rule = bp["data"][col]["sharing"]
        member = None if rule in ("solo", "announce") else "member_a"
        for label, times in (("after it closes", {"closes_at": fmt(now - timedelta(days=1))}),
                             ("before it opens", {"opens_at": fmt(now + timedelta(days=1))})):
            ww = World(_with_window(bp, col, **times), public)
            wl = _seed_links(bp, ww, col)
            if member:
                u, g = ww.who(member)
                ok, _ = _try(lambda: appruntime.add(ww.conn, ww.app(), u, g, col, _record(bp, col, 70, ww, wl)))
                rep.check("rules", f"{col}: a member can't add {label}", not ok, "a member could add outside the opening times")
            u, g = ww.who("owner")
            ok, why = _try(lambda: appruntime.add(ww.conn, ww.app(), u, g, col, _record(bp, col, 71, ww, wl)))
            rep.check("rules", f"{col}: the creator can still add {label}", ok, f"the creator was refused: {why}")

    # ---- a reminder before closing reaches the people it names
    for i, s in enumerate(bp["schedules"]):
        wh = s["when"]
        if "before_close" not in wh:
            continue
        col = wh["collection"]
        rule = bp["data"][col]["sharing"]
        closes = now + timedelta(hours=wh["before_close"] / 2)
        tb = _with_window(bp, col, closes_at=fmt(closes))
        tb["schedules"] = [s]
        rw = World(tb, public)
        rl = _seed_links(bp, rw, col)
        actor = "owner" if rule in ("solo", "announce") else "member_a"
        u, g = rw.who(actor)
        _try(lambda: appruntime.add(rw.conn, rw.app(), u, g, col, _record(bp, col, 95, rw, rl)))
        before = {k: rw.notes(k) for k in rw.users}
        appruntime.run_due(rw.conn, now)
        appruntime.run_due(rw.conn, now + timedelta(minutes=1))          # twice: it must go out only once
        got = {k for k in rw.users if rw.notes(k) > before[k]}
        twice = [k for k in rw.users if rw.notes(k) > before[k] + 1]
        want = _expected_recipients(s["do"]["who"], None, rw, public, rule, col)
        rep.check("schedules", f"schedule {i + 1} ({wh['before_close']} h before {col} closes) tells {s['do']['who'].replace('_', ' ')}, once",
                  got == want and not twice, f"notified {sorted(got) or 'nobody'}{' (some twice)' if twice else ''}, expected {sorted(want) or 'nobody'}")

    # ---- schedules on events notify the right people
    for i, s in enumerate(bp["schedules"]):
        wh = s["when"]
        if "on" not in wh:
            continue
        col = wh["collection"]
        ew = World(copy.deepcopy(_without_limits(bp)), public)
        elinks = _seed_links(bp, ew, col)
        rule = bp["data"][col]["sharing"]
        actor = "owner" if rule in ("solo", "announce") else "member_a"
        u, g = ew.who(actor)
        rec = _record(bp, col, 90, ew, elinks)
        if wh.get("if"):
            _satisfy(wh["if"], rec, bp["data"][col]["fields"])
        before = {k: ew.notes(k) for k in ew.users}
        if wh["on"] == "added":
            ok, _ = _try(lambda: appruntime.add(ew.conn, ew.app(), u, g, col, rec))
        else:
            ok, r = _try(lambda: appruntime.add(ew.conn, ew.app(), u, g, col, _record(bp, col, 91, ew, elinks)))
            if ok:
                changed = dict(rec)
                for sf in _state_fields(bp, col):
                    changed.pop(sf, None)
                mover = "owner"
                st = next((x for x in bp["rules"]["states"] if x["collection"] == col), None)
                if st and wh.get("if"):
                    tgt = rec.get(st["field"])
                    if tgt and tgt != st["start"]:
                        changed[st["field"]] = tgt
                mu, mg = ew.who(mover)
                ok, why = _try(lambda: appruntime.edit(ew.conn, ew.app(), mu, mg, col, r["id"], changed))
                actor = mover
        if not ok:
            rep.check("schedules", f"schedule {i + 1}: could be triggered", False, "the test record couldn't be saved or changed")
            continue
        got = {k for k in ew.users if ew.notes(k) > before[k]}
        want = _expected_recipients(s["do"]["who"], actor, ew, public, rule, col)
        rep.check("schedules", f"schedule {i + 1} ({wh['on']} in {col}) tells {s['do']['who'].replace('_', ' ')}", got == want,
                  f"notified {sorted(got) or 'nobody'}, expected {sorted(want) or 'nobody'}")
    return rep.summary()


# --------------------------------------------------------------------------- helpers

def _role(key):
    return {"owner": "owner", "editor": "editor", "member_a": "submitter", "member_b": "submitter", "viewer": "viewer", "guest": "submitter"}[key]


def _state_fields(bp, col):
    return {s["field"] for s in bp["rules"]["states"] if s["collection"] == col}


def _path(st, a, b):
    """Shortest chain of allowed moves from a to b (any mover)."""
    seen, queue = {a}, [[a]]
    while queue:
        p = queue.pop(0)
        if p[-1] == b:
            return p
        for m in st["moves"]:
            if m["from"] == p[-1] and m["to"] not in seen:
                seen.add(m["to"])
                queue.append(p + [m["to"]])
    return [a]


def _without_limits(bp):
    """The app without its limits and opening times: the other checks must not depend on today's date."""
    b = copy.deepcopy(bp)
    b["rules"]["limits"] = []
    b["rules"]["windows"] = []
    return b


def _only_limit(bp, lim):
    b = _without_limits(bp)
    b["rules"]["limits"] = [lim]
    return b


def _with_window(bp, col, **times):
    b = _without_limits(bp)
    b["rules"]["windows"] = [{"collection": col, **times}]
    return b


def _link_order(bp):
    cols, done = list(bp["data"]), []
    for _ in range(len(cols) + 1):
        for c in cols:
            if c in done:
                continue
            deps = {f["to"] for f in bp["data"][c]["fields"].values() if f["type"] == "link"} - {c}
            if deps <= set(done):
                done.append(c)
    return done + [c for c in cols if c not in done]


def _seed_links(bp, world, col):
    """Records for the collections `col` links to, so link fields have something to point at."""
    links = {}
    for c in _link_order(bp):
        if c == col:
            break
        if any(f["type"] == "link" and f["to"] == c for f in bp["data"][col]["fields"].values()):
            u, g = world.who("owner")
            ok, out = _try(lambda: appruntime.add(world.conn, world.app(), u, g, c, _record(bp, c, 99, world, links)))
            if ok:
                links[c] = out["id"]
    return links


def _recount(c, rows):
    rows = [r for r in rows if appruntime.holds(c.get("where"), r["data"], r["by"], r["created"])]

    def agg(rs):
        if c["aggregate"] == "count":
            return len(rs)
        vals = [float(r["data"][c["field"]]) for r in rs if isinstance(r["data"].get(c["field"]), (int, float))]
        if not vals:
            return None if c["aggregate"] != "sum" else 0
        return round({"sum": sum(vals), "avg": sum(vals) / len(vals), "min": min(vals), "max": max(vals)}[c["aggregate"]], 2)
    if c.get("group_by"):
        groups = {}
        for r in rows:
            k = r["by"] if c["group_by"] == "_by" else r["created"] if c["group_by"] == "_created" else r["data"].get(c["group_by"])
            if c.get("period") and k not in (None, ""):          # recounted independently of the runtime's period_key
                ts = datetime.fromtimestamp(k) if isinstance(k, (int, float)) else datetime.fromisoformat(str(k)[:10])
                k = {"day": ts.date().isoformat(), "week": "%d-W%02d" % ts.isocalendar()[:2], "month": ts.strftime("%Y-%m"), "year": str(ts.year)}[c["period"]]
            for kk in (k if isinstance(k, list) else [k]):
                if kk not in (None, ""):
                    groups.setdefault(str(kk), []).append(r)
        return {k: agg(v) for k, v in groups.items()}
    return agg(rows)


def _same(a, b):
    if isinstance(a, dict) or isinstance(b, dict):
        return (a or {}) == (b or {})
    if a is None or b is None:
        return a == b
    return abs(float(a) - float(b)) < 0.01


def _expected_recipients(who, actor, world, public, rule, col):
    members = {"owner", "editor", "member_a", "member_b", "viewer"}
    if who == "owner":
        out = {"owner"}
    elif who == "editors":
        out = {"owner", "editor"}
    elif who == "members":
        out = set(members)
    elif who == "record_owner":
        out = {"member_a"} if rule not in ("solo", "announce") else {"owner"}
    elif who == "not_yet_added":
        out = members - {"member_a" if rule not in ("solo", "announce") else "owner"} - {"owner"}
    else:
        out = set()
    out.discard(actor)                       # people aren't told about their own action
    return out


# --------------------------------------------------------------------------- reports

REPORT_TABLES = """
CREATE TABLE IF NOT EXISTS test_reports (
    id INTEGER PRIMARY KEY,
    app_id INTEGER NOT NULL REFERENCES apps(id) ON DELETE CASCADE,
    version INTEGER,
    passed INTEGER NOT NULL,
    checks INTEGER NOT NULL,
    failed INTEGER NOT NULL,
    report TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""


def init(conn):
    conn.executescript(REPORT_TABLES)


def save_report(conn, app_id, version, report):
    conn.execute("INSERT INTO test_reports (app_id, version, passed, checks, failed, report, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (app_id, version, int(report["passed"]), report["checks"], report["failed"], json.dumps(report["items"]), time.time()))


def latest(conn, app_id):
    r = conn.execute("SELECT * FROM test_reports WHERE app_id = ? ORDER BY id DESC LIMIT 1", (app_id,)).fetchone()
    if not r:
        return None
    return {"version": r["version"], "passed": bool(r["passed"]), "checks": r["checks"], "failed": r["failed"],
            "items": json.loads(r["report"]), "at": r["created_at"]}


def run_program(spec):
    """Test an app that runs its own code: the safety scan, its sharing rules, and a run in a headless browser
    (open it, look for errors, see that it shows something and reads its data, press its buttons). No AI."""
    from . import runtime, sandbox_test
    rep = Report()
    html = (spec.get("program") or {}).get("html") or ""
    cols = spec.get("data") or {}
    sp = runtime.static_problems(html, cols)
    rep.check("code", "the code passes the safety scan (no network, storage, eval or undeclared data)", not sp, "; ".join(sp))
    for name, c in cols.items():
        rule = (c or {}).get("rule")
        rep.check("sharing", f"{name}: has a valid sharing rule ({rule})", rule in runtime.RULES, f"unknown rule {rule}")
    res = sandbox_test.run(html, cols)
    if not res.get("ran"):
        rep.check("browser", "opened in a headless browser", False, res.get("note") or "no browser on this server")
    else:
        errs = list(res.get("errors") or []) + [f"SDK call failed: {e}" for e in res.get("sdk_errors") or []]
        rep.check("browser", "opens and runs without script errors", not errs, "; ".join(errs))
        rep.check("browser", "shows something on screen", res.get("shown"), "the page is empty after loading")
        rep.check("browser", "reads its saved data", any(c.startswith("list:") for c in res.get("calls") or []), "it never calls appshare.list")
        if res.get("buttons"):
            rep.check("browser", f"its buttons can be pressed ({res.get('buttons_pressed')} of {res.get('buttons')} tried)",
                      res.get("buttons_pressed"), "no button could be pressed")
    return rep.summary()


PART_AGENT = {"screens": "Screens agent", "data": "Data agent", "sharing": "Data agent", "rules": "Rules agent", "computed": "Rules agent", "schedules": "Schedules agent"}


def problems_by_agent(report):
    out = {}
    for i in report["items"]:
        if not i["passed"]:
            out.setdefault(PART_AGENT.get(i["part"], "Planner"), []).append(f"Tester: {i['check']} — {i['detail']}")
    return out
