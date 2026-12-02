# AppShare: who owns what

Two members, one project. Every file has exactly one owner. The owner can explain that part in the viva, demo it and answer questions on it. The other member only needs to know the "shared ground" (section 3).

- **Anurag** has the core: the agents, the engine, safety, the backend and evaluation.
- **Aniket** has everything people see and touch: the phone app, the Control Center screens, the seeded demo data, the docs and presentation, and the UI tests.

---

## 1. Aniket: user experience, Control Center, demo and docs

### A. The phone app (PWA): `frontend/`
| File | What it is | Explain in the viva |
|---|---|---|
| `login.html` | Sign-in: the workspace's name, an email step, "continue as" for accounts used on this device, sample accounts | Why one email step and the recent accounts (design thinking, adapted from top apps) |
| `index.html` | Home (the Assistant's briefing and the "Ask AppShare…" bar), Create, the template sheet | Layout and the home briefing |
| `manage.html` | The owner's page for one app: responses, share, settings, Ask AI tab | Tabs and how an owner manages an app |
| `app.html` | An app as people see it (the form) | How one page draws any app from its spec |
| `install.html`, `offline.html`, `manifest.webmanifest`, `sw.js` | Installing as an app, the offline page, cache versions (now v28) | What a PWA is; why the version number is bumped |
| `common.js` | Top bar, icons, `api()`, sheets, the shared helpers | Shared building blocks |
| `assistant.js` | **The Assistant's screen only**: chat, cards, the Conversations list, automations | How conversations are resumed; cards are confirmed in the UI (the logic behind them is Anurag's) |
| `style.css`, `looks.css` | Design tokens and **colour roles**: orange = action, violet = AI, red = attention, green = done | Why colour roles; the contrast ratios (e.g. 5.4:1 for secondary text) |
| `play.js`, `play.css`, `host.html` | Screens for quizzes, live quizzes and the party light show | The host screen vs. the players' screens |
| `site.js`, `site.css` | How Sites (block pages) look | Blocks and themes |

### B. The Control Center screens: `launcher/ui/`
| File | Tab |
|---|---|
| `index.html`, `core.js`, `control.css` | Shell, start/stop of the server, settings |
| `live.js` | **Live** |
| `monitor.js` | **Monitor** (graphs of requests, devices, cost) |
| `theater.js`, `characters.js` | **Agent theater** (the agents shown as characters) |
| `flow.js` | **Flow** (how a request moves through the system) |
| `evaluation.js` | **Evaluation** tab (shows the results; the evaluation itself is Anurag's) |
| `sim.js` | Simulated traffic for demos |

### C. Light backend parts
| File | What it is |
|---|---|
| `backend/seed.py` | The demo workspaces (Riverside University, sections 34ML/34MK, accounts) |
| `backend/templates.py` | Ready-made apps (no AI needed) |
| `backend/installs.py` | Counting which devices installed the app |
| `Start Control Center.bat`, `README.md`, `requirements.txt` | Setup and how to run it |

### D. Tests, docs and the presentation
- Tests: `tests/test_ui_smoke.py` (every page loads with no script errors) and `tests/test_live.py` (open screens update within 2 s).
- Docs: `docs/VIVA_PREP.*`, `docs/VISION_NOTES.md`, the slides (they stay local) and the user survey with its analysis.
- **Demo script:** the order of screens in the live demo, plus a backup recording in case the network fails.

---

## 2. Anurag: the core (agents, engine, safety, backend, evaluation)

### A. The agents: the heart of the project
| File | What it is |
|---|---|
| `backend/planner.py` | The Planner team (Planner on Opus; Data, Rules, Schedules, Screens and Code agents on Haiku) |
| `backend/blueprint.py`, `appruntime.py`, `tester.py` | The blueprint and its Validator, the runtime that enforces it, the Tester (plain code) |
| `backend/migrate.py`, `parts.py`, `runtime.py`, `program_agent.py` | Moving form apps, the parts store, apps with their own code |
| `backend/agents.py` | The form team (Builder on Opus, specialists on Haiku) and Insights; the agent loop, sessions, retries |
| `backend/assistant.py` | The Assistant: read tools; `prepare_*` tools that only make cards; Confirm checks everything again; conversations saved in `assistant_log`; automations (no AI when they run) |
| `backend/providers.py` | Claude / Groq / a mix of the two, per agent |
| `backend/limits.py` | Daily cost budget, rate limits, alerts |

### B. The engine: specs, not generated code
| File | What it is |
|---|---|
| `backend/spec.py` | The form spec contract and its plain-code Validator |
| `backend/play.py`, `backend/site.py` | Rules for quizzes and Sites (the logic; how they look is Aniket's) |
| `backend/db.py` | SQLite schema; the three workspace modes |
| `backend/main.py` | The API server: every endpoint, the scheduler |
| `backend/access.py` | Docs-style sharing: roles, groups, open by link |
| `backend/filetext.py` | Reading uploaded PDF/DOCX for the Review agent |

### C. Safety and transparency
| File | What it is |
|---|---|
| `backend/guard.py` | Prompt-injection scanner, forbidden data, review override, all in code outside the model |
| `backend/trace.py` | The saved record of what every agent did, with redaction |
| `backend/monitor.py` | Live server events (data source for Aniket's Monitor tab) |
| `launcher/control.py` | The Control Center server (the API behind Aniket's screens) |

### D. Evaluation and proof
- Everything in `evals/`: the cases, checks, live and replay runs, safety and attack runs, held-out tasks, load tests, the Assistant eval (11/11), proof seals (`SEALS.json`), the examiner tool, the system card.
- Tests: all suites in `tests/` except the two UI ones (assistant, guard, trace_flow, responsible, minimisation, providers, creator, sites, play, proof, limits, eval_checks), plus `fake_claude.py` and `run_all.py`.
- Docs: `docs/SYSTEM_CARD.md`, `EVALUATION_GUIDE.*`, `VALIDATION.md`, `DATA_FLOW.md`.

---

## 3. Shared ground: both must be able to explain this

An examiner can ask either of you. Each of you needs to explain these in two or three sentences:

1. **The idea:** agents build apps as JSON specs and people share them by link, like a Google Doc.
2. **Why specs and not code:** the Validator checks every spec in plain code, so a bad model output can't break or attack the app.
3. **"The AI prepares, the person confirms":** the Assistant has no tool that acts. Confirm re-checks everything.
4. **Safety in one line each:** the injection scanner, no emails sent to the AI, the cost budget, traces.
5. **The headline results:** the Assistant scored 11/11 tasks (58/58 checks), the evaluations replay identically, the test gate has 23 suites and 552 checks, and the live check of the Planner team found six defects that were then fixed.
6. **The architecture:** phone PWA → FastAPI + SQLite → agents (Claude) → Validator → engine; plus the Control Center.

---

## 4. Handover: how Aniket gets up to speed (about a week)

| Day | Task | Done when |
|---|---|---|
| 1 | Run the project from `Start Control Center.bat`, sign in as a student and as a teacher, try every screen | Aniket can demo the phone app end to end |
| 2 | Read `style.css` (tokens + colour roles) and `common.js` | Aniket can change a colour and an icon and say why it is a token |
| 3 | Read `index.html`, `manage.html`, `assistant.js` (the UI part) | Aniket can explain how the Assistant screen resumes a conversation |
| 4 | Read the Control Center tabs (`live.js`, `monitor.js`, `theater.js`) | Aniket can present the Live and Monitor tabs |
| 5 | Run `python -m tests.run_all`; read `test_ui_smoke.py` | Aniket can explain what the UI tests check |
| 6 | Own the slides and the demo script; do one mock viva each | Each of you answers questions on the other's shared-ground topics |

**Working rule:** each of you edits only your own files. If a change needs both sides (e.g. a new screen needs a new endpoint), the UI owner asks for the endpoint and the core owner adds it with a test. Then run `python -m tests.run_all` before pushing.
