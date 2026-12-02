"""Moving today's apps onto blueprints, and the deadlines blueprints gained for it (offline, no AI, throwaway workspace).
python -m tests.test_migrate"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta

os.environ.update(APPSHARE_DATA=tempfile.mkdtemp(prefix="appshare-move-"), APPSHARE_MODE="general", APPSHARE_NO_SCHEDULERS="1",
                  APPSHARE_BUILD_LEAD="builder")
from fastapi.testclient import TestClient  # noqa: E402

from backend import appruntime, blueprint, main, migrate, tester  # noqa: E402
from backend.db import connect  # noqa: E402
from backend.seed import Seeder  # noqa: E402

failed = 0


def expect(cond, label):
    global failed
    print(("  PASS  " if cond else "  FAIL  ") + label)
    failed += 0 if cond else 1


def client(email=None):
    c = TestClient(main.app)
    if email:
        c.post("/api/login", json={"email": email}).raise_for_status()
    return c


fmt = lambda d: d.strftime("%Y-%m-%dT%H:%M")      # noqa: E731
CLOSES = fmt(datetime.now() + timedelta(days=3))
FORM = {"title": "Workshop sign-up", "kind": "registration", "description": "Pick a session.", "closes_at": CLOSES,
        "statuses": ["Pending", "Confirmed", "Waitlisted"], "responses_per_person": "one",
        "fields": [{"id": "about", "type": "info", "label": "Bring a laptop."},
                   {"id": "name", "type": "short_text", "label": "Your name", "required": True},
                   {"id": "session", "type": "radio", "label": "Session", "options": ["Morning", "Afternoon"], "required": True,
                    "limits": {"Morning": 2}},
                   {"id": "topics", "type": "checkbox", "label": "Topics", "options": ["Python", "SQL"]},
                   {"id": "level", "type": "rating", "label": "Your level"},
                   {"id": "1st-choice note", "type": "long_text", "label": "Anything else"}]}

conn = connect()
sd = Seeder(conn)
app_id, _ = sd.app("riya@example.com", FORM, [("group", "Book club", "submitter"), ("user", "alex@example.com", "submitter")], link="public")
conn.commit()
slug = connect().execute("SELECT slug FROM apps WHERE id = ?", (app_id,)).fetchone()[0]
owner, jo, sam, guest = client("riya@example.com"), client("jo@example.com"), client("sam@example.com"), client()
jo.post(f"/api/a/{slug}/submit", data={"name": "Jo", "session": "Morning", "topics": ["Python", "SQL"], "level": "4", "1st-choice note": "veg"}).raise_for_status()
sam.post(f"/api/a/{slug}/submit", data={"name": "Sam", "session": "Afternoon", "level": "2"}).raise_for_status()
g = guest.post(f"/api/a/{slug}/submit", data={"name": "Ana", "session": "Morning", "_guest_name": "Ana Guest"})
c = connect()
c.execute("UPDATE submissions SET status = 'Confirmed' WHERE app_id = ? AND data LIKE '%Jo%'", (app_id,))
c.commit()
n_subs = connect().execute("SELECT COUNT(*) FROM submissions WHERE app_id = ?", (app_id,)).fetchone()[0]

print("== What moving would do ==")
P = owner.get(f"/api/apps/{app_id}/move").json()
expect(P["can"] and P.get("tested", "").endswith("checks passed"), f"the form can move, and the converted app passed the Tester first ({P.get('tested')})")
expect(any("same link" in k for k in P["keeps"]) and any(f"All {n_subs} response" in k for k in P["keeps"]), "it says the link and every response stay")
expect(any("Reminder" in x for x in P["changes"]) and any("Insights" in x for x in P["changes"]), "it says honestly what changes")
expect(jo.get(f"/api/apps/{app_id}/move").status_code in (403, 404), "only the people who manage it can see this")
expect(jo.post(f"/api/apps/{app_id}/move").status_code in (403, 404), "and only the owner can move it")

blocked = []
for extra, why in (({"anonymous": True, "statuses": []}, "anonymous"), ({"fields": FORM["fields"] + [{"id": "cv", "type": "file", "label": "CV"}]}, "files"),
                   ({"show_results": "always"}, "results")):
    p = migrate.plan({**json.loads(connect().execute("SELECT spec FROM apps WHERE id = ?", (app_id,)).fetchone()[0]), **extra})
    blocked.append(not p["can"] and p["blocks"])
expect(all(blocked), "anonymous, file and show-results apps stay on the form engine, with the reason")

print("\n== Moving it ==")
r = owner.post(f"/api/apps/{app_id}/move").json()
row = connect().execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
spec = json.loads(row["spec"])
expect(spec["kind"] == "app" and row["slug"] == slug, "it's a blueprint app now, at the same link")
expect(r["records"] == n_subs and connect().execute("SELECT COUNT(*) FROM submissions WHERE app_id = ?", (app_id,)).fetchone()[0] == n_subs,
       f"all {n_subs} responses were copied; the originals are kept")
expect([v["version"] for v in blueprint.versions(connect(), app_id)] == [2, 1], "the form is version 1, the moved app version 2")
expect(tester.latest(connect(), app_id)["passed"], "the Tester's report is stored with it")
recs = owner.get(f"/api/app/{slug}/data/responses").json()["records"]
jo_rec = next(x for x in recs if x["data"].get("name") == "Jo")
expect(jo_rec["by"] == "Jo Fernandes" and jo_rec["data"]["topics"] == ["Python", "SQL"] and jo_rec["data"]["status"] == "Confirmed",
       "a response keeps who sent it, its answers and its status")
expect(g.status_code == 200 and any(x["by"] == "Ana" and x["data"]["name"] == "Ana" for x in recs), "a guest's response keeps the guest's name")
names = set(spec["blueprint"]["data"]["responses"]["fields"])
expect("f_1st_choice_note" in names or "1st_choice_note" not in names, "field names are made valid (an id starting with a digit)")

print("\n== It works the same for the people using it ==")
page = owner.get(f"/a/{slug}").text
expect("/api/app/" in page and "/api/a/" not in page, "the old link opens the new app page")
sam_view = sam.get(f"/api/app/{slug}/data/responses").json()["records"]
expect(len(sam_view) == 1 and sam_view[0]["data"]["name"] == "Sam", "each person still sees only their own response")
expect(sam.post(f"/api/app/{slug}/data/responses", json={"name": "Sam again", "session": "Afternoon"}).status_code == 400, "one response per person still holds")
r_full = owner.post(f"/api/app/{slug}/data/responses", json={"name": "Extra", "session": "Morning"})
expect(r_full.status_code == 400 and "full" in r_full.json()["detail"], "the 2 Morning places are taken (Jo and Ana): Morning is full")
meta = owner.get(f"/api/app/{slug}").json()
expect(meta["windows"]["responses"]["state"] == "open" and meta["windows"]["responses"]["closes_at"] == CLOSES, "the deadline carried over")
sched = spec["blueprint"]["schedules"]
expect(sum(1 for s in sched if "before_close" in s["when"]) == 2, "reminders 24 h and 2 h before the deadline, as plain code")

print("\n== Deadlines in blueprint apps ==")
c = connect()
bp = spec["blueprint"]
bp["rules"]["windows"] = [{"collection": "responses", "closes_at": fmt(datetime.now() - timedelta(hours=1))}]
c.execute("UPDATE apps SET spec = ? WHERE id = ?", (json.dumps({**spec, "blueprint": bp}), app_id))
c.commit()
late = jo.post(f"/api/app/{slug}/data/responses", json={"name": "Late", "session": "Afternoon"})
expect(late.status_code == 400 and "closed" in late.json()["detail"], "after the deadline members can't add: " + late.json().get("detail", ""))
expect(owner.get(f"/api/app/{slug}").json()["windows"]["responses"]["state"] == "closed", "the app page is told it's closed")
bp["rules"]["windows"] = [{"collection": "responses", "closes_at": fmt(datetime.now() + timedelta(hours=1))}]
c.execute("UPDATE apps SET spec = ? WHERE id = ?", (json.dumps({**spec, "blueprint": bp}), app_id))
c.commit()
sent = appruntime.run_due(c)
again = appruntime.run_due(c)
mine = [x for x in sent if x[0] == app_id]
expect(len(mine) == 2 and all(x[3] == 1 for x in mine) and not [x for x in again if x[0] == app_id],
       f"an hour before closing both reminders go out, once each ({[x[3] for x in mine]} person each: Alex hasn't responded)")
told = {r_["user_id"] for r_ in c.execute("SELECT user_id FROM notifications WHERE app_id = ? AND body LIKE '%closes%'", (app_id,))}
owner_id = row["owner_id"]
responded = {x["owner_user"] for x in c.execute("SELECT owner_user FROM records WHERE app_id = ?", (app_id,))}
expect(told and not (told & responded) and owner_id not in told, "only people who haven't responded are reminded (not the owner)")

print("\n== Going back ==")
back = owner.post(f"/api/apps/{app_id}/versions/1/restore", json={})
expect(back.status_code == 409, "going back to the form asks first (it shows only the responses from before the move)")
back = owner.post(f"/api/apps/{app_id}/versions/1/restore", json={"confirm_data_changes": True})
spec_b = json.loads(connect().execute("SELECT spec FROM apps WHERE id = ?", (app_id,)).fetchone()[0])
expect(back.status_code == 200 and spec_b.get("kind") == "registration" and spec_b["fields"], "after the OK the form is back, exactly as it was")

print("\n== Apps that run their own code keep a history ==")
c = connect()
pid = c.execute("INSERT INTO apps (slug, owner_id, title, spec, status) VALUES ('oldprog', ?, 'Old program', ?, 'published')",
                (owner_id, json.dumps({"title": "Old program", "kind": "program", "program": {"html": "<p>x</p>"}, "data": {"items": {"rule": "shared"}}}))).lastrowid
c.commit()
migrate.backfill_versions(c)
c.commit()
expect([v["version"] for v in blueprint.versions(c, pid)] == [1], "an older program app gets its version 1 when versions begin")
expect(not migrate.plan(json.loads(c.execute("SELECT spec FROM apps WHERE id = ?", (pid,)).fetchone()[0]))["can"], "and stays a program")

print(f"\n{'ALL PASSED' if not failed else str(failed) + ' FAILED'}")
sys.exit(failed)
