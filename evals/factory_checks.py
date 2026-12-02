"""Exact checks for the factory evaluation: what a request needs, written BEFORE any run, checked on what was built.

An expectation is a small dict; each key becomes one named check that passes or fails, and each check belongs to the
agent that owns that part, so failures can be counted per agent:

  route          "app" (built as a blueprint) | "form" (handed to the form team: files, anonymous, quizzes, sites)
  who_sees       "own" | "all" | "only_me" | "everyone_reads"   the sharing rule of the collection people add to
  field_types    ["money", "date", ...]                          types that must exist (blueprint names; form names for route form)
  options        [["Morning", "Afternoon"], ...]                 a choice field offering at least these (any case)
  computed       [{"aggregate": "sum", "group_by": "field" | "_by" | "month", "where": true}, ...]
  states         {"start": "pend", "only": ["owner", "editor"]}  a state starting like this, moved only by these
  schedules      [{"every": "week", "day": "sunday"} | {"on": "changed", "who": "record_owner"} | {"before_close": true}]
  limits         [{"max_per_person": 1} | {"places": 10} | {"max_total": 40}]
  closes_at      "YYYY-MM-DDTHH:MM"                              the deadline (opening times / form closes_at)
  compare_fields true                                            a check comparing two fields (e.g. until >= from)
  anonymous      true                                            (form route) responses are anonymous
Plain code, no AI. The same functions check a reference blueprint in the self-test and a built app in a live run.
"""

OWNER = {"route": "Planner", "who_sees": "Data agent", "field_types": "Data agent", "options": "Data agent", "computed": "Rules agent",
         "states": "Rules agent", "limits": "Rules agent", "closes_at": "Rules agent", "compare_fields": "Rules agent",
         "schedules": "Schedules agent", "anonymous": "Planner"}
SHARING = {"own": "collect", "all": "shared", "only_me": "solo", "everyone_reads": "announce"}


def _main_collection(bp):
    """The collection people add to: the one with a form for members, else the first."""
    for s in bp["screens"]:
        for p in s["parts"]:
            if p["type"] == "form" and any(r in s["for"] for r in ("submitter", "guest")):
                return p["collection"]
    return next(iter(bp["data"]), None)


def _cond_has_other(c):
    if not isinstance(c, dict):
        return False
    if "other" in c:
        return True
    return any(_cond_has_other(x) for k in ("all", "any") for x in c.get(k, []))


def check_app(spec, expect):
    """[(name, passed, owner, detail)] for a built app's spec against the expectation."""
    out = []

    def add(key, name, ok, detail=""):
        out.append((name, bool(ok), OWNER[key], "" if ok else detail))

    kind = "app" if spec.get("kind") == "app" else "program" if spec.get("kind") == "program" else "form"
    if "route" in expect:
        add("route", f"built as {expect['route']}", kind == expect["route"], f"built as {kind}")
    if kind != "app":
        if kind == "form":
            _check_form(spec, expect, add)
        return out
    bp = spec["blueprint"]
    main = _main_collection(bp)
    fields = [f for c in bp["data"].values() for f in c["fields"].values()]
    if "who_sees" in expect:
        want = SHARING[expect["who_sees"]]
        add("who_sees", f"the collection people add to is {want}", main and bp["data"][main]["sharing"] == want,
            f"'{main}' is {main and bp['data'][main]['sharing']}")
    for t in expect.get("field_types", []):
        ok = any(f["type"] == t or (t == "money" and f["type"] == "number") for f in fields)
        add("field_types", f"a {t} field", ok, "missing")
    for opts in expect.get("options", []):
        want = {o.lower() for o in opts}
        ok = any(f["type"] in ("choice", "multi_choice") and want <= {o.lower() for o in f.get("options", [])} for f in fields)
        add("options", f"a choice of {', '.join(opts)}", ok, "no choice field offers these")
    r = bp["rules"]
    for c in expect.get("computed", []):
        def fits(x, c=c):
            if c.get("aggregate") and x["aggregate"] != c["aggregate"]:
                return False
            g = c.get("group_by")
            if g == "field" and (not x.get("group_by") or x["group_by"] in ("_by", "_created") or x.get("period")):
                return False
            if g == "_by" and x.get("group_by") != "_by":
                return False
            if g in ("day", "week", "month", "year") and x.get("period") != g:
                return False
            if c.get("where") and not x.get("where"):
                return False
            return True
        add("computed", f"a calculation: {c}", any(fits(x) for x in r["computed"].values()), "no calculation like it")
    if "states" in expect:
        e = expect["states"]
        st = next((s for s in r["states"]), None)
        ok = bool(st) and e.get("start", "").lower() in st["start"].lower()
        movers = {m["who"] for m in st["moves"]} if st else set()
        if e.get("only"):
            ok = ok and movers and movers <= set(e["only"])
        add("states", f"stages starting like '{e.get('start')}', moved only by {', '.join(e.get('only', []))}", ok,
            f"start {st and st['start']}, movers {sorted(movers)}")
    for s in expect.get("schedules", []):
        def fits(x, s=s):
            w = x["when"]
            if s.get("every") and (w.get("every") != s["every"] or (s.get("day") and w.get("day") != s["day"])):
                return False
            if s.get("on") and w.get("on") != s["on"]:
                return False
            if s.get("before_close") and "before_close" not in w:
                return False
            if s.get("who") and x["do"]["who"] != s["who"]:
                return False
            return True
        add("schedules", f"something that happens on its own: {s}", any(fits(x) for x in bp["schedules"]), "no schedule like it")
    for lim in expect.get("limits", []):
        if "places" in lim:
            ok = any(l.get("per_option") and lim["places"] in l["per_option"]["places"].values() for l in r["limits"])
        else:
            k, v = next(iter(lim.items()))
            ok = any(l.get(k) == v for l in r["limits"])
        add("limits", f"a limit: {lim}", ok, f"limits are {r['limits']}")
    if "closes_at" in expect:
        add("closes_at", f"closes at {expect['closes_at']}", any(w.get("closes_at") == expect["closes_at"] for w in r.get("windows", [])),
            f"windows are {r.get('windows')}")
    if expect.get("compare_fields"):
        add("compare_fields", "a check comparing two fields", any(_cond_has_other(c["must"]) for c in r["checks"]), "no such check")
    return out


def _check_form(spec, expect, add):
    for t in expect.get("field_types", []):
        add("field_types", f"a {t} field", any(f["type"] == t for f in spec.get("fields", [])), "missing")
    if "closes_at" in expect:
        add("closes_at", f"closes at {expect['closes_at']}", spec.get("closes_at") == expect["closes_at"], f"closes {spec.get('closes_at')}")
    if expect.get("anonymous"):
        add("anonymous", "responses are anonymous", spec.get("anonymous"), "not anonymous")
