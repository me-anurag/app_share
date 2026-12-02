"""The factory evaluation's own checks are correct (offline, no AI): apps the real models built correctly pass every
check of their request, and a copy broken in one part fails exactly the check of the agent that owns that part.
python -m tests.test_factory_eval"""
import copy
import json
import os
import subprocess
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from evals import factory_cases, factory_checks, factory_eval  # noqa: E402

failed = 0


def expect(cond, label):
    global failed
    print(("  PASS  " if cond else "  FAIL  ") + label)
    failed += 0 if cond else 1


DAY = datetime(2026, 12, 2)                  # the day the reference apps were built
REFS = json.load(open(os.path.join(ROOT, "evals", "factory_refs.json"), encoding="utf-8"))
CASES = {c["id"]: factory_cases.resolve(c, DAY) for c in factory_cases.load()}


def failing(spec, case_id):
    return [(n, o) for n, ok, o, _ in factory_checks.check_app(spec, CASES[case_id]["expect"]) if not ok]


print("== Apps the real models built correctly pass every check ==")
for cid, ref in REFS.items():
    res = factory_checks.check_app(ref["spec"], CASES[cid]["expect"])
    expect(res and all(x[1] for x in res), f"{cid}: {sum(x[1] for x in res)} of {len(res)} checks pass")


def broken(cid, fn):
    s = copy.deepcopy(REFS[cid]["spec"])
    fn(s["blueprint"])
    return failing(s, cid)


print("\n== A copy broken in one part fails that part's check, owned by the right agent ==")
main = lambda bp: factory_checks._main_collection(bp)       # noqa: E731
MUT = [
    ("D2-loans", "sharing: everyone sees all", lambda bp: bp["data"][main(bp)].update(sharing="shared"), "Data agent"),
    ("D2-loans", "no message when decided", lambda bp: bp.update(schedules=[]), "Schedules agent"),
    ("D2-loans", "members can approve", lambda bp: bp["rules"]["states"][0]["moves"].append({"from": bp["rules"]["states"][0]["start"], "to": "Approved", "who": "submitter"}), "Rules agent"),
    ("D2-loans", "no until-after-from check", lambda bp: bp["rules"].update(checks=[]), "Rules agent"),
    ("D3-shifts", "no places per shift", lambda bp: bp["rules"].update(limits=[l for l in bp["rules"]["limits"] if not l.get("per_option")]), "Rules agent"),
    ("D3-shifts", "wrong closing time", lambda bp: [w.update(closes_at="2026-12-19T20:00") for w in bp["rules"]["windows"]], "Rules agent"),
    ("D3-shifts", "no reminder before closing", lambda bp: bp.update(schedules=[s for s in bp["schedules"] if "before_close" not in s["when"]]), "Schedules agent"),
    ("D1-expenses", "a total over everything, not per category", lambda bp: [c.pop("group_by", None) for c in bp["rules"]["computed"].values()], "Rules agent"),
    ("D1-expenses", "reminder on Monday", lambda bp: [s["when"].update(day="monday") for s in bp["schedules"]], "Schedules agent"),
    ("D1-expenses", "shared with others", lambda bp: bp["data"][main(bp)].update(sharing="collect"), "Data agent"),
]
for cid, what, fn, owner in MUT:
    f = broken(cid, fn)
    expect(f and all(o == owner for _, o in f), f"{cid} — {what}: caught by {sorted({o for _, o in f}) or 'nothing'}")

print("\n== Form-team requests ==")
form = {"title": "Essays", "kind": "form", "fields": [{"id": "essay", "type": "file", "label": "Essay"}], "closes_at": CASES["D7-uploads"]["expect"]["closes_at"]}
expect(not failing(form, "D7-uploads"), "a file upload with the right deadline passes")
expect(failing({**form, "fields": [{"id": "e", "type": "long_text", "label": "Essay"}]}, "D7-uploads"), "without a file field it fails")
expect(failing(REFS["D1-expenses"]["spec"], "D7-uploads")[0][0].startswith("built as form"), "a blueprint where the form team was needed fails the route check (Planner)")
expect(failing({"title": "F", "kind": "feedback", "fields": [], "anonymous": False}, "D8-anon-feedback"), "feedback that isn't anonymous fails")

print("\n== Requests and splits ==")
expect(all("{" not in c["text"] for c in CASES.values()), "every date in the requests is filled in for the run day")
expect(CASES["D3-shifts"]["expect"]["closes_at"] == "2026-12-18T20:00" and "Friday 18 December at 8 pm" in CASES["D3-shifts"]["text"],
       "relative dates: 'Friday 18 December at 8 pm' ↔ 2026-12-18T20:00")
ids = [f"S{i}" for i in range(200)]
held = sum(factory_cases.split_of(i) == "heldout" for i in ids)
expect(45 <= held <= 75 and all(factory_cases.split_of(i) == factory_cases.split_of(i) for i in ids), f"the survey split is fixed and about 30% held out ({held} of 200)")
expect(all(c["synthetic"] for c in factory_cases.load()), "made-up requests are labelled synthetic")

print("\n== The summary and the report ==")
fake = [{"case": "A", "repeat": 0, "success": True, "route": "app", "secs": 40, "cost": 0.05, "saves_sent_back": 0, "parts_reused": 0,
         "checks": [{"name": "x", "ok": True, "owner": "Rules agent", "detail": ""}], "use": [],
         "agents": {"planner": {"runs": 1, "ms": 20000, "calls": 5, "tokens_in": 1, "tokens_out": 1, "cost": 0.045}}},
        {"case": "B", "repeat": 0, "success": False, "route": "app", "secs": 60, "cost": 0.07, "saves_sent_back": 1, "parts_reused": 1,
         "checks": [{"name": "y", "ok": False, "owner": "Schedules agent", "detail": "no schedule like it"}], "use": [],
         "agents": {"planner": {"runs": 1, "ms": 30000, "calls": 7, "tokens_in": 1, "tokens_out": 1, "cost": 0.06}}}]
s = factory_eval.summarise(fake)
expect(s["built_correctly"] == 1 and s["coverage"] == 0.5 and s["coverage_95"][0] < 0.5 < s["coverage_95"][1], f"coverage 1 of 2 with its interval {s['coverage_95']}")
expect(s["defects_by_owner"]["Schedules agent"]["failed"] == 1 and s["agents"]["planner"]["avg_calls"] == 6.0, "misses counted per owner; averages per agent")
md = factory_eval.report_md(s, fake, {"when": "now", "source": "dev"})
expect("synthetic" in md and "Built correctly: 1 of 2" in md and "no schedule like it" in md, "the report says it's synthetic and names each miss")

print("\n== Running it costs nothing unless confirmed ==")
r = subprocess.run([sys.executable, "-X", "utf8", "-m", "evals.factory_eval", "--estimate"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
expect(r.returncode == 0 and "about $" in r.stdout, "--estimate prints the cost: " + r.stdout.strip().splitlines()[0])
r = subprocess.run([sys.executable, "-X", "utf8", "-m", "evals.factory_eval", "--live"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
expect(r.returncode != 0 and "--yes" in (r.stdout + r.stderr), "--live without --yes refuses")

print(f"\n{'ALL PASSED' if not failed else str(failed) + ' FAILED'}")
sys.exit(failed)
