# AppShare

Create and share small apps, for yourself or for others (an expense log, a task board, sign-ups with places,
requests with approvals, a shared budget, feedback forms, polls, submissions), as easily as sharing a doc. You
describe the app in plain language (or start from a template), a team of agents builds it as a **blueprint** that
the platform runs and enforces, plain code tests it as its future users, and you share it with people, groups,
your whole organization, or anyone with the link, each with an access level.

## Three workspaces

| Workspace | Demo organization | Who shares with whom | Example apps (seeded, with responses) |
|---|---|---|---|
| **University** | Riverside University (`@riverside.edu`) | Faculty, staff and students; sections (34ML, 34MK, 23EC), years, departments, clubs | Assignment upload (34ML), anonymous mid-semester feedback, TechFest registration with 60 places, lab slot booking (3 per slot), elective poll with results after voting, campus maintenance requests (Open → In progress → Resolved), a student-run club sign-up |
| **Office** | Northwind Labs (`@northwind.co`) | Managers and employees; departments, teams | Leave requests (Pending → Approved/Rejected by managers), IT help desk, expense claims with receipts, anonymous engagement pulse, team lunch poll, workshop with limited sessions |
| **General** | Anyone (`@example.com` demo people, open sign-up) | Shared by link, like a public Doc; guests answer without an account | Birthday RSVP, book club poll with public results, bakery feedback (anonymous), sourdough workshop sign-up |

Pick the workspace in the Control Center (power screen or **Connect phones → Workspace**), or set
`APPSHARE_MODE=university|office|general`. Each workspace keeps its own data in `data/<workspace>/`.

What a **blueprint app** can do (the agents choose these from your description): several kinds of records, each
with its own sharing rule (only me · each person sees their own · everyone sees all · everyone reads, I write);
16 field types; checks (also comparing two fields); limits and places per option; stages with who may move them;
opening times; totals, averages and counts (also per day/week/month/year); screens per role (form, list, table,
summary, chart, board, calendar, text, one sandboxed custom part); schedules (every day/week/month, when something
is added or changed, before closing). Every change is a version that can be restored.

**Form apps** (built by the form team) add what blueprints can't yet: anonymous answers, file uploads with type
and size checks, results shown to respondents, scored quizzes and sites. A form app that uses none of these can be
moved onto a blueprint from its owner page (same link, every response kept).

Beyond forms:

- **Sites**: pages of blocks (hero, text, cards, schedule, FAQ, live countdown, map, contact, buttons, the form) in
  eight themes. The Site agent builds only what was asked; extras are suggestions the owner switches on.
- **Quizzes**: scored on the server with a live leaderboard, played alone, or **host-led** on a TV (players join
  with a nickname from a QR code, a timer per question, faster right answers score more, a podium at the end).
- **Party lights**: every phone that opens the link becomes a light; the host picks effects and colours on a
  host screen and all phones stay in sync. Strobe is off unless asked and capped at 3 flashes per second.
- **The Assistant**: each person's own agent. It reads, and prepares actions as cards; only the person's
  **Confirm** runs them (see below).

## How it works

```
 You: "a sign-up for our clean-up: morning or afternoon, 10 places each, closes Friday 8 pm"
          │
          ▼
 Planner (Opus) ──► parts store: a tested app like this?        (start from it if it fits)
          │
          ├─► Data agent        collections + who sees which records
          ├─► Rules agent  ┐    checks, limits, places, stages, totals, opening times
          ├─► Schedules agent┘  (in parallel) reminders and notices
          └─► Screens agent     what each person sees (Code agent only for one custom part)
          ▼
 save_app ──► Validator (every part, how they fit) ──► Tester (the app used by 6 pretend people)
          │        a problem goes back to the agent that owns it ◄──┘
          ▼
 Blueprint saved as version 1 ──► the platform runs it: every write checked on the server,
                                  totals over what each person may see, schedules as plain code
          ▼
 Share dialog (pre-filled) ──► members use it on their phones
```

Agents describe apps; they don't program them. Code is written only for one custom screen part (or a whole
program app when nothing structured fits); it runs in a sandboxed frame with no network and reaches data only
through the platform, after a static scan and a headless-browser test.

## The agents

| Agent | When it runs | What it does | Its tools |
|---|---|---|---|
| **Planner** (lead) | You ask for an app or a change | Decides what the app needs, looks in the parts store, briefs the part agents, saves; hands form-only needs to the form team | `find_parts`, `start_from_part`, `ask_data/rules/schedules/screens_agent`, `list_groups`, `search_people`, `get_current_app`, `save_app`, `use_form_team` |
| **Data agent** | Briefed first | Collections, fields and each collection's sharing rule | `get_draft`, `check_data`, `submit_data` |
| **Rules agent** | After the data | Checks, limits, places, stages and who moves them, calculations, opening times | `get_draft`, `check_rules`, `submit_rules` |
| **Schedules agent** | After the data (with Rules) | What happens on its own: on time, on a change, before closing | `get_draft`, `check_schedules`, `submit_schedules` |
| **Screens agent** | After data and rules | What each kind of person sees, from standard parts | `get_draft`, `check_screens`, `submit_screens`, `find_custom_parts`, `ask_code_agent` |
| **Code agent** | Asked by the Screens agent | One custom part, browser-tested, sandboxed | `test_part`, `submit_part` |
| **Builder** (form team lead) | Files, anonymous answers, quizzes, sites | Writes a brief, hands it to the form team, saves the result | `ask_data_agent`, `ask_design_agent`, `ask_access_agent`, `ask_site_agent`, `ask_program_agent`, `get_current_app`, `save_app` |
| **Data** (form team) | Asked by the Builder | Designs what a form collects: fields, types, file rules, deadline | `check_fields`, `submit_fields` |
| **Design** | Asked by the Builder | Designs how it reads and looks: title, instructions, wording, order, colour (checks contrast) | `get_fields`, `check_color`, `submit_design` |
| **Access** | Asked by the Builder | Finds the real groups/people and proposes roles | `list_groups`, `search_people`, `submit_access` |
| **Program agent** | Asked by the Builder | A whole app as sandboxed code, with a sharing rule per collection | `test_program`, `submit_program` |
| **Insights** | The owner asks a question | Answers questions about responses | `get_overview`, `list_responses`, `list_missing` |
| **Review** | After every submission (background) | Reads the file and answers, flags empty / wrong / copied work for the owner | `get_assignment`, `read_submission`, `compare_with_others`, `submit_review` |
| **Reminder** | 24 h and 2 h before a deadline, or **Remind now** | Reminds only the people who haven't submitted (in-app notification) | `get_overview`, `list_missing`, `send_reminders` |
| **Site** | Asked by the Builder for a site | Lays the site out as pages of blocks in a theme — only what was asked | `get_fields`, `check_site`, `submit_site` |
| **Assistant** | The person asks (Home → **Ask the Assistant**) | Works for one person across everything they can see: reads, and **prepares** actions as cards; nothing happens until they press Confirm | `my_overview`, `open_app`, `list_requests`, `ask_about_my_app`, `list_automations`, `prepare_*` (answers, status change, reminder, deadline, close/reopen, edit through the Builder, automation on/off) |

**The Assistant never acts by itself.** Every action tool only prepares a card showing exactly what will happen
(which app, which answers, which people, which date). The server performs it only when the person presses **Confirm**,
and checks everything again then: rights, places left, whether the date is valid, who still hasn't answered. It uses
the person's own permissions; other people's text reaches it as fenced data; it won't answer quizzes or attach files.
Automations it helps set up (reminders on a schedule, a summary, a note at N responses) run as plain code with limits,
stop when the app closes, and are listed with on/off switches.

In the Planner team, Rules and Schedules work in parallel; in the form team, Data and Access do, and Design starts
as soon as Data's fields are ready. The part agents and specialists run on a faster model
(`APPSHARE_SPECIALIST_MODEL`, default `claude-haiku-5-5`); the Planner, the Builder and Insights use `APPSHARE_MODEL`
(default `claude-opus-5-5`). `APPSHARE_BUILD_LEAD` picks the lead (`planner`, the default, or `builder`).

The **Validator** and the **Tester** are plain code, not agents. The Validator checks every part of an app and how
the parts fit; the Tester builds a private copy of the app with six pretend people (creator, editor, two members,
viewer, guest) and checks sharing, rules, stages, limits, calculations and schedules, derived from the blueprint
itself (about 0.02 s, no AI). Every failure is sent back to the agent that owns that part. The **parts store** keeps
the structure (never the records) of shared apps that passed the Tester, as starting points for similar requests.

**Roles:** owner, editor (change and share), viewer (see responses), submitter (fill in). Share with a person,
a group, or anyone in the organization who has the link.

## Run it (Control Center — recommended for demos)

```powershell
pip install -r requirements.txt
python -m launcher          # or double-click "Start Control Center.bat"
```

The **Control Center** opens at http://127.0.0.1:7000 (only on the server laptop). Press the power button to
start AppShare. Add the Claude API key under **Connect phones → Agent API key** (or set `ANTHROPIC_API_KEY`).

It has three modes:

| Mode | What it shows |
|---|---|
| **Live server** | Animated server: phones and laptops on the left, a firewall, a 4-blade server rack (web, auth, engine, AI) with LEDs and fans, and the database, file storage, agents and Claude cloud. Every real request travels as a glowing packet; blocked uploads and denied access flash red. A QR code lets phones connect. |
| **Monitor** | What the server tracks: devices online, uptime, requests per minute (stacked by type, with hover and a table view), connected devices, apps with response progress, security blocks, agent calls and tokens, busiest endpoints, and a live request log with filters. |
| **Agent theater** | Each build as an assembly line of animated agents: the Planner, the Data agent, the Rules and Schedules agents side by side, the Screens agent (and the Code agent), then the Validator + Tester stamping PASSED or sending a part back to the agent that owns it; the form team, Insights, Review and Reminder have their own lines — with a plain-language narration and a step timeline. |

**Rehearsal:** "Rehearsal traffic" (Live) and the recorded builds in the Agent theater ("Build (Planner team)", "Build (form team)", Review, Reminder, Insights) play pretend data so you
can show the animations without phones or an API key. Both are clearly labelled as simulations and never
change the Monitor numbers.

Without the Control Center you can still run the server directly: `uvicorn backend.main:app --host 0.0.0.0`.

The sign-in page lists the demo people of the current workspace. University: sign in as **Dr. Mehta** to see
anonymous feedback results, as **Ms. Kapoor** to move maintenance requests along, or as a 34ML student (Diya
Patel) to see what's due. Office: **Vikram Shah** approves leave, **Priya Nair** requests it. General: open a
shared link on a phone without signing in.

## Installing on phones needs an https address

Phones only install apps (and only open shared links inside the installed app) from an **https** address.
Install a tunnel tool once, then press **Connect phones → Get internet address** in the Control Center:

- **Tailscale Funnel** (recommended): `winget install Tailscale.Tailscale`, sign in, and enable Funnel once.
  You get a fixed address like `https://your-pc.your-tailnet.ts.net` with no warning page, so phones can install
  the app. It stays on after the Control Center closes, and the Control Center picks it up again on start.
- **cloudflared** (free, no account): `winget install Cloudflare.cloudflared`. No warning page, but the address
  changes each time you start it.
- **ngrok** free static domain: a fixed address, but ngrok's free "Visit Site" warning page stops Android from
  installing the app, so use it only for opening links.

While the internet address is on, every link AppShare copies or sends uses it automatically.

**The QR code opens the Install page** (`/install`). It works out where it was opened and shows the one step
that works there. A camera or scanner "quick view" can't install apps, so the page shows an **Open in Chrome**
button. In Chrome it shows **Install AppShare**. iPhone and Samsung Internet get their own steps. On Vivo, Oppo,
Xiaomi and similar phones, Chrome may also need the **Home screen shortcuts** permission (Settings → Apps → Chrome
→ Permissions).

## Phones connect (and reconnect) automatically

- Scan the QR code in the Control Center with the phone on the same Wi-Fi or on the laptop's hotspot.
- The app checks in with the server every few seconds. If the server goes off, it shows "Server offline ·
  reconnecting…" and comes back by itself as soon as you press power again.
- An installed app remembers its address, so keep the address the same: use the **laptop's Mobile Hotspot**
  (the laptop is always `192.168.137.1`, http only) or **Tailscale Funnel** (a fixed HTTPS address). The HTTPS
  address also lets phones install the app and connect from any network.

Optional settings: `APPSHARE_MODEL` (default `claude-opus-5-5`), `APPSHARE_EFFORT` (default `low` for fast
replies; `medium` or `high` for harder requests), `APPSHARE_ORG` (organization name), `APPSHARE_DATA` (data folder).

## On a phone

AppShare is an installable web app (PWA). Scan the Control Center's QR code (or open `https://<address>/install`)
and follow the one step the Install page shows. The full flow works on the phone:
describe the app in **Create**, check it in **Preview**, press **Share**, and use **Send** to post the link to
WhatsApp or email.

To test on your own phone during development, run the server so the phone can reach it
(`uvicorn backend.main:app --host 0.0.0.0`) and open `http://<your-PC's-IP>:8000` on the same Wi-Fi.
Installing as an app requires HTTPS (or localhost), so for the install button on a real phone either deploy it or
use a tunnel (Tailscale Funnel or cloudflared, see above).

After changing files in `frontend/`, bump `VERSION` in `frontend/sw.js` so installed apps pick up the new files.

## Project layout

| Path | What it does |
|---|---|
| `backend/planner.py` | The Planner team: the Planner, the Data, Rules, Schedules and Screens agents, the Code agent |
| `backend/blueprint.py` · `backend/appruntime.py` | The blueprint and its Validator, versions, safe data changes · runs blueprint apps (rules, stages, totals, opening times, schedules) |
| `backend/tester.py` | Tests an app as its people before it is saved; reports by the agent that owns each part |
| `backend/runtime.py` · `program_agent.py` · `sandbox_test.py` | Records and sharing rules for apps with their own code · the Program agent · the headless-browser test |
| `backend/migrate.py` · `backend/parts.py` | Moving form apps onto blueprints · the parts store |
| `backend/agents.py` | The form team, Insights, Review and Reminder: prompts, tools, the shared tool loop (parallel hand-offs) |
| `backend/assistant.py` | The Assistant: its tools, cards, Confirm, and the automations scheduler |
| `backend/site.py` · `backend/play.py` | Sites (blocks, themes) · quizzes, live host mode and party lights |
| `backend/filetext.py` | Reads PDF / DOCX text and detects copied files for the Review agent |
| `backend/spec.py` | App spec validation, deadline window, server-side file and answer checks |
| `backend/access.py` | Effective role resolution (user, group, org link), audience |
| `backend/main.py` | API routes: login, apps, share, submit, files, responses, CSV export |
| `backend/db.py` | SQLite schema, workspace mode and vocabulary |
| `backend/seed.py` | Demo people, groups, apps and responses for each workspace |
| `backend/templates.py` | Ready-made templates per workspace (8 university, 8 office, 6 general) |
| `backend/monitor.py` | Live monitor: requests, devices, agent steps, streamed to the Control Center |
| `frontend/` | Phone-first PWA: Home / Create / Inbox (`index.html`), the form app people answer (`app.html`) and its owner page (`manage.html`), the blueprint app page (`appview.html`) and its owner page (`appmanage.html`: Overview with the Tester, Data, Changes with versions, Schedules), the sandbox host for apps with their own code (`run.html`) |
| `launcher/control.py` | Control Center backend: start/stop the server, logs, addresses, QR codes, https tunnel (Tailscale / cloudflared / ngrok) |
| `launcher/ui/` | Control Center screens: `live.js`, `monitor.js`, `theater.js`, `flow.js` (each agent's from / input / did / output / to), `evaluation.js`, rehearsal data in `sim.js` |

Data lives in `data/<workspace>/` (SQLite file and uploads). **Reset demo data** in the Control Center
recreates the current workspace.

## Measuring the agents

Every app has a saved **journey** (`backend/trace.py`): the request, every agent run, model call (tokens, calculated
cost, time), tool call (arguments and result), Validator verdict, retry, and the agents' stated reasons — plus what
happened after sharing. Answers and file text are redacted before saving. See it in the Control Center's **Flow** tab
(key 4); app owners see a plain version under **How this app was built** on the app's Overview.

The evaluation suite (`evals/`) runs 12 realistic tasks across the three workspaces with exact checks:

```powershell
python -m evals.run --mode fake                    # harness self-test: no API, proves the checks catch mistakes
python -m evals.run --mode live --estimate         # cost estimate from real measured runs
python -m evals.run --mode live --yes              # real agents (≈ $1.20); records every reply
python -m evals.run --mode replay --from data\evals\<live run>   # reproduce a live run free, no API key
python -m tests.run_all                            # every offline test suite (23 suites, 552 checks), one command
python -m evals.factory_eval --estimate | --live --yes   # the Planner team on requests with exact checks per agent
python -m evals.safety --mode fake | live --yes    # prompt-injection and chat attacks, guardrails off vs on (live ≈ $0.80)
python -m evals.review_eval --mode fake | live --yes   # Review agent accuracy + fairness across names (live ≈ $0.05)
python -m evals.heldout                            # the injection scanner on attacks it was never tuned on
python -m evals.load                               # load and concurrency test (free: stand-in model)
python -m evals.site_eval | play_eval | assistant_eval --live --yes   # sites, quizzes + party, the Assistant (cents)
python -m evals.examiner --job job.json --yes      # an examiner's own request, marked by the same checks (≈ $0.05)
python -m evals.proof --seal --check               # SHA-256 fingerprints of every result file (evals/SEALS.json)
python -m evals.system_card                        # writes docs/SYSTEM_CARD.md from the measured results
python -m evals.eval_guide                         # writes docs/EVALUATION_GUIDE.md / .pdf
```

The Control Center's **Evaluation** tab (key 5) shows every number from the eight chapter topics with its sample, 95%
interval and how it was obtained (live / replayed / measured / self-test / not measured), and the evidence behind
it. Four buttons re-check the numbers on the spot: **Reproduce** (re-score the recorded live run, free), the
**scoring audit** (both scorings of the live run and every change between them), **fingerprints**, and the
**self-test**; **Test it yourself** lets an examiner set a task for the real agents.

Reports land in `data/evals/<time>-<mode>/` (`report.html`, `report.md`, `results.json`, `cassettes/`).
`docs/SYSTEM_CARD.md` is the evaluation report (generated, no hand-typed numbers); `docs/DATA_FLOW.md` lists exactly
what each agent sends to the API.

**AI provider:** Claude by default. In the Control Center (Connect phones → **AI provider**) switch all agents to
**Groq's free tier** or choose per agent (**Mixed**); add a free key from console.groq.com there. Compare them on the
same tasks: `python -m evals.run --mode live --ai groq --yes` ($0 on the free tier).

**AI limits** (checked before any model call): `APPSHARE_DAILY_BUDGET_USD` (default 3.00, calculated spend per day) and
`APPSHARE_USER_AGENT_RUNS_PER_HOUR` (default 30 per person). The Monitor shows the budget and alerts.

## Members and groups

An admin (Prof. Sharma, Ananya Rao, Riya Kapoor) can import members from the profile menu
(**Import members (CSV)**):

```
email,name,groups,title
student1@riverside.edu,Student One,34ML,Student · 34ML
student2@riverside.edu,Student Two,34ML;Coding Club,Student · 34ML
```

## Deliberately minimal for now

- Login is email only, with no password. Replace with your organization's SSO before real use.
- No email notifications yet. Shared apps appear on each person's Home, and status changes and reminders arrive
  in the in-app Inbox.
