"""The app blueprint: each part is checked, the links between parts are checked, versions and safe changes work.
python -m tests.test_blueprint   (offline, no AI)"""
import copy
import os
import sys
import tempfile

os.environ.update(APPSHARE_DATA=tempfile.mkdtemp(prefix="appshare-bp-"), APPSHARE_MODE="general", APPSHARE_NO_SCHEDULERS="1")
from backend import blueprint as bp  # noqa: E402
from backend.db import connect, init_db  # noqa: E402

failed = 0


def expect(cond, label):
    global failed
    print(("  PASS  " if cond else "  FAIL  ") + label)
    failed += 0 if cond else 1


def has(errors, text):
    return any(text in e for e in errors)


from tests.bp_samples import COLLECT, GROUP, SOLO  # noqa: E402

print("== Well-formed blueprints of different shapes pass ==")
for b in (SOLO, COLLECT, GROUP):
    clean, errors = bp.validate(copy.deepcopy(b))
    expect(not errors, f"{b['title']}: valid {errors or ''}")
for b in (SOLO, COLLECT, GROUP):
    c1, _ = bp.validate(copy.deepcopy(b))
    c2, e2 = bp.validate(copy.deepcopy(c1))
    expect(not e2 and c2 == c1, f"{b['title']}: a validated blueprint validates again unchanged {e2 or ''}")
clean, _ = bp.validate(copy.deepcopy(SOLO))
expect(clean["data"]["books"]["fields"]["pages"]["type"] == "number" and clean["theme_color"] == "#c4471a", "the clean blueprint keeps types and fills safe defaults")


def bad(change, text, label):
    b = copy.deepcopy(GROUP)
    change(b)
    _, errors = bp.validate(b)
    expect(has(errors, text), f"{label}  [{next((x for x in errors if text in x), errors[:1])}]")


print("\n== Data ==")
bad(lambda b: b["data"]["collections"]["tasks"].update(sharing="everyone"), "sharing must be one of", "a collection without a valid sharing rule")
bad(lambda b: b["data"]["collections"]["tasks"]["fields"]["stage"].update(options=[]), "a choice needs options", "a choice without options")
bad(lambda b: b["data"]["collections"]["tasks"]["fields"].update(Bad={"type": "text", "label": "x"}), "lowercase", "a badly named field")
bad(lambda b: b["data"]["collections"]["tasks"]["fields"].update(parent={"type": "link", "label": "Parent", "to": "projects"}), "not a collection of this app", "a link to a collection that doesn't exist")

print("\n== Rules ==")
bad(lambda b: b["rules"]["computed"].update(x={"collection": "tasks", "aggregate": "sum", "field": "what", "label": "x"}), "needs a number", "summing a text field")
bad(lambda b: b["rules"]["computed"].update(x={"collection": "tasks", "aggregate": "count", "group_by": "colour", "label": "x"}), "group_by 'colour'", "grouping by a field that doesn't exist")
bad(lambda b: b["rules"]["checks"].append({"collection": "tasks", "must": {"field": "due", "op": "~", "value": 1}, "message": "m"}), "op '~'", "an unknown comparison")
bad(lambda b: b["rules"].update(states=[{"collection": "tasks", "field": "stage", "start": "Backlog", "moves": [{"from": "To do", "to": "Done", "who": "editor"}]}]), "start 'Backlog'", "a state starting outside its options")
bad(lambda b: b["rules"].update(states=[{"collection": "tasks", "field": "stage", "start": "To do", "moves": [{"from": "To do", "to": "Done", "who": "boss"}]}]), "who must be one of", "a move allowed to an unknown role")
bad(lambda b: b["rules"].update(limits=[{"collection": "tasks"}]), "set max_total", "a limit with nothing set")

print("\n== Screens, and the links between parts ==")
bad(lambda b: b["screens"][0]["parts"].append({"type": "summary", "computed": ["overdue"]}), "computed values that don't exist", "showing a computed value that doesn't exist")
bad(lambda b: b["screens"][0]["parts"].append({"type": "list", "collection": "tasks", "fields": ["colour"]}), "fields that don't exist", "showing a field that doesn't exist")
bad(lambda b: b["screens"][1]["parts"][0].update(date_field="what"), "date or datetime field", "a calendar on a text field")
bad(lambda b: b["screens"][0]["parts"].append({"type": "chart", "computed": "done"}), "needs a computed value with group_by", "a chart of a single number")
bad(lambda b: b["screens"][2].update(**{"for": ["owner", "submitter"]}), "announce", "a form for members on a collection only the creator writes")
bad(lambda b: b["screens"].append({"id": "board", "title": "Again", "parts": [{"type": "text", "text": "hi"}]}), "used twice", "two screens with the same id")
bad(lambda b: b["screens"].pop(2), "nothing adds records", "a collection nobody can add to")
bad(lambda b: b["data"]["collections"].update(extra={"sharing": "shared", "fields": {"x": {"type": "text", "label": "X"}}}), "no screen or computed value uses", "a collection no screen uses")

print("\n== Schedules ==")
bad(lambda b: b["schedules"].append({"when": {"every": "week", "at": "09:00"}, "do": {"action": "notify", "who": "owner", "message": "m"}}), "needs day", "a weekly schedule without a day")
bad(lambda b: b["schedules"].append({"when": {"every": "day", "at": "25:00"}, "do": {"action": "notify", "who": "owner", "message": "m"}}), "HH:MM", "an impossible time")
bad(lambda b: b["schedules"].append({"when": {"every": "day"}, "do": {"action": "notify", "who": "record_owner", "message": "m"}}), "only makes sense", "notifying 'the record's owner' on a timer")
bad(lambda b: b["schedules"].append({"when": {"every": "day"}, "do": {"action": "delete_all", "who": "owner", "message": "m"}}), "action must be one of", "an action the platform doesn't offer")

print("\n== Versions and safe changes ==")
init_db()
conn = connect()
uid = conn.execute("SELECT id FROM users LIMIT 1").fetchone()[0]
app_id = conn.execute("INSERT INTO apps (slug, owner_id, title, spec) VALUES ('bp1', ?, 'Team tasks', ?)", (uid, '{"v": 1}')).lastrowid
v1 = bp.save_version(conn, app_id, '{"v": 1}', uid, "first build")
conn.execute("UPDATE apps SET spec = ? WHERE id = ?", ('{"v": 2}', app_id))
v2 = bp.save_version(conn, app_id, '{"v": 2}', uid, "added due dates")
spec, v3 = bp.restore(conn, app_id, 1, uid)
cur = conn.execute("SELECT spec FROM apps WHERE id = ?", (app_id,)).fetchone()[0]
expect((v1, v2, v3) == (1, 2, 3) and cur == '{"v": 1}', "restoring version 1 makes it current as version 3 (history is kept)")
expect([v["note"] for v in bp.versions(conn, app_id)] == ["restored version 1", "added due dates", "first build"], "every version is listed with its note")

old, _ = bp.validate(copy.deepcopy(GROUP))
new_b = copy.deepcopy(GROUP)
del new_b["data"]["collections"]["tasks"]["fields"]["due"]
new_b["screens"].pop(1)
new_b["data"]["collections"]["tasks"]["fields"]["stage"]["options"] = ["To do", "Done"]
new_b["data"]["collections"]["tasks"]["fields"]["what"]["type"] = "long_text"
new_b["data"]["collections"]["tasks"]["fields"]["hours"] = {"type": "number", "label": "Hours", "required": True}
new, errs = bp.validate(new_b)
ch = bp.data_changes(old, new, {"tasks": 12, "notes": 0})
kinds = {(c["change"].split(":")[0], c["field"]): c["safe"] for c in ch}
expect(not errs, f"the changed blueprint is itself valid {errs or ''}")
expect(kinds.get(("field removed", "due")) is False, "removing a field that holds data is flagged as unsafe")
expect(kinds.get(("options removed", "stage")) is False, "removing an option in use is flagged as unsafe")
expect(kinds.get(("type text → long_text", "what")) is True, "widening text to long text is safe")
expect(kinds.get(("new required field without a default", "hours")) is False, "a new required field without a default is unsafe for existing records")
expect(not bp.data_changes(old, old, {"tasks": 12}), "no change, nothing reported")

print(f"\n{'ALL PASSED' if not failed else str(failed) + ' FAILED'}")
sys.exit(failed)
