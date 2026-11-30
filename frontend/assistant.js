// AppShare Assistant — the person's own agent, as a full-screen companion (not a feature tucked in a list).
// Opened from the orb in the top bar, the "Ask AppShare" bar on Home, or a suggestion. It looks things up and PREPARES
// actions as cards; nothing happens until the person presses Confirm (the server checks everything again then).
"use strict";

/** The Assistant's mark: one orb, used everywhere it appears, so it is recognisable at a glance. */
function orb(size = 28, live = false) {
  return `<span class="orb ${live ? "live" : ""}" style="--o:${size}px" aria-hidden="true"><i></i></span>`;
}

const Assistant = (() => {
  let root = null, session = null, busy = false, thinkTimer = null, loaded = false;
  const KEY = "appshare.asst";
  try { session = +localStorage.getItem(KEY) || null; } catch { /* private mode */ }
  const remember = id => { try { id ? localStorage.setItem(KEY, id) : localStorage.removeItem(KEY); } catch { /* private mode */ } };
  const THINKING = ["Looking at your apps…", "Checking the details…", "Working it out…", "Getting a card ready…"];
  const STARTERS = [
    { icon: "inbox", t: "Catch me up", s: "What's due, what's waiting", q: "What do I need to do?" },
    { icon: "send", t: "Answer an app for me", s: "You check every answer first", fill: "Answer " },
    { icon: "sparkle", t: "Build an app", s: "Describe it — the team builds it", fill: "Build an app for " },
    { icon: "clock", t: "Automate a reminder", s: "Runs on a schedule, no AI", fill: "Every Monday at 9am, remind people who haven't answered " },
  ];

  function build() {
    root = document.createElement("div");
    root.className = "asst hidden";
    root.setAttribute("role", "dialog");
    root.setAttribute("aria-modal", "true");
    root.setAttribute("aria-label", "Assistant");
    const first = (ME?.name || "").replace(/^(Prof\.|Dr\.|Ms\.|Mr\.)\s*/, "").split(" ")[0];
    root.innerHTML = `
      <header class="asst-top">
        <button class="icon-btn" data-x aria-label="Close">${ic("back")}</button>
        <div class="asst-id">${orb(30)}<div><b>Assistant</b><span>Acts only when you confirm</span></div></div>
        <button class="icon-btn" data-list aria-label="Your conversations" title="Your conversations">${ic("list")}</button>
      </header>
      <div class="asst-body" id="asstBody">
        <div class="asst-hello" id="asstHello">
          ${orb(64, true)}
          <h1>${first ? `Hi ${esc(first)}, how can I help?` : "How can I help?"}</h1>
          <p>I can build and share apps, answer them for you, run your apps and set up reminders. I prepare everything — you check it and press Confirm.</p>
          <div class="asst-starters">${STARTERS.map((x, i) => `<button data-st="${i}"><span class="st-ic">${ic(x.icon)}</span><b>${esc(x.t)}</b><span>${esc(x.s)}</span></button>`).join("")}</div>
        </div>
        <div class="asst-convo" id="asstConvo"></div>
      </div>
      <form class="asst-ask" id="asstForm">
        <div class="asst-field"><textarea id="asstIn" rows="1" placeholder="Ask AppShare…" aria-label="Message the Assistant"></textarea>
          <button class="asst-send" id="asstGo" aria-label="Send" disabled>${ic("send")}</button></div>
        <p class="asst-fine"><span>Nothing is sent or changed until you press Confirm on a card.</span>
          <button type="button" class="asst-new hidden" data-new>${ic("pencil")}New chat</button></p>
      </form>`;
    document.body.appendChild(root);
    const input = root.querySelector("#asstIn"), go = root.querySelector("#asstGo");
    const grow = () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 140) + "px"; go.disabled = !input.value.trim() || busy; };
    input.addEventListener("input", grow);
    input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input.value); } });
    root.querySelector("#asstForm").onsubmit = e => { e.preventDefault(); send(input.value); };
    root.querySelector("[data-x]").onclick = () => history.state?.asst ? history.back() : close();
    root.querySelector("[data-list]").onclick = conversations;
    root.querySelector("[data-new]").onclick = () => { if (!busy) { fresh(); root.querySelector("#asstIn").focus(); } };
    root.querySelectorAll("[data-st]").forEach(b => b.onclick = () => {
      const s = STARTERS[+b.dataset.st];
      if (s.q) send(s.q); else { input.value = s.fill; grow(); input.focus(); input.setSelectionRange(input.value.length, input.value.length); }
    });
    root.addEventListener("keydown", e => { if (e.key === "Escape") root.querySelector("[data-x]").click(); });
    window.addEventListener("popstate", () => { if (!root.classList.contains("hidden") && !history.state?.asst) close(); });
  }

  const convo = () => root.querySelector("#asstConvo");
  /** A fresh conversation: nothing said earlier is carried over (shown on the welcome screen again). */
  function fresh() {
    session = null;
    remember(null);
    convo().innerHTML = "";
    root.querySelector("#asstHello").classList.remove("gone");
    root.querySelector("[data-new]").classList.add("hidden");
  }
  let quiet = false;                             // while a past conversation is being drawn: no animated scrolling per item
  function add(html) {
    root.querySelector("#asstHello").classList.add("gone");
    root.querySelector("[data-new]").classList.remove("hidden");
    convo().insertAdjacentHTML("beforeend", html);
    const el = convo().lastElementChild;
    if (!quiet) requestAnimationFrame(() => el.scrollIntoView({ block: "end", behavior: "smooth" }));
    return el;
  }

  /** Show a conversation as it was left: messages, replies, and each card with what became of it.
      A card still waiting for Confirm can still be confirmed. */
  async function show(id) {
    let t;
    try { t = await api(`/api/assistant/conversations/${id}`); }
    catch { fresh(); return false; }
    session = id; remember(id);
    convo().innerHTML = "";
    quiet = true;
    t.items.forEach(x => {
      if (x.role === "me") add(`<div class="msg me"><div class="bub">${esc(x.text || "")}</div></div>`);
      else if (x.role === "ai") add(`<div class="msg ai"><span class="av">${orb(26)}</span><div class="bub">${said(x.text || "")}</div></div>`);
      else if (x.role === "err") add(`<div class="msg ai"><span class="av">${orb(26)}</span><div class="bub err">${esc(x.text || "")}</div></div>`);
      else if (x.role === "card") card(x.card, x.status, x.result);
    });
    quiet = false;
    if (!t.items.length) fresh();
    const body = root.querySelector("#asstBody");
    requestAnimationFrame(() => { body.scrollTop = body.scrollHeight; });
    return true;
  }

  /** Continue where the person left off: the conversation they were in, or their latest one. */
  async function resume() {
    loaded = true;
    if (session && await show(session)) return;
    try {
      const { conversations: L } = await api("/api/assistant/conversations");
      if (L.length) await show(L[0].id);
    } catch { /* offline: start fresh */ }
  }

  const ago = secs => {
    const m = Math.round((Date.now() / 1000 - secs) / 60);
    return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : new Date(secs * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  };
  async function conversations() {
    const sh = sheet(`<div class="sheet-head"><h2>Conversations</h2><button class="icon-btn" data-close aria-label="Close">${ic("x")}</button></div>
      <button class="btn ai block" id="cvNew">${ic("pencil")}New chat</button>
      <div id="cvList" class="stack" style="margin-top:14px"><p class="muted">Loading…</p></div>
      <button class="lrow cv-auto" id="cvAuto"><span class="ti">${ic("clock")}</span><div><div class="t">Automations</div>
        <div class="m">Reminders and summaries you've set up</div></div><span class="end">${ic("chev")}</span></button>`);
    sh.el.querySelector("#cvNew").onclick = () => { sh.close(); fresh(); root.querySelector("#asstIn").focus(); };
    sh.el.querySelector("#cvAuto").onclick = () => { sh.close(); automations(); };
    const box = sh.el.querySelector("#cvList");
    async function draw() {
      const { conversations: L } = await api("/api/assistant/conversations");
      box.innerHTML = L.length ? `<div class="card list">${L.map(x => `<div class="cv-row ${x.id === session ? "on" : ""}">
          <button class="grow" data-open="${x.id}"><b>${esc(x.title)}</b><span>${esc(ago(x.last))} · ${x.asked} message${x.asked === 1 ? "" : "s"}${x.waiting ? ` · <em>${x.waiting} waiting for you</em>` : ""}</span></button>
          <button class="icon-btn" data-forget="${x.id}" aria-label="Delete this conversation">${ic("trash")}</button></div>`).join("")}</div>`
        : `<p class="muted">No conversations yet.</p>`;
      box.querySelectorAll("[data-open]").forEach(b => b.onclick = async () => { sh.close(); await show(+b.dataset.open); });
      box.querySelectorAll("[data-forget]").forEach(b => b.onclick = async () => {
        await api(`/api/assistant/conversations/${b.dataset.forget}`, { method: "DELETE" });
        if (+b.dataset.forget === session) fresh();
        draw();
      });
    }
    draw();
  }
  const said = t => esc(t).replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/\n/g, "<br>");

  async function send(text) {
    text = (text || "").trim();
    if (!text || busy) return;
    const input = root.querySelector("#asstIn");
    busy = true; input.value = ""; input.style.height = "auto"; root.querySelector("#asstGo").disabled = true;
    add(`<div class="msg me"><div class="bub">${esc(text)}</div></div>`);
    const think = add(`<div class="msg ai"><span class="av">${orb(26, true)}</span><div class="bub thinking"><span class="dots"><i></i><i></i><i></i></span><span class="tl">${THINKING[0]}</span></div></div>`);
    let n = 0; clearInterval(thinkTimer);
    thinkTimer = setInterval(() => { const tl = think.querySelector(".tl"); if (tl) tl.textContent = THINKING[++n % THINKING.length]; }, 1800);
    try {
      const r = await api("/api/agent/assistant", { json: { message: text, session_id: session } });
      session = r.session_id;
      remember(session);
      think.remove();
      add(r.error ? `<div class="msg ai"><span class="av">${orb(26)}</span><div class="bub err">${esc(r.error)}</div></div>`
                  : `<div class="msg ai"><span class="av">${orb(26)}</span><div class="bub">${said(r.reply || "")}</div></div>`);
      (r.cards || []).forEach(c => card(c));
    } catch (e) {
      think.remove();
      add(`<div class="msg ai"><span class="av">${orb(26)}</span><div class="bub err">${esc(e.message)}</div></div>`);
    }
    clearInterval(thinkTimer);
    busy = false; input.focus();
  }

  const CARD_ICON = { build: "sparkle", share: "users", submit: "send", status: "check", remind: "bell", deadline: "calendar", app_status: "lock", edit: "pencil", automation: "clock", automation_off: "clock" };
  const DONE = { confirmed: ["ok", "check"], cancelled: ["off", null], expired: ["off", "clock"], failed: ["bad", "x"], working: ["off", "clock"] };
  function card(c, status = "pending", result = null) {
    const el = add(`<div class="acard"><div class="acard-h"><span class="ach-ic">${ic(CARD_ICON[c.kind] || "sparkle")}</span>
        <div><span class="ach-k">Ready for you to check</span><b>${esc(c.title)}</b></div></div>
        <dl>${c.rows.map(x => `<div><dt>${esc(x.label)}</dt><dd>${esc(x.value)}${x.tag ? `<span class="tag">${esc(x.tag)}</span>` : ""}</dd></div>`).join("")}</dl>
        ${c.note ? `<p class="acard-note">${ic("info")}${esc(c.note)}</p>` : ""}${c.cost ? `<p class="acard-note">${ic("sparkle")}Uses the AI once more: ${esc(c.cost)}.</p>` : ""}
        ${c.reason ? `<details class="acard-why"><summary>Why the Assistant chose this</summary><p>${esc(c.reason)}</p></details>` : ""}
        <div class="acard-acts"><button class="btn" data-no>Cancel</button><button class="btn primary" data-yes>${ic("check")}${esc(c.confirm_label || "Confirm")}</button></div></div>`);
    const settle = html => { el.querySelector(".acard-acts").outerHTML = `<div class="acard-done">${html}</div>`; };
    if (status !== "pending") {
      const [cls, icon] = DONE[status] || ["off", null];
      const text = { confirmed: result || "Done.", cancelled: "Cancelled — nothing happened.", expired: "Expired — ask again if you still need it.",
                     failed: result || "It couldn't be done.", working: "Was being handled." }[status] || status;
      el.classList.add(cls);
      el.querySelector(".ach-k").textContent = { confirmed: "Done", cancelled: "Cancelled", expired: "Expired", failed: "Couldn't be done" }[status] || "";
      settle(`${icon ? ic(icon) : ""}<span>${esc(text)}</span>${status === "confirmed" && c.slug ? `<a class="btn sm" href="/a/${esc(c.slug)}">Open</a>` : ""}`);
      return el;
    }
    el.querySelector("[data-yes]").onclick = async e => {
      const b = e.currentTarget; b.disabled = true; b.innerHTML = `<span class="conn-spin"></span> Working…`;
      try {
        const r = await api("/api/assistant/confirm", { json: { id: c.id, accept: true } });
        el.classList.add("ok");
        const open = r.open || (r.slug || c.slug ? "/a/" + (r.slug || c.slug) : null);
        settle(`${ic("check")}<span>${esc(r.done || "Done.")}</span>${open ? `<a class="btn sm" href="${esc(open)}">Open</a>` : ""}`);
        window.dispatchEvent(new Event("appshare:changed"));
      } catch (err) { el.classList.add("bad"); settle(`${ic("x")}<span>${esc(err.message)}</span>`); }
    };
    el.querySelector("[data-no]").onclick = async () => {
      try { await api("/api/assistant/confirm", { json: { id: c.id, accept: false } }); } catch { /* already gone */ }
      el.classList.add("off");
      settle(`<span>Cancelled — nothing happened.</span>`);
    };
  }

  async function automations() {
    const sh = sheet(`<div class="sheet-head"><h2>Automations</h2><button class="icon-btn" data-close aria-label="Close">${ic("x")}</button></div>
      <p class="muted small" style="margin-bottom:12px">Set up by asking the Assistant. They run without AI, stop when the app closes, and you can switch them off here.</p>
      <div id="auList" class="stack"><p class="muted">Loading…</p></div>`);
    const box = sh.el.querySelector("#auList");
    async function draw() {
      const { automations: L } = await api("/api/automations");
      box.innerHTML = L.length ? L.map(x => `<div class="au-row ${x.enabled ? "" : "off"}"><div class="grow"><b>${esc(x.what)}</b>
          <span class="muted small">${x.runs} run${x.runs === 1 ? "" : "s"}${x.last_run ? ` · last ${esc(timeAgo(x.last_run))}` : ""}${x.last_result ? ` · ${esc(x.last_result)}` : ""}</span></div>
          <label class="switch" title="On / off"><input type="checkbox" data-au="${x.id}" ${x.enabled ? "checked" : ""}><i></i></label>
          <button class="icon-btn" data-del="${x.id}" aria-label="Delete">${ic("trash")}</button></div>`).join("")
        : `<div class="card empty-state"><div class="ei">${ic("clock")}</div><b>No automations yet</b><p>Try: “Every Monday at 9, remind people who haven't answered my feedback form.”</p></div>`;
      box.querySelectorAll("[data-au]").forEach(i => i.onchange = async () => { await api(`/api/automations/${i.dataset.au}`, { json: { enabled: i.checked } }); draw(); });
      box.querySelectorAll("[data-del]").forEach(b => b.onclick = async () => { await api(`/api/automations/${b.dataset.del}`, { method: "DELETE" }); draw(); });
    }
    draw();
  }

  function open({ ask = null, fill = null } = {}) {
    if (!root) build();
    if (root.classList.contains("hidden")) {
      root.classList.remove("hidden");
      document.body.classList.add("asst-open");
      history.pushState({ asst: true }, "", location.pathname + location.search + "#assistant");
    }
    const input = root.querySelector("#asstIn");
    const go = () => {
      if (ask) send(ask);
      else {
        if (fill) { input.value = fill; input.dispatchEvent(new Event("input")); }
        setTimeout(() => input.focus(), 250);
      }
    };
    // the first time it opens, continue the conversation the person was in (or their latest one)
    if (!loaded) resume().then(go); else go();
  }
  function close() {
    if (!root) return;
    root.classList.add("hidden");
    document.body.classList.remove("asst-open");
    if (location.hash === "#assistant") history.replaceState(null, "", location.pathname + location.search);
  }
  return { open, close, isOpen: () => !!root && !root.classList.contains("hidden") };
})();
