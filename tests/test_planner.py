"""The build team for blueprint apps (scripted model, no cost): Planner → Data agent → Rules + Schedules agents in
parallel → Screens agent (which can ask the Code agent for a custom part) → save; the rework loop; versions; an edit
that would affect saved records waits for the person's OK; form-only needs go to the form team.
python -m tests.test_planner"""
import copy
import json
import os
import sys
import tempfile

os.environ.update(APPSHARE_DATA=tempfile.mkdtemp(prefix="appshare-plan-"), APPSHARE_MODE="general", APPSHARE_NO_SCHEDULERS="1",
                  APPSHARE_BUILD_LEAD="planner", ANTHROPIC_API_KEY="offline-test-not-a-key")
from fastapi.testclient import TestClient  # noqa: E402

from backend import agents, blueprint, main, sandbox_test, trace  # noqa: E402
from backend.db import connect  # noqa: E402
from tests.bp_samples import GROUP  # noqa: E402
from tests.fake_claude import FakeClaude, text, tool  # noqa: E402

failed = 0


def expect(cond, label):
    global failed
    print(("  PASS  " if cond else "  FAIL  ") + label)
    failed += 0 if cond else 1


G = copy.deepcopy(GROUP)
PART_CODE = ("<p id=n>…</p><script>appshare.ready.then(async()=>{const r=await appshare.list('tasks');"
             "n.textContent=r.length+' tasks'});appshare.onChange(async()=>{n.textContent=(await appshare.list('tasks')).length+' tasks'})</script>")
CUSTOM = {"type": "custom", "title": "Task count", "uses": ["tasks"], "code": PART_CODE}
SCREENS_OK = copy.deepcopy(G["screens"])
SCREENS_OK[0]["parts"].append(CUSTOM)
SCREENS_BROKEN = [s for s in copy.deepcopy(G["screens"]) if s["id"] != "post"]       # nothing adds to "notes"

fake = FakeClaude(agents, {
    "planner": [[tool("ask_data_agent", brief="Team tasks with stages and notes from the lead.")],
                [tool("ask_rules_agent", brief="Count done tasks; a task must say what it is."), tool("ask_schedules_agent", brief="Daily morning reminder.")],
                [tool("ask_screens_agent", brief="Board for everyone, calendar, a posting screen for the lead.")],
                [tool("save_app", title="Team tasks", description="Our shared task board.", reason="All four parts ready.",
                      share_suggestions=[{"type": "group", "name": "Book club", "role": "submitter"}])],
                text("Built your team board. Everyone in the book club can add tasks; only you post notes. Check it and press Share.")],
    "bp_data": [[tool("submit_data", data=G["data"], reason="Tasks everyone shares; notes only the lead writes.")]],
    "rules": [[tool("submit_rules", rules=G["rules"], reason="The need asks for a done count and named tasks.")]],
    "schedules": [[tool("submit_schedules", schedules=G["schedules"], reason="A morning nudge was asked for.")]],
    "screens": [[tool("ask_code_agent", brief="Show how many tasks there are.", title="Task count", uses=["tasks"])],
                [tool("submit_screens", screens=SCREENS_BROKEN, reason="first try")],
                [tool("submit_screens", screens=SCREENS_OK, reason="Members get the board and a form; the lead gets a posting screen.")]],
    "code": [[tool("submit_part", code=PART_CODE, reason="A live count")]],
})
agents._call_model = fake

owner = TestClient(main.app)
owner.post("/api/login", json={"email": "riya@example.com"}).raise_for_status()

print("== A new app: the agents build it in order ==")
r = owner.post("/api/agent/build", json={"message": "A task board for our book club: stages, due dates, and notes only I post. Remind everyone every morning."}).json()
row = connect().execute("SELECT * FROM apps WHERE title = 'Team tasks'").fetchone()
spec = json.loads(row["spec"]) if row else {}
bp = spec.get("blueprint") or {}
expect(row is not None and spec.get("kind") == "app" and row["status"] == "draft", "saved as a private draft blueprint app")
expect(set(bp.get("data", {})) == {"tasks", "notes"} and bp["data"]["notes"]["sharing"] == "announce", "the Data agent's collections and sharing rules are in it")
expect("done" in bp.get("rules", {}).get("computed", {}) and len(bp.get("schedules", [])) == 1, "the Rules and Schedules agents' sections are in it")
expect(any(p["type"] == "custom" for s in bp.get("screens", []) for p in s["parts"]), "the Screens agent placed the Code agent's custom part")
calls = fake.calls
expect(calls.index("bp_data") < min(calls.index("rules"), calls.index("schedules")) and max(calls.index("rules"), calls.index("schedules")) < calls.index("screens"),
       "order: Data first, then Rules and Schedules, then Screens")
expect(calls.count("screens") == 3, "the rework loop: the Screens agent's incomplete version was refused and it fixed it")
expect(json.loads(row["share_suggestions"])[0]["name"] == "Book club", "the audience is a real group, ready in the Share dialog")
expect([v["version"] for v in blueprint.versions(connect(), row["id"])] == [1], "version 1 is recorded")
from backend import tester  # noqa: E402
rep = tester.latest(connect(), row["id"])
expect(rep and rep["passed"] and rep["version"] == 1 and rep["checks"] >= 20, f"the Tester's report is stored with version 1 ({rep and rep['checks']} checks)")
steps = [s for j in trace.list_journeys() if j["app_id"] == row["id"] for run in trace.get_journey(j["id"])["runs"] for s in run["steps"]]
first_screens = next((s for s in steps if s["kind"] == "tool" and s["name"] == "submit_screens"), None)
expect(first_screens is not None and not first_screens["ok"] and "nothing adds records" in json.dumps(first_screens["detail"]),
       "the refusal reason is in the trace")
runs = {run["agent"] for j in trace.list_journeys() if j["app_id"] == row["id"] for run in trace.get_journey(j["id"])["runs"]}
expect({"planner", "data", "rules", "schedules", "screens", "code"} <= runs, f"every agent's work is traced by its plain name {sorted(runs)}")
if sandbox_test.available():
    code_ok = [s for s in steps if s["kind"] == "tool" and s["name"] == "submit_part"]
    expect(code_ok and code_ok[-1]["ok"], "the custom part passed the browser test before it was accepted")

print("\n== Changing it: an edit that would affect saved records waits for the person ==")
slug = row["slug"]
owner.post(f"/api/apps/{row['id']}/share", json={"entries": [], "link_access": "restricted", "publish": True})
owner.post(f"/api/app/{slug}/data/tasks", json={"what": "Pick the next book", "stage": "Doing"}).raise_for_status()
d2 = copy.deepcopy(G["data"])
d2["collections"]["tasks"]["fields"]["stage"]["options"] = ["To do", "Done"]        # drops "Doing", which a task uses
sess = r["session_id"]
fake.scripts["planner"] = [[tool("get_current_app")], [tool("ask_data_agent", brief="Only two stages: To do and Done.")],
                           [tool("save_app", title="Team tasks", reason="Two stages only.")],
                           text("Removing 'Doing' affects 1 task that's in it. Shall I go ahead?")]
fake.scripts["bp_data"] = [[tool("submit_data", data=d2, reason="Two stages, as asked.")]]
r2 = owner.post("/api/agent/build", json={"message": "Just two stages: To do and Done.", "session_id": sess, "app_id": row["id"]}).json()
spec2 = json.loads(connect().execute("SELECT spec FROM apps WHERE id = ?", (row["id"],)).fetchone()[0])
expect(spec2["blueprint"]["data"]["tasks"]["fields"]["stage"]["options"] == ["To do", "Doing", "Done"], "not saved yet: the unsafe change waits")
expect("Shall I go ahead" in (r2.get("reply") or ""), "the Planner asks the person")
fake.scripts["planner"] = [[tool("save_app", title="Team tasks", reason="The person agreed.", confirm_data_changes=True)], text("Done: two stages now.")]
owner.post("/api/agent/build", json={"message": "Yes, go ahead.", "session_id": sess, "app_id": row["id"]}).raise_for_status()
spec3 = json.loads(connect().execute("SELECT spec FROM apps WHERE id = ?", (row["id"],)).fetchone()[0])
expect(spec3["blueprint"]["data"]["tasks"]["fields"]["stage"]["options"] == ["To do", "Done"] and
       [v["version"] for v in blueprint.versions(connect(), row["id"])] == [2, 1], "after the OK it's saved as version 2")

print("\n== The Tester blocks a save and names the agent to fix it ==")
IMP_RULES = copy.deepcopy(G["rules"])
IMP_RULES["checks"] = [{"collection": "tasks", "must": {"field": "due", "op": "<", "value": "2000-01-01"}, "message": "Due before 2000."}]
fake.scripts["planner"] = [[tool("ask_data_agent", brief="Tasks and notes.")], [tool("ask_rules_agent", brief="Rules.")],
                           [tool("ask_screens_agent", brief="Screens.")], [tool("save_app", title="Strict tasks", reason="Ready.")],
                           [tool("ask_rules_agent", brief="The Tester says no task can be saved: fix the check.")],
                           [tool("save_app", title="Strict tasks", reason="Fixed the rule.")], text("Built it.")]
fake.scripts["bp_data"] = [[tool("submit_data", data=G["data"], reason="r")]]
fake.scripts["rules"] = [[tool("submit_rules", rules=IMP_RULES, reason="r")]]
fake.scripts["screens"] = [[tool("submit_screens", screens=G["screens"], reason="r")]]
fake.calls.clear()
owner2 = TestClient(main.app)
owner2.post("/api/login", json={"email": "riya@example.com"}).raise_for_status()


def second_rules():                     # the Rules agent's second brief gets the fixed rules
    fake.scripts["rules"] = [[tool("submit_rules", rules=G["rules"], reason="Fixed: tasks need a name.")]]


orig_call = agents._call_model


def watching(model, effort, system, tools, messages):
    from backend import planner as _pl
    if system == _pl.RULES_SYSTEM and fake.calls.count("rules") == 1:
        second_rules()
    return orig_call(model, effort, system, tools, messages)


agents._call_model = watching
owner2.post("/api/agent/build", json={"message": "A strict task list."}).raise_for_status()
agents._call_model = fake
strict = connect().execute("SELECT id FROM apps WHERE title = 'Strict tasks'").fetchone()
steps = [st for j in trace.list_journeys() for run in trace.get_journey(j["id"])["runs"] if run["agent"] == "planner"
         for st in run["steps"] if st["kind"] == "tool" and st["name"] == "save_app"]
blocked = [st for st in steps if not st["ok"] and "Tester" in json.dumps(st["detail"]) and "Rules agent" in json.dumps(st["detail"])]
expect(blocked, "the first save was blocked by the Tester, which named the Rules agent")
expect(strict is not None and tester.latest(connect(), strict["id"])["passed"], "after the Rules agent's fix the app saved, with a passing report")

print("\n== A change that drops screens goes back to the Screens agent (found with real models) ==")
fake.scripts["planner"] = [[tool("ask_screens_agent", brief="Add a count of open tasks on the lead's screen.")],
                           [tool("save_app", title="Team tasks", reason="Count added.")],
                           [tool("ask_screens_agent", brief="Keep every screen; add the count.")],
                           [tool("save_app", title="Team tasks", reason="Count added, all screens kept.")], text("Added the count.")]
only_lead = [x for x in copy.deepcopy(spec3["blueprint"]["screens"]) if x["id"] != "cal"]     # the calendar quietly dropped
fake.scripts["screens"] = [[tool("submit_screens", screens=only_lead, reason="Only the changed screen.")],
                           [tool("submit_screens", screens=copy.deepcopy(spec3["blueprint"]["screens"]), reason="All screens kept.")]]
owner.post("/api/agent/build", json={"message": "Add a count of open tasks.", "session_id": sess, "app_id": row["id"]}).raise_for_status()
saves = [st for j in trace.list_journeys() if j["app_id"] == row["id"] for run in trace.get_journey(j["id"])["runs"] if run["agent"] == "planner"
         for st in run["steps"] if st["kind"] == "tool" and st["name"] == "save_app"]
dropped = [st for st in saves if not st["ok"] and "was dropped" in json.dumps(st["detail"])]
spec4 = json.loads(connect().execute("SELECT spec FROM apps WHERE id = ?", (row["id"],)).fetchone()[0])
expect(dropped and "Screens agent" in json.dumps(dropped[-1]["detail"]), "the save that quietly dropped the calendar screen was sent back to the Screens agent")
expect({x["id"] for x in spec4["blueprint"]["screens"]} == {x["id"] for x in spec3["blueprint"]["screens"]}, "after the fix every screen is still there")
expect(any(p.get("code") == PART_CODE for x in spec4["blueprint"]["screens"] for p in x["parts"]) or
       not any(p["type"] == "custom" for x in spec3["blueprint"]["screens"] for p in x["parts"]), "a kept custom part kept its tested code")

print("\n== Form-only needs go to the form team ==")
fake.scripts["planner"] = [[tool("use_form_team", brief="Collect assignment files (PDF) from the book club by Friday.")], text("Your upload form is ready.")]
fake.scripts["builder"] = [[tool("save_app", spec={"title": "Essay upload", "fields": [{"id": "essay", "type": "file", "label": "Your essay", "required": True, "accept": [".pdf"]}]},
                                 reason="A file upload needs the form engine.")], text("Built the upload form.")]
owner.post("/api/agent/build", json={"message": "I need people to upload their essays as PDF files."}).raise_for_status()
up = connect().execute("SELECT spec FROM apps WHERE title = 'Essay upload'").fetchone()
expect(up is not None and json.loads(up[0])["fields"][0]["type"] == "file", "a file upload was handed to the form team and built there")

print(f"\n{'ALL PASSED' if not failed else str(failed) + ' FAILED'}")
sys.exit(failed)
