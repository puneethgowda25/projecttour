// ProjectTour page logic. No framework: fetch + DOM.
// Safety rule: text from the server is set with textContent. The ONLY innerHTML is markdown the
// server already rendered with raw HTML disabled (see app/web/main.py), marked "server-rendered".
"use strict";

const $ = (id) => document.getElementById(id);
const state = { project: null, sessionId: null, busy: false, saved: false };

async function api(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && path !== "/api/me") showSignIn("Your sign-in expired. Please sign in again.");
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
    throw Object.assign(new Error(detail || `HTTP ${res.status}`), { status: res.status });
  }
  return data;
}

let statusTimer;
function setStatus(text, kind = "") {
  $("status").textContent = text;
  $("status").className = `status ${kind}`;
  clearTimeout(statusTimer);
  if (kind === "ok") statusTimer = setTimeout(() => setStatus(""), 4000);   // success fades away
}

function setBusy(busy) {
  state.busy = busy;
  for (const id of ["collect", "regenerate", "ask", "new-chat"]) $(id).disabled = busy;
}

function el(tag, attrs = {}, text) {
  const node = document.createElement(tag);
  Object.assign(node, attrs);
  if (text !== undefined) node.textContent = text;
  return node;
}

// Our own static SVG from <template id="tpl-route"> (never built from server data).
const routeArt = () => document.importNode($("tpl-route").content, true);

// The 3-step journey card shown in the tour panel until a tour exists.
function journey(current, title, text, actionLabel, onAction) {
  const list = el("ol", { className: "journey" });
  ["Collect", "Generate tour", "Ask questions"].forEach((name, i) => {
    const step = i + 1;
    const li = el("li", { className: step < current ? "done" : step === current ? "current" : "" });
    li.append(el("span", { className: "journey-dot" }, step < current ? "✓" : String(step)), el("span", {}, name));
    list.append(li);
  });
  const hero = el("div", { className: "hero" });
  hero.append(routeArt(), el("h3", {}, title), el("p", {}, text), list);
  if (actionLabel) {
    const button = el("button", { type: "button", className: "hero-action" }, actionLabel);
    button.addEventListener("click", onAction);
    hero.append(button);
  }
  $("tour").replaceChildren(hero);
}

function writingPlaceholder(message) {
  const box = el("div", { className: "skeleton", ariaBusy: "true" });
  box.append(routeArt(), el("p", { className: "skeleton-text" }, message));
  for (let i = 0; i < 7; i++) box.append(el("div", { className: `sk-line w${i % 3}` }));
  $("tour").replaceChildren(box);
}

// ---- project + stats ---------------------------------------------------------------------
function renderStats(o) {
  const stats = $("stats");
  stats.replaceChildren();
  state.saved = true;            // stats exist only when there is a saved copy
  updateButton();
  const when = new Date(o.collected_at).toLocaleString();
  const items = [
    [`${o.coverage.resources_total}`, "resources"],
    [`${o.coverage.shown_individually}`, "shown in tour"],
    [`${o.looks_unused}`, "look unused"],
    [when, "collected"],
  ];
  for (const [value, label] of items) {
    const box = el("div", { className: "stat" });
    box.append(el("span", { className: "stat-value" }, value), el("span", { className: "stat-label" }, label));
    stats.append(box);
  }
  // Project at a glance: main resources by purpose, as one bar + clickable legend.
  const groups = Object.entries(o.groups || {}).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1]);
  if (groups.length) {
    const bar = el("div", { className: "glance-bar" });
    const legend = el("div", { className: "glance-legend" });
    groups.forEach(([name, count], i) => {
      const seg = el("span", { className: `seg c${i % 8}`, title: `${name}: ${count}` });
      seg.style.flexGrow = String(count);   // set via CSSOM: allowed by our CSP (no inline style attribute)
      bar.append(seg);
      const chip = el("button", { type: "button", className: "legend-chip", title: `Ask about ${name}` });
      chip.append(el("span", { className: `dot c${i % 8}` }), el("span", {}, name), el("span", { className: "legend-count" }, String(count)));
      chip.addEventListener("click", () => askQuestion(`What is in the "${name}" group, and what is each resource for?`));
      legend.append(chip);
    });
    const glance = el("div", { className: "glance" });
    glance.append(el("div", { className: "glance-title" }, "Project at a glance · main resources by purpose (click to ask)"), bar, legend);
    stats.append(glance);
  }
  if (o.coverage.collector_warnings.length) {
    stats.append(el("p", { className: "warning" }, `Collector warnings: ${o.coverage.collector_warnings.join(" · ")}`));
  }
}

async function loadProject(project) {
  state.project = project;
  newChat();
  $("tour").replaceChildren(el("p", { className: "empty" }, "Loading…"));
  $("tour-meta").textContent = "";
  $("regenerate").hidden = true;
  state.saved = false;           // until we know there is a saved copy
  updateButton();
  try {
    const overview = await api("GET", `/api/projects/${encodeURIComponent(project)}`);
    if (state.project !== project) return;    // another project was chosen meanwhile
    renderStats(overview);
    if (overview.has_tour) await loadTour(false, true);
    else showGenerateButton();
    setStatus("");
  } catch (err) {
    if (state.project !== project) return;
    $("stats").replaceChildren();
    if (err.status === 404) {
      journey(1, `Let's tour ${project}`,
        "First, ProjectTour reads the project's resources and access settings from Google Cloud. Read-only, about 20 seconds.",
        `Collect ${project}`, collect);
      setStatus("");
    } else {
      $("tour").replaceChildren();
      setStatus(err.message, "error");
    }
  }
}

function showGenerateButton() {
  journey(2, "Snapshot ready",
    "Gemini will now write a guided tour: what the project runs, how the pieces connect, who has access and what looks unused. About 30 seconds.",
    "Generate tour", () => loadTour(false));
}

async function collect() {
  const project = state.project;
  if (!project) return;
  setBusy(true);
  setStatus(`Collecting ${project} from Google Cloud (read-only)… about 20 seconds`, "busy");
  try {
    const overview = await api("POST", `/api/projects/${encodeURIComponent(project)}/collect`);
    state.project = project;
    newChat();
    renderStats(overview);
    showGenerateButton();
    setStatus("Collected. Generate the tour when you're ready.", "ok");
  } catch (err) {
    setStatus(err.message, "error");
  } finally {
    setBusy(false);
  }
}

// ---- project dropdown ----------------------------------------------------------------------
// Our own list, not <datalist>: browsers don't reliably open that one on click.
const picker = { all: [], shown: [], active: -1 };

async function loadProjectList() {
  try {
    const r = await api("GET", "/api/projects");
    picker.all = r.projects;
    if (r.warning) setStatus(r.warning, "error");
    if (document.activeElement === $("project")) openList("");   // clicked before the list arrived
  } catch (err) {
    if (err.status !== 401) setStatus(err.message, "error");
  }
}

function openList(filter) {
  picker.shown = picker.all.filter((id) => id.includes(filter.trim().toLowerCase()));
  picker.active = -1;
  $("project-list").replaceChildren(...picker.shown.map((id, i) => {
    const option = el("li", { id: `project-option-${i}`, role: "option" }, id);
    option.addEventListener("mousedown", (e) => e.preventDefault());   // keep focus in the box
    option.addEventListener("click", () => pickProject(id));
    return option;
  }));
  const open = picker.shown.length > 0;
  $("project-list").hidden = !open;
  $("project").setAttribute("aria-expanded", String(open));
  $("project").removeAttribute("aria-activedescendant");
}

function closeList() {
  $("project-list").hidden = true;
  $("project").setAttribute("aria-expanded", "false");
  $("project").removeAttribute("aria-activedescendant");
  picker.active = -1;
}

function pickProject(id) {
  $("project").value = id;
  closeList();
  if (!state.busy) loadProject(id);
}

function moveActive(step) {
  const count = picker.shown.length;
  if (!count) return;
  picker.active = picker.active < 0 ? (step > 0 ? 0 : count - 1) : (picker.active + step + count) % count;
  [...$("project-list").children].forEach((li, i) => li.setAttribute("aria-selected", String(i === picker.active)));
  $("project").setAttribute("aria-activedescendant", `project-option-${picker.active}`);
  $("project-list").children[picker.active].scrollIntoView({ block: "nearest" });
}

// The one button next to the box. Its label says what it will do:
// Open (another project is typed), Collect (no saved copy yet), Refresh (read it again).
function buttonMode() {
  const typed = $("project").value.trim();
  if (typed && typed !== state.project) return "Open";
  return state.saved ? "Refresh" : "Collect";
}

function updateButton() {
  const button = $("collect");
  button.hidden = !state.project && !$("project").value.trim();
  button.textContent = buttonMode();
  button.title = { Open: "Open the project in the box", Collect: "Read this project from Google Cloud (read-only)",
    Refresh: "Read this project again from Google Cloud (read-only)" }[button.textContent];
}

function onButtonClick() {
  if (buttonMode() !== "Open") collect();
  else if ($("project").reportValidity()) loadProject($("project").value.trim());
}

function setUpProjectBox() {
  const box = $("project");
  // Opening shows every project; typing narrows the list.
  box.addEventListener("focus", () => { box.select(); openList(""); });
  box.addEventListener("click", () => { if ($("project-list").hidden) openList(""); });
  box.addEventListener("input", () => { openList(box.value); updateButton(); });
  box.addEventListener("blur", () => {
    closeList();
    if (!box.value.trim()) box.value = state.project || "";
    updateButton();
  });
  box.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if ($("project-list").hidden) openList("");
      moveActive(e.key === "ArrowDown" ? 1 : -1);
    } else if (e.key === "Enter" && picker.active >= 0) {
      e.preventDefault();               // pick the highlighted one instead of submitting the text
      pickProject(picker.shown[picker.active]);
    } else if (e.key === "Enter" || e.key === "Escape") {
      closeList();
    }
  });
}

// ---- tour --------------------------------------------------------------------------------
// saved = a tour already exists on the server, so nothing is being written.
async function loadTour(refresh, saved = false) {
  setBusy(true);
  setStatus(saved ? "Loading your saved tour…" : "Writing the tour with Gemini… about 30 seconds", "busy");
  try {
    writingPlaceholder(saved ? "Loading your saved tour…" : "Gemini is writing your tour…");
    const t = await api("POST", `/api/projects/${encodeURIComponent(state.project)}/tour`, { refresh });
    $("tour").innerHTML = t.html;  // server-rendered markdown, raw HTML disabled
    makeNamesClickable($("tour"));
    const check = t.check || {};
    const run = t.run || {};
    $("tour-meta").replaceChildren(
      el("span", { className: `badge ${check.passed ? "pass" : "fail"}`,
        title: `${(check.grounded || []).length} names checked against the data; ${(check.ungrounded || []).length} not found` },
        check.passed ? "check passed" : "check failed"),
      el("span", {}, ` ${run.model || ""} · ${run.prompt_version || ""}`),
    );
    $("regenerate").hidden = false;
    setStatus("");
  } catch (err) {
    if (err.status !== 401) showGenerateButton();     // let the user retry
    setStatus(err.message, "error");
  } finally {
    setBusy(false);
  }
}

// Names in the tour are `code`: clicking one starts a question about it.
function makeNamesClickable(root) {
  for (const code of root.querySelectorAll("code")) {
    code.classList.add("name");
    code.tabIndex = 0;
    code.setAttribute("role", "button");   // announced as a button by screen readers
    code.title = "Ask about this";
    const ask = () => {
      $("question").value = `Tell me about \`${code.textContent}\``;
      $("question").focus();
    };
    code.addEventListener("click", ask);
    // A real button reacts to Enter and Space; this one must too.
    code.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      e.preventDefault();   // Space would otherwise scroll the page
      ask();
    });
  }
}

// ---- chat --------------------------------------------------------------------------------
const SUGGESTIONS = [
  "What does this project run?",
  "What is exposed to the internet?",
  "Who has the most access?",
  "What looks unused, and why?",
];

function newChat() {
  state.sessionId = null;
  const intro = el("div", { className: "empty chat-intro" });
  intro.append(el("p", { className: "chat-intro-title" }, "Ask anything about this project"),
    el("p", {}, "The agent looks things up with read-only tools; each answer shows its lookups."));
  const chips = el("div", { className: "suggestions" });
  for (const q of SUGGESTIONS) {
    const chip = el("button", { type: "button", className: "suggestion" }, q);
    chip.addEventListener("click", () => askQuestion(q));
    chips.append(chip);
  }
  intro.append(chips);
  $("messages").replaceChildren(intro);
}

function askQuestion(question) {
  if (state.busy) { setStatus("Still working. Try again when this finishes.", "ok"); return; }
  $("question").value = question;
  ask({ preventDefault() {} });
}

function addMessage(role, text) {
  const msg = el("div", { className: `msg ${role}` });
  if (text !== undefined) msg.append(el("p", {}, text));
  $("messages").querySelector(".empty")?.remove();
  $("messages").append(msg);
  msg.scrollIntoView({ block: "end" });
  return msg;
}

function renderSteps(r) {
  const details = el("details", { className: "steps" });
  const n = r.steps.length;
  details.append(el("summary", {},
    `${n} lookup${n === 1 ? "" : "s"} · ${r.seconds}s · ${r.input_tokens.toLocaleString()} tokens in`
    + (r.hit_step_limit ? " · stopped at step limit" : "")));
  const list = el("ol");
  for (const s of r.steps) {
    const args = Object.entries(s.args).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(", ");
    list.append(el("li", { className: s.error ? "step-error" : "" },
      `${s.tool}(${args}) → ${s.result_chars} chars${s.error ? ` · error: ${s.error}` : ""}`));
  }
  details.append(list);
  return details;
}

async function ask(event) {
  event.preventDefault();
  const question = $("question").value.trim();
  if (!question || state.busy) return;
  if (!state.project) { setStatus("Load a project first.", "error"); return; }
  addMessage("user", question);
  $("question").value = "";
  const pending = addMessage("agent", "Looking things up…");
  pending.classList.add("pending");
  setBusy(true);
  try {
    const r = await api("POST", `/api/projects/${encodeURIComponent(state.project)}/chat`,
      { message: question, session_id: state.sessionId });
    state.sessionId = r.session_id;
    const body = el("div", { className: "markdown" });
    body.innerHTML = r.html;  // server-rendered markdown, raw HTML disabled
    makeNamesClickable(body);
    pending.classList.remove("pending");
    pending.replaceChildren(body, renderSteps(r));
  } catch (err) {
    pending.classList.remove("pending");
    pending.classList.add("error");
    pending.replaceChildren(el("p", {}, err.message));
  } finally {
    setBusy(false);
    $("question").focus();
  }
}

// ---- sign-in -----------------------------------------------------------------------------
function showSignIn(message = "", kind = "error") {
  for (const id of ["app", "project-form", "user", "signout"]) $(id).hidden = true;
  $("signin").hidden = false;
  setStatus("");
  $("login-error").textContent = message;      // textContent: the message comes from the URL
  $("login-error").className = `login-message ${kind}`;
}

function showApp(me) {
  $("signin").hidden = true;
  for (const id of ["app", "project-form", "user", "signout"]) $(id).hidden = false;
  $("user").replaceChildren(
    el("span", { className: "avatar", title: me.email }, (me.name || me.email).trim().charAt(0)),
    el("span", { className: "user-email" }, me.email));
}

async function signOut() {
  await api("POST", "/auth/logout").catch(() => {});
  state.project = null;
  showSignIn("You are signed out.", "info");
}

// ---- wire up -----------------------------------------------------------------------------
document.addEventListener("DOMContentLoaded", async () => {
  $("project-form").addEventListener("submit", (e) => {   // Enter in the box
    e.preventDefault();
    if ($("project").reportValidity()) loadProject($("project").value.trim());
  });
  setUpProjectBox();
  $("collect").addEventListener("click", onButtonClick);
  $("regenerate").addEventListener("click", () => loadTour(true));
  $("new-chat").addEventListener("click", newChat);
  $("chat-form").addEventListener("submit", ask);
  $("question").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) ask(e);
  });
  $("signout").addEventListener("click", signOut);
  newChat();
  const loginError = new URLSearchParams(location.search).get("login_error");
  if (loginError) history.replaceState(null, "", "/");   // clean the address bar
  let me;
  try {
    me = await api("GET", "/api/me");
  } catch (err) {
    if (err.status === 401) showSignIn(loginError || "");
    else setStatus(`Server not reachable: ${err.message}`, "error");
    return;
  }
  showApp(me);
  loadProjectList();   // not awaited: the page shouldn't wait for the list
  if (me.default_project) {
    $("project").value = me.default_project;
    loadProject(me.default_project);
  } else {
    journey(1, "Welcome to ProjectTour", "Pick a project at the top, or type its ID and press Enter.");
  }
});
