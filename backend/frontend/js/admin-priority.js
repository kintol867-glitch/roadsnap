// Repair priority (admin only): ranked list of open damage spots + CSV export.

const $ = (id) => document.getElementById(id);
const esc = (v) => UI.esc(v);
const PLACE_KEY = "roadsnap_place_cache";
const TYPE_NAMES = { pothole: "Pothole", uneven: "Uneven surface", D00: "Longitudinal crack", D10: "Transverse crack", D20: "Alligator crack", D40: "Pothole" };

function goToLogin() { window.location.href = "admin-login.html"; }

async function api(path) {
  const resp = await fetch(`${API_BASE_URL}${path}`, { credentials: "include" });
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

// ---- place names (OpenStreetMap, top spots only, remembered in this browser) ----
function readCache() { try { return JSON.parse(localStorage.getItem(PLACE_KEY) || "{}"); } catch (e) { return {}; } }
function writeCache(c) { try { localStorage.setItem(PLACE_KEY, JSON.stringify(c)); } catch (e) { /* ignore */ } }
const placeKey = (s) => `${s.latitude.toFixed(4)},${s.longitude.toFixed(4)}`;

async function fillPlaces(spots) {
  const cache = readCache();
  for (const s of spots.slice(0, 10)) {
    const key = placeKey(s);
    const el = document.querySelector(`[data-place="${key}"]`);
    if (!el) continue;
    if (!cache[key]) {
      try {
        const r = await fetch(`https://nominatim.openstreetmap.org/reverse?format=jsonv2&zoom=17&lat=${s.latitude}&lon=${s.longitude}`);
        const d = await r.json();
        const a = d.address || {};
        cache[key] = [a.road, a.suburb || a.neighbourhood || a.village, a.city || a.town || a.municipality].filter(Boolean).join(", ") || d.display_name || "";
        writeCache(cache);
      } catch (e) { continue; }
      await new Promise((ok) => setTimeout(ok, 1100)); // be polite to the free service
    }
    if (cache[key]) el.textContent = cache[key];
  }
}

function renderSummary(s) {
  const avg = s.avg_days_to_fix == null ? "-" : `${s.avg_days_to_fix} d`;
  const tiles = [
    ["Open spots", s.open_spots, "tile-total"],
    ["Severe", s.severe_spots, "tile-severe"],
    ["Waiting over 14 days", s.waiting_over_14_days, "tile-flagged"],
    ["Riders say fixed (check)", s.needs_check, "tile-progress"],
    ["Fixed this month", s.fixed_this_month, "tile-fixed"],
    ["Average days to fix", avg, "tile-verified"],
  ];
  $("summary").innerHTML = tiles.map(([label, value, cls]) =>
    `<div class="stat-tile ${cls}"><div class="stat-value">${esc(value)}</div><div class="stat-label">${esc(label)}</div></div>`).join("");
}

function renderByType(byType) {
  const entries = Object.entries(byType).sort((a, b) => b[1] - a[1]);
  if (!entries.length) { $("by-type").textContent = "No open damage right now."; return; }
  const max = Math.max(...entries.map((e) => e[1]));
  $("by-type").innerHTML = entries.map(([k, v]) =>
    `<div class="bar-row"><span class="bar-label">${esc(TYPE_NAMES[k] || k)}</span>` +
    `<span style="flex:1;background:#eef1f6;border-radius:6px;height:12px"><span style="display:block;height:12px;border-radius:6px;background:#2f6fed;width:${Math.round((v / max) * 100)}%"></span></span>` +
    `<b>${esc(v)}</b></div>`).join("");
}

function renderSpots(spots, total) {
  if (!spots.length) { $("spots").innerHTML = '<div class="panel">No open spots to rank. Verified reports with damage will show up here.</div>'; return; }
  const rows = spots.map((s) => `
    <tr>
      <td class="prio-rank">${esc(s.rank)}</td>
      <td>
        <strong>${esc(TYPE_NAMES[s.damage_type] || s.damage_type)}</strong>
        <span class="sev-pill sev-${esc(s.severity)}">${esc(s.severity || "?")}</span>
        <div class="prio-place" data-place="${esc(placeKey(s))}">${esc(s.latitude.toFixed(5))}, ${esc(s.longitude.toFixed(5))}</div>
        <div class="prio-why">${esc(s.reasons.join(" · "))}</div>
        ${s.needs_check ? `<span class="check-pill">${esc(s.looks_fixed)} riders say it looks fixed. Please check.</span>` : ""}
      </td>
      <td class="prio-score">${esc(s.score)}</td>
      <td>${esc(s.people)} ${s.people === 1 ? "person" : "people"}<br><span class="prio-place">${esc(s.reports)} report${s.reports === 1 ? "" : "s"}</span></td>
      <td>${esc(Math.floor(s.days_open))} d</td>
      <td><a class="prio-link" target="_blank" rel="noopener" href="https://www.google.com/maps?q=${esc(s.latitude)},${esc(s.longitude)}">Map ↗</a></td>
    </tr>`).join("");
  $("spots").innerHTML = `
    <table class="prio-table">
      <thead><tr><th>#</th><th>Spot</th><th>Score</th><th>Reported by</th><th>Open</th><th></th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
    ${total > spots.length ? `<p class="muted-note">Showing the top ${spots.length} of ${total}. Export the CSV for the full list.</p>` : ""}`;
}

async function load() {
  try {
    const d = await api("/admin/priority?limit=50");
    renderSummary(d.summary);
    renderByType(d.by_type);
    renderSpots(d.spots, d.total_spots);
    fillPlaces(d.spots);
  } catch (err) {
    $("spots").innerHTML = `<div class="panel">Couldn't load: ${esc(err.message)}</div>`;
  }
}

$("refresh-btn").addEventListener("click", load);
$("export-btn").addEventListener("click", () => { window.location.href = `${API_BASE_URL}/admin/priority/export`; });
$("logout-link").addEventListener("click", async (e) => {
  e.preventDefault();
  await fetch(`${API_BASE_URL}/admin/logout`, { method: "POST", credentials: "include" }).catch(() => {});
  goToLogin();
});

checkAuth().then((ok) => { if (ok) load(); });