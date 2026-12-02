"""The parts store: shared apps that passed the Tester become starting points; the Planner starts from one that fits and
briefs only what differs; the Screens agent reuses a tested custom part instead of new code (scripted model, no cost).
python -m tests.test_parts"""
import copy
import json
import os
import sys
import tempfile

os.environ.update(APPSHARE_DATA=tempfile.mkdtemp(prefix="appshare-parts-"), APPSHARE_MODE="general", APPSHARE_NO_SCHEDULERS="1",
                  APPSHARE_BUILD_LEAD="planner", ANTHROPIC_API_KEY="offline-test-not-a-key")
from fastapi.testclient import TestClient  # noqa: E402

from backend import agents, main, monitor, parts  # noqa: E402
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
SCREENS = copy.deepcopy(G["screens"])
SCREENS[0]["parts"].append({"type": "custom", "title": "Task count", "uses": ["tasks"], "code": PART_CODE})

fake = FakeClaude(agents, {
    "planner": [[tool("find_parts", need="team task board with stages")],
                [tool("ask_data_agent", brief="Team tasks with stages; notes from the lead.")],
                [tool("ask_rules_agent", brief="Count done tasks."), tool("ask_schedules_agent", brief="Morning reminder.")],
                [tool("ask_screens_agent", brief="Board, calendar, posting screen.")],
                [tool("save_app", title="Team tasks", description="Our shared task board.", reason="All parts ready.")],
                text("Built your team board.")],
    "bp_data": [[tool("submit_data", data=G["data"], reason="r")]],
    "rules": [[tool("submit_rules", rules=G["rules"], reason="r")]],
    "schedules": [[tool("submit_schedules", schedules=G["schedules"], reason="r")]],
    "screens": [[tool("ask_code_agent", brief="Show how many tasks there are.", title="Task count", uses=["tasks"])],
                [tool("submit_screens", screens=SCREENS, reason="r")]],
    "code": [[tool("submit_part", code=PART_CODE, reason="A live count")]],
})
agents._call_model = fake
owner = TestClient(main.app)
owner.post("/api/login", json={"email": "riya@example.com"}).raise_for_status()

print("== A tested app joins the store when it is shared ==")
owner.post("/api/agent/build", json={"message": "A task board for our book club with stages and a morning reminder."}).raise_for_status()
a = connect().execute("SELECT * FROM apps WHERE title = 'Team tasks'").fetchone()
expect(a is not None, "the first app was built from scratch (nothing stored yet)")
expect(not connect().execute("SELECT 1 FROM parts").fetchone(), "a draft is not in the store")
owner.post(f"/api/apps/{a['id']}/share", json={"entries": [], "link_access": "org", "publish": True}).raise_for_status()
rows = {r["kind"]: r for r in connect().execute("SELECT * FROM parts WHERE source_app = ?", (a["id"],))}
expect("app" in rows and rows["app"]["checks"] > 20, f"once shared, its blueprint is a part ({rows.get('app') and rows['app']['checks']} checks passed)")
expect("custom" in rows, "and its browser-tested custom part is a part of its own")
body = rows["app"]["body"]
emails = [r[0] for r in connect().execute("SELECT email FROM users")]
expect(not any(e in body for e in emails) and "records" not in json.loads(body), "a part holds structure only: no records, no emails")

print("\n== Finding the closest part ==")
c = connect()
hit = parts.find_apps(c, "we need a board to track our team's tasks and their stage")
expect(hit and hit[0]["title"] == "Team tasks" and "tasks" in hit[0]["collections"], "a similar need finds it, with its data and screens")
expect(not parts.find_apps(c, "wedding catering menu tasting"), "an unrelated need finds nothing")

print("\n== Starting from a stored app: only what differs is briefed ==")
pid = hit[0]["part_id"]
R2 = copy.deepcopy(G["rules"])
fake.calls.clear()
fake.scripts["planner"] = [[tool("find_parts", need="task board for a study group")],
                           [tool("start_from_part", part_id=pid, reason="Same shape: tasks with stages and notes.")],
                           [tool("ask_rules_agent", brief="Same, but also count the tasks still to do.")],
                           [tool("save_app", title="Study group tasks", reason="Stored board, one more count.")],
                           text("Built it from your team board.")]
R2["computed"]["open"] = {"collection": "tasks", "aggregate": "count", "where": {"field": "stage", "op": "!=", "value": "Done"}, "label": "Still to do"}
fake.scripts["rules"] = [[tool("submit_rules", rules=R2, reason="One more count.")]]
owner2 = TestClient(main.app)
owner2.post("/api/login", json={"email": "riya@example.com"}).raise_for_status()
owner2.post("/api/agent/build", json={"message": "A task board for my study group, also showing how many are still to do."}).raise_for_status()
b = connect().execute("SELECT * FROM apps WHERE title = 'Study group tasks'").fetchone()
bbp = json.loads(b["spec"])["blueprint"] if b else {}
expect(b is not None and set(bbp["data"]) == {"tasks", "notes"} and "open" in bbp["rules"]["computed"],
       "saved: the stored app's parts plus the one change")
expect(set(fake.calls) == {"planner", "rules"}, f"only the Rules agent was briefed (calls: {sorted(set(fake.calls))})")
expect(connect().execute("SELECT uses FROM parts WHERE id = ?", (pid,)).fetchone()[0] == 1, "the stored app counts one more use")
from backend import tester  # noqa: E402
expect(tester.latest(connect(), b["id"])["passed"], "the result still went through the Validator and the Tester")

print("\n== The Screens agent reuses a tested custom part ==")
cid = connect().execute("SELECT id FROM parts WHERE kind = 'custom'").fetchone()[0]
S3 = copy.deepcopy(G["screens"])
S3[0]["parts"].append({"type": "custom", "from_part": cid, "title": "How many tasks", "uses": ["tasks"]})
fake.calls.clear()
fake.scripts["planner"] = [[tool("ask_data_agent", brief="Chores with stages; notes.")], [tool("ask_rules_agent", brief="Count done chores.")],
                           [tool("ask_screens_agent", brief="Board and a count.")],
                           [tool("save_app", title="House chores", reason="r")], text("Done.")]
fake.scripts["bp_data"] = [[tool("submit_data", data=G["data"], reason="r")]]
fake.scripts["rules"] = [[tool("submit_rules", rules=G["rules"], reason="r")]]
fake.scripts["screens"] = [[tool("find_custom_parts", need="how many tasks")], [tool("submit_screens", screens=S3, reason="Reused the tested count.")]]
owner2.post("/api/agent/build", json={"message": "A chores board for our flat, with a count of chores."}).raise_for_status()
h = connect().execute("SELECT * FROM apps WHERE title = 'House chores'").fetchone()
hp = [p for s in json.loads(h["spec"])["blueprint"]["screens"] for p in s["parts"] if p["type"] == "custom"] if h else []
expect(h is not None and hp and hp[0]["code"] == PART_CODE, "the stored part's tested code was filled in, and the app saved")
expect("code" not in fake.calls, "no new code was written (the Code agent wasn't asked)")
other = copy.deepcopy(G["data"])
other["collections"]["tasks"]["fields"].pop("stage")
expect(not parts.find_custom(connect(), "how many tasks", {"collections": {"jobs": other["collections"]["tasks"]}}),
       "a part isn't offered to a draft without the data it needs")

print("\n== A part leaves with its app ==")
owner.delete(f"/api/apps/{a['id']}").raise_for_status()
expect(not connect().execute("SELECT 1 FROM parts WHERE source_app = ?", (a["id"],)).fetchone(), "deleting the app removes its parts")

print(f"\n{'ALL PASSED' if not failed else str(failed) + ' FAILED'}")
sys.exit(failed)
