"""Blueprint apps run by the server: field types, rules (checks, limits, places, state moves by role), computed values
over what each person may see, schedules (events and time), guest names.   python -m tests.test_appruntime   (offline)"""
import copy
import os
import sys
import tempfile
from datetime import datetime

os.environ.update(APPSHARE_DATA=tempfile.mkdtemp(prefix="appshare-apprt-"), APPSHARE_MODE="general", APPSHARE_NO_SCHEDULERS="1")
from fastapi.testclient import TestClient  # noqa: E402

from backend import appruntime, main  # noqa: E402
from backend.db import connect  # noqa: E402
from backend.seed import Seeder  # noqa: E402
from tests.bp_samples import COLLECT, GROUP  # noqa: E402

failed = 0


def expect(cond, label):
    global failed
    print(("  PASS  " if cond else "  FAIL  ") + label)
    failed += 0 if cond else 1


conn = connect()
sd = Seeder(conn)
uid = lambda email: conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()[0]
club = conn.execute("SELECT id FROM groups WHERE name = 'Book club'").fetchone()[0]


def make(bp, link="restricted"):
    app_id, _ = sd.app("riya@example.com", {"title": bp["title"], "kind": "app", "blueprint": copy.deepcopy(bp)}, [], link=link)
    conn.execute("INSERT INTO permissions (app_id, principal_type, principal_id, role) VALUES (?, 'group', ?, 'submitter')", (app_id, club))
    conn.commit()
    return app_id, conn.execute("SELECT slug FROM apps WHERE id = ?", (app_id,)).fetchone()[0]


def client(email=None):
    c = TestClient(main.app)
    if email:
        c.post("/api/login", json={"email": email}).raise_for_status()
    return c


riya, jo, sam = client("riya@example.com"), client("jo@example.com"), client("sam@example.com")
req_id, R = make(COLLECT)
D = lambda slug, col: f"/api/app/{slug}/data/{col}"

print("== Meta: each person gets the screens for their role ==")
mj, mr = jo.get(f"/api/app/{R}").json(), riya.get(f"/api/app/{R}").json()
expect([s["id"] for s in mj["screens"]] == ["ask"] and [s["id"] for s in mr["screens"]] == ["ask", "manage"],
       "a member sees only the request screen; the owner also sees the manage screen")
expect({p["name"] for p in mr["people"]} >= {"Riya Kapoor", "Jo Fernandes", "Sam Lee"}, "the people of the app are known (owner + members)")

print("\n== Every write is checked on the server ==")
r = jo.post(D(R, "requests"), json={"item": "Laptop", "why": "Exam prep", "status": "Approved"})
expect(r.status_code == 200 and r.json()["data"]["status"] == "Pending", "a new request starts Pending, whatever the client sent")
lap = r.json()["id"]
expect(jo.post(D(R, "requests"), json={"item": "Drone"}).status_code == 400, "a choice outside the options is refused")
expect(jo.post(D(R, "requests"), json={"why": "no item"}).status_code == 400, "a missing required field is refused")
expect(jo.post(D(R, "requests"), json={"item": "Laptop", "colour": "red"}).status_code == 400, "an unknown field is refused")

print("\n== State moves are allowed only to the right people ==")
expect(jo.patch(f"{D(R, 'requests')}/{lap}", json={"status": "Approved"}).status_code in (400, 403), "the member can't approve their own request")
expect(sam.patch(f"{D(R, 'requests')}/{lap}", json={"status": "Approved"}).status_code in (400, 403), "another member can't approve it either")
before = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND kind = 'app'", (uid("jo@example.com"),)).fetchone()[0]
r = riya.patch(f"{D(R, 'requests')}/{lap}", json={"status": "Approved"})
after = connect().execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND kind = 'app'", (uid("jo@example.com"),)).fetchone()[0]
expect(r.status_code == 200 and r.json()["data"]["status"] == "Approved", "the owner approves it")
expect(after == before + 1, "the schedule 'when changed and not Pending → tell the record's owner' notified Jo")
expect(riya.patch(f"{D(R, 'requests')}/{lap}", json={"status": "Pending"}).status_code == 400, "a move that isn't allowed (back to Pending) is refused")

print("\n== Limits ==")
jo.post(D(R, "requests"), json={"item": "Camera"})
expect(jo.post(D(R, "requests"), json={"item": "Camera"}).status_code == 400, "at most 2 requests per person")
for who in (sam, riya):
    who.post(D(R, "requests"), json={"item": "Projector"})
alex_admin = client("alex@example.com")
conn.execute("INSERT INTO permissions (app_id, principal_type, principal_id, role) VALUES (?, 'user', ?, 'submitter')", (req_id, uid("alex@example.com")))
conn.commit()
expect(alex_admin.post(D(R, "requests"), json={"item": "Projector"}).status_code == 200, "the third projector place is taken")
riya.post(D(R, "requests"), json={"item": "Laptop"})
expect(riya.patch(f"{D(R, 'requests')}/{riya.get(D(R, 'requests')).json()['records'][-1]['id']}", json={"item": "Projector"}).status_code == 400,
       "switching to a full option is refused (3 places)")

print("\n== Computed values cover only what each person may see ==")
cj, cr = jo.get(f"/api/app/{R}/computed").json(), riya.get(f"/api/app/{R}/computed").json()
expect(cj["by_item"]["groups"] == {"Laptop": 1, "Camera": 1}, f"Jo's counts cover only Jo's requests (collect) {cj['by_item']['groups']}")
expect(sum(cr["by_item"]["groups"].values()) == 6 and cr["by_item"]["groups"]["Projector"] == 3, f"the owner's counts cover everyone's {cr['by_item']['groups']}")

print("\n== A group app: shared, announce, checks ==")
gid, G = make(GROUP, link="public")
t = jo.post(D(G, "tasks"), json={"what": "Book the hall", "stage": "To do", "due": "2027-01-10"})
expect(t.status_code == 200, "a member adds a task")
expect(jo.post(D(G, "tasks"), json={"what": "   "}).status_code == 400, "the check 'say what the task is' holds (blank text is empty)")
expect(jo.post(D(G, "notes"), json={"text": "hi"}).status_code == 403, "members can't post to an announce collection")
expect(riya.post(D(G, "notes"), json={"text": "Meeting moved to 6 pm"}).status_code == 200 and
       jo.get(D(G, "notes")).json()["records"][0]["data"]["text"] == "Meeting moved to 6 pm", "the owner posts; members read")
sam.post(D(G, "tasks"), json={"what": "Print posters", "stage": "Done"})
expect(riya.get(f"/api/app/{G}/computed").json()["done"]["value"] == 1, "computed with a filter: 1 task done")
expect(sam.patch(f"{D(G, 'tasks')}/{t.json()['id']}", json={"what": "Changed by Sam"}).status_code == 403, "Sam can't change Jo's task (shared: own records)")
expect(jo.post(D(G, "tasks"), json={"what": "x", "due": "10/01/2027"}).status_code == 400, "a date in the wrong format is refused")

print("\n== Guests have a name the platform remembers ==")
guest = client()
guest.get("/")
expect(guest.get(f"/api/app/{G}").json()["me"]["named"] is False, "a new guest has no name yet")
guest.post("/api/guest/name", json={"name": "Meera"})
guest.post(D(G, "tasks"), json={"what": "Bring chairs"})
rows = riya.get(D(G, "tasks")).json()["records"]
expect(guest.get(f"/api/app/{G}").json()["me"]["name"] == "Meera" and any(r["by"] == "Meera" for r in rows),
       "the guest named themselves once; every app shows their name")

print("\n== Timed schedules run once per period, with no AI ==")
c2 = connect()
due = appruntime.run_due(c2, datetime(2027, 1, 4, 9, 0))      # a Monday 09:00; GROUP has "every day at 08:30 → members"
again = appruntime.run_due(c2, datetime(2027, 1, 4, 18, 0))
early = appruntime.run_due(c2, datetime(2027, 1, 5, 8, 0))
nextday = appruntime.run_due(c2, datetime(2027, 1, 5, 8, 45))
expect(any(a == gid and n >= 3 for a, _, _, n in due), f"the daily 08:30 message went to the members {due}")
expect(not [x for x in again if x[0] == gid], "not again the same day")
expect(not [x for x in early if x[0] == gid] and [x for x in nextday if x[0] == gid], "the next day: not before 08:30, then once")

print("\n== The app page ==")
expect("appview" in riya.get(f"/a/{G}").text or riya.get(f"/a/{G}").status_code == 200, "the app page opens")

print(f"\n{'ALL PASSED' if not failed else str(failed) + ' FAILED'}")
sys.exit(failed)
