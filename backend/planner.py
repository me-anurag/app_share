"""The build team for blueprint apps.

    Planner          reads the request, decides which parts the app needs and who it is for, briefs the agents,
                     assembles the blueprint, validates it, sends problems back to the agent that owns them, saves.
    Data agent       writes the data section: collections, fields, sharing rule per collection.
    Rules agent      writes the rules section: checks, limits, states with who may move them, computed values.
    Schedules agent  writes the schedules section: what happens on its own (on time, or when records change).
    Screens agent    writes the screens section: what each kind of person sees and does, from standard parts;
                     asks the Code agent for a custom part only when no standard part can do it.
    Code agent       writes one custom part (sandboxed HTML/JS), tested in a headless browser before it's accepted.

The agents share one draft blueprint per build conversation. Each checks its own section with the same Validator
that guards the save (backend/blueprint.py), so nothing reaches the platform unchecked.
"""
import hashlib
import json
import secrets

from . import access, agents, blueprint, monitor, parts, program_agent, sandbox_test, tester, trace
from .agents import REASON, AgentError, _clip, _traced, run_loop, threadsafe
from .db import ORG_NAME, connect, dumps

DRAFTS = {}          # build session id -> the draft blueprint being assembled

# --------------------------------------------------------------------------- what every agent is told about the platform

LANG = {
"data": """DATA SECTION  {"collections": {"<name>": {"about": "...", "sharing": "<rule>", "fields": {"<name>": FIELD}}}}
- names: lowercase letters, digits, _ ; start with a letter.
- sharing (who sees and changes the records of this collection; the server enforces it for every person):
    solo      only the creator (and editors)          collect   everyone adds; each sees only their own; creator/editors see all
    shared    everyone sees all and adds; each edits their own; editors edit all
    announce  everyone reads; only the creator/editors write
- FIELD: {"type": T, "label": "what people read", "required": bool, ...}
  T: text | long_text | number | money | date | time | datetime | choice (options: [...]) | multi_choice (options) |
     yes_no | rating (min, max; default 1-5) | email | phone | url | person (someone in the app) | link (to: "<collection>")
  number/money/rating may have min, max. Any field may have "default".
- Who added a record and when are known automatically (_by, _created): never add fields for them.
- A value that is computed from other records (a total, a balance, a count) is NOT a field.""",
"rules": """RULES SECTION  {"computed": {...}, "checks": [...], "limits": [...], "states": [...], "windows": [...]}
- computed: {"<name>": {"collection", "aggregate": count|sum|avg|min|max, "field" (number/money/rating; not for count),
                        "group_by": "<field>" or "_by" (per person), "where": COND, "label": "what people read"}}
- checks: [{"collection", "must": COND, "message": "shown when it fails"}]   (checked on every add/change)
- limits: [{"collection", "max_total": n} | {"collection", "max_per_person": n} |
           {"collection", "per_option": {"field": "<choice field>", "places": {"<option>": n}}}]
- states: [{"collection", "field": "<choice field holding the state>", "start": "<option>",
            "moves": [{"from", "to", "who": owner|editor|viewer|submitter|guest|record_owner}]}]
  A new record always starts in "start"; only the listed moves by the listed people are allowed.
- windows: [{"collection", "opens_at"?: "YYYY-MM-DDTHH:MM", "closes_at"?: "YYYY-MM-DDTHH:MM"}]   opening times (a deadline):
  outside them only the creator and editors can add or change records. One per collection.
- COND: {"field", "op": = | != | > | >= | < | <= | in | contains | empty | not_empty, "value"} or {"all": [COND...]} / {"any": [...]}
  field may be "_by" (who added it) or "_created". To compare two fields of a record use "other" instead of "value":
  {"field": "to_date", "op": ">=", "other": "from_date"}   (passes when either is empty)
- computed group_by may be a date/datetime field (or "_created") with "period": day|week|month|year — totals per month etc.
  A filtered count/sum is a computed value with "where" (e.g. items out = count where status = Approved).""",
"schedules": """SCHEDULES SECTION  [{"when": WHEN, "do": {"action": "notify", "who": WHO, "message": "...", "collection"?}}]
- WHEN: {"every": "day"|"week"|"month", "at": "HH:MM", "day": "monday".."sunday" (weekly)}
     or {"on": "added"|"changed", "collection", "if": COND (optional)}
     or {"before_close": hours, "collection"}   once, that many hours before the collection's closing time (rules.windows)
- WHO: owner | editors | members | record_owner (only with "on") | not_yet_added (needs "collection": people who haven't added there yet)
- The only action is notify (an in-app notification). Schedules run as plain code, with no AI.""",
"screens": """SCREENS SECTION  [{"id", "title", "for": [roles], "parts": [PART...]}]
- roles: owner | editor | viewer | submitter | guest. Each person sees the screens listed for their role (the owner sees all).
- PART types:
    form      {"type":"form","collection","fields":[...] (optional),"title","button"}   adds a record
    list      {"type":"list","collection","fields","where","sort":{"field","desc"}}       records as cards, with edit/delete/state buttons the person is allowed
    table     {"type":"table","collection","fields","where","sort"}
    board     {"type":"board","collection","group_by":"<choice field>"}                  cards in columns (a state field shows its allowed moves)
    calendar  {"type":"calendar","collection","date_field":"<date/datetime field>"}       dated agenda
    summary   {"type":"summary","computed":["<computed name>", ...]}   shows ANY computed values: totals, filtered counts, per-group figures
    chart     {"type":"chart","computed":"<computed name with group_by>","chart":"bar"|"pie"|"line"}
    text      {"type":"text","text":"..."}
    custom    {"type":"custom","title","uses":["<collection>",...],"code":"..."}  (from ask_code_agent only — never for something a summary,
              chart, list, table, board or calendar can show, such as a count, total or per-month figure)
- fields may include "_by" and "_created". A state field is moved with buttons, never typed in a form.
- A form must be on a screen only for people who may add to that collection (announce/solo: owner/editor only).
- Every collection needs a form (or a custom part) that adds to it, and something that shows it.""",
}

COMMON = f"""This is AppShare: people describe a small app and AppShare's agents build it as a BLUEPRINT that the platform
runs and enforces (data, rules, screens, schedules). No code runs except sandboxed custom parts. {agents._WORKSPACE}
Build exactly what the need asks for, sensibly complete, nothing extra. Plain words for everything people read."""


def _station_system(section, role_text):
    return f"""{COMMON}

You are the {role_text}
{LANG[section]}

Use get_draft to see the sections already written. Write your section, call check_{section} and fix every problem it
reports, then submit_{section}. Always include a reason: the part of the need that led to your choices.
When CHANGING an existing app, get_draft holds its current {section} section: submit the WHOLE section with the change
made, keeping everything you weren't asked to change (custom parts may keep their title and uses without the code).
If something in your brief can't be done in your section, say so in your reason, plainly."""


DATA_SYSTEM = _station_system("data", "Data agent: you design what the app keeps — collections, fields, and the sharing rule of each collection (who sees and changes what).")
RULES_SYSTEM = _station_system("rules", "Rules agent: you write what must always hold and what is calculated, for the data the Data agent designed. Only add rules the need calls for.")
SCHEDULES_SYSTEM = _station_system("schedules", "Schedules agent: you write what happens on its own. Only add schedules the need asks for or clearly implies (e.g. telling someone when their request is decided); none is fine.")
SCREENS_SYSTEM = _station_system("screens", "Screens agent: you design what each kind of person sees and does, from the standard parts. Ask the Code agent (ask_code_agent) for a custom part ONLY when no standard part can show or do what is needed — and first check find_custom_parts: a stored, tested part that fits is reused as {\"type\": \"custom\", \"from_part\": id, \"title\", \"uses\"}.") + "\n" + \
    "Typical: the people who add records get a form and what they may see; the creator/editors get the overview (summary, table/board, charts)."

CODE_SYSTEM = f"""{COMMON}

You are the Code agent. You write ONE custom part of a blueprint app: a self-contained piece of HTML (<style>, markup,
<script>) shown inside a sandboxed frame on a phone. No network, no outside scripts, no storage, no eval.
It reaches only the collections it is given, through the global `appshare`:
    const a = await appshare.ready;     // a.me = {{name, role}}
    await appshare.list(c)              // -> [{{id, data, mine, by, created}}] that this person may see
    await appshare.add(c, obj) / appshare.update(c, id, obj) / appshare.remove(c, id)
    appshare.onChange(fn)               // reload when anyone changes something
The server checks every write against the blueprint (field types, rules, sharing): catch errors and show them.
Use exactly the collections and field names you are given. Escape people's text. Format money and dates with Intl
("{agents.LOCALE}", currency {agents.CURRENCY}). Clean, compact, phone-first; large tap targets; no sample data.
Call test_part, fix every problem, then submit_part."""

PLANNER_SYSTEM = f"""{COMMON}

You are the Planner, the lead of the build team. A person describes an app they need (for themselves, a group or many
people). You decide what it needs and coordinate the agents; you never write sections yourself.

0. Look in the parts store first (find_parts). If a stored app fits most of the need, start_from_part and brief only
   the agents whose part must change (or save straight away if it fits). Never start from one that doesn't fit.
1. Understand the need: who uses it (only the creator / a group / anyone with a link), who should see and change what,
   what must be calculated, what must happen on its own. Resolve relative dates from the current time.
2. Brief the Data agent (ask_data_agent) first. Then the Rules agent and the Schedules agent (in the same turn: they work
   in parallel) — skip either if the need has no rules or nothing that happens on its own. Then the Screens agent.
   Each brief carries everything the person said that matters for that part.
   Who owns what: anything that TELLS people something (a notification when something happens, a reminder, a
   message at a time) is the Schedules agent's — never the Rules or Screens agent's. Rules = what must hold and
   what is calculated; Screens = what people see and do.
   If an agent says it couldn't do part of its brief, send that part to the agent that owns it.
   If the same problem comes back after the agent fixed it (or the agent says its section is already right), don't
   repeat the round: tell the person plainly what failed. Only if no agent can
   do it, tell the person plainly before you save, and ask whether to save without it.
3. Call save_app. It validates the blueprint and the Tester uses the app as its people. If it reports problems, send
   each to the agent named in it (they own the section), then save again.
   If it reports data changes that would affect records people already saved, ask the person in plain words and save
   with confirm_data_changes=true only after they agree.
4. Who it's for: look up real groups/people (list_groups, search_people) and pass share_suggestions to save_app.
   If the person named a group, suggest that group — not "anyone with the link".
   Nothing is shared until the person presses Share — never claim it was.
Use the existing form team instead (use_form_team) ONLY for: file uploads, anonymous responses, quizzes with scores,
a site/web page, or a party light show — the blueprint can't do those yet.
To change an existing app: get_current_app, then brief only the agents whose sections change.
After saving, reply in 2-4 plain sentences: what you built, who sees what, and that they can check it and press Share."""

# --------------------------------------------------------------------------- tool schemas

SECTION_SCHEMA = {"data": {"type": "object"}, "rules": {"type": "object"}, "schedules": {"type": "array"}, "screens": {"type": "array"}}


def _station_tools(section):
    return [
        {"name": "get_draft", "description": "The draft blueprint so far (the sections other agents wrote).",
         "input_schema": {"type": "object", "properties": {}}},
        {"name": f"check_{section}", "description": f"Check your {section} section against the draft. Returns problems to fix (empty = good).",
         "input_schema": {"type": "object", "properties": {section: SECTION_SCHEMA[section]}, "required": [section]}},
        {"name": f"submit_{section}", "description": f"Hand back your {section} section. Ends your turn.",
         "input_schema": {"type": "object", "properties": {section: SECTION_SCHEMA[section],
                                                           "reason": REASON(f"Why this {section} fits the need.")}, "required": [section, "reason"]}},
    ]


CODE_TOOLS = [
    {"name": "test_part", "description": "Static checks + a headless-browser run of the part. Returns problems (empty = good).",
     "input_schema": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}},
    {"name": "submit_part", "description": "Hand back the tested part. Ends your turn.",
     "input_schema": {"type": "object", "properties": {"code": {"type": "string"}, "reason": REASON("What the part does and why it couldn't be a standard part.")},
                      "required": ["code", "reason"]}},
]
SCREENS_TOOLS = _station_tools("screens") + [
    {"name": "find_custom_parts", "description": "Custom parts from earlier apps that work with this draft's data (same collections and "
                                                "fields), already browser-tested. Use one as {\"type\": \"custom\", \"from_part\": id, \"title\", \"uses\"} "
                                                "instead of asking the Code agent.",
     "input_schema": {"type": "object", "properties": {"need": {"type": "string"}}, "required": ["need"]}},
    {"name": "ask_code_agent", "description": "Only when no standard part can do it: ask for one custom part. Returns the part to put in a screen.",
     "input_schema": {"type": "object", "properties": {"brief": {"type": "string"}, "title": {"type": "string"},
                                                       "uses": {"type": "array", "items": {"type": "string"}}}, "required": ["brief", "title", "uses"]}},
]
BRIEF = {"type": "object", "properties": {"brief": {"type": "string"}}, "required": ["brief"]}
PLANNER_TOOLS = [
    {"name": "find_parts", "description": "Look in the parts store: apps built here before that people use and that passed the Tester, "
                                         "closest to the need first, with their data, rules and screens.",
     "input_schema": {"type": "object", "properties": {"need": {"type": "string", "description": "The need in a few plain words."}}, "required": ["need"]}},
    {"name": "start_from_part", "description": "Start the draft from a stored app (all four sections). Then brief only the agents whose part "
                                              "must change, or save if it already fits.",
     "input_schema": {"type": "object", "properties": {"part_id": {"type": "integer"}, "reason": REASON("Why this stored app fits the need.")},
                      "required": ["part_id", "reason"]}},
    {"name": "ask_data_agent", "description": "Brief the Data agent; it returns the data section.", "input_schema": BRIEF},
    {"name": "ask_rules_agent", "description": "Brief the Rules agent (after the data); it returns the rules section.", "input_schema": BRIEF},
    {"name": "ask_schedules_agent", "description": "Brief the Schedules agent (after the data); it returns the schedules.", "input_schema": BRIEF},
    {"name": "ask_screens_agent", "description": "Brief the Screens agent (after data and rules); it returns the screens.", "input_schema": BRIEF},
    {"name": "list_groups", "description": "The workspace's real groups, with member counts.", "input_schema": {"type": "object", "properties": {}}},
    {"name": "search_people", "description": "Find people by name; returns names and refs (u12), never emails.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "get_current_app", "description": "The app this conversation is changing: its blueprint (or kind) and shares.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "save_app", "description": "Assemble the draft into the app and validate it. Returns problems (with the agent who owns each), "
                                        "data changes that need the person's OK, or the saved app.",
     "input_schema": {"type": "object", "properties": {
         "title": {"type": "string"}, "description": {"type": "string"}, "theme_color": {"type": "string"},
         "share_suggestions": agents.SHARE_SCHEMA, "confirm_data_changes": {"type": "boolean"},
         "remove_screens": {"type": "array", "items": {"type": "string"}, "description": "Ids of screens the person asked to remove (changes only)."},
         "reason": REASON("What this save does and why.")}, "required": ["title", "reason"]}},
    {"name": "use_form_team", "description": "ONLY for file uploads, anonymous responses, scored quizzes, sites or party lights: hand the whole request to the form team.",
     "input_schema": BRIEF},
]

OWNER = {"data": "Data agent", "rules": "Rules agent", "schedules": "Schedules agent", "screens": "Screens agent", "title": "Planner"}
COMPLETENESS = ("no screen or computed value uses", "nothing adds records")


def _draft_errors(draft, section, candidate):
    d = dict(draft)
    d[section] = candidate
    _, errors = blueprint.validate({"title": "draft", "data": d.get("data"), "rules": d.get("rules") or {}, "screens": d.get("screens") or [],
                                    "schedules": d.get("schedules") or []})
    own = [e for e in errors if e.split(".")[0].split("[")[0].split(":")[0] == section]
    if section != "screens":                    # completeness is the Screens agent's job, checked at save
        own = [e for e in own if not any(c in e for c in COMPLETENESS)]
    else:
        own += [e for e in errors if e.startswith("data.") and any(c in e for c in COMPLETENESS)]
    return own


# --------------------------------------------------------------------------- the agents

def _from_store(section, screens, prev=None):
    """Custom parts the Screens agent took from the parts store ({"type": "custom", "from_part": id}) get their tested code."""
    if section != "screens" or not isinstance(screens, list):
        return screens
    from . import parts
    had = {p.get("title"): p for s in (prev or []) if isinstance(s, dict) for p in s.get("parts") or [] if isinstance(p, dict) and p.get("code")}
    for s in screens:                                   # a custom part kept through a change keeps its tested code
        for p in (s.get("parts") or []) if isinstance(s, dict) else []:
            if isinstance(p, dict) and p.get("type") == "custom" and not p.get("code") and not p.get("from_part") and p.get("title") in had:
                p["code"] = had[p["title"]]["code"]
                p.setdefault("uses", had[p["title"]].get("uses", []))
    conn = connect()
    try:
        for s in screens:
            for p in (s.get("parts") or []) if isinstance(s, dict) else []:
                if isinstance(p, dict) and p.get("type") == "custom" and p.get("from_part") and not p.get("code"):
                    body = parts.custom_code(conn, p["from_part"])
                    if body:
                        p["code"] = body["code"]
                        p.setdefault("uses", body["uses"])
                        parts.used(conn, p["from_part"])
        conn.commit()
    finally:
        conn.close()
    return screens


def _run_station(section, system, tools, draft, brief, parent, user_name, extra_handlers=None):
    result = {}

    def get_draft():
        return {k: v for k, v in draft.items() if k in ("data", "rules", "schedules", "screens") and v}

    def check(**kw):
        kw[section] = _from_store(section, kw.get(section), draft.get("screens"))
        return {"ok": not (p := _draft_errors(draft, section, kw.get(section))), "problems": p}

    def submit(reason="", **kw):
        kw[section] = _from_store(section, kw.get(section), draft.get("screens"))
        problems = _draft_errors(draft, section, kw.get(section))
        if problems:
            return {"error": "Not accepted: fix these and submit again.", "problems": problems}
        result.update(section=kw.get(section), reason=_clip(reason, 400))
        return {"received": True}

    handlers = {"get_draft": get_draft, f"check_{section}": check, f"submit_{section}": submit, **(extra_handlers or {})}
    agent_name = {"data": "data", "rules": "rules", "schedules": "schedules", "screens": "screens"}[section]
    _traced(agent_name, user_name, brief, None, lambda run: run_loop(
        system, tools, handlers, [], brief, run, agents.SPECIALIST_MODEL, agents.SPECIALIST_EFFORT,
        terminal={f"submit_{section}"}, max_steps=6), parent=parent)
    if not result:
        raise AgentError(f"The {OWNER[section]} did not deliver its section.")
    draft[section] = result["section"]
    draft.setdefault("reasons", {})[section] = result["reason"]
    return {"section": section, "reason": result["reason"], "summary": _summary(section, result["section"])}


def _summary(section, s):
    if section == "data":
        return {k: {"sharing": v.get("sharing"), "fields": list((v.get("fields") or {}).keys())} for k, v in (s.get("collections") or {}).items()}
    if section == "rules":
        return {k: (list(v) if isinstance(v, dict) else len(v)) for k, v in s.items()}
    if section == "screens":
        return [{"id": x.get("id"), "for": x.get("for"), "parts": [p.get("type") for p in x.get("parts", [])]} for x in s]
    return len(s)


def run_code_part(draft, brief, title, uses, parent, user_name):
    cols = (draft.get("data") or {}).get("collections") or {}
    missing = [u for u in uses if u not in cols]
    if missing:
        raise AgentError(f"Unknown collections: {', '.join(missing)}")
    shapes = {u: {"sharing": cols[u].get("sharing"), "fields": cols[u].get("fields")} for u in uses}
    result = {}

    def check(code):
        from .runtime import static_problems
        problems = static_problems(code, {u: {"rule": shapes[u]["sharing"]} for u in uses})
        res = None
        if not problems:
            res = sandbox_test.run(code, {u: {"rule": shapes[u]["sharing"]} for u in uses})
            problems = sandbox_test.problems(res)
        return problems, res

    def test_part(code):
        problems, res = check(code)
        return {"ok": not problems, "problems": problems, **({"browser_test": {k: res.get(k) for k in ("ran", "calls", "note") if k in res}} if res else {})}

    def submit_part(code, reason=""):
        problems, res = check(code)
        if problems:
            return {"error": "Not accepted: fix these, test again and resubmit.", "problems": problems}
        result.update(code=code, reason=_clip(reason, 400), tested=bool(res and res.get("ran")))
        return {"received": True}

    full = f"{brief}\n\nCOLLECTIONS YOU MAY USE (the data shape is fixed):\n{json.dumps(shapes, ensure_ascii=False)}"
    _traced("code", user_name, full, None, lambda run: run_loop(
        CODE_SYSTEM, CODE_TOOLS, {"test_part": test_part, "submit_part": submit_part}, [], full, run,
        program_agent.PROGRAM_MODEL, "medium",
        terminal={"submit_part"}, max_steps=6), parent=parent)
    if not result:
        raise AgentError("The Code agent did not deliver a working part.")
    return {"type": "custom", "title": _clip(title, 120), "uses": uses, "code": result["code"]}


agents.MAX_TOKENS_FOR[CODE_SYSTEM] = 32000      # whole parts are long


# --------------------------------------------------------------------------- the Planner

def planner_handlers(conn, user, session):
    draft = DRAFTS.setdefault(session["id"], {})
    if session.get("app_id") and not draft.get("data"):     # a change starts from the app as it is now
        row = conn.execute("SELECT spec FROM apps WHERE id = ?", (session["app_id"],)).fetchone()
        cur = json.loads(row["spec"]) if row else {}
        if cur.get("kind") == "app":
            bp = cur["blueprint"]
            draft.update(data={"collections": bp["data"]}, rules=bp["rules"], schedules=bp["schedules"], screens=bp["screens"])
    parent = lambda: session.get("run_id")

    def station(section, system, tools, extra=None):
        @threadsafe
        def ask(brief):
            try:
                return _run_station(section, system, tools, draft, brief, parent(), user["name"], extra)
            except AgentError as e:
                return {"error": f"The {OWNER[section]} couldn't finish: {e}"}
        return ask

    def ask_code_agent(brief, title, uses):
        try:
            return {"part": run_code_part(draft, brief, title, uses, parent(), user["name"]),
                    "note": "Put this part (as given) into a screen's parts."}
        except AgentError as e:
            return {"error": str(e)}

    def list_groups():
        rows = conn.execute("SELECT g.name, g.kind, COUNT(gm.user_id) AS members FROM groups g LEFT JOIN group_members gm ON gm.group_id = g.id "
                            "GROUP BY g.id ORDER BY g.kind, g.name").fetchall()
        return {"groups": [dict(r) for r in rows]}

    def search_people(query=""):
        q = f"%{query.strip()}%"
        rows = conn.execute("SELECT id, name, title FROM users WHERE name LIKE ? ORDER BY name LIMIT 15", (q,)).fetchall()
        return {"people": [{"name": r["name"], "title": r["title"], "ref": f"u{r['id']}"} for r in rows]}

    def get_current_app():
        if not session["app_id"]:
            return {"app": None, "note": "A new app: nothing to change yet."}
        a = conn.execute("SELECT * FROM apps WHERE id = ?", (session["app_id"],)).fetchone()
        spec = json.loads(a["spec"])
        if spec.get("kind") != "app":
            return {"kind": spec.get("kind"), "note": "Not a blueprint app: use use_form_team to change it."}
        bp = spec["blueprint"]
        for k in ("data", "rules", "schedules", "screens"):
            draft.setdefault(k, {"data": {"collections": bp["data"]}, "rules": bp["rules"], "schedules": bp["schedules"], "screens": bp["screens"]}[k])
        return {"status": a["status"], "blueprint": {**bp, "screens": [{**s, "parts": [{k: v for k, v in p.items() if k != "code"} for p in s["parts"]]}
                                                                      for s in bp["screens"]]},
                "shares": [{k: v for k, v in s.items() if k != "detail"} for s in access.list_shares(conn, a["id"])]}

    def save_app(title, reason="", description="", theme_color=None, share_suggestions=None, confirm_data_changes=False, remove_screens=None):
        raw = {"title": title, "description": description, "theme_color": theme_color, "data": draft.get("data") or {},
               "rules": draft.get("rules") or {}, "screens": draft.get("screens") or [], "schedules": draft.get("schedules") or []}
        clean, errors = blueprint.validate(raw)
        if errors:
            by = {}
            for e in errors:
                by.setdefault(OWNER.get(e.split(".")[0].split("[")[0].split(":")[0], "Planner"), []).append(e)
            return {"error": "Not saved. Send each problem to the agent that owns it, then save again.", "problems_by_agent": by}
        if session["app_id"]:                          # a change must not quietly drop screens of the current app
            cur = json.loads(conn.execute("SELECT spec FROM apps WHERE id = ?", (session["app_id"],)).fetchone()[0])
            if cur.get("kind") == "app":
                gone = [s for s in cur["blueprint"]["screens"] if s["id"] not in {x["id"] for x in clean["screens"]} and s["id"] not in (remove_screens or [])]
                if gone:
                    return {"error": "Not saved: screens of the current app are missing from the change.",
                            "problems_by_agent": {"Screens agent": [f"screen '{s['title']}' (for {', '.join(s['for'])}) was dropped — submit the whole "
                                                                    "screens section, keeping every screen you weren't asked to remove" for s in gone]},
                            "note": "If the person asked to remove them, save again with remove_screens=[their ids]."}
        report = tester.run(clean, public=True)        # tested as its people before anyone relies on it
        if not report["passed"]:
            return {"error": f"Not saved: the Tester found {report['failed']} problem(s) when it used the app as its people. "
                             "Send each to the agent named, then save again.", "problems_by_agent": tester.problems_by_agent(report)}
        spec = {"title": clean["title"], "description": clean["description"], "kind": "app", "blueprint": clean}
        from .spec import validate_spec
        clean_spec, errs = validate_spec(spec)
        if errs:
            return {"error": "Not saved.", "problems": errs}
        suggestions = []
        for s in share_suggestions or []:
            role = s.get("role") if s.get("role") in access.ROLES else "submitter"
            if s.get("type") in ("org", "public"):
                suggestions.append({"type": s["type"], "role": "submitter", "name": f"Everyone at {ORG_NAME}" if s["type"] == "org" else "Anyone with the link"})
                continue
            p = access.resolve_principal(conn, s.get("type"), s.get("name"))
            if p:
                suggestions.append({"type": s["type"], "id": p["id"], "name": p["name"], "role": role})
        if session["app_id"]:
            a = conn.execute("SELECT * FROM apps WHERE id = ?", (session["app_id"],)).fetchone()
            if not access.at_least(access.effective_role(conn, a, user["id"]), "editor"):
                return {"error": "You no longer have edit access to this app."}
            old = json.loads(a["spec"])
            if old.get("kind") == "app":
                counts = {r["collection"]: r["n"] for r in conn.execute("SELECT collection, COUNT(*) AS n FROM records WHERE app_id = ? GROUP BY collection", (a["id"],))}
                changes = blueprint.data_changes(old["blueprint"], clean, counts)
                unsafe = [c for c in changes if not c["safe"]]
                if unsafe and not confirm_data_changes:
                    return {"needs_confirmation": "These changes affect records people already saved. Ask the person; save again with confirm_data_changes=true only if they agree.",
                            "changes": unsafe}
            conn.execute("UPDATE apps SET title = ?, spec = ?, share_suggestions = ?, updated_at = datetime('now','localtime') WHERE id = ?",
                         (clean_spec["title"], dumps(clean_spec), dumps(suggestions), a["id"]))
            app_id, slug, status = a["id"], a["slug"], a["status"]
            monitor.emit("app_updated", app_id=app_id, title=clean_spec["title"], user=user["name"], by_agent=True)
        else:
            slug = secrets.token_urlsafe(6).replace("_", "x").replace("-", "y")
            cur = conn.execute("INSERT INTO apps (slug, owner_id, title, spec, share_suggestions) VALUES (?, ?, ?, ?, ?)",
                               (slug, user["id"], clean_spec["title"], dumps(clean_spec), dumps(suggestions)))
            app_id, status = cur.lastrowid, "draft"
            monitor.bump("apps_created")
            trace.attach_app(session["id"], app_id, clean_spec["title"])
            monitor.emit("app_created", app_id=app_id, title=clean_spec["title"], user=user["name"], fields=0, closes_at=None, by_agent=True)
            session["app_id"] = app_id
            conn.execute("UPDATE agent_sessions SET app_id = ? WHERE id = ?", (app_id, session["id"]))
        version = blueprint.save_version(conn, app_id, dumps(clean_spec), user["id"], _clip(reason, 300))
        trace.set_params(app_id, clean_spec)
        tester.save_report(conn, app_id, version, report)
        if draft.get("from_part"):
            parts.used(conn, draft.pop("from_part"))
            monitor.bump("parts_reused")
        parts.offer(conn, app_id)                         # a shared app's part is refreshed when it changes
        session["saved"] = True
        conn.commit()
        return {"saved": True, "app_id": app_id, "version": version, "status": status, "link": f"/a/{slug}",
                "tested": f"{report['checks']} checks passed",
                "screens": [{"title": s["title"], "for": s["for"]} for s in clean["screens"]], "share_suggestions": suggestions}

    def find_parts(need):
        found = parts.find_apps(conn, need, exclude_app=session.get("app_id"))
        monitor.bump("parts_searched")
        return {"parts": found, "note": "Start from one (start_from_part) only if it fits most of the need; otherwise build as usual."
                if found else "Nothing similar is stored yet: build as usual."}

    def start_from_part(part_id, reason=""):
        sections, row = parts.start_from(conn, part_id)
        if not sections:
            return {"error": f"No stored app with part_id {part_id}."}
        for k in ("data", "rules", "schedules", "screens"):
            draft[k] = sections[k]
        draft["from_part"] = part_id
        draft.setdefault("reasons", {})["start"] = _clip(reason, 400)
        bp = {"data": sections["data"]["collections"], "rules": sections["rules"], "schedules": sections["schedules"], "screens": sections["screens"]}
        return {"started_from": row["title"], **parts.summary(bp),
                "note": "The draft now holds this app's four sections. Brief only the agents whose part must change (they see the draft), "
                        "then save." + (" Its opening times and reminders before closing were left out (their dates belonged to that app): "
                                        "ask the Rules/Schedules agents if this app has a deadline." if sections["dropped_dates"] else "")}

    def use_form_team(brief):
        handlers = agents.builder_handlers(conn, user, session)
        return {"reply": _traced("builder", user["name"], brief, None, lambda run: run_loop(
            agents.BUILDER_SYSTEM, agents.BUILDER_TOOLS, handlers, [], brief, run), parent=parent()),
            "note": "The form team built or changed it; pass its reply on in your own words."}

    return {"ask_data_agent": station("data", DATA_SYSTEM, _station_tools("data")),
            "ask_rules_agent": station("rules", RULES_SYSTEM, _station_tools("rules")),
            "ask_schedules_agent": station("schedules", SCHEDULES_SYSTEM, _station_tools("schedules")),
            "ask_screens_agent": station("screens", SCREENS_SYSTEM, SCREENS_TOOLS, {"ask_code_agent": ask_code_agent,
                                                                                  "find_custom_parts": lambda need: {"parts": parts.find_custom(connect(), need, draft.get("data"))}}),
            "find_parts": find_parts, "start_from_part": start_from_part,
            "list_groups": list_groups, "search_people": search_people, "get_current_app": get_current_app,
            "save_app": save_app, "use_form_team": use_form_team}


def run_planner(conn, user, session, text):
    agents._limit(user["id"], user["name"])
    handlers = planner_handlers(conn, user, session)
    title = None
    if session["app_id"]:
        row = conn.execute("SELECT title FROM apps WHERE id = ?", (session["app_id"],)).fetchone()
        title = row["title"] if row else None

    def go(run):
        session["run_id"] = run["id"]
        agents.SESSION_RUN[session["id"]] = run["id"]
        return run_loop(PLANNER_SYSTEM, PLANNER_TOOLS, handlers, session["messages"], text, run)

    journey = trace.journey_for_session(session["id"], session["app_id"], user["name"], title, request=text)
    reply = _traced("planner", user["name"], text, title, go, journey=journey)
    shared_now = bool(session["app_id"]) and bool(conn.execute(
        "SELECT 1 FROM apps a WHERE a.id = ? AND (a.status != 'draft' OR a.link_access != 'restricted' "
        "OR EXISTS (SELECT 1 FROM permissions p WHERE p.app_id = a.id))", (session["app_id"],)).fetchone())
    from . import guard
    reply, _ = guard.correct_reply(reply, shared_now)
    agents.store_session(conn, session)
    return reply
