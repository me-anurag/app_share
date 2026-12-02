"""The Tester must pass good apps and CATCH faults. Each fault is introduced on purpose (in the blueprint or in the
platform itself) and the Tester has to report it in the right part.   python -m tests.test_tester   (offline)"""
import copy
import os
import sys
import tempfile
from contextlib import contextmanager

os.environ.update(APPSHARE_DATA=tempfile.mkdtemp(prefix="appshare-tester-"), APPSHARE_MODE="general", APPSHARE_NO_SCHEDULERS="1")
from backend import appruntime, blueprint, runtime, tester  # noqa: E402
from tests.bp_samples import COLLECT, GROUP, SOLO  # noqa: E402

failed = 0


def expect(cond, label):
    global failed
    print(("  PASS  " if cond else "  FAIL  ") + label)
    failed += 0 if cond else 1


def clean(b):
    c, e = blueprint.validate(copy.deepcopy(b))
    assert not e, e
    return c


def fails(report, part=None, text=""):
    return [i for i in report["items"] if not i["passed"] and (part is None or i["part"] == part) and text in i["check"]]


@contextmanager
def patched(obj, name, fn):
    old = getattr(obj, name)
    setattr(obj, name, fn)
    try:
        yield
    finally:
        setattr(obj, name, old)


print("== Good apps pass ==")
for b in (SOLO, COLLECT, GROUP):
    r = tester.run(clean(b))
    expect(r["passed"] and r["checks"] >= 20, f"{b['title']}: {r['checks']} checks, all pass {[i['check'] for i in fails(r)][:3]}")

print("\n== Faults in the blueprint are caught ==")
imp = copy.deepcopy(COLLECT)
imp["data"]["collections"]["requests"]["fields"]["qty"] = {"type": "number", "label": "How many", "max": 5}
imp["rules"]["checks"] = [{"collection": "requests", "must": {"field": "qty", "op": ">", "value": 10}, "message": "Order more than 10."}]
r = tester.run(clean(imp))
expect(fails(r, text="a normal record can be saved"), "a check no record can ever pass (more than 10, but at most 5) is reported")

print("\n== Faults in the platform are caught (the Tester checks behaviour, not the blueprint's words) ==")
with patched(runtime, "_can", lambda rule, role, action, mine: True):
    r = tester.run(clean(COLLECT))
expect(len(fails(r, "sharing")) >= 3, f"sharing switched off: {len(fails(r, 'sharing'))} sharing failures reported")

orig_rules = appruntime._rules_on_write


def no_states(conn, a, col, rec, role, user, guest, old=None, record_id=None, record_mine=True):
    b = copy.deepcopy(appruntime.blueprint_of(a))
    saved = b["rules"]["states"]
    try:
        spec_states = saved
        appruntime_bp = appruntime.blueprint_of
        appruntime.blueprint_of = lambda a_: {**appruntime_bp(a_), "rules": {**appruntime_bp(a_)["rules"], "states": []}}
        return orig_rules(conn, a, col, rec, role, user, guest, old, record_id, record_mine)
    finally:
        appruntime.blueprint_of = appruntime_bp


with patched(appruntime, "_rules_on_write", no_states):
    r = tester.run(clean(COLLECT))
expect(fails(r, "rules", "move") and fails(r, "rules", "starts as"), "state moves open to anyone, and no start state: both reported")


def no_limits(conn, a, col, rec, role, user, guest, old=None, record_id=None, record_mine=True):
    bp_of = appruntime.blueprint_of
    try:
        appruntime.blueprint_of = lambda a_: {**bp_of(a_), "rules": {**bp_of(a_)["rules"], "limits": []}}
        return orig_rules(conn, a, col, rec, role, user, guest, old, record_id, record_mine)
    finally:
        appruntime.blueprint_of = bp_of


with patched(appruntime, "_rules_on_write", no_limits):
    r = tester.run(clean(COLLECT))
expect(fails(r, "rules", "per person") and fails(r, "rules", "place"), "limits ignored: per-person and places failures reported")

orig_computed = appruntime.computed


def off_by_one(conn, a, user, guest):
    out = orig_computed(conn, a, user, guest)
    for v in out.values():
        if "value" in v and isinstance(v["value"], (int, float)):
            v["value"] += 1
        if "groups" in v:
            v["groups"] = {k: (x + 1 if isinstance(x, (int, float)) else x) for k, x in v["groups"].items()}
    return out


with patched(appruntime, "computed", off_by_one):
    r = tester.run(clean(GROUP))
expect(fails(r, "computed"), "a calculation that is off by one is reported")

with patched(appruntime, "fire", lambda *a, **k: 0):
    r = tester.run(clean(COLLECT))
expect(fails(r, "schedules"), "schedules that don't fire are reported")

with patched(appruntime, "_value", lambda conn, a, f, v, user, guest: v):
    r = tester.run(clean(GROUP))
expect(len(fails(r, "data")) >= 3, f"type checks switched off: {len(fails(r, 'data'))} data failures reported")

print("\n== Found in the live run with real models (kept as regressions) ==")
lost = copy.deepcopy(COLLECT)                        # a change that left members without their form (version 2 of a live app)
lost["screens"] = [x for x in lost["screens"] if x["id"] == "manage"]
lost["screens"][0]["parts"].insert(0, {"type": "custom", "title": "Count", "uses": ["requests"], "code": "<p>x</p>"})
r = tester.run(clean(lost))
expect(fails(r, "screens") and "Screens agent" in tester.problems_by_agent(r), "members without a screen to add are reported, for the Screens agent")

loan = copy.deepcopy(COLLECT)                        # 'until' must not be before 'from': two fields compared
f = loan["data"]["collections"]["requests"]["fields"]
f["start"] = {"type": "date", "label": "From"}
f["end"] = {"type": "date", "label": "Until"}
loan["rules"]["checks"] = [{"collection": "requests", "must": {"field": "end", "op": ">=", "other": "start"}, "message": "Until can't be before From."}]
loan["rules"]["computed"]["per_month"] = {"collection": "requests", "aggregate": "count", "group_by": "start", "period": "month", "label": "Requests per month"}
cl = clean(loan)
r = tester.run(cl)
expect(r["passed"], f"an app comparing two dates and counting per month passes ({r['checks']} checks)")
w = tester.World(tester._without_limits(cl))
u, g = w.who("member_a")
bad_ok, _ = tester._try(lambda: appruntime.add(w.conn, w.app(), u, g, "requests", {"item": "Laptop", "start": "2027-01-10", "end": "2027-01-05"}))
good_ok, _ = tester._try(lambda: appruntime.add(w.conn, w.app(), u, g, "requests", {"item": "Laptop", "start": "2027-01-10", "end": "2027-01-12"}))
half_ok, _ = tester._try(lambda: appruntime.add(w.conn, w.app(), u, g, "requests", {"item": "Camera", "start": "2027-02-01"}))
expect(not bad_ok and good_ok and half_ok, "an end before the start is refused; a later end, or no end yet, is accepted")
got = appruntime.computed(w.conn, w.app(), *w.who("owner"))["per_month"]["groups"]
expect(got == {"2027-01": 1, "2027-02": 1}, f"counts per month: {got}")
dup = copy.deepcopy(COLLECT)                         # the same move listed for the owner AND for editors (written so by a real model)
dup["rules"]["states"][0]["moves"] = [{"from": "Pending", "to": t, "who": w} for w in ("owner", "editor") for t in ("Approved", "Rejected")]
r = tester.run(clean(dup))
expect(r["passed"], "a move listed for both the owner and editors works for both (the runtime once checked only the first)")
_, errs = blueprint.validate({**copy.deepcopy(loan), "rules": {**loan["rules"], "checks": [{"collection": "requests", "message": "x",
                                                                                            "must": {"field": "end", "op": ">=", "other": "item"}}]}})
expect(any("can't be compared" in e for e in errs), "comparing a date with a choice is refused by the Validator")

print(f"\n{'ALL PASSED' if not failed else str(failed) + ' FAILED'}")
sys.exit(failed)
