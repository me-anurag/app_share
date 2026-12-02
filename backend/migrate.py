"""Moving today's apps onto blueprints. Plain code, no AI.

A form app becomes a blueprint app with one collection ("responses", sharing: collect), when everything it uses
exists in blueprints. The link stays the same; every response is copied into the new records with who sent it and
when; the original responses stay in place, so restoring the earlier version brings the form back exactly. The
Tester must pass before anything is changed, and the owner sees what stays, what changes, and what can't move.

What can't move yet (the app keeps working on the form engine): file uploads, anonymous responses, quizzes with
scores, sites, party lights, and results shown to the people who respond.

Apps that run their own code stay programs: their code is the app, and rewriting it into parts would change how it
behaves. They already run on the platform's data and sharing rules; from now on they also have versions and tests.
"""
import json
import re
import time
from datetime import datetime

from fastapi import HTTPException

from . import blueprint, monitor, tester

TYPE = {"short_text": "text", "long_text": "long_text", "number": "number", "email": "email", "phone": "phone",
        "date": "date", "select": "choice", "radio": "choice", "checkbox": "multi_choice", "rating": "rating"}
COL = "responses"


def _name(fid, taken):
    n = re.sub(r"[^a-z0-9_]+", "_", str(fid).lower()).strip("_")[:36] or "field"
    if not n[0].isalpha():
        n = "f_" + n
    base, i = n, 2
    while n in taken:
        n, i = f"{base}_{i}", i + 1
    taken.add(n)
    return n


def _nice(dt):
    return datetime.strptime(dt, "%Y-%m-%dT%H:%M").strftime("%a %d %b, %H:%M")


def plan(spec, responses=0):
    """What converting this app would do: {"can", "blocks", "keeps", "changes", "blueprint" (when it can)}."""
    blocks = []
    kind = spec.get("kind")
    if kind in ("app", "program"):
        return {"can": False, "blocks": ["It already runs on the new engine." if kind == "app" else
                                         "It runs its own code: it stays a program (it already has versions and tests)."],
                "keeps": [], "changes": []}
    if kind in ("site", "party"):
        blocks.append("It's a web page" if kind == "site" else "It's a party light show")
    if spec.get("quiz"):
        blocks.append("It's a quiz with scores")
    if spec.get("anonymous"):
        blocks.append("Responses are anonymous")
    if any(f["type"] == "file" for f in spec.get("fields", [])):
        blocks.append("It collects files")
    if spec.get("show_results", "never") != "never":
        blocks.append("People who respond see everyone's results")
    if blocks:
        return {"can": False, "blocks": blocks, "keeps": [], "changes": []}

    taken, names, fields, infos = {"status", "request_status"}, {}, {}, []
    for f in spec["fields"]:
        if f["type"] == "info":
            infos.append(f["label"] + (f"\n{f['help']}" if f.get("help") else ""))
            continue
        n = names[f["id"]] = _name(f["id"], taken)
        out = {"type": TYPE[f["type"]], "label": f["label"][:120], "required": bool(f.get("required"))}
        if f.get("options"):
            out["options"] = f["options"]
        for k in ("min", "max"):
            if f.get(k) is not None and f["type"] == "number":
                out[k] = f[k]
        fields[n] = out
    status = None
    if spec.get("statuses"):
        status = "status"
        fields[status] = {"type": "choice", "label": "Status", "options": spec["statuses"], "required": False}

    rules = {"computed": {"responses": {"collection": COL, "aggregate": "count", "label": "Responses"}},
             "checks": [], "limits": [], "states": [], "windows": []}
    charts = []
    for f in spec["fields"]:
        n = names.get(f["id"])
        if n and f["type"] in ("select", "radio"):
            rules["computed"][f"by_{n}"[:40]] = {"collection": COL, "aggregate": "count", "group_by": n, "label": f["label"][:80]}
            charts.append(f"by_{n}"[:40])
        if n and f["type"] in ("number", "rating"):
            rules["computed"][f"avg_{n}"[:40]] = {"collection": COL, "aggregate": "avg", "field": n, "label": f"Average {f['label']}"[:80]}
    if status:
        rules["computed"]["by_status"] = {"collection": COL, "aggregate": "count", "group_by": status, "label": "By status"}
        rules["states"].append({"collection": COL, "field": status, "start": spec["statuses"][0],
                                "moves": [{"from": a, "to": b, "who": "editor"} for a in spec["statuses"] for b in spec["statuses"] if a != b]})
    if spec.get("responses_per_person", "one") == "one":
        rules["limits"].append({"collection": COL, "max_per_person": 1})
    if spec.get("max_responses"):
        rules["limits"].append({"collection": COL, "max_total": spec["max_responses"]})
    for f in spec["fields"]:
        if f.get("limits") and names.get(f["id"]):
            rules["limits"].append({"collection": COL, "per_option": {"field": names[f["id"]], "places": f["limits"]}})
    if spec.get("opens_at") or spec.get("closes_at"):
        rules["windows"].append({"collection": COL, **{k: spec[k] for k in ("opens_at", "closes_at") if spec.get(k)}})

    schedules = []
    if spec.get("closes_at"):
        for h, when in ((24, "tomorrow"), (2, "in 2 hours")):
            schedules.append({"when": {"before_close": h, "collection": COL},
                              "do": {"action": "notify", "who": "not_yet_added", "collection": COL,
                                     "message": f"“{spec['title']}” closes {when} ({_nice(spec['closes_at'])}). You haven't responded yet."}})
    if status:
        schedules.append({"when": {"on": "changed", "collection": COL, "if": {"field": status, "op": "!=", "value": spec["statuses"][0]}},
                          "do": {"action": "notify", "who": "record_owner", "message": f"Your response to “{spec['title']}” was updated: open it to see its status."}})

    shown = [n for n in fields if n != status][:6]
    intro = "\n\n".join(x for x in infos if x.strip())          # the description is already shown at the top
    respond = [{"type": "text", "text": intro[:2000]}] if intro.strip() else []
    respond += [{"type": "form", "collection": COL, "title": "Your response", "button": "Send", "fields": [n for n in fields if n != status]},
                {"type": "list", "collection": COL, "title": "Sent so far", "fields": shown[:4] + ([status] if status else []) + ["_created"],
                 "can_edit": bool(spec.get("allow_edit_after_submit", True))}]
    overview = [{"type": "summary", "title": "So far", "computed": [c for c in rules["computed"] if not c.startswith("by_")]}]
    overview += [{"type": "chart", "computed": c, "chart": "bar", "title": rules["computed"][c]["label"]} for c in charts[:4]]
    if status:
        overview.append({"type": "board", "collection": COL, "group_by": status, "title": "Requests by status", "fields": shown[:3] + ["_by"]})
    overview.append({"type": "table", "collection": COL, "title": "All responses", "fields": list(fields) + ["_by", "_created"]})
    bp = {"title": spec["title"], "description": spec.get("description", ""), "theme_color": spec.get("theme_color"),
          "data": {"collections": {COL: {"sharing": "collect", "about": "one response per person", "fields": fields}}},
          "rules": rules, "schedules": schedules,
          "screens": [{"id": "respond", "title": "Respond", "for": ["submitter", "guest"], "parts": respond},
                      {"id": "responses", "title": "Responses", "for": ["owner", "editor", "viewer"], "parts": overview}]}

    keeps = ["The same link: people who have it can keep using it",
             f"All {responses} response{'s' if responses != 1 else ''}, with who sent each and when",
             "Who it's shared with and their roles"]
    if spec.get("closes_at") or spec.get("opens_at"):
        keeps.append("The opening times" + (f" (closes {_nice(spec['closes_at'])})" if spec.get("closes_at") else ""))
    if rules["limits"]:
        keeps.append("The limits (one response per person, places per option, maximum responses)")
    if status:
        keeps.append(f"The statuses ({', '.join(spec['statuses'])}); people are told when theirs changes")
    changes = ["Your page for it gains a live summary, charts and a version history"]
    if spec.get("closes_at"):
        changes.append("Reminders 24 h and 2 h before the deadline go to people who haven't responded as plain notifications, "
                       "written once now instead of by the Reminder agent (no AI cost)")
    if spec.get("ai_review") and any(f["type"] == "long_text" for f in spec["fields"]):
        changes.append("The Review agent no longer reads each long answer")
    changes.append("Asking the Insights agent about responses isn't available on the new engine yet")
    if (spec.get("confirmation_message") or "").strip() and not spec["confirmation_message"].startswith("Thanks! Your response has been recorded"):
        changes.append(f"After sending, people see a short 'Saved' note instead of your message “{spec['confirmation_message'][:80]}”")
    if spec.get("allow_edit_after_submit") is False:
        changes.append("People can change what they sent (the edit button is hidden, but the new engine doesn't forbid it)")
    return {"can": True, "blocks": [], "keeps": keeps, "changes": changes, "blueprint": bp, "names": names, "status": status}


def preview(conn, app):
    n = conn.execute("SELECT COUNT(*) FROM submissions WHERE app_id = ?", (app["id"],)).fetchone()[0]
    p = plan(json.loads(app["spec"]), n)
    if p["can"]:
        clean, errs = blueprint.validate(p["blueprint"])
        if errs:                                  # a gap in the converter, not the owner's problem: say so plainly
            return {"can": False, "blocks": ["The converter couldn't express this app: " + "; ".join(errs[:3])], "keeps": [], "changes": []}
        rep = tester.run(clean, public=app["link_access"] == "public")
        if not rep["passed"]:
            bad = [f"{i['check']}: {i['detail']}" for i in rep["items"] if not i["passed"]]
            return {"can": False, "blocks": ["The Tester found problems in the converted app: " + "; ".join(bad[:3])], "keeps": [], "changes": []}
        p.update(blueprint=clean, tested=f"{rep['checks']} checks passed", report=rep)
    return p


def _epoch(text):
    try:
        return datetime.strptime(str(text)[:19], "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return time.time()


def convert(conn, app, user):
    """Move a form app onto a blueprint. Returns {"version", "records", "tested"}."""
    p = preview(conn, app)
    if not p["can"]:
        raise HTTPException(400, "Can't move this app: " + "; ".join(p["blocks"]))
    old = json.loads(app["spec"])
    clean, names, status = p["blueprint"], p["names"], p["status"]
    if not blueprint.versions(conn, app["id"]):
        blueprint.save_version(conn, app["id"], app["spec"], user["id"], "The form, before moving to the new engine")
    copied = 0
    for s in conn.execute("SELECT * FROM submissions WHERE app_id = ? ORDER BY id", (app["id"],)).fetchall():
        data = json.loads(s["data"])
        rec = {names[k]: v for k, v in data.items() if k in names and v not in (None, "", [])}
        if status:
            rec[status] = s["status"] or old["statuses"][0]
        guest = None
        if not s["user_id"]:
            guest = s["guest_key"] or f"moved-{s['id']}"
            if s["guest_name"] and not conn.execute("SELECT 1 FROM guest_names WHERE guest_key = ?", (guest,)).fetchone():
                conn.execute("INSERT INTO guest_names (guest_key, name, updated_at) VALUES (?, ?, ?)", (guest, s["guest_name"][:60], time.time()))
        conn.execute("INSERT INTO records (app_id, collection, owner_user, owner_guest, data, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (app["id"], COL, s["user_id"], guest, json.dumps(rec, ensure_ascii=False), _epoch(s["created_at"]), _epoch(s["updated_at"])))
        copied += 1
    spec = {"title": clean["title"], "description": clean["description"], "kind": "app", "blueprint": clean,
            "theme_color": clean["theme_color"], "moved_from": old.get("kind") or "form"}
    text = json.dumps(spec, ensure_ascii=False)
    conn.execute("UPDATE apps SET spec = ?, updated_at = datetime('now','localtime') WHERE id = ?", (text, app["id"]))
    v = blueprint.save_version(conn, app["id"], text, user["id"], f"Moved to the new engine ({copied} responses copied)")
    tester.save_report(conn, app["id"], v, p["report"])
    from . import parts
    parts.offer(conn, app["id"])
    from . import trace
    trace.set_params(app["id"], spec)
    conn.commit()
    monitor.emit("app_updated", app_id=app["id"], title=clean["title"], user=user["name"], by_agent=False)
    monitor.bump("apps_moved")
    return {"version": v, "records": copied, "tested": p["tested"]}


def backfill_versions(conn):
    """Apps saved before versions existed get their current state recorded as version 1."""
    for a in conn.execute("""SELECT a.id, a.spec, a.owner_id FROM apps a
                             WHERE NOT EXISTS (SELECT 1 FROM app_versions v WHERE v.app_id = a.id)""").fetchall():
        if json.loads(a["spec"]).get("kind") in ("program", "app"):
            blueprint.save_version(conn, a["id"], a["spec"], a["owner_id"], "Recorded when versions began")
