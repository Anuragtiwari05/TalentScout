// Talent Market Scout front end. Sections: helpers, space and intro, mission panel, stream client,
// request form, pause scenes, brief, chat drawer, JD modal, history, scrolling and start.
import { createGlobe } from "./globe.js";

/* ---------- Helpers ---------- */
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const G = window.gsap || null;
if (G && window.ScrollTrigger) G.registerPlugin(window.ScrollTrigger);
const reduceMQ = matchMedia("(prefers-reduced-motion: reduce)");
const reduced = reduceMQ.matches;
const lowPower = innerWidth <= 480 || !!navigator.connection?.saveData || (navigator.hardwareConcurrency || 8) <= 2 || (navigator.deviceMemory || 8) <= 2;
const COLORS = { cyan: "#4FE3FF", amber: "#FFB547", mint: "#5CF2A6", coral: "#FF6B5B" };
const OUTLOOK = { "Favourable": "fav", "Competitive": "comp", "Hard to fill": "hard" };
const OUTLOOK_HEX = { "Favourable": COLORS.mint, "Competitive": COLORS.amber, "Hard to fill": COLORS.coral };
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : null);
const pct = (part, whole) => (whole ? Math.round((part / whole) * 100) + "%" : "—");
const money = (v, cur) => (v == null ? "—" : new Intl.NumberFormat(cur === "INR" ? "en-IN" : "en-GB", { maximumFractionDigits: 0 }).format(v));
const fmtDate = (iso) => new Date(String(iso).slice(0, 10) + "T00:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
const slug = (s) => String(s).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const userId = localStorage.getItem("tms-user-id") || (crypto.randomUUID?.() || String(Math.random()).slice(2));
localStorage.setItem("tms-user-id", userId);

let threadId = null, lastRequest = null, answered = [], result = null, running = false;

// Count a number up in mono digits; with reduced motion it is set straight away
function countUp(el, to, format = (v) => Math.round(v).toLocaleString("en-IN"), ms = 1100) {
  if (!el || !Number.isFinite(to)) return;
  if (reduced) { el.textContent = format(to); return; }
  const t0 = performance.now();
  const step = (now) => {
    const p = Math.min(1, (now - t0) / ms), eased = 1 - Math.pow(1 - p, 4);
    el.textContent = format(p === 1 ? to : to * eased);
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

// Text decodes in from scrambled glyphs, left to right; screen readers get the final text at once
function decode(el, ms = 1100) {
  if (!el || reduced) return;
  const nodes = [];
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) nodes.push([walker.currentNode, walker.currentNode.textContent]);
  const total = nodes.reduce((n, [, t]) => n + t.length, 0), glyphs = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789";
  el.setAttribute("aria-label", el.textContent.trim());
  const t0 = performance.now();
  const step = (now) => {
    const settled = Math.floor(Math.min(1, (now - t0) / ms) * total);
    let seen = 0;
    for (const [node, text] of nodes) {
      node.textContent = [...text].map((c, i) => (seen + i < settled || c === " " ? c : glyphs[(Math.random() * glyphs.length) | 0])).join("");
      seen += text.length;
    }
    if (settled < total) requestAnimationFrame(step);
    else { nodes.forEach(([node, text]) => (node.textContent = text)); el.removeAttribute("aria-label"); }
  };
  requestAnimationFrame(step);
}

/* ---------- Space: stars, globe, intro ---------- */
function stars() {
  const cv = $("#stars"), ctx = cv.getContext("2d"), dpr = Math.min(2, devicePixelRatio || 1);
  let pts = [], raf = 0, last = 0;
  const size = () => {
    cv.width = innerWidth * dpr; cv.height = innerHeight * dpr;
    pts = Array.from({ length: lowPower ? 90 : 220 }, () => ({ x: Math.random() * innerWidth, y: Math.random() * innerHeight,
      r: Math.random() < 0.9 ? 0.7 : 1.3, a: 0.15 + Math.random() * 0.5, p: Math.random() * 6 }));
  };
  const draw = (t) => {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, innerWidth, innerHeight);
    for (const s of pts) {
      ctx.globalAlpha = reduced || lowPower ? s.a : s.a * (0.65 + 0.35 * Math.sin(t / 1400 + s.p));
      ctx.fillStyle = "#E9EEF7";
      ctx.fillRect(s.x, s.y, s.r, s.r);
    }
  };
  const loop = (t) => {
    raf = requestAnimationFrame(loop);
    if (t - last > 66) { last = t; draw(t); } // ~15 fps is enough for a twinkle
  };
  size(); draw(0);
  if (!reduced && !lowPower) raf = requestAnimationFrame(loop);
  document.addEventListener("visibilitychange", () => {
    cancelAnimationFrame(raf);
    if (!document.hidden && !reduced && !lowPower) raf = requestAnimationFrame(loop);
  });
  addEventListener("resize", () => { size(); draw(performance.now()); });
}

// globe.gl is about 500 KB, so the page doesn't wait for it: the hero shows at once and the globe is loaded
// (already preloaded by index.html) once the intro has moved. Calls made before then are replayed in order.
const GLOBE_GL = "https://cdn.jsdelivr.net/npm/globe.gl@2.46.2/dist/globe.gl.min.js";
const globe = (() => {
  let real = null;
  const queue = [];
  const load = () => {
    const s = document.createElement("script");
    s.src = GLOBE_GL;
    s.onload = () => {
      real = createGlobe($("#globe"), { reducedMotion: reduced, lowPower });
      real.assemble();
      queue.splice(0).forEach(([name, args]) => real[name]?.(...args));
    };
    s.onerror = () => $("#globe").classList.add("no-globe");
    document.head.appendChild(s);
  };
  const call = (name) => (...args) => (real ? real[name]?.(...args) : queue.push([name, args]));
  return { load, focus: call("focus"), mode: call("mode"), batch: call("batch"), results: call("results"), history: call("history") };
})();

function intro() {
  document.documentElement.classList.remove("intro");
  if (!G || reduced) { globe.load(); $("#role").focus({ preventScroll: true }); return; }
  const tl = G.timeline({ defaults: { ease: "power3.out" } });
  tl.from(".topbar", { opacity: 0, y: -10, duration: 0.45 })
    .from(".hero > div > .eyebrow, .lede", { opacity: 0, y: 14, duration: 0.5, stagger: 0.06 }, 0.1)
    .from("#hero-title", { opacity: 0, duration: 0.2, onStart: () => decode($("#hero-title"), 800) }, 0.15)
    .from(".console", { opacity: 0, y: 30, duration: 0.6 }, 0.2)
    .add(() => $("#role").focus({ preventScroll: true }));
  // The globe's script is parsed after the hero has settled, so that work never stutters the intro
  setTimeout(globe.load, 650);
}

/* ---------- Mission panel: stages, ticker, run log ---------- */
const Mission = (() => {
  const STAGES = [
    { id: "intake", label: "Read the request" }, { id: "clarify", label: "Check it is specific" },
    { id: "plan", label: "Plan the search" }, { id: "fetch", label: "Fetch live postings" },
    { id: "analyse", label: "Read postings in parallel" }, { id: "write", label: "Write the brief" },
    { id: "verify", label: "Verify every number" },
  ];
  const STATUS = { intake: "Reading the request…", check_clarity: "Checking the request is specific enough…",
    ask_user: "Answers recorded.", plan_search: "Planning job titles and dates…", approve_plan: "Plan confirmed. Fetching postings…",
    fetch_postings: "Postings in. Enough to go on, or widen the search?", broaden: "Too few postings: widening the search.",
    analyse: "Reading postings in parallel batches…", analyse_batch: "A batch is done: relevance, level and skills.",
    merge_analysis: "Numbers computed in Python. Writing the brief…", write_brief: "Brief drafted. Checking every number…", finish: "Saved." };
  const state = {};
  let t0 = 0, acc = 0, timer = 0, steps = 0, logCount = 0, batches = 0, retries = 0;

  const set = (id, status, info) => {
    state[id] = status;
    const li = $(`#stage-${id}`);
    if (!li) return;
    li.className = `stage ${status}`;
    if (info !== undefined) $(".info", li).innerHTML = info;
    li.querySelector(".sr-only").textContent = { run: "running", done: "done", pause: "waiting for you", fail: "stopped" }[status] || "not started";
  };
  const chip = (text, cls) => { const c = $("#mission-chip"); c.textContent = text; c.className = `chip ${cls}`; };
  const status = (text) => ($("#mission-status").textContent = text);
  const fmt = (ms) => { const s = Math.floor(ms / 1000); return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`; };
  const tick = () => ($("#t-elapsed").textContent = fmt(acc + (t0 ? performance.now() - t0 : 0)));
  const clock = { go() { t0 = performance.now(); clearInterval(timer); timer = setInterval(tick, 250); },
    hold() { if (t0) acc += performance.now() - t0; t0 = 0; clearInterval(timer); tick(); } };

  function log(kind, node, desc) {
    const li = document.createElement("li");
    li.innerHTML = `<span class="t">${esc($("#t-elapsed").textContent)}</span><span>${esc(kind)} ${esc(node)}<span class="desc">${esc(desc)}</span></span>`;
    $("#log").appendChild(li);
    $("#log").scrollTop = $("#log").scrollHeight;
    $("#log-count").textContent = `(${++logCount})`;
  }

  function start(req) {
    $("#mission").hidden = false;
    $("#stages").innerHTML = STAGES.map((s) => `<li class="stage" id="stage-${s.id}"><span class="pip" aria-hidden="true"></span>
      <span>${s.label}<span class="sr-only">not started</span></span><span class="info"></span></li>`).join("");
    $("#mission-title").textContent = `${req.role} · ${req.location}`;
    ["t-postings", "t-llm", "t-tokens", "t-cost"].forEach((id) => ($("#" + id).textContent = "—"));
    $("#t-steps").textContent = "0";
    $("#log").innerHTML = ""; logCount = 0; steps = 0; batches = 0; retries = 0; acc = 0;
    Object.keys(state).forEach((k) => delete state[k]);
    chip("Live", "live"); status("Starting the run…");
    set("intake", "run");
    clock.go();
    if (G && !reduced) G.from("#mission", { opacity: 0, y: 30, duration: 0.7, ease: "power3.out" });
  }

  // A step event means that node has finished
  function step(node) {
    $("#t-steps").textContent = String(++steps);
    log("✓", node, STATUS[node] || "");
    status(STATUS[node] || "Working…");
    const done = (a, b) => { set(a, "done"); if (b) set(b, "run"); };
    switch (node) {
      case "intake": done("intake", "clarify"); break;
      case "check_clarity": done("clarify", "plan"); globe.mode("plan"); break;
      case "ask_user": set("clarify", "run"); break;
      case "plan_search": set("plan", "run"); break;
      case "approve_plan": done("plan", "fetch"); $("#t-postings").textContent = "…"; globe.mode("fetch"); break;
      case "fetch_postings": set("fetch", "run"); break;
      case "broaden":
        retries += 1;
        set("fetch", "run", `widened ${retries}/2`);
        globe.mode("broaden", `widening search ${retries}/2`);
        break;
      case "analyse": done("fetch", "analyse"); globe.mode("analyse"); break;
      case "analyse_batch":
        batches += 1;
        set("analyse", "run", `batch ×${batches}<span class="batches" aria-hidden="true">${"<i class=on></i>".repeat(batches)}</span>`);
        globe.batch();
        break;
      case "merge_analysis": done("analyse", "write"); globe.mode("write"); break;
      case "write_brief": done("write", "verify"); break;
      case "finish": set("verify", "done"); break;
    }
  }

  function pause(kind) {
    clock.hold();
    Object.keys(state).forEach((k) => state[k] === "run" && set(k, "done"));
    if (kind === "plan") { set("clarify", "done"); set("plan", "pause", "your review"); }
    else { set("clarify", "pause", "your answer"); set("plan", ""); }
    chip("Paused", "pause");
    status(kind === "plan" ? "Paused: review the search plan." : "Paused: the scout needs a detail from you.");
    log("…", "paused", kind === "plan" ? "Waiting for you to approve the plan" : "Waiting for your answers");
    globe.mode("pause");
  }

  function resume(kind) {
    clock.go();
    set(kind === "plan" ? "plan" : "clarify", "run", "");
    chip("Live", "live"); status("Resuming…");
  }

  function finish(ev) {
    clock.hold();
    Object.keys(state).forEach((k) => set(k, "done"));
    const g = ev.grounding || ev.brief?.grounding, t = ev.telemetry || ev.brief?.telemetry || {};
    if (g?.checked != null) set("verify", "done", `${g.grounded}/${g.checked}`);
    chip("Complete", "ok"); status("Brief ready. Scroll down to read it.");
    countUp($("#t-postings"), ev.stats?.postings_analysed ?? 0);
    countUp($("#t-llm"), t.llm_calls || 0);
    countUp($("#t-tokens"), (t.tokens_in || 0) + (t.tokens_out || 0));
    countUp($("#t-cost"), t.total_cost_usd || 0, (v) => "$" + v.toFixed(4));
  }

  function fail(message) {
    clock.hold();
    Object.keys(state).forEach((k) => state[k] === "run" && set(k, "fail"));
    chip("Stopped", "bad"); status(message);
    log("×", "stopped", message);
  }

  return { start, step, pause, resume, finish, fail, note: (text) => log("↻", "resume", text), go: clock.go };
})();

/* ---------- Stream client ---------- */
async function streamEvents(url, body, onEvent) {
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok || !res.body) {
    const detail = await res.json().then((j) => j.detail, () => null);
    const err = new Error(typeof detail === "string" ? detail : `The server returned ${res.status}.`);
    err.final = true; // a refusal (429, 422): retrying won't help
    throw err;
  }
  const reader = res.body.getReader(), decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let i;
    while ((i = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, i).trim();
      buffer = buffer.slice(i + 1);
      if (line) onEvent(JSON.parse(line));
    }
  }
}

const MAX_RECOVERIES = 4;
// Runs a request. If the server hands over ("continue") or the connection drops, the run is picked up
// again from its last checkpoint through /api/continue.
async function run(url, body) {
  setBusy(true);
  let failures = 0;
  try {
    for (;;) {
      let outcome = null, problem = null, final = false;
      try {
        await streamEvents(url, body, (ev) => {
          if (ev.type === "start" && ev.thread_id) threadId = ev.thread_id;
          if (ev.type === "step") failures = 0;
          if (ev.type === "continue") outcome = "continue";
          else if (["done", "error", "interrupt"].includes(ev.type)) outcome = "finished";
          handleEvent(ev);
        });
      } catch (err) {
        problem = err.message || "Could not reach the server.";
        final = !!err.final;
      }
      if (outcome === "finished") return;
      if (final || !threadId || failures >= MAX_RECOVERIES) { showError(problem || "The connection closed before the run finished."); return; }
      failures += 1;
      Mission.note(outcome === "continue" ? "Time limit reached, resuming from the last step" : "Connection reset, resuming from the last step");
      await wait(2000);
      url = "/api/continue";
      body = { thread_id: threadId, user_id: userId };
    }
  } finally {
    setBusy(false);
  }
}

function handleEvent(ev) {
  if (ev.type === "step") Mission.step(ev.node);
  else if (ev.type === "interrupt") {
    threadId = ev.thread_id;
    Mission.pause(ev.kind);
    ev.kind === "plan" ? showPlan(ev.plan || {}) : showQuestions(ev.questions || []);
  } else if (ev.type === "done") {
    result = ev;
    Mission.finish(ev);
    globe.results(ev, OUTLOOK_HEX[ev.brief?.hiring_outlook] || COLORS.cyan, ev.stats?.postings_analysed ?? 0);
    remember(ev);
    renderBrief(ev);
  } else if (ev.type === "error") showError(ev.message);
}

function setBusy(busy) {
  running = busy;
  $("#submit").disabled = busy;
  $("#submit").textContent = busy ? "Scouting…" : "Scout the market";
}

function showError(message) {
  Mission.fail(message || "The run stopped.");
  globe.mode("error");
  closeScene();
  const brief = $("#brief");
  brief.hidden = false;
  brief.innerHTML = `<section class="card" role="alert"><p class="eyebrow">Run stopped</p><p>${esc(message)}</p>
    <button type="button" id="retry">Try again</button></section>`;
  $("#retry").addEventListener("click", () => (lastRequest ? $("#request-form").requestSubmit() : $("#role").focus()));
}

/* ---------- Request form ---------- */
function fieldValid(id) {
  const input = $("#" + id), value = input.value.trim(), err = $("#" + id + "-error");
  const message = !value ? (id === "role" ? "Enter the role you are hiring for." : "Enter a city or region.")
    : value.length < 2 ? "Use at least 2 characters." : /[<>]/.test(value) ? "Please leave out < and >." : "";
  input.setAttribute("aria-invalid", String(!!message));
  err.textContent = message; err.hidden = !message;
  return !message;
}

$("#request-form").addEventListener("submit", (e) => {
  e.preventDefault();
  if (running) return;
  const okRole = fieldValid("role"), okLocation = fieldValid("location");
  if (!okRole || !okLocation) { $(okRole ? "#location" : "#role").focus(); return; }
  lastRequest = {
    role: $("#role").value.trim(), location: $("#location").value.trim(),
    seniority: $("#seniority").value || null, remote: $("#remote").value || null, currency: $("#currency").value || null,
    approve_plan: $("#approve-plan").checked, user_id: userId,
  };
  answered = []; threadId = null; result = null;
  $("#brief").hidden = true; $("#brief").innerHTML = "";
  Mission.start(lastRequest);
  globe.focus(lastRequest.location);
  if (innerWidth <= 1080) scrollToEl($("#mission"));
  run("/api/run", lastRequest);
});
["role", "location"].forEach((id) => $("#" + id).addEventListener("input", () => {
  if ($("#" + id).getAttribute("aria-invalid") === "true") fieldValid(id);
}));

/* ---------- Pause scenes ---------- */
let sceneReturn = null;
function openScene(html) {
  sceneReturn = document.activeElement;
  $("#scene-card").innerHTML = html;
  $("#scene").hidden = false;
  $("#space").classList.add("dim");
  lenis?.stop();
  if (G && !reduced) {
    G.fromTo(".scene-backdrop", { opacity: 0 }, { opacity: 1, duration: 0.4 });
    G.fromTo("#scene-card", { opacity: 0, y: 24, scale: 0.97 }, { opacity: 1, y: 0, scale: 1, duration: 0.55, ease: "power3.out" });
  }
}
function closeScene() {
  $("#scene").hidden = true;
  $("#space").classList.remove("dim");
  lenis?.start();
  sceneReturn?.focus?.({ preventScroll: true });
}
async function leaveScene() {
  if (G && !reduced) {
    G.to(".scene-backdrop", { opacity: 0, duration: 0.35 });
    await G.to("#scene-card", { opacity: 0, y: -16, scale: 0.98, duration: 0.35, ease: "power2.in" });
  }
  closeScene();
}

function showQuestions(questions) {
  const previous = answered.length ? `<dl class="qa">${answered.map(([q, a]) => `<dt>${esc(q)}</dt><dd>${esc(a)}</dd>`).join("")}</dl>` : "";
  openScene(`
    <p class="eyebrow">Paused · clarification</p>
    <h2 id="scene-title">The scout needs a detail before it searches</h2>
    ${previous}
    <form id="pause-form">
      ${questions.map((q, i) => `<div class="field"><label for="q${i}">${esc(q)}</label>
        <input id="q${i}" data-question="${esc(q)}" autocomplete="off" maxlength="200" aria-describedby="pause-hint"></div>`).join("")}
      <p class="hint" id="pause-hint">Leave a field blank for no preference.</p>
      <button class="primary" type="submit">Continue</button>
    </form>`);
  $("#q0")?.focus();
  $("#pause-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const answers = {};
    $$("input", e.target).forEach((input) => {
      const a = input.value.trim() || "no preference";
      answers[input.dataset.question] = a;
      answered.push([input.dataset.question, a]);
    });
    await leaveScene();
    Mission.resume("questions");
    globe.mode("plan");
    run("/api/resume", { thread_id: threadId, user_id: userId, answers });
  });
}

function showPlan(plan) {
  const titles = [...(plan.titles || [])];
  const place = [plan.location, (plan.country || "").toUpperCase()].filter(Boolean).join(" · ");
  openScene(`
    <p class="eyebrow">Paused · search plan</p>
    <h2 id="scene-title">Check the search before the scout fetches postings</h2>
    <form id="plan-form" novalidate>
      <div class="field">
        <label for="title-add">Job titles to search</label>
        <ul class="chips" id="chips" aria-label="Job titles"></ul>
        <div class="chip-add"><input id="title-add" autocomplete="off" maxlength="80" placeholder="Add a title">
          <button type="button" id="title-add-btn">Add</button></div>
        <p class="field-error" id="titles-error" hidden>Keep at least one title.</p>
      </div>
      <div class="row two">
        <div class="field"><span class="label">Location</span><p class="plan-place">${esc(place) || "—"}</p></div>
        <div class="field"><label for="plan-days">Posted in the last (days)</label>
          <input id="plan-days" type="number" min="1" max="365" inputmode="numeric" value="${esc(plan.max_days_old ?? 30)}"></div>
      </div>
      <button class="primary" type="submit">Looks good, fetch postings</button>
    </form>`);
  const chips = $("#chips"), input = $("#title-add");
  const draw = () => (chips.innerHTML = titles.map((t, i) => `<li class="title-chip">${esc(t)}
    <button type="button" data-remove="${i}" aria-label="Remove ${esc(t)}">×</button></li>`).join(""));
  const add = () => {
    const t = input.value.trim().replace(/[<>]/g, "");
    if (t && !titles.some((x) => x.toLowerCase() === t.toLowerCase())) titles.push(t);
    input.value = ""; $("#titles-error").hidden = true; draw();
  };
  chips.addEventListener("click", (e) => {
    const i = e.target.dataset?.remove;
    if (i == null) return;
    titles.splice(Number(i), 1); draw(); input.focus();
  });
  $("#title-add-btn").addEventListener("click", add);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add(); } });
  draw(); input.focus();
  $("#plan-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (input.value.trim()) add();
    if (!titles.length) { $("#titles-error").hidden = false; input.focus(); return; }
    const days = parseInt($("#plan-days").value, 10);
    await leaveScene();
    Mission.resume("plan");
    run("/api/resume", { thread_id: threadId, user_id: userId, plan: { titles, max_days_old: Number.isFinite(days) ? days : plan.max_days_old } });
  });
}

/* ---------- Brief ---------- */
const card = (eyebrow, title, body, cls = "") =>
  `<section class="card reveal ${cls}"><div class="section-head"><h3>${title}</h3><p class="eyebrow">${eyebrow}</p></div>${body}</section>`;

function kpi(value, label, count) {
  const attrs = count ? ` data-count="${count.to}" data-format="${count.format || ""}" data-cur="${esc(count.cur || "")}"` : "";
  return `<div class="kpi"><span class="kpi-value"${attrs}>${value == null ? "—" : esc(value)}</span>
    <span class="kpi-label">${esc(label)}${value == null ? " · not enough data" : ""}</span></div>`;
}

function rangeView(s, cur) {
  const spread = s.p75 - s.p25 || s.median * 0.25 || 1;
  const lo = Math.max(0, s.p25 - spread), hi = s.p75 + spread, x = (v) => ((v - lo) / (hi - lo)) * 100;
  const desc = `Middle 50% of disclosed annual pay: ${money(s.p25, cur)} to ${money(s.p75, cur)} ${cur}, median ${money(s.median, cur)}.`;
  return `<div class="range" role="img" aria-label="${esc(desc)}">
      <div class="track"></div>
      <div class="band" style="left:${x(s.p25)}%;width:${Math.max(0.6, x(s.p75) - x(s.p25))}%"></div>
      <div class="median" style="left:${x(s.median)}%"></div>
      <span class="m-label" style="left:${x(s.median)}%">median ${money(s.median, cur)}</span>
      <span class="lo" style="left:${x(s.p25)}%">p25 ${money(s.p25, cur)}</span>
      <span class="hi" style="left:${x(s.p75)}%">p75 ${money(s.p75, cur)}</span>
    </div>
    <p class="range-legend">p25 ${money(s.p25, cur)} · median ${money(s.median, cur)} · p75 ${money(s.p75, cur)}</p>`;
}

function compensation(sal, n, cur) {
  const fromText = sal.n_parsed_from_text ? `, ${sal.n_parsed_from_text} of them read from the description text` : "";
  const body = sal.median != null ? rangeView(sal, cur) : `<p>Too few postings disclose pay to draw a range. At least 3 are needed.</p>`;
  return card("Compensation", "What the market pays", `${body}
    <p class="note">Annual pay in ${esc(cur)}. Based on ${sal.n_with_pay ?? 0} of ${n} postings that disclose pay
    (${pct(sal.n_with_pay ?? 0, n)}${fromText}); estimated salaries are excluded.</p>`, "r-comp");
}

function skills(stats, n) {
  const tech = stats.tech_skills || stats.skills || [], soft = stats.soft_skills || [];
  if (!tech.length && !soft.length) return card("Skills", "What employers ask for", "<p>No skills could be extracted from these postings.</p>");
  const top = tech.slice(0, 10), max = top[0]?.postings || 1;
  const bars = top.length ? `<ul class="bars">${top.map((s) => `<li><span>${esc(s.skill)}</span>
    <span class="bar" aria-hidden="true"><i style="--w:${(s.postings / max).toFixed(3)}"></i></span>
    <span class="bar-num">${s.postings} · ${Math.round(s.share * 100)}%</span></li>`).join("")}</ul>` : "";
  const softList = soft.length ? `<div class="soft"><p class="eyebrow">Soft skills, mentioned less precisely</p>
    <ul>${soft.slice(0, 10).map((s) => `<li>${esc(s.skill)}<span class="num">${Math.round(s.share * 100)}%</span></li>`).join("")}</ul></div>` : "";
  return card("Skills", "What employers ask for", `${bars}${softList}
    <p class="note">Tech skills: postings mentioning each, out of ${n} analysed, counted once per posting with variants merged.</p>`, "r-skills");
}

function demand(stats) {
  const d = stats.demand || {}, count = d.count || 0, levels = Object.entries(stats.seniority || {});
  const employers = (d.top_employers || []).map(([name, c]) => `<li><span class="name">${esc(name)}</span><span class="num">${c}</span></li>`).join("");
  const mix = levels.length ? `<div><dt>Seniority mix</dt><dd class="num">${levels.map(([k, v]) => `${esc(k)} ${v}`).join(" · ")}</dd></div>` : "";
  return card("Demand", "Who is hiring, and how recently", `<div class="cols">
      <div><h4>Top employers</h4>${employers ? `<ol class="ranked">${employers}</ol>` : "<p>No employer names in the data.</p>"}</div>
      <div><h4>Recency</h4><dl class="facts">
        <div><dt>Postings analysed</dt><dd class="num">${count}</dd></div>
        <div><dt>Posted in last 7 days</dt><dd class="num">${d.posted_last_7d ?? 0} · ${pct(d.posted_last_7d ?? 0, count)}</dd></div>
        <div><dt>Posted in last 30 days</dt><dd class="num">${d.posted_last_30d ?? 0} · ${pct(d.posted_last_30d ?? 0, count)}</dd></div>
        ${mix}</dl></div></div>`);
}

function findings(list) {
  const rows = list.map((i) => `<tr><td data-label="Dimension">${esc(i.dimension)}</td><td data-label="Finding">${esc(i.text)}</td>
    <td data-label="Confidence"><span class="conf ${esc(String(i.confidence).toLowerCase())}">${esc(i.confidence)}</span></td>
    <td class="n num" data-label="Postings">${i.postings_count}</td></tr>`).join("");
  return card("Findings", "What the postings say", `<div class="table-wrap"><table>
    <thead><tr><th scope="col">Dimension</th><th scope="col">Finding</th><th scope="col">Confidence</th><th scope="col" class="n">Postings</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="4">No findings.</td></tr>`}</tbody></table></div>
    <p class="note">Confidence comes from the number of postings behind each finding: High ≥30, Medium 10–29, Low &lt;10.</p>`, "r-findings");
}

function recommendations(rec) {
  const band = rec.salary_band || {};
  const bandText = band.min == null && band.max == null ? "Not enough data to recommend a band"
    : `<span class="num">${money(band.min, band.currency)} – ${money(band.max, band.currency)}</span> ${esc(band.currency)} a year`;
  return card("Recommendations", "How to post this role", `<dl class="rec">
    <dt>Advertise as</dt><dd>${esc(rec.job_title)}</dd><dt>Salary band</dt><dd>${bandText}</dd>
    <dt>Lead the JD with</dt><dd>${esc((rec.lead_skills || []).join(", ")) || "—"}</dd></dl>`);
}

function evidence(postings, n, notes, errors) {
  const items = postings.map((p, i) => {
    const url = safeUrl(p.url), title = esc(p.title || "Untitled posting");
    const parts = [url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${title}</a>` : title, esc(p.company), esc(p.location),
      p.salary ? `<span class="num">${esc(p.salary)}</span>` : ""].filter(Boolean);
    return `<li id="posting-${i + 1}">${parts.join(' <span class="sep">—</span> ')}</li>`;
  }).join("");
  const qa = Object.entries(notes.answers || {});
  const list = (xs, cls = "") => `<ul>${xs.map((x) => `<li class="${cls}">${esc(x)}</li>`).join("")}</ul>`;
  return card("Evidence and run notes", "Where this comes from", `
    ${postings.length ? `<details><summary>Sample postings (${postings.length} of ${n})</summary><ol class="postings">${items}</ol></details>` : "<p>No postings were found.</p>"}
    <div class="notes">
      ${qa.length ? `<dl class="qa">${qa.map(([q, a]) => `<dt>${esc(q)}</dt><dd>${esc(a)}</dd>`).join("")}</dl>` : "<p class=\"note\">No clarifying questions were needed.</p>"}
      ${notes.assumptions?.length ? `<p class="eyebrow">Assumptions and steps</p>${list(notes.assumptions)}` : ""}
      ${errors.length ? `<p class="eyebrow">Warnings</p>${list(errors, "warn-text")}` : ""}
    </div>`);
}

function badges(stats, grounding) {
  const out = [];
  if (grounding?.checked != null) {
    const ok = grounding.checked === grounding.grounded;
    out.push(`<span class="chip ${ok ? "ok" : "pause"}">${grounding.grounded}/${grounding.checked} numbers verified</span>`);
  }
  const t = stats.trend;
  const chip = (v, what) => `<span class="chip ${v >= 0 ? "trend-up" : "trend-down"}">${v >= 0 ? "+" : "−"}${Math.abs(v)}% ${what} vs last run</span>`;
  if (t?.postings_delta_pct != null) out.push(chip(t.postings_delta_pct, "postings"));
  if (t?.median_delta_pct != null) out.push(chip(t.median_delta_pct, "median pay"));
  return out.length ? `<div class="badges">${out.join("")}</div>` : "";
}

function telemetryFooter(t, notes) {
  if (!t || !t.total_ms) return "";
  const sources = {};
  (notes || []).filter((n) => /^Sources:/.test(n)).forEach((n) => [...String(n).matchAll(/(\w+) \((\d+)\)/g)].forEach(([, k, v]) => (sources[k] = (sources[k] || 0) + Number(v))));
  const src = Object.entries(sources).map(([k, v]) => `${k} ${v}`).join(", ") || "cache";
  return `<footer class="telemetry" aria-label="Run telemetry">
    <span><b>Duration</b>${(t.total_ms / 1000).toFixed(1)}s</span><span><b>LLM calls</b>${t.llm_calls ?? 0}</span>
    <span><b>Tokens</b>${((t.tokens_in || 0) + (t.tokens_out || 0)).toLocaleString("en-IN")}</span>
    <span><b>Est. cost</b>$${(t.total_cost_usd || 0).toFixed(4)}</span><span><b>Job API calls</b>${t.api_calls ?? 0}</span>
    <span><b>Sources</b>${esc(src)}</span></footer>`;
}

function renderBrief(ev, { archived = null } = {}) {
  const { brief, stats = {}, postings = [], meta = {}, errors = [] } = ev;
  const n = stats.postings_analysed ?? brief.run_notes?.postings_analysed ?? 0;
  const sal = stats.salary || {}, cur = sal.currency || brief.recommendations?.salary_band?.currency || "";
  const range = meta.date_from ? `${fmtDate(meta.date_from)} – ${fmtDate(meta.date_to)}` : "dates unavailable";
  const grounding = ev.grounding || brief.grounding, telemetry = ev.telemetry || brief.telemetry;
  const el = $("#brief");
  el.hidden = false;
  el.innerHTML = `
    <section class="card reveal">
      ${n < 30 ? `<p class="notice">Thin evidence: treat figures as directional</p>` : ""}
      ${archived ? `<p class="notice">Saved run from ${esc(fmtDate(archived))}</p>` : ""}
      <p class="eyebrow">Market brief</p>
      <h2 class="b-title" id="b-title">${esc(meta.role)}, ${esc(meta.location)}</h2>
      <p class="meta">${n} postings analysed · ${range} · ${esc(cur)} · annual</p>
      ${badges(stats, grounding)}
    </section>
    <section class="card reveal r-outlook">
      <div class="outlook"><span class="outlook-label ${OUTLOOK[brief.hiring_outlook] || ""}">${esc(brief.hiring_outlook)}</span>
        <p>${esc(brief.outlook_reason)}</p></div>
      <p class="summary">${esc(brief.summary)}</p>
      <div class="kpis">
        ${kpi(n, "Relevant postings", { to: n })}
        ${kpi(sal.median != null ? money(sal.median, cur) : null, `Median salary, ${cur}`, sal.median != null ? { to: sal.median, format: "money", cur } : null)}
        ${kpi(sal.p25 != null ? `${money(sal.p25, cur)}–${money(sal.p75, cur)}` : null, "Middle 50% range")}
        ${kpi(n ? pct(sal.n_with_pay ?? 0, n) : null, "Postings disclosing pay", n ? { to: Math.round(((sal.n_with_pay ?? 0) / n) * 100), format: "pct" } : null)}
      </div>
    </section>
    ${compensation(sal, n, cur)}
    ${skills(stats, n)}
    ${demand(stats)}
    ${findings(brief.insights || [])}
    ${recommendations(brief.recommendations || {})}
    ${evidence(postings, n, brief.run_notes || {}, errors)}
    <section class="card reveal">
      <div class="actions">
        <button type="button" data-action="json">Download JSON</button>
        <button type="button" data-action="md">Download Markdown</button>
        <button type="button" data-action="copy">Copy summary</button>
        <button type="button" data-action="jd" ${threadId ? "" : "disabled title='Run this again to draft a JD'"}>Draft a job description</button>
        <button type="button" class="primary" data-action="chat" ${threadId ? "" : "disabled title='Run this again to ask questions'"}>Ask the market</button>
      </div>
      ${telemetryFooter(telemetry, brief.run_notes?.assumptions)}
    </section>`;
  choreograph(el);
  setTimeout(() => scrollToEl(el), reduced ? 0 : 700);
}

// Each card rises in as it enters; its data then animates what it means
function choreograph(root) {
  const cards = $$(".reveal", root);
  cards.forEach((c) => onEnter(c, () => {
    c.classList.add("revealed");
    $$("[data-count]", c).forEach((f) => {
      const cur = f.dataset.cur, fmt = f.dataset.format === "money" ? (v) => money(v, cur) : f.dataset.format === "pct" ? (v) => Math.round(v) + "%" : undefined;
      countUp(f, Number(f.dataset.count), fmt);
    });
    if (c.id === "" && $("#b-title", c)) decode($("#b-title", c), 900);
    if (!G || reduced) return;
    const outlook = $(".outlook-label", c);
    if (outlook) G.from(outlook, { scale: 1.25, opacity: 0, duration: 0.6, ease: "back.out(2)", delay: 0.15 });
    const band = $(".range .band", c);
    if (band) {
      G.from(band, { scaleX: 0, duration: 1, ease: "power3.out", delay: 0.2 });
      G.from($(".range .median", c), { y: -30, opacity: 0, duration: 0.5, ease: "bounce.out", delay: 1 });
      G.from($$(".range span", c), { opacity: 0, duration: 0.4, stagger: 0.1, delay: 1.1 });
    }
    const bars = $$(".bar i", c);
    if (bars.length) G.from(bars, { scaleX: 0, duration: 0.8, ease: "power3.out", stagger: 0.07, delay: 0.2 });
    const rows = $$("tbody tr", c);
    if (rows.length > 1) G.from(rows, { opacity: 0, x: -14, duration: 0.45, stagger: 0.08, delay: 0.2 });
    const soft = $$(".soft li", c);
    if (soft.length) G.from(soft, { opacity: 0, y: 8, duration: 0.35, stagger: 0.04, delay: 0.6 });
  }));
}

function onEnter(el, fn) {
  if (reduced || !("IntersectionObserver" in window)) { fn(); return; }
  const io = new IntersectionObserver((entries) => entries.forEach((e) => { if (e.isIntersecting) { io.disconnect(); fn(); } }),
    { rootMargin: "0px 0px -10% 0px" });
  io.observe(el);
}

function download(text, filename, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  Object.assign(document.createElement("a"), { href: url, download: filename }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

$("#brief").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-action]"), action = btn?.dataset.action;
  if (!action || !result) return;
  const name = slug(`${result.meta.role}-${result.meta.location}`) || "brief";
  if (action === "json") download(JSON.stringify({ ...result.brief, telemetry: result.telemetry || result.brief.telemetry }, null, 2), `${name}.json`, "application/json");
  if (action === "md") download(result.markdown, `${name}.md`, "text/markdown");
  if (action === "copy") {
    try { await navigator.clipboard.writeText(result.brief.summary); btn.textContent = "Copied"; } catch { btn.textContent = "Copy failed"; }
    setTimeout(() => (btn.textContent = "Copy summary"), 1600);
  }
  if (action === "chat") openDrawer();
  if (action === "jd") openJD();
});

/* ---------- Chat drawer ---------- */
function openDrawer() {
  $("#drawer").classList.add("open"); $("#drawer-backdrop").classList.add("open");
  $("#drawer").setAttribute("aria-hidden", "false");
  $("main").inert = true;
  lenis?.stop();
  setTimeout(() => $("#question").focus(), 60);
}
function closeDrawer() {
  $("#drawer").classList.remove("open"); $("#drawer-backdrop").classList.remove("open");
  $("#drawer").setAttribute("aria-hidden", "true");
  $("main").inert = false;
  lenis?.start();
  $("[data-action='chat']")?.focus();
}
$("#drawer-close").addEventListener("click", closeDrawer);
$("#drawer-backdrop").addEventListener("click", closeDrawer);
addEventListener("keydown", (e) => { if (e.key === "Escape" && $("#drawer").classList.contains("open")) closeDrawer(); });
$("#suggest").addEventListener("click", (e) => {
  if (e.target.tagName !== "BUTTON") return;
  $("#question").value = e.target.textContent;
  $("#chat-form").requestSubmit();
});

function typeOut(el, text) {
  if (reduced) { el.textContent = text; return Promise.resolve(); }
  el.classList.add("typing");
  return new Promise((done) => {
    let i = 0;
    const step = () => {
      i += Math.max(1, Math.round(text.length / 180));
      el.textContent = text.slice(0, i);
      if (i < text.length) setTimeout(step, 14); else { el.classList.remove("typing"); done(); }
    };
    step();
  });
}

$("#chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#question"), question = input.value.trim().replace(/[<>]/g, "");
  if (!question || !threadId) return;
  input.value = "";
  $("#suggest")?.remove();
  const box = $("#messages");
  box.insertAdjacentHTML("beforeend", `<div class="msg q">${esc(question)}</div>`);
  const msg = document.createElement("div");
  msg.className = "msg a";
  msg.innerHTML = `<p class="loading">Reading the postings</p>`;
  box.appendChild(msg);
  box.scrollTop = box.scrollHeight;
  const button = $("#chat-form button");
  button.disabled = true;
  let typed = Promise.resolve();
  try {
    await streamEvents("/api/chat", { thread_id: threadId, user_id: userId, question }, (ev) => {
      if (ev.type === "answer") {
        msg.innerHTML = "<p></p>";
        const p = $("p", msg);
        p.setAttribute("aria-label", ev.text);
        typed = typeOut(p, ev.text).then(() => { p.removeAttribute("aria-label"); box.scrollTop = box.scrollHeight; });
      } else if (ev.type === "citations" && ev.items.length) {
        typed.then(() => msg.insertAdjacentHTML("beforeend", `<ul class="cites" aria-label="Cited postings">${ev.items.map((c) => {
          const url = safeUrl(c.url), text = `${c.id} · ${c.title || ""}${c.company ? " · " + c.company : ""}`;
          return `<li>${url ? `<a class="cite" href="${esc(url)}" target="_blank" rel="noopener">${esc(text)}</a>` : `<span class="cite">${esc(text)}</span>`}</li>`;
        }).join("")}</ul>`));
      } else if (ev.type === "grounding") {
        typed.then(() => msg.insertAdjacentHTML("beforeend", `<p class="g">${ev.grounded}/${ev.checked} numbers verified against the data</p>`));
      } else if (ev.type === "error") msg.innerHTML = `<p class="warn-text">${esc(ev.message)}</p>`;
    });
  } catch (err) { msg.innerHTML = `<p class="warn-text">${esc(err.message)}</p>`; }
  await typed;
  button.disabled = false;
  box.scrollTop = box.scrollHeight;
});

/* ---------- JD modal ---------- */
let jdMarkdown = "";
function markdownToHtml(md) {
  const out = [];
  let list = false;
  for (const raw of md.split("\n")) {
    const line = esc(raw.trim()).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    if (line.startsWith("- ")) { if (!list) { out.push("<ul>"); list = true; } out.push(`<li>${line.slice(2)}</li>`); continue; }
    if (list) { out.push("</ul>"); list = false; }
    if (line.startsWith("## ")) out.push(`<h4>${line.slice(3)}</h4>`);
    else if (line.startsWith("# ")) out.push(`<h3>${line.slice(2)}</h3>`);
    else if (line) out.push(`<p>${line}</p>`);
  }
  if (list) out.push("</ul>");
  return out.join("");
}
async function openJD() {
  const modal = $("#jd-modal"), body = $("#jd-body");
  body.innerHTML = `<p class="loading">Drafting the job description from the brief</p>`;
  modal.showModal();
  try {
    const res = await fetch("/api/jd", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ thread_id: threadId, user_id: userId }) });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `The server returned ${res.status}.`);
    jdMarkdown = data.markdown;
    const g = data.grounding || {};
    body.innerHTML = markdownToHtml(jdMarkdown) + `<p class="note">${g.grounded ?? 0}/${g.checked ?? 0} numbers verified against the stats` +
      (g.removed ? `; ${g.removed} unsupported line(s) removed` : "") + ". Skills and pay come from the computed stats.</p>";
    if (G && !reduced) G.from(body.children, { opacity: 0, y: 10, duration: 0.4, stagger: 0.03 });
  } catch (err) { body.innerHTML = `<p class="warn-text">${esc(err.message)}</p>`; }
}
$("#jd-close").addEventListener("click", () => $("#jd-modal").close());
$("#jd-copy").addEventListener("click", async (e) => {
  try { await navigator.clipboard.writeText(jdMarkdown); e.target.textContent = "Copied"; } catch { e.target.textContent = "Copy failed"; }
  setTimeout(() => (e.target.textContent = "Copy"), 1500);
});
$("#jd-download").addEventListener("click", () => jdMarkdown && download(jdMarkdown, `${slug(result?.meta?.role || "job")}-jd.md`, "text/markdown"));

/* ---------- History ---------- */
// The last 8 full briefs stay in this browser; /api/history adds summaries of runs from anywhere
const RUN_STORE = "tms-runs";
const CITY_ALIASES = { bengaluru: "bangalore", gurugram: "gurgaon", bombay: "mumbai", "new delhi": "delhi" };
const normRole = (s) => String(s || "").toLowerCase().replace(/[^\w\s+#]/g, " ").split(/\s+/).filter(Boolean).join(" ");
const normCity = (s) => { const c = String(s || "").split(",")[0].toLowerCase().replace(/[^\w\s]/g, " ").split(/\s+/).filter(Boolean).join(" "); return CITY_ALIASES[c] || c; };
const storedRuns = () => { try { return JSON.parse(localStorage.getItem(RUN_STORE)) || []; } catch { return []; } };

function remember(ev) {
  const entry = { key: `${normRole(ev.meta?.role)}|${normCity(ev.meta?.location)}`, saved_at: new Date().toISOString(), thread_id: threadId, ev };
  let runs = [entry, ...storedRuns().filter((r) => r.key !== entry.key)].slice(0, 8);
  while (runs.length) {
    try { localStorage.setItem(RUN_STORE, JSON.stringify(runs)); break; } catch { runs = runs.slice(0, -1); }
  }
  loadHistory();
}

async function loadHistory() {
  let server = [];
  try { server = (await (await fetch("/api/history?limit=12")).json()).runs || []; } catch { server = []; }
  const local = storedRuns();
  const cards = local.map((r) => ({ role: r.ev.meta.role, location: r.ev.meta.location, outlook: r.ev.brief.hiring_outlook,
    postings: r.ev.stats?.postings_analysed, at: r.saved_at, local: r }));
  for (const row of server) {
    if (local.some((r) => r.key === `${row.role_norm}|${row.location_norm}`)) continue;
    cards.push({ role: row.role_norm, location: row.location_norm, outlook: row.outlook, postings: row.postings, at: row.created_at, row });
  }
  cards.sort((a, b) => String(b.at).localeCompare(String(a.at)));
  const shown = cards.slice(0, 12);
  $("#history").hidden = !shown.length;
  $("#history-link").hidden = !shown.length;
  globe.history(shown, OUTLOOK_HEX);
  $("#history-cards").innerHTML = shown.map((c, i) => `<button type="button" class="run-card" data-i="${i}"
      style="--c:${OUTLOOK_HEX[c.outlook] || COLORS.cyan}" aria-label="${esc(`${c.role}, ${c.location}: ${c.outlook || "no outlook"}, ${c.postings ?? 0} postings, ${fmtDate(c.at)}`)}">
      <span class="top"><i aria-hidden="true"></i>${esc(c.outlook || "—")}</span>
      <strong>${esc(c.role)}</strong><span>${esc(c.location)} · ${c.postings ?? 0} postings</span><span>${esc(fmtDate(c.at))}</span></button>`).join("");
  $("#history-cards").onclick = (e) => {
    const c = shown[e.target.closest(".run-card")?.dataset.i];
    if (!c) return;
    if (c.local) {
      result = c.local.ev; threadId = c.local.thread_id;
      globe.focus(c.location);
      globe.results(result, OUTLOOK_HEX[c.outlook] || COLORS.cyan, c.postings ?? 0);
      renderBrief(result, { archived: c.local.saved_at });
    } else renderArchived(c.row);
  };
}

function renderArchived(row) {
  // The server keeps a summary of each run, not the whole brief
  result = null; threadId = null;
  globe.focus(row.location_norm);
  const el = $("#brief"), cur = row.currency || "";
  el.hidden = false;
  el.innerHTML = `<section class="card reveal"><p class="notice">Summary of a run from ${esc(fmtDate(row.created_at))}</p>
      <h2 class="b-title">${esc(row.role_norm)}, ${esc(row.location_norm)}</h2>
      <p class="meta">${row.postings} postings · ${esc(cur)} · annual</p></section>
    <section class="card reveal r-outlook"><div class="outlook"><span class="outlook-label ${OUTLOOK[row.outlook] || ""}">${esc(row.outlook || "—")}</span></div>
      <div class="kpis">${kpi(row.postings, "Relevant postings", { to: row.postings })}
      ${kpi(row.median_salary != null ? money(row.median_salary, cur) : null, `Median salary, ${cur}`)}
      ${kpi(row.disclosed_share != null ? Math.round(row.disclosed_share * 100) + "%" : null, "Postings disclosing pay")}</div></section>
    ${row.top_skills?.length ? card("Skills", "Top tech skills", `<ul class="bars">${row.top_skills.map((s) => `<li><span>${esc(s.skill)}</span>
      <span class="bar" aria-hidden="true"><i style="--w:${s.share}"></i></span><span class="bar-num">${Math.round(s.share * 100)}%</span></li>`).join("")}</ul>`) : ""}
    <section class="card reveal"><div class="actions"><button type="button" id="rerun">Run this again for the full brief</button></div>
      ${telemetryFooter(row.telemetry, [])}</section>`;
  $("#rerun").addEventListener("click", () => {
    $("#role").value = row.role_norm; $("#location").value = row.location_norm;
    scrollToEl($("#top")); $("#role").focus({ preventScroll: true });
  });
  choreograph(el);
  scrollToEl(el);
}

/* ---------- Scrolling and start ---------- */
let lenis = null;
function setupScroll() {
  if (window.Lenis && !reduced) {
    lenis = new window.Lenis({ lerp: 0.11 });
    if (G && window.ScrollTrigger) {
      lenis.on("scroll", window.ScrollTrigger.update);
      G.ticker.add((t) => lenis.raf(t * 1000));
      G.ticker.lagSmoothing(0);
    } else {
      const raf = (t) => { lenis.raf(t); requestAnimationFrame(raf); };
      requestAnimationFrame(raf);
    }
  }
  // The globe steps back as you read the brief
  if (G && window.ScrollTrigger && !reduced) {
    G.to("#space", { opacity: 0.3, ease: "none", scrollTrigger: { trigger: "#brief", start: "top 85%", end: "top 15%", scrub: true } });
  }
  document.addEventListener("click", (e) => {
    const a = e.target.closest('a[href^="#"]');
    if (!a) return;
    e.preventDefault();
    scrollToEl($(a.getAttribute("href")) || document.body);
  });
}
function scrollToEl(el) {
  if (!el) return;
  if (lenis) lenis.scrollTo(el, { offset: -20, duration: 1.2 });
  else el.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
}

addEventListener("beforeprint", () => {
  $$("details").forEach((d) => (d.open = true));
  $$(".reveal").forEach((c) => c.classList.add("revealed"));
});

stars();
setupScroll();
intro();
loadHistory();
