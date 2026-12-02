"""Test an app's own code before anyone relies on it: run it in a headless browser, under the same sandbox rules as
the real host (frontend/run.html), with a stand-in data store, and click through it.

Generic on purpose: it knows nothing about what the app is for. It loads the app, waits for it to settle, then fills
the visible inputs and presses the visible buttons one at a time, and reports
  - JavaScript errors and failed SDK calls (an undeclared collection, a bad record),
  - which SDK calls the app made (an app that never reads or writes its data can't keep anything),
  - whether it showed anything at all.
If no headless browser is available the result says so; it never pretends a test ran.
"""
import json
import threading

_lock = threading.Lock()

CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; "
       "media-src data: blob:; connect-src 'none'; form-action 'none'; base-uri 'none'")

# The same SDK surface as the real host, backed by memory. Every call is logged; unknown collections fail like the server.
MOCK_SDK = """window.__errs=[];addEventListener("error",e=>window.__errs.push("JavaScript error: "+(e.message||e)));
addEventListener("unhandledrejection",e=>window.__errs.push("Unhandled promise rejection: "+((e.reason&&e.reason.message)||e.reason)));
(()=>{const C=__COLS__,store={},log=window.__calls=[],subs=[];let id=0;
for(const k in C)store[k]=[];
const chk=c=>{if(!(c in C))throw new Error("No collection '"+c+"' in this app");};
const rec=(c,d)=>{if(d===null||typeof d!=="object"||Array.isArray(d))throw new Error("A record must be an object");
  if(JSON.stringify(d).length>20000)throw new Error("A record may be at most 20000 characters");};
const out=r=>({id:r.id,data:JSON.parse(JSON.stringify(r.data)),mine:true,by:"Test Person",created:r.t,updated:r.t});
const run=(op,c,f)=>{log.push(op+":"+c);return new Promise((res,rej)=>setTimeout(()=>{try{chk(c);res(f())}catch(e){window.__sdkErrors.push(op+" "+c+": "+e.message);rej(e)}},5))};
window.__sdkErrors=[];
const A=window.appshare={me:{name:"Test Person",role:"owner",signed_in:true},collections:C,
ready:Promise.resolve().then(()=>A),
list:c=>run("list",c,()=>store[c].map(out)),
add:(c,d)=>run("add",c,()=>{rec(c,d);const r={id:++id,data:JSON.parse(JSON.stringify(d)),t:Date.now()/1000};store[c].push(r);setTimeout(()=>subs.forEach(f=>{try{f()}catch(_){}}),20);return out(r)}),
update:(c,i,d)=>run("update",c,()=>{rec(c,d);const r=store[c].find(x=>x.id===Number(i));if(!r)throw new Error("Record not found");r.data=JSON.parse(JSON.stringify(d));return out(r)}),
remove:(c,i)=>run("remove",c,()=>{const n=store[c].length;store[c]=store[c].filter(x=>x.id!==Number(i));if(store[c].length===n)throw new Error("Record not found");return {ok:true}}),
onChange:f=>{subs.push(f)}};})();"""

PROBE = """() => {
  const vis = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none" && !el.disabled; };
  return { inputs: [...document.querySelectorAll("input, textarea, select")].filter(vis).length,
           buttons: [...document.querySelectorAll("button, [role=button], input[type=submit], input[type=button]")].filter(vis).length,
           text: (document.body.innerText || "").trim().length };
}"""

FILL = """() => {
  for (const el of document.querySelectorAll("input, textarea, select")) {
    const r = el.getBoundingClientRect(); if (!r.width || el.disabled) continue;
    const t = (el.type || "").toLowerCase();
    try {
      if (el.tagName === "SELECT") { if (el.options.length > 1) el.selectedIndex = 1; }
      else if (t === "checkbox" || t === "radio") { el.checked = true; }
      else if (t === "number" || t === "range") { el.value = "12"; }
      else if (t === "date") { el.value = "2027-01-15"; }
      else if (t === "time") { el.value = "10:30"; }
      else if (t === "datetime-local") { el.value = "2027-01-15T10:30"; }
      else if (t === "email") { el.value = "test@example.com"; }
      else if (["text", "search", "tel", "url", ""].includes(t) || el.tagName === "TEXTAREA") { el.value = "Test entry"; }
      else continue;
      el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true }));
    } catch (e) {}
  }
}"""


PRESS = """i => {
  const vis = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none" && !el.disabled; };
  const b = [...document.querySelectorAll("button, [role=button], input[type=submit], input[type=button]")].filter(vis)[i];
  if (!b) return false;
  try { b.click(); } catch (e) { window.__errs.push("JavaScript error: " + e.message); }
  return true;
}"""


def available():
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        return False


def run(html, collections, max_buttons=8):
    """Returns {"ran", "errors", "sdk_errors", "calls", "shown", "buttons_pressed", "note"}."""
    if not available():
        return {"ran": False, "note": "No headless browser on this server: the app was NOT browser-tested."}
    from playwright.sync_api import sync_playwright
    cols = json.dumps({k: (v.get("rule") if isinstance(v, dict) else v) for k, v in (collections or {}).items()})
    page_html = (f'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                 f'<meta http-equiv="Content-Security-Policy" content="{CSP}"><script>{MOCK_SDK.replace("__COLS__", cols)}</script>'
                 f'</head><body>{html}</body></html>')
    errors, pressed = [], 0
    with _lock:
        try:
            with sync_playwright() as p:
                try:
                    b = p.chromium.launch(channel="chrome", headless=True)
                except Exception:  # noqa: BLE001
                    b = p.chromium.launch(headless=True)
                pg = b.new_page(viewport={"width": 390, "height": 800})
                pg.on("pageerror", lambda e: errors.append(f"JavaScript error: {e}"))
                pg.on("dialog", lambda d: d.accept())
                pg.set_content(page_html, wait_until="load", timeout=10000)
                pg.wait_for_timeout(600)
                first = pg.evaluate(PROBE)
                for i in range(max_buttons):
                    pg.evaluate(FILL)
                    # press the i-th visible button directly in the page: no dependence on animation or timing
                    if not pg.evaluate(PRESS, i):
                        break
                    pressed += 1
                    pg.wait_for_timeout(300)
                pg.wait_for_timeout(400)
                after = pg.evaluate(PROBE)
                calls = pg.evaluate("window.__calls || []")
                for e in pg.evaluate("window.__errs || []"):          # caught in the page itself: no timing races
                    if not any(e.split(": ", 1)[-1] in x for x in errors):
                        errors.append(e)
                sdk_errors = pg.evaluate("window.__sdkErrors || []")
                b.close()
        except Exception as e:  # noqa: BLE001
            return {"ran": False, "note": f"The browser test could not run: {type(e).__name__}: {e}"}
    return {"ran": True, "errors": errors[:8], "sdk_errors": sdk_errors[:8], "calls": sorted(set(calls)),
            "shown": first["text"] > 0 or first["inputs"] > 0, "inputs": first["inputs"], "buttons": after["buttons"],
            "buttons_pressed": pressed}


def problems(result):
    """What must be fixed before the app is accepted."""
    if not result.get("ran"):
        return []
    out = list(result["errors"]) + [f"SDK call failed: {e}" for e in result["sdk_errors"]]
    if result.get("buttons", 0) and not result.get("buttons_pressed"):
        out.append("The tester could not press any of the app's buttons, so its actions were not tested.")
    if not result["shown"]:
        out.append("The app shows nothing: the page is empty after loading.")
    if not any(c.startswith("list:") for c in result["calls"]):
        out.append("The app never reads its data (appshare.list): it can't show what was saved.")
    return out
