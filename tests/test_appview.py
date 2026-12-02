"""The blueprint app page in a real browser: forms, state moves by role, the board, a guest naming themselves once,
computed totals in the workspace currency, and a sandboxed custom part whose writes the server still checks.
python -m tests.test_appview   (offline, needs Chrome + Playwright; skipped otherwise)"""
import copy, json, os, sqlite3, subprocess, sys, tempfile, time, glob
import httpx
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print('SKIPPED: Playwright not installed'); sys.exit(0)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tests.bp_samples import COLLECT, GROUP
OUT = tempfile.mkdtemp(prefix="appshare-av-shots-")
tmp = tempfile.mkdtemp(prefix="appshare-av-")
env = {**os.environ, "APPSHARE_DATA": tmp, "APPSHARE_MODE": "general", "APPSHARE_NO_SCHEDULERS": "1", "ANTHROPIC_API_KEY": ""}
srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app", "--port", "8782", "--log-level", "warning"], cwd=ROOT, env=env)
B = "http://127.0.0.1:8782"
MONEY = {"title": "Club fund", "data": {"collections": {
    "payments": {"sharing": "shared", "fields": {"what": {"type": "text", "label": "For", "required": True},
                 "amount": {"type": "money", "label": "Amount", "required": True, "min": 0},
                 "payer": {"type": "person", "label": "Paid by"}}}}},
    "rules": {"computed": {"total": {"collection": "payments", "aggregate": "sum", "field": "amount", "label": "Total"},
                           "per_person": {"collection": "payments", "aggregate": "sum", "field": "amount", "group_by": "payer", "label": "By person"}}},
    "screens": [{"id": "main", "title": "Fund", "parts": [{"type": "summary", "computed": ["total"]}, {"type": "chart", "computed": "per_person"},
        {"type": "form", "collection": "payments"}, {"type": "table", "collection": "payments"},
        {"type": "custom", "title": "Quick add", "uses": ["payments"], "code":
         "<button id=q style='padding:10px'>Add ₹100 snacks</button><p id=s></p><script>q.onclick=async()=>{try{await appshare.add('payments',{what:'Snacks',amount:100});s.textContent='added'}catch(e){s.textContent='refused: '+e.message}};"
         "appshare.ready.then(async()=>{try{await appshare.add('payments',{what:'x',amount:-5})}catch(e){s.textContent='refused: '+e.message}})</script>"}]}]}
try:
    for _ in range(90):
        try:
            if httpx.get(B + "/api/ping", timeout=2).status_code == 200: break
        except Exception: time.sleep(1)
    db = glob.glob(os.path.join(tmp, "*", "appshare.db"))[0]
    c = sqlite3.connect(db)
    owner = c.execute("SELECT id FROM users WHERE email='riya@example.com'").fetchone()[0]
    club = c.execute("SELECT id FROM groups WHERE name='Book club'").fetchone()[0]
    sys.path.insert(0, ROOT)
    os.environ["APPSHARE_DATA"] = tmp; os.environ["APPSHARE_MODE"] = "general"
    from backend.spec import validate_spec
    slugs = {}
    for key, bpd, link in (("req", COLLECT, "restricted"), ("group", GROUP, "public"), ("money", MONEY, "restricted")):
        spec, errs = validate_spec({"title": bpd["title"], "kind": "app", "blueprint": copy.deepcopy(bpd)})
        assert not errs, errs
        slug = key + "x" + str(int(time.time()) % 10000)
        aid = c.execute("INSERT INTO apps (slug, owner_id, title, spec, status, link_access) VALUES (?, ?, ?, ?, 'published', ?)",
                        (slug, owner, spec["title"], json.dumps(spec), link)).lastrowid
        c.execute("INSERT INTO permissions (app_id, principal_type, principal_id, role) VALUES (?, 'group', ?, 'submitter')", (aid, club))
        slugs[key] = slug
    c.commit()
    res = {}
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)

        def open_as(email, slug, name):
            ctx = b.new_context(viewport={"width": 400, "height": 900}, device_scale_factor=2)
            pg = ctx.new_page(); errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            if email:
                pg.request.post(B + "/api/login", data={"email": email})
            pg.goto(f"{B}/a/{slug}"); pg.wait_for_timeout(1500)
            res[name] = errs
            return pg

        jo = open_as("jo@example.com", slugs["req"], "jo")
        jo.select_option("#f_requests_item", "Laptop"); jo.fill("#f_requests_why", "Exam prep")
        jo.click("button[data-add=requests]"); jo.wait_for_timeout(1200)
        res["jo_has_approve_button"] = jo.locator("button[data-move]").count()
        res["jo_tabs"] = jo.locator(".av-tabs button").count()
        jo.screenshot(path=os.path.join(OUT, "av_jo.png"), full_page=True)
        riya = open_as("riya@example.com", slugs["req"], "riya")
        riya.click("button[data-tab='1']"); riya.wait_for_timeout(500)
        riya.click("button[data-move$=':Approved']"); riya.wait_for_timeout(1200)
        res["after_approve"] = [r[0] for r in sqlite3.connect(db).execute("SELECT json_extract(data,'$.status') FROM records WHERE collection='requests'")]
        riya.screenshot(path=os.path.join(OUT, "av_riya_board.png"), full_page=True)
        g = open_as(None, slugs["group"], "guest")
        res["guest_gate"] = g.locator("#gName").count()
        g.fill("#gName", "Meera"); g.click("#gGo"); g.wait_for_timeout(1500)
        g.fill("#f_tasks_what", "Bring chairs"); g.click("button[data-add=tasks]"); g.wait_for_timeout(1200)
        res["guest_task_by"] = [r[0] for r in sqlite3.connect(db).execute("SELECT owner_guest IS NOT NULL FROM records WHERE collection='tasks'")]
        res["guest_task_on_board"] = g.locator(".av-board", has_text="Bring chairs").count()
        g.screenshot(path=os.path.join(OUT, "av_guest.png"), full_page=True)
        m = open_as("sam@example.com", slugs["money"], "sam")
        m.fill("#f_payments_what", "Venue deposit"); m.fill("#f_payments_amount", "2500")
        m.select_option("#f_payments_payer", label="Sam Lee"); m.click("button[data-add=payments]"); m.wait_for_timeout(1500)
        fr = m.frame_locator("iframe.av-custom")
        res["custom_refusal"] = fr.locator("#s").inner_text()
        fr.locator("#q").click(); m.wait_for_timeout(2000)
        res["custom_after"] = fr.locator("#s").inner_text()
        res["money_rows"] = [tuple(r) for r in sqlite3.connect(db).execute("SELECT json_extract(data,'$.what'), json_extract(data,'$.amount') FROM records WHERE collection='payments'")]
        res["summary_text"] = m.locator(".av-sum").first.inner_text()
        m.screenshot(path=os.path.join(OUT, "av_money.png"), full_page=True)
        mg = open_as("riya@example.com", slugs["money"], "manage")
        mid = sqlite3.connect(db).execute("SELECT id FROM apps WHERE slug=?", (slugs["money"],)).fetchone()[0]
        mg.goto(f"{B}/manage/{mid}"); mg.wait_for_timeout(2500)
        res["manage_tabs"] = mg.locator(".am-tabs button").all_inner_texts()
        res["manage_overview"] = mg.locator("#pane").inner_text()
        mg.click("#retest"); mg.wait_for_timeout(1500)
        res["manage_tested"] = mg.locator("#pane").inner_text()
        mg.click("button[data-tab=data]"); mg.wait_for_timeout(1500)
        res["manage_data"] = mg.locator("#pane").inner_text()
        mg.click("button[data-tab=schedules]"); mg.wait_for_timeout(1000)
        res["manage_sched"] = mg.locator("#pane").inner_text()
        mg.click("button[data-tab=changes]"); mg.wait_for_timeout(1000)
        res["manage_changes_has_ask"] = mg.locator("#ask").count()
        mg.screenshot(path=os.path.join(OUT, "av_manage.png"), full_page=True)
        b.close()
finally:
    srv.terminate()

failed = 0


def expect(cond, label):
    global failed
    print(("  PASS  " if cond else "  FAIL  ") + label)
    failed += 0 if cond else 1


expect(not any(res[k] for k in ("jo", "riya", "guest", "sam")), f"no script errors for anyone {[res[k] for k in ('jo','riya','guest','sam')]}")
expect(res["jo_has_approve_button"] == 0 and res["jo_tabs"] == 0, "a member sees only their screen and no approve button")
expect(res["after_approve"] == ["Approved"], "the owner approves from the board")
expect(res["guest_gate"] == 1 and res["guest_task_by"] == [1], "a guest names themselves once and adds a task")
expect(res["guest_task_on_board"] == 1, "a task without a stage still shows on the board (its own column)")
expect(res["custom_refusal"].startswith("refused: Amount") and res["custom_after"] == "added", "the custom part's bad write is refused by the server; its good one is saved; it keeps running")
expect(res["summary_text"].endswith("2,600.00") and "₹" in res["summary_text"], "the total is shown in the workspace currency")
expect(not res["manage"] and res["manage_tabs"] == ["Overview", "Data", "Changes", "Schedules"], f"the owner's page opens with its four tabs {res['manage']}")
expect("Venue deposit" in res["manage_data"] and "Sam Lee" in res["manage_data"], "the Data tab shows every record with who added it")
expect("2,600.00" in res["manage_overview"], "the overview shows the calculated total")
expect(res["manage_changes_has_ask"] == 1 and "Nothing runs on its own" in res["manage_sched"], "the Changes tab offers 'ask for a change'; schedules are listed (none here)")
expect("Not tested yet" in res["manage_overview"] and "checks passed" in res["manage_tested"], "the owner presses 'Test now' and sees the Tester's result")
print('\nALL PASSED' if not failed else f'\n{failed} FAILED')
sys.exit(failed)
