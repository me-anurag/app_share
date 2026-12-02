"""The runtime: apps that run their own code inside AppShare, with one sharing rule per data collection enforced by
the server for every person.   python -m tests.test_runtime   (offline, no AI, throwaway workspace)"""
import os
import sys
import tempfile

os.environ.update(APPSHARE_BUILD_LEAD="builder", APPSHARE_DATA=tempfile.mkdtemp(prefix="appshare-run-"), APPSHARE_MODE="university", APPSHARE_NO_SCHEDULERS="1")
from fastapi.testclient import TestClient  # noqa: E402

from backend import main, runtime  # noqa: E402
from backend.db import connect  # noqa: E402
from backend.seed import Seeder  # noqa: E402
from backend.spec import validate_spec  # noqa: E402

failed = 0


def expect(cond, label):
    global failed
    print(("  PASS  " if cond else "  FAIL  ") + label)
    failed += 0 if cond else 1


HTML = "<h1>Any app</h1><script>appshare.ready.then(a => document.body.dataset.me = a.me.name)</script>"
DATA = {"notes": {"rule": "solo"}, "entries": {"rule": "collect"}, "items": {"rule": "shared"}, "news": {"rule": "announce"}}

print("== The program part of a spec is checked ==")
_, e = validate_spec({"title": "X", "kind": "program", "data": DATA})
expect(any("program.html" in x for x in e), "an app without code is refused")
_, e = validate_spec({"title": "X", "kind": "program", "program": {"html": HTML}})
expect(any("collection" in x for x in e), "an app must declare its data and sharing rules")
_, e = validate_spec({"title": "X", "kind": "program", "program": {"html": HTML}, "data": {"items": {"rule": "everyone"}}})
expect(any("rule must be one of" in x for x in e), "an unknown sharing rule is refused")
_, e = validate_spec({"title": "X", "kind": "program", "program": {"html": '<script src="https://evil.example/x.js"></script>'}, "data": DATA})
expect(any("outside scripts" in x for x in e), "loading outside scripts is refused")
clean, e = validate_spec({"title": "Shared app", "kind": "program", "program": {"html": HTML}, "data": DATA})
expect(not e and clean["data"]["items"]["rule"] == "shared", "a valid program app passes with its rules")

conn = connect()
sd = Seeder(conn)
app_id, _ = sd.app("dr.mehta@riverside.edu", {"title": "Shared app", "kind": "program", "program": {"html": HTML}, "data": DATA}, [])
conn.commit()
slug = connect().execute("SELECT slug FROM apps WHERE id = ?", (app_id,)).fetchone()[0]


def client(email=None):
    c = TestClient(main.app)
    if email:
        c.post("/api/login", json={"email": email}).raise_for_status()
    return c


owner, kabir, diya = client("dr.mehta@riverside.edu"), client("kabir@riverside.edu"), client("diya@riverside.edu")
D = lambda name: f"/api/run/{slug}/data/{name}"

print("\n== A draft is private ==")
conn = connect()
conn.execute("UPDATE apps SET status = 'draft' WHERE id = ?", (app_id,))
conn.commit()
expect(owner.get(f"/api/run/{slug}").status_code == 200 and kabir.get(f"/api/run/{slug}").status_code == 403, "only the creator can open a draft")
conn.execute("UPDATE apps SET status = 'published' WHERE id = ?", (app_id,))
conn.commit()
expect(kabir.get(f"/api/run/{slug}").status_code == 403, "published but not shared: still no access")
gid = connect().execute("SELECT id FROM groups WHERE name = 'All students'").fetchone()[0]
owner.post(f"/api/apps/{app_id}/share", json={"entries": [{"type": "group", "id": gid, "role": "submitter"}]}).raise_for_status()
m = kabir.get(f"/api/run/{slug}").json()
expect(m.get("me", {}).get("role") == "submitter" and m["collections"]["items"] == "shared", "shared with the class: students open it as submitters")

print("\n== solo: only the creator ==")
expect(owner.post(D("notes"), json={"t": "mine"}).status_code == 200 and len(owner.get(D("notes")).json()["records"]) == 1, "the creator writes and reads private notes")
expect(kabir.get(D("notes")).status_code == 403 and kabir.post(D("notes"), json={"t": "x"}).status_code == 403, "a member can neither read nor write them")

print("\n== collect: each sees their own, the creator sees all ==")
k = kabir.post(D("entries"), json={"amount": 120}).json()
d = diya.post(D("entries"), json={"amount": 80}).json()
expect([r["data"]["amount"] for r in kabir.get(D("entries")).json()["records"]] == [120], "Kabir sees only his entry")
expect(len(owner.get(D("entries")).json()["records"]) == 2, "the creator sees both")
expect(kabir.patch(f"{D('entries')}/{d['id']}", json={"amount": 1}).status_code == 403, "Kabir can't change Diya's entry")
expect(kabir.patch(f"{D('entries')}/{k['id']}", json={"amount": 150}).json()["data"]["amount"] == 150, "Kabir can change his own")

print("\n== shared: everyone sees all, edits their own ==")
ki = kabir.post(D("items"), json={"text": "tent"}).json()
di = diya.post(D("items"), json={"text": "stove"}).json()
expect(len(kabir.get(D("items")).json()["records"]) == 2 and len(diya.get(D("items")).json()["records"]) == 2, "both see the whole list")
expect(diya.delete(f"{D('items')}/{ki['id']}").status_code == 403, "Diya can't delete Kabir's item")
expect(owner.patch(f"{D('items')}/{di['id']}", json={"text": "stove (packed)"}).status_code == 200, "the creator can change anyone's item")
mine = [r for r in kabir.get(D("items")).json()["records"] if r["mine"]]
expect(len(mine) == 1 and mine[0]["by"] == "Kabir Verma", "each record says whose it is")

print("\n== announce: the creator writes, everyone reads ==")
expect(kabir.post(D("news"), json={"t": "hi"}).status_code == 403, "a member can't post an announcement")
owner.post(D("news"), json={"t": "Bus leaves at 7"})
expect(kabir.get(D("news")).json()["records"][0]["data"]["t"] == "Bus leaves at 7", "members read it")

print("\n== Limits and unknown parts ==")
expect(kabir.get(D("nope")).status_code == 404, "an undeclared collection doesn't exist")
expect(kabir.post(D("items"), json={"x": "a" * (runtime.MAX_RECORD + 10)}).status_code == 400, "an oversized record is refused")
expect(kabir.post(D("items"), json=["not", "an", "object"]).status_code in (400, 422), "a record must be an object")

print("\n== Guests on a public link ==")
guest = client()
expect(guest.get(f"/api/run/{slug}").status_code in (401, 404), "not public: a guest can't open it")
conn = connect()
conn.execute("UPDATE apps SET link_access = 'public' WHERE id = ?", (app_id,))
conn.commit()
guest.get("/")                                                     # the device cookie a guest is known by
g = guest.post(D("entries"), json={"amount": 5})
expect(g.status_code == 200 and [r["data"]["amount"] for r in guest.get(D("entries")).json()["records"]] == [5],
       "a guest adds and sees only their own entry")
expect(guest.get(D("notes")).status_code == 403, "a guest can't see the creator's private notes")

print("\n== The app runs in a sandbox ==")
page = owner.get(f"/a/{slug}").text
import re  # noqa: E402
sb = re.search(r'<iframe[^>]*sandbox="([^"]*)"', page)
expect(sb and "allow-scripts" in sb.group(1) and "allow-same-origin" not in sb.group(1), "the code runs in a frame without same-origin access")
expect("connect-src 'none'" in page, "the app's code can't reach the network")
expect(owner.get(f"/api/run/{slug}/code").json()["html"] == HTML, "the host loads the app's code")

print("\n== The agents build a program (scripted model, no cost) ==")
import json as _json  # noqa: E402
from backend import agents, sandbox_test, trace  # noqa: E402
from tests.fake_claude import FakeClaude, text, tool  # noqa: E402
GOOD = ("<input id=t><button id=b>Add</button><ul id=l></ul><script>"
        "const esc=s=>String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));"
        "async function load(){const r=await appshare.list('items');l.innerHTML=r.map(x=>'<li>'+esc(x.data.text)+'</li>').join('')}"
        "b.onclick=async()=>{await appshare.add('items',{text:t.value});load()};appshare.ready.then(load);appshare.onChange(load);</script>")
BROKEN = "<button id=b>Go</button><script>b.onclick=()=>{missing.run()};appshare.ready.then(()=>appshare.list('items'))</script>"
fake = FakeClaude(agents, {
    "builder": [[tool("ask_program_agent", brief="A list several people add to together."), tool("ask_access_agent", brief="the class")],
                [tool("save_app", use_team_draft=True, reason="Needs shared editing, beyond a form: a program.")],
                text("Built it; check the preview and press Share.")],
    "access": [[tool("submit_access", share_suggestions=[{"type": "group", "name": "All students", "role": "submitter"}], reason="the class")]],
    "program": [[tool("test_program", html="<p>cut", data={"items": {"rule": "shared"}}), ("cutoff",)],
                [tool("submit_program", title="Together list", html=BROKEN, data={"items": {"rule": "shared"}}, reason="r")],
                [tool("test_program", html=GOOD, data={"items": {"rule": "shared"}})],
                [tool("submit_program", title="Together list", description="Add items together.", html=GOOD,
                      data={"items": {"rule": "shared"}}, reason="Everyone adds and sees all items, so shared.")]],
})
agents._call_model = fake
r = owner.post("/api/agent/build", json={"message": "a list my class adds to together"}).json()
row = connect().execute("SELECT * FROM apps WHERE title = 'Together list'").fetchone()
spec = _json.loads(row["spec"]) if row else {}
expect(row is not None and spec.get("kind") == "program" and spec["data"]["items"]["rule"] == "shared" and row["status"] == "draft",
       "the Builder chose a program; it was saved as a private draft with its sharing rule")
expect(spec.get("program", {}).get("html") == GOOD, "only the tested code was saved")
expect(fake.calls.count("program") == 4, "a reply cut off at the length limit was sent back to the agent, which carried on")
steps = [s for j in trace.list_journeys() if j["app_id"] == row["id"] for run in (trace.get_journey(j["id"]) or {}).get("runs", [])
         if run["agent"] == "program" for s in run["steps"] if s["kind"] == "tool"]
first = next((s for s in steps if s["name"] == "submit_program"), None)
if sandbox_test.available():
    expect(first is not None and not first["ok"] and "missing is not defined" in _json.dumps(first["detail"]),
           "the broken first version was refused by the browser test, with the JavaScript error as the reason")
else:
    print("  (browser test unavailable here: the refusal of the broken version is not checked)")
sugg = _json.loads(row["share_suggestions"])
expect(any(s.get("name") == "All students" for s in sugg), "the Access agent's audience is ready in the Share dialog")

print("\n== The owner's page of an app with its own code: versions, data, a browser test ==")
from backend import blueprint, tester  # noqa: E402
expect([v["version"] for v in blueprint.versions(connect(), row["id"])] == [1], "the Builder's save is recorded as version 1")
expect("appmanage" in owner.get(f"/manage/{row['id']}").text or "Tested in a browser" in owner.get(f"/manage/{row['id']}").text,
       "the owner's page for it is the one with versions and tests")
tslug = row["slug"]
owner.post(f"/api/apps/{row['id']}/share", json={"entries": [], "link_access": "org", "publish": True})
kabir.post(f"/api/run/{tslug}/data/items", json={"text": "Bring snacks"}).raise_for_status()
rep = owner.post(f"/api/apps/{row['id']}/tests").json()["report"]
if sandbox_test.available():
    expect(rep["passed"] and any("buttons" in i["check"] for i in rep["items"]), f"the good app passes its browser test ({rep['checks']} checks)")
    bad = tester.run_program({"program": {"html": BROKEN}, "data": {"items": {"rule": "shared"}}})
    expect(not bad["passed"] and any("missing is not defined" in i["detail"] for i in bad["items"]), "a broken app fails it, with the error named")
else:
    expect(not rep["passed"] and "browser" in _json.dumps(rep), "without a browser the report says it was not browser-tested")
expect(kabir.post(f"/api/apps/{row['id']}/tests").status_code == 403, "only editors can run the test")
c = connect()
v_old = _json.loads(row["spec"])
v_old["data"] = {"other": {"rule": "shared", "about": ""}}
blueprint.save_version(c, row["id"], _json.dumps(v_old), None, "an older shape")
c.commit()
r1 = owner.post(f"/api/apps/{row['id']}/versions/2/restore", json={})
expect(r1.status_code == 409 and r1.json()["changes"][0]["collection"] == "items",
       "restoring a version that drops a collection with saved records asks first")
expect(_json.loads(connect().execute("SELECT spec FROM apps WHERE id = ?", (row["id"],)).fetchone()[0])["data"].get("items"),
       "nothing changed until the person agrees")

print(f"\n{'ALL PASSED' if not failed else str(failed) + ' FAILED'}")
sys.exit(failed)
