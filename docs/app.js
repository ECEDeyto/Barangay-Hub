"use strict";
// Barangay Request Hub - web client. All text from the API is inserted with
// textContent (never as HTML), and the token lives only in sessionStorage.
const API = (window.APP_CONFIG && window.APP_CONFIG.API_BASE || "").replace(/\/$/, "");
const $ = (id) => document.getElementById(id);
const STATUS_LABEL = { submitted: "Submitted", in_review: "In review", in_progress: "In progress", resolved: "Resolved", rejected: "Rejected" };
const state = { token: null, user: null, meta: null, selected: null, timer: null };

function store(key, value) {
  try { if (value === undefined) return sessionStorage.getItem(key); if (value === null) sessionStorage.removeItem(key); else sessionStorage.setItem(key, value); }
  catch (e) { return state["_" + key] = value === undefined ? state["_" + key] : value; }
}
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) { if (k === "class") el.className = v; else if (k.startsWith("on")) el.addEventListener(k.slice(2), v); else el.setAttribute(k, v); }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined) el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return el;
}
const when = (iso) => { const d = new Date(iso); return isNaN(d) ? "" : d.toLocaleString("en-PH", { dateStyle: "medium", timeStyle: "short" }); };

let msgTimer = null;
function say(text, kind) {
  const m = $("msg");
  m.textContent = text; m.className = "notice" + (kind === "err" ? " err" : ""); m.hidden = !text;
  clearTimeout(msgTimer);
  if (text && kind !== "err") msgTimer = setTimeout(() => (m.hidden = true), 5000);
}

async function api(path, { method = "GET", body, auth = true } = {}) {
  const ctl = new AbortController();
  const abort = setTimeout(() => ctl.abort(), 75000);
  const wake = setTimeout(() => ($("waking").hidden = false), 4000);
  try {
    const res = await fetch(API + path, {
      method, signal: ctl.signal,
      headers: Object.assign({}, body ? { "Content-Type": "application/json" } : {}, auth && state.token ? { Authorization: "Bearer " + state.token } : {}),
      body: body ? JSON.stringify(body) : undefined });
    let data = {};
    try { data = await res.json(); } catch (e) { /* non-JSON answer */ }
    if (res.status === 401 && auth) { logout(); throw new Error("Please log in again."); }
    if (!res.ok) throw new Error(data.error || "Something went wrong (" + res.status + ").");
    return data;
  } catch (e) {
    if (e.name === "AbortError") throw new Error("The server took too long to answer. Try again.");
    if (e instanceof TypeError) throw new Error("Cannot reach the server. Check your internet connection.");
    throw e;
  } finally { clearTimeout(abort); clearTimeout(wake); $("waking").hidden = true; }
}

// ---------- session ----------
function setSession(token, user) {
  state.token = token; state.user = user;
  store("brh_token", token); store("brh_user", JSON.stringify(user));
}
function logout() {
  state.token = state.user = null; store("brh_token", null); store("brh_user", null);
  closeDetail(); setTab(true); render();
}
function render() {
  const loggedIn = !!state.user;
  $("view-auth").hidden = loggedIn; $("view-app").hidden = !loggedIn; $("who").hidden = !loggedIn;
  if (!loggedIn) return;
  $("who-name").textContent = state.user.full_name + " (" + state.user.role + ")";
  const staff = state.user.role === "staff";
  $("citizen-box").hidden = staff; $("staff-box").hidden = !staff;
  $("list-title").textContent = staff ? "All requests" : "My requests";
  loadAll();
}

// ---------- data ----------
async function loadMeta() {
  if (state.meta) return;
  state.meta = await api("/api/categories", { auth: false });
  const cat = $("n-cat"); cat.replaceChildren(...state.meta.categories.map((c) => h("option", { value: c }, c)));
  const fs = $("f-status");
  fs.replaceChildren(h("option", { value: "" }, "All statuses"), ...state.meta.statuses.map((s) => h("option", { value: s }, STATUS_LABEL[s])));
}
async function loadAll() {
  try {
    await loadMeta();
    await Promise.all([loadList(), loadWeather(), state.user.role === "staff" ? loadStats() : null]);
  } catch (e) { say(e.message, "err"); }
}
async function loadWeather() {
  const box = $("weather");
  try {
    const w = (await api("/api/weather")).weather;
    if (!w) { box.hidden = true; return; }
    box.replaceChildren(
      h("div", { class: "temp" }, Math.round(w.temperature_c) + "°C"),
      h("div", {}, h("strong", {}, w.summary), h("br"), h("small", {}, "Sto. Tomas now · wind " + Math.round(w.wind_kmh) + " km/h · rain " + w.precipitation_mm + " mm · via " + w.source)));
    box.hidden = false;
  } catch (e) { box.hidden = true; }
}
async function loadStats() {
  const d = await api("/api/stats");
  $("stats").replaceChildren(h("div", { class: "stat" }, h("b", {}, d.total), "Total"),
    ...Object.entries(d.counts).map(([s, n]) => h("div", { class: "stat" }, h("b", {}, n), STATUS_LABEL[s])));
}
async function loadList() {
  const p = new URLSearchParams({ limit: "50" });
  if ($("f-status").value) p.set("status", $("f-status").value);
  if ($("f-q").value.trim()) p.set("q", $("f-q").value.trim());
  const rows = (await api("/api/requests?" + p)).requests;
  const staff = state.user.role === "staff";
  $("list").replaceChildren(...(rows.length ? rows.map((r) =>
    h("button", { class: "item", type: "button", onclick: () => openDetail(r.id) },
      h("div", { class: "row" }, h("span", { class: "t" }, r.title), h("span", { class: "badge s-" + r.status }, STATUS_LABEL[r.status])),
      h("div", { class: "m" }, "#" + r.id + " · " + r.category + (staff ? " · " + r.citizen_name : "") + " · " + when(r.created_at))))
    : [h("div", { class: "empty" }, "No requests to show.")]));
}

// ---------- detail ----------
async function openDetail(id) {
  try {
    const r = (await api("/api/requests/" + id)).request;
    state.selected = id;
    const staff = state.user.role === "staff";
    const body = $("detail-body");
    const w = r.weather;
    body.replaceChildren(...[
      h("span", { class: "badge s-" + r.status }, STATUS_LABEL[r.status]),
      h("h2", {}, r.title),
      h("div", { class: "kv" }, "#" + r.id + " · " + r.category),
      staff ? h("div", { class: "kv" }, "From: " + r.citizen_name) : null,
      h("div", { class: "kv" }, "Where: " + r.location_text),
      h("div", { class: "kv" }, "Filed: " + when(r.created_at)),
      w ? h("div", { class: "kv" }, "Weather when filed: " + w.summary + ", " + Math.round(w.temperature_c) + "°C") : null,
      h("p", { class: "desc" }, r.description),
      h("h3", {}, "Tracking"),
      h("ul", { class: "timeline" },
        h("li", {}, h("strong", {}, "Submitted"), h("small", {}, when(r.created_at))),
        r.history.map((x) => h("li", {}, h("strong", {}, STATUS_LABEL[x.new_status]),
          h("small", {}, when(x.created_at) + " · " + x.staff_name), x.note ? h("div", {}, x.note) : null))),
      staff ? statusForm(r) : null].filter(Boolean));
    $("detail").hidden = false; $("detail").scrollTop = 0;
  } catch (e) { say(e.message, "err"); }
}
function statusForm(r) {
  if (r.status === "resolved" || r.status === "rejected") return h("p", { class: "kv" }, "This request is closed.");
  const sel = h("select", { id: "u-status" }, ...state.meta.statuses.filter((s) => s !== r.status).map((s) => h("option", { value: s }, STATUS_LABEL[s])));
  const note = h("textarea", { id: "u-note", rows: "3", maxlength: "500" });
  const btn = h("button", { class: "primary", type: "submit" }, "Save update");
  const form = h("form", { class: "card" }, h("h3", {}, "Update status"),
    h("label", {}, "New status", sel), h("label", {}, "Note for the citizen (optional)", note), btn);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault(); btn.disabled = true;
    try {
      await api("/api/requests/" + r.id + "/status", { method: "PATCH", body: { status: sel.value, note: note.value.trim() } });
      say("Status updated."); await Promise.all([openDetail(r.id), loadList(), loadStats()]);
    } catch (e) { say(e.message, "err"); btn.disabled = false; }
  });
  return form;
}
function closeDetail() { $("detail").hidden = true; state.selected = null; }

// ---------- events ----------
function setTab(login) {
  $("tab-login").classList.toggle("on", login); $("tab-register").classList.toggle("on", !login);
  $("form-login").hidden = !login; $("form-register").hidden = login; say("");
}
$("tab-login").addEventListener("click", () => setTab(true));
$("tab-register").addEventListener("click", () => setTab(false));
$("r-staff").addEventListener("change", (e) => ($("r-code-wrap").hidden = !e.target.checked));
$("logout").addEventListener("click", logout);
$("close").addEventListener("click", closeDetail);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDetail(); });

async function submitAuth(ev, path, payload) {
  ev.preventDefault();
  const btn = ev.target.querySelector("button[type=submit]"); btn.disabled = true;
  try { const d = await api(path, { method: "POST", body: payload, auth: false }); setSession(d.token, d.user); say(""); render(); }
  catch (e) { say(e.message, "err"); }
  finally { btn.disabled = false; }
}
$("form-login").addEventListener("submit", (ev) => submitAuth(ev, "/api/auth/login", { email: $("l-email").value, password: $("l-pass").value }));
$("form-register").addEventListener("submit", (ev) => submitAuth(ev, "/api/auth/register", {
  email: $("r-email").value, full_name: $("r-name").value, password: $("r-pass").value,
  staff_code: $("r-staff").checked ? $("r-code").value : "" }));

$("form-new").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const btn = ev.target.querySelector("button[type=submit]"); btn.disabled = true;
  try {
    await api("/api/requests", { method: "POST", body: { category: $("n-cat").value, title: $("n-title").value, description: $("n-desc").value, location_text: $("n-loc").value } });
    ev.target.reset(); $("new-wrap").open = false; say("Request sent. You can follow its progress below."); await loadList();
  } catch (e) { say(e.message, "err"); } finally { btn.disabled = false; }
});
for (const id of ["f-status"]) $(id).addEventListener("change", () => loadList().catch((e) => say(e.message, "err")));
$("f-q").addEventListener("input", () => { clearTimeout(state.timer); state.timer = setTimeout(() => loadList().catch((e) => say(e.message, "err")), 300); });

// ---------- start ----------
try {
  const t = store("brh_token"), u = store("brh_user");
  if (t && u) { state.token = t; state.user = JSON.parse(u); }
} catch (e) { /* ignore a damaged session */ }
render();
