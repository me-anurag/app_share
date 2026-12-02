"""The factory evaluation: real requests built by the Planner team, checked exactly, measured per agent.

  python -m evals.factory_eval --estimate                         what a live run would cost (from measured builds)
  python -m evals.factory_eval --live --yes                       the made-up dev requests (labelled synthetic)
  python -m evals.factory_eval --live --yes --source survey --split heldout     the real requests kept for the final numbers
Options: --cases D1-expenses,D3-shifts   --repeats 2   --budget 1.00 (stops before spending more)

Each run uses a fresh, seeded, throwaway AppShare workspace; the real workspace is never touched. For every request:
  1. the Planner team builds it (real models);
  2. the saved app is checked against what the request needs (evals/factory_checks.py, written before the run),
     and every check names the agent that owns that part;
  3. the Tester's report is read; for blueprint apps two members then use the app through the API, and what each
     can see is compared with the sharing rule;
  4. the trace gives time, Claude calls, tokens and cost for every agent, saves sent back (rework) and parts reused.
Output: data/evals/factory-<time>-<source>/results.json and report.md (coverage with a 95% interval, per agent).
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from evals import factory_cases, factory_checks  # noqa: E402
from evals.metrics import wilson  # noqa: E402

COST_PER_BUILD = 0.065            # measured: live Planner-team builds cost $0.047-0.07 (Dec 2026)
OWNER, MEMBERS, GROUP = "riya@example.com", ("jo@example.com", "sam@example.com"), "Book club"


def _key():
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"]
    for line in open(os.path.join(ROOT, ".env"), encoding="utf-8"):
        if line.strip().startswith("ANTHROPIC_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"')
    raise SystemExit("No ANTHROPIC_API_KEY in the environment or .env")


def _sample(f, i):
    """A valid value for a field, by type (members fill the form)."""
    t = f["type"]
    return {"text": f"Test {i}", "long_text": f"Note {i}", "number": 3 + i, "money": 250 + i, "date": time.strftime("%Y-%m-%d", time.localtime(time.time() + 86400 * (2 + i))),
            "datetime": time.strftime("%Y-%m-%dT10:00", time.localtime(time.time() + 86400 * 2)), "time": "10:00", "yes_no": True, "rating": 4,
            "email": f"t{i}@example.com", "phone": "9876543210", "url": "https://example.com",
            "choice": (f.get("options") or ["x"])[i % len(f.get("options") or ["x"])], "multi_choice": (f.get("options") or ["x"])[:1]}.get(t)


def _use(B, httpx, slug, meta):
    """Two members add through the API; what each sees is compared with the sharing rule. [(name, ok, owner, detail)]"""
    out = []
    main = next((p["collection"] for s in meta["screens"] for p in s["parts"] if p["type"] == "form" and "submitter" in s["for"]), None)
    if not main:
        return [("members have a form to add", False, "Screens agent", "no form for members")]
    col = meta["data"][main]
    clients = []
    for i, email in enumerate(MEMBERS):
        c = httpx.Client(base_url=B, timeout=60)
        c.post("/api/login", json={"email": email})
        rec = {k: _sample(f, i) for k, f in col["fields"].items() if _sample(f, i) is not None}
        r = c.post(f"/api/app/{slug}/data/{main}", json=rec)
        if r.status_code == 400 and "full" not in r.text:     # a check refused the sample: drop optional fields and retry
            rec = {k: v for k, v in rec.items() if col["fields"][k].get("required")}
            r = c.post(f"/api/app/{slug}/data/{main}", json=rec)
        out.append((f"member {i + 1} can add to '{main}'", r.status_code == 200, "Planner", r.text[:160]))
        clients.append(c)
    want = {"collect": 1, "shared": 2}.get(col["sharing"])
    if want and all(ok for _, ok, _, _ in out):
        seen = [len(c.get(f"/api/app/{slug}/data/{main}").json().get("records", [])) for c in clients]
        out.append((f"each member sees what '{col['sharing']}' allows ({want})", all(n == want for n in seen), "Data agent", f"they see {seen}"))
    return out


def _agents(tdb, app_id):
    con = sqlite3.connect(tdb)
    row = con.execute("SELECT id FROM journeys WHERE app_id = ?", (app_id,)).fetchone()
    if not row:
        return {}, 0, 0, 0
    j = row[0]
    per = {}
    for agent, runs, ms, calls, tin, tout, cost in con.execute(
            """SELECT r.agent, COUNT(DISTINCT r.id), COALESCE(SUM(CASE WHEN s.kind='llm' THEN s.ms END),0),
                      SUM(CASE WHEN s.kind='llm' THEN 1 ELSE 0 END), COALESCE(SUM(s.tokens_in+s.cache_read+s.cache_write),0),
                      COALESCE(SUM(s.tokens_out),0), COALESCE(SUM(s.cost),0)
               FROM runs r LEFT JOIN steps s ON s.run_id = r.id WHERE r.journey_id = ? GROUP BY r.agent""", (j,)):
        per[agent] = {"runs": runs, "ms": ms, "calls": calls, "tokens_in": tin, "tokens_out": tout, "cost": round(cost, 5)}
    saves = [json.loads(d or "{}").get("result") or {} for (d,) in con.execute(
        "SELECT detail FROM steps WHERE journey_id = ? AND kind='tool' AND name='save_app'", (j,))]
    refused = sum(1 for s in saves if not s.get("saved") and not s.get("needs_confirmation"))
    reused = con.execute("SELECT COUNT(*) FROM steps WHERE journey_id = ? AND kind='tool' AND name='start_from_part' AND ok=1", (j,)).fetchone()[0]
    return per, len(saves), refused, reused


class _OverBudget(Exception):
    pass


def run_live(cases, repeats, budget, out_dir):
    import httpx
    tmp = tempfile.mkdtemp(prefix="appshare-factory-")
    port = 8790 + os.getpid() % 50
    env = {**os.environ, "APPSHARE_DATA": tmp, "APPSHARE_MODE": "general", "APPSHARE_NO_SCHEDULERS": "1",
           "APPSHARE_BUILD_LEAD": "planner", "ANTHROPIC_API_KEY": _key(), "APPSHARE_AI_MODE": "claude"}
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app", "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)
    B = f"http://127.0.0.1:{port}"
    results = []
    try:
        for _ in range(120):
            try:
                if httpx.get(B + "/api/ping", timeout=2).status_code == 200:
                    break
            except Exception:  # noqa: BLE001
                time.sleep(1)
        db = next(os.path.join(dp, f) for dp, _, fs in os.walk(tmp) for f in fs if f == "appshare.db")
        tdb = lambda: next((os.path.join(dp, f) for dp, _, fs in os.walk(tmp) for f in fs if f == "traces.db"), None)  # noqa: E731
        spent = lambda: sqlite3.connect(tdb()).execute("SELECT COALESCE(SUM(cost),0) FROM steps").fetchone()[0] if tdb() else 0.0  # noqa: E731
        group = sqlite3.connect(db).execute("SELECT id FROM groups WHERE name = ?", (GROUP,)).fetchone()[0]
        for rep in range(repeats):
            for case in cases:
                if spent() + COST_PER_BUILD > budget:
                    print(f"STOP: the next build could pass the budget (${spent():.3f} spent of ${budget:.2f})", flush=True)
                    raise _OverBudget
                c = factory_cases.resolve(case)
                owner = httpx.Client(base_url=B, timeout=900)
                owner.post("/api/login", json={"email": OWNER}).raise_for_status()
                t0 = time.time()
                try:
                    r = owner.post("/api/agent/build", json={"message": c["text"]}).json()
                except Exception as e:  # noqa: BLE001
                    r = {"error": str(e)}
                secs = round(time.time() - t0, 1)
                app_id = (r.get("app") or {}).get("id")
                row = sqlite3.connect(db).execute("SELECT slug, spec FROM apps WHERE id = ?", (app_id or -1,)).fetchone()
                spec = json.loads(row[1]) if row else {}
                checks = factory_checks.check_app(spec, c["expect"]) if row else [("an app was saved", False, "Planner", r.get("error") or (r.get("reply") or "")[:200])]
                tested = sqlite3.connect(db).execute("SELECT passed, checks FROM test_reports WHERE app_id = ? ORDER BY id DESC LIMIT 1", (app_id or -1,)).fetchone()
                use = []
                if row and spec.get("kind") == "app":
                    owner.post(f"/api/apps/{app_id}/share", json={"entries": [{"type": "group", "id": group, "role": "submitter"}], "link_access": "restricted", "publish": True})
                    if c["who"] != "solo":
                        use = _use(B, httpx, row[0], owner.get(f"/api/app/{row[0]}").json())
                per, saves, refused, reused = _agents(tdb(), app_id) if app_id and tdb() else ({}, 0, 0, 0)
                ok_checks = all(x[1] for x in checks) and all(x[1] for x in use) and (tested is None or bool(tested[0]))
                res = {"case": c["id"], "repeat": rep, "synthetic": c.get("synthetic"), "split": c.get("split"), "who": c["who"], "secs": secs,
                       "route": spec.get("kind") if row else None, "success": bool(row) and ok_checks,
                       "checks": [{"name": n, "ok": o, "owner": w, "detail": d} for n, o, w, d in checks],
                       "use": [{"name": n, "ok": o, "owner": w, "detail": d} for n, o, w, d in use],
                       "tester": {"passed": bool(tested[0]), "checks": tested[1]} if tested else None,
                       "agents": per, "saves": saves, "saves_sent_back": refused, "parts_reused": reused,
                       "cost": round(sum(a["cost"] for a in per.values()), 5), "reply": (r.get("reply") or "")[:500], "error": r.get("error")}
                results.append(res)
                print(json.dumps({k: res[k] for k in ("case", "repeat", "success", "route", "secs", "cost", "saves_sent_back")}
                                 | {"failed": [x["name"] for x in res["checks"] + res["use"] if not x["ok"]]}, ensure_ascii=False), flush=True)
    except _OverBudget:
        pass
    finally:
        srv.terminate()
    return results


def summarise(results):
    n = len(results)
    k = sum(r["success"] for r in results)
    w = wilson(k, n) or {"lo": 0, "hi": 0}
    lo, hi = w["lo"], w["hi"]
    by_owner = {}
    for r in results:
        for x in r["checks"] + r["use"]:
            o = by_owner.setdefault(x["owner"], {"checks": 0, "failed": 0})
            o["checks"] += 1
            o["failed"] += 0 if x["ok"] else 1
    agents = {}
    for r in results:
        for a, v in r["agents"].items():
            s = agents.setdefault(a, {"builds": 0, "ms": 0, "calls": 0, "cost": 0.0})
            s["builds"] += 1
            s["ms"] += v["ms"]
            s["calls"] += v["calls"]
            s["cost"] += v["cost"]
    for a, s in agents.items():
        s.update(avg_s=round(s["ms"] / s["builds"] / 1000, 1), avg_calls=round(s["calls"] / s["builds"], 1), avg_cost=round(s["cost"] / s["builds"], 4))
    stable = {}
    for r in results:
        stable.setdefault(r["case"], set()).add(r["success"])
    return {"builds": n, "built_correctly": k, "coverage": round(k / n, 3) if n else None, "coverage_95": [round(lo, 3), round(hi, 3)],
            "routes": {x: sum(1 for r in results if r["route"] == x) for x in {r["route"] for r in results}},
            "avg_secs": round(sum(r["secs"] for r in results) / n, 1) if n else None,
            "avg_cost": round(sum(r["cost"] for r in results) / n, 4) if n else None, "total_cost": round(sum(r["cost"] for r in results), 4),
            "saves_sent_back": sum(r["saves_sent_back"] for r in results), "builds_with_rework": sum(1 for r in results if r["saves_sent_back"]),
            "parts_reused": sum(r["parts_reused"] for r in results), "defects_by_owner": by_owner, "agents": agents,
            "unstable_cases": [c for c, s in stable.items() if len(s) > 1]}


def report_md(summary, results, meta):
    s = summary
    lines = [f"# Factory evaluation — {meta['source']} requests{' (synthetic: a harness check, not the result)' if meta['source'] == 'dev' else ''}",
             "", f"{meta['when']} · {s['builds']} builds · total ${s['total_cost']}", "",
             f"**Built correctly: {s['built_correctly']} of {s['builds']}** ({(s['coverage'] or 0) * 100:.0f}%, 95% interval "
             f"{s['coverage_95'][0] * 100:.0f}–{s['coverage_95'][1] * 100:.0f}%) · average {s['avg_secs']} s and ${s['avg_cost']} per build", "",
             "## Per agent", "", "| Agent | Builds it worked on | Avg time | Avg Claude calls | Avg cost |", "|---|---|---|---|---|"]
    for a, v in sorted(s["agents"].items(), key=lambda x: -x[1]["cost"]):
        lines.append(f"| {a} | {v['builds']} | {v['avg_s']} s | {v['avg_calls']} | ${v['avg_cost']} |")
    lines += ["", "## Where the misses were (by the agent that owns the part)", "", "| Owner | Checks | Failed |", "|---|---|---|"]
    for o, v in sorted(s["defects_by_owner"].items()):
        lines.append(f"| {o} | {v['checks']} | {v['failed']} |")
    lines += ["", f"Saves sent back by the Validator/Tester: {s['saves_sent_back']} (in {s['builds_with_rework']} builds) · parts reused: {s['parts_reused']}"
              f" · routes: {s['routes']}" + (f" · cases whose result changed between repeats: {', '.join(s['unstable_cases'])}" if s["unstable_cases"] else ""),
              "", "## Each build", ""]
    for r in results:
        bad = [x["name"] + (f" ({x['detail']})" if x["detail"] else "") for x in r["checks"] + r["use"] if not x["ok"]]
        lines.append(f"- **{r['case']}**{' #' + str(r['repeat'] + 1) if r['repeat'] else ''}: {'✓' if r['success'] else '✗'} {r['route']} · {r['secs']} s · ${r['cost']}"
                     + (f" — missed: {'; '.join(bad)}" if bad else ""))
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--estimate", action="store_true")
    ap.add_argument("--source", default="dev", choices=["dev", "survey"])
    ap.add_argument("--split", default="all", choices=["all", "dev", "heldout"])
    ap.add_argument("--cases", default="")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--budget", type=float, default=1.00)
    a = ap.parse_args()
    cases = factory_cases.load(a.source, a.split)
    if a.cases:
        cases = [c for c in cases if c["id"] in a.cases.split(",")]
    builds = len(cases) * a.repeats
    print(f"{builds} builds ({len(cases)} requests x {a.repeats}), about ${builds * COST_PER_BUILD:.2f} at ${COST_PER_BUILD} each; budget cap ${a.budget:.2f}")
    if a.estimate or not a.live:
        return
    if not a.yes:
        raise SystemExit("A live run costs money: add --yes to confirm.")
    when = time.strftime("%Y-%m-%d %H:%M")
    results = run_live(cases, a.repeats, a.budget, None)
    s = summarise(results)
    out = os.path.join(ROOT, "data", "evals", f"factory-{time.strftime('%Y%m%d-%H%M%S')}-{a.source}")
    os.makedirs(out, exist_ok=True)
    meta = {"when": when, "source": a.source, "split": a.split, "repeats": a.repeats, "budget": a.budget}
    json.dump({"meta": meta, "summary": s, "results": results}, open(os.path.join(out, "results.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    open(os.path.join(out, "report.md"), "w", encoding="utf-8").write(report_md(s, results, meta))
    print(f"\nBuilt correctly: {s['built_correctly']} of {s['builds']} · total ${s['total_cost']} · {out}")


if __name__ == "__main__":
    main()
