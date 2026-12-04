// SOS alerts (admin only): live list, sound on new alert, mark seen / resolved / false alarm.

const $ = (id) => document.getElementById(id);
const esc = (v) => UI.esc(v);
const TYPE_NAMES = { accident: "🚑 Accident", breakdown: "🔧 Breakdown", danger: "⚠ Dangerous road", other: "🆘 Other" };
const STATUS_NAMES = { open: "NEW", acknowledged: "Seen", resolved: "Resolved", false_alarm: "False alarm" };
const BASE_TITLE = document.title;
let knownOpen = null;      // ids of open alerts we've already announced
let timer = null;
let flashTimer = null;
let audioCtx = null;
let typing = false;        // don't redraw the list while the admin types a note

function goToLogin() { window.location.href = "admin-login.html"; }

async function api(path, options = {}) {
  const resp = await fetch(`${API_BASE_URL}${path}`, { credentials: "include", headers: { "Content-Type": "application/json" }, ...options });
  if (resp.status === 401) { goToLogin(); throw new Error("Not logged in"); }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.error || `Request failed (${resp.status})`);
  return data;
}

async function checkAuth() {
  try {
    const resp = await fetch(`${API_BASE_URL}/admin/me`, { credentials: "include" });
    const data = await resp.json();
    if (!data.logged_in) { goToLogin(); return false; }
    $("welcome-msg").textContent = `Logged in as ${data.username}`;
    return true;
  } catch (err) {
    $("welcome-msg").textContent = "Can't reach the server.";
    return false;
  }
}

function beep() {
  if (!$("sound-toggle").checked) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    [0, 0.35, 0.7].forEach((t) => {
      const o = audioCtx.createOscillator(), g = audioCtx.createGain();
      o.type = "square"; o.frequency.value = 880;
      g.gain.setValueAtTime(0.15, audioCtx.currentTime + t);
      g.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + t + 0.25);
      o.connect(g); g.connect(audioCtx.destination);
      o.start(audioCtx.currentTime + t); o.stop(audioCtx.currentTime + t + 0.28);
    });
  } catch (e) { /* the browser blocks sound until you click on the page once */ }
}

function flashTitle(count) {
  clearInterval(flashTimer);
  if (!count) { document.title = BASE_TITLE; return; }
  let on = false;
  flashTimer = setInterval(() => { on = !on; document.title = on ? `🆘 ${count} NEW SOS` : BASE_TITLE; }, 900);
}

function ago(min) {
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  const h = Math.floor(min / 60);
  return h < 24 ? `${h} h ${min % 60} min ago` : `${Math.floor(h / 24)} d ago`;
}

function render(d) {
  $("summary").innerHTML = [
    ["New (not seen)", d.open, "tile-severe"], ["Seen, not resolved", d.acknowledged, "tile-flagged"],
  ].map(([l, v, c]) => `<div class="stat-tile ${c}"><div class="stat-value">${esc(v)}</div><div class="stat-label">${esc(l)}</div></div>`).join("");

  if (!d.alerts.length) { $("list").innerHTML = '<div class="sos-empty">No active SOS alerts. This page checks every 5 seconds.</div>'; return; }
  $("list").innerHTML = d.alerts.map((a) => {
    const live = a.status === "open" || a.status === "acknowledged";
    const maps = `https://www.google.com/maps?q=${a.latitude},${a.longitude}`;
    return `
    <div class="sos-item ${esc(a.status)}" data-id="${esc(a.alert_id)}">
      <div class="sos-top">
        <span><span class="sos-type">${esc(TYPE_NAMES[a.type] || a.type)}</span> <span class="sos-badge ${esc(a.status)}">${esc(STATUS_NAMES[a.status] || a.status)}</span></span>
        <span class="sos-time">${esc(ago(a.minutes_ago))}</span>
      </div>
      ${a.note ? `<div class="sos-note">“${esc(a.note)}”</div>` : ""}
      <div class="sos-meta">Location ${esc(a.latitude.toFixed(5))}, ${esc(a.longitude.toFixed(5))}${a.accuracy ? ` (±${esc(Math.round(a.accuracy))} m)` : ""} · location updated ${esc(a.updated_seconds_ago < 60 ? a.updated_seconds_ago + " s" : Math.floor(a.updated_seconds_ago / 60) + " min")} ago${a.updated_seconds_ago > 300 && (a.status === "open" || a.status === "acknowledged") ? " (signal lost?)" : ""} · phone ending ${esc(a.device)}${a.alerts_from_device > 1 ? ` · ${esc(a.alerts_from_device)} alerts from this phone` : ""}</div>
      <div class="sos-links">
        <a target="_blank" rel="noopener" href="${esc(maps)}">📍 Open map</a>
        ${a.phone ? `<a href="tel:${esc(a.phone)}">📞 Call ${esc(a.phone)}</a>` : ""}
      </div>
      ${a.admin_note && !live ? `<div class="sos-meta">Admin note: ${esc(a.admin_note)}</div>` : ""}
      ${live ? `<div class="sos-actions">
        <input type="text" maxlength="200" placeholder="Note for the rider (optional)" value="${esc(a.admin_note)}" data-note>
        ${a.status === "open" ? '<button type="button" class="btn-progress" data-act="acknowledged">👀 Seen</button>' : ""}
        <button type="button" class="btn-fixed" data-act="resolved">✔ Resolved</button>
        <button type="button" class="btn-flag" data-act="false_alarm">False alarm</button>
      </div>` : ""}
    </div>`;
  }).join("");
}

async function load() {
  clearTimeout(timer);
  try {
    const d = await api(`/admin/sos${$("all-toggle").checked ? "?status=all" : ""}`);
    const openIds = d.alerts.filter((a) => a.status === "open").map((a) => a.alert_id);
    if (knownOpen !== null && openIds.some((id) => !knownOpen.has(id))) {
      beep();
      UI.toast("🆘 New SOS alert!", "error", 6000);
    }
    knownOpen = new Set(openIds);
    flashTitle(d.open);
    if (!typing) render(d);
  } catch (err) {
    $("list").innerHTML = `<div class="sos-empty">Couldn't load alerts: ${esc(err.message)}</div>`;
  }
  timer = setTimeout(load, 5000);
}

$("list").addEventListener("focusin", (e) => { if (e.target.matches("[data-note]")) typing = true; });
$("list").addEventListener("focusout", () => { typing = false; });
$("list").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-act]");
  if (!btn) return;
  const item = btn.closest(".sos-item");
  const note = item.querySelector("[data-note]").value;
  btn.disabled = true;
  try {
    await api(`/admin/sos/${item.dataset.id}`, { method: "PATCH", body: JSON.stringify({ status: btn.dataset.act, note }) });
  } catch (err) { UI.toast(err.message, "error", 5000); }
  typing = false;
  load();
});
$("all-toggle").addEventListener("change", load);
document.addEventListener("click", () => { try { audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)(); audioCtx.resume(); } catch (e) { /* ignore */ } }, { once: true });
$("logout-link").addEventListener("click", async (e) => {
  e.preventDefault();
  await fetch(`${API_BASE_URL}/admin/logout`, { method: "POST", credentials: "include" }).catch(() => {});
  goToLogin();
});

checkAuth().then((ok) => { if (ok) load(); });