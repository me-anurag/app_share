"""The Program agent: writes an app's own code when the spec can't express what the person needs.

It writes one self-contained HTML app that runs inside AppShare's sandbox and keeps all its data through the
platform SDK, and it declares each data collection with the sharing rule the need calls for. Its work is accepted
only when the static checks pass and the app has run in a headless browser without errors (backend/sandbox_test.py).
It knows nothing about particular kinds of app: everything it is told is about the platform.
"""
import hashlib
import os

from . import agents, runtime, sandbox_test
from .agents import REASON, AgentError, _clip, _traced, run_loop

PROGRAM_MODEL = os.environ.get("APPSHARE_PROGRAM_MODEL") or agents.SPECIALIST_MODEL
PROGRAM_EFFORT = os.environ.get("APPSHARE_PROGRAM_EFFORT", "medium")
LOCALE, CURRENCY = agents.LOCALE, agents.CURRENCY

SYSTEM = f"""You are the Program agent on AppShare's build team. This is {agents._WORKSPACE}
The Builder hands you a person's need that AppShare's ready-made form engine can't express. You write the app's
code: ONE self-contained piece of HTML (a <style>, the markup, a <script>) that runs inside AppShare, on phones first.

THE PLATFORM (the only things your code can use)
- Your HTML is placed inside <body> of a sandboxed page. No network, no outside scripts, fonts or images, no
  localStorage/cookies, no eval. Everything is inline. Plain modern JavaScript; no frameworks.
- All data lives in AppShare and is reached through the global `appshare` object:
    const a = await appshare.ready;          // a.me = {{name, role, signed_in}}; role: owner | editor | viewer | submitter
    await appshare.list(c)                   // -> [{{id, data, mine, by, created, updated}}] that this person may see
    await appshare.add(c, obj)               // -> the new record (data must be a plain JSON object)
    await appshare.update(c, id, obj)        // replaces the record's data
    await appshare.remove(c, id)
    appshare.onChange(fn)                    // someone (anyone) changed something: reload what you show
  Every call can fail (no permission, limits): catch it and show the message to the person.
- You declare the app's data as named collections (lowercase, e.g. "entries"), each with ONE sharing rule, which
  the server enforces for every person:
    solo      only the creator (and editors) can see and change it
    collect   everyone adds; each person sees only their own records; the creator/editors see everyone's
    shared    everyone with access sees all records and can add; each edits their own; editors edit all
    announce  everyone reads; only the creator/editors write
  Pick each rule from WHO should see WHAT in the person's need. One app can mix rules (e.g. creator-only settings
  in an `announce` or `solo` collection next to a `shared` one). An app used by one person alone uses `solo`.
  The same app keeps working when the creator later shares it: your code never decides who sees what.

PEOPLE AND PLACE
- Everyone using the app is an AppShare member (or a guest on a public link) and AppShare knows who they are:
  use a.me.name for the current person and r.by / r.mine for who added a record. Don't make people type names
  the platform already knows; keep your own list of names only when the need includes people who don't use the
  app themselves.
- Locale {LOCALE}: format numbers, money and dates with Intl.NumberFormat / Intl.DateTimeFormat("{LOCALE}").
  Money is in {CURRENCY} unless the person names another currency (the Builder's brief may echo a currency the person never named: ignore it).

HOW TO WRITE IT
- Design records as small JSON objects you define. Compute totals, balances, counts, progress, rankings, schedules
  and other derived values in code from the records every time you render; never store values that can go stale.
- Show creator-only controls (settings, managing others' records) only when a.me.role is owner or editor; the
  server enforces it anyway.
- On start: await appshare.ready, load every collection you show, render. After every add/update/remove and on
  onChange, reload and re-render. Show a loading state, an empty state that says what to do first, and errors.
- Never build HTML from people's text without escaping it (use textContent or an escape function).
- Start with NO sample or made-up data. Use r.by to show who added a record when that matters.
- Look: clean and calm, system font, readable 15-16px text, large tap targets (44px), works at 360px wide, one
  accent colour (use the theme colour the Builder gives, else #c4471a), light background, cards with soft borders.
- Keep it focused and compact (well under 40 KB). Build exactly what the need asks for, sensibly complete, no extras.

YOUR TOOLS
1. test_program(html, data): runs the static checks, then runs the app in a headless browser with a stand-in data
   store, fills inputs and presses buttons, and reports errors, SDK calls and problems.
2. submit_program(title, description, html, data, reason): accepted only if the same checks and test pass.
Write the app, call test_program, fix every problem it reports, then submit_program. If you are improving an
existing app, start from its current code (given in the brief) and keep the person's data shape compatible."""

agents.MAX_TOKENS_FOR[SYSTEM] = int(os.environ.get("APPSHARE_PROGRAM_MAX_TOKENS", "32000"))   # code is long

DATA_SCHEMA = {"type": "object", "description": "collection name -> {rule, about}",
               "additionalProperties": {"type": "object", "properties": {
                   "rule": {"type": "string", "enum": list(runtime.RULES)},
                   "about": {"type": "string", "description": "what one record holds, in a few words"}},
                   "required": ["rule"]}}

TOOLS = [
    {"name": "test_program", "description": "Static checks + a headless-browser run of the app. Returns problems to fix (empty = good).",
     "input_schema": {"type": "object", "properties": {"html": {"type": "string"}, "data": DATA_SCHEMA}, "required": ["html", "data"]}},
    {"name": "submit_program", "description": "Hand the finished, tested app back to the Builder. Ends your turn.",
     "input_schema": {"type": "object", "properties": {
         "title": {"type": "string"}, "description": {"type": "string", "description": "one or two sentences shown with the app"},
         "html": {"type": "string"}, "data": DATA_SCHEMA,
         "reason": REASON("Why this data design and these sharing rules fit the need.")},
         "required": ["title", "html", "data", "reason"]}},
]


def check(html, data):
    """Static checks and the browser test. Returns (problems, test_result)."""
    _, cols, problems = runtime.validate_program({"program": {"html": html}, "data": data})
    result = None
    if not problems:
        result = sandbox_test.run(html, cols)
        problems = sandbox_test.problems(result)
    return problems, result


def run_program_agent(team, brief, parent, user_name):
    result = {}
    tested = {}

    def test_program(html, data):
        problems, res = check(html, data)
        tested[hashlib.sha256(html.encode()).hexdigest()] = not problems
        out = {"ok": not problems, "problems": problems}
        if res:
            out["browser_test"] = {k: res.get(k) for k in ("ran", "calls", "buttons_pressed", "note") if k in res}
        return out

    def submit_program(title, html, data, description="", reason=""):
        problems, res = check(html, data)
        if problems:
            return {"error": "Not accepted: fix these, test again and resubmit.", "problems": problems}
        result.update(title=_clip(title, 120), description=_clip(description, 600), html=html, data=data, reason=_clip(reason, 400),
                      browser_tested=bool(res and res.get("ran")), test_note=(res or {}).get("note"))
        return {"received": True}

    handlers = {"test_program": test_program, "submit_program": submit_program}
    _traced("program", user_name, brief, None, lambda run: run_loop(
        SYSTEM, TOOLS, handlers, [], brief, run, PROGRAM_MODEL, PROGRAM_EFFORT,
        terminal={"submit_program"}, max_steps=6), parent=parent)
    if not result:
        raise AgentError("The Program agent did not deliver a working app.")
    team["program"] = result
    return {"title": result["title"], "collections": {k: v.get("rule") for k, v in result["data"].items()},
            "browser_tested": result["browser_tested"], "reason": result["reason"]}
