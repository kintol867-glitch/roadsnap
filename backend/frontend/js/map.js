// Leaflet map: plots reports as color-coded pins by severity, with
// severity filters, live counts and popups showing description + safety tips.

const SEVERITY_COLORS = {
  Minor: "#ffc800",
  Moderate: "#ff7a00",
  Severe: "#e60023",
  None: "#8a93a3",
  Fixed: "#00a651",
};
const SEVERITIES = ["Severe", "Moderate", "Minor", "None", "Fixed"];
const HEAT_WEIGHT = { Severe: 1, Moderate: 0.6, Minor: 0.3 };

// Default center: Cebu City, Philippines (adjust to your area if needed)
const map = L.map("map").setView([10.3157, 123.8854], 13);

L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  attribution: "&copy; OpenStreetMap contributors",
  maxZoom: 19,
}).addTo(map);

// One layer group per severity so the checkboxes can toggle them.
const layers = {};
SEVERITIES.forEach((s) => {
  layers[s] = L.layerGroup();
});
const counts = { Severe: 0, Moderate: 0, Minor: 0, None: 0, Fixed: 0 };
const heatPoints = [];
let heatLayer = null;
let heatOn = false;

// Same escaping as UI.esc, kept here so the map page doesn't need ui.js.
function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[c]));
}

// ---- "Still there?" votes ----
// Same device id as My Reports when the page provides it; otherwise this browser makes its own.
function voterId() {
  try {
    if (typeof getDeviceId === "function") return getDeviceId();
  } catch (e) { /* fall through */ }
  try {
    let id = localStorage.getItem("roadsnap_voter_id");
    if (!id) {
      id = (window.crypto && crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}${Math.random().toString(16).slice(2)}0000000000000000`).replace(/[^A-Za-z0-9-]/g, "").slice(0, 60);
      localStorage.setItem("roadsnap_voter_id", id);
    }
    return id;
  } catch (e) {
    return null;
  }
}

(function addConfirmStyles() {
  const style = document.createElement("style");
  style.textContent = `
    .popup-confirm { margin-top: 10px; padding-top: 8px; border-top: 1px solid #e6e9ef; }
    .popup-confirm .confirm-title { font-size: 0.8rem; font-weight: 700; margin-bottom: 6px; }
    .popup-confirm .confirm-row { display: flex; gap: 6px; flex-wrap: wrap; }
    .popup-confirm .confirm-btn { flex: 1 1 120px; min-height: 38px; padding: 6px 8px; border: 1.5px solid #cfd6e4; border-radius: 10px;
      background: #fff; color: #1f2a44; font: inherit; font-size: 0.8rem; font-weight: 600; cursor: pointer; }
    .popup-confirm .confirm-btn.on { background: #e8f0ff; border-color: #2f6fed; color: #1b4fc4; }
    .popup-confirm .confirm-btn[disabled] { opacity: 0.55; cursor: not-allowed; }
    .popup-confirm .confirm-note { margin-top: 6px; font-size: 0.75rem; color: #8a5a00; background: #fff6e0; border-radius: 8px; padding: 6px 8px; }
    .popup-confirm .confirm-msg { margin-top: 4px; font-size: 0.75rem; color: #5b6478; min-height: 1em; }
    .popup-confirm .confirm-msg.error { color: #b00020; }
  `;
  document.head.appendChild(style);
})();

function confirmHtml(report, isFixed) {
  const c = report.confirm;
  if (!c || isFixed) return "";
  const on = (v) => (c.my_vote === v ? " on" : "");
  const dis = c.can_vote ? "" : " disabled";
  return `
    <div class="popup-confirm" data-report="${esc(report.report_id)}">
      <div class="confirm-title">Is this still there?</div>
      <div class="confirm-row">
        <button type="button" class="confirm-btn${on("still_there")}" data-vote="still_there"${dis}>👍 Still there <b>${esc(c.still_there || 0)}</b></button>
        <button type="button" class="confirm-btn${on("looks_fixed")}" data-vote="looks_fixed"${dis}>✅ Looks fixed <b>${esc(c.looks_fixed || 0)}</b></button>
      </div>
      <div class="confirm-note"${c.needs_check ? "" : " hidden"}>Several riders say this may be fixed. An admin will check it.</div>
      <div class="confirm-msg" aria-live="polite">${c.can_vote ? "" : esc(c.reason || "")}</div>
    </div>`;
}

function wireConfirm(popupEl, reportId) {
  const box = popupEl && popupEl.querySelector(".popup-confirm");
  if (!box || box.dataset.wired) return;
  box.dataset.wired = "1";
  const msg = box.querySelector(".confirm-msg");
  box.querySelectorAll(".confirm-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = voterId();
      msg.className = "confirm-msg";
      msg.textContent = "Saving...";
      box.querySelectorAll(".confirm-btn").forEach((b) => { b.disabled = true; });
      try {
        const resp = await fetch(`${API_BASE_URL}/reports/${reportId}/confirm`, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Device-Id": id || "" },
          body: JSON.stringify({ vote: btn.dataset.vote }),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.error || `Request failed (${resp.status})`);
        box.querySelector('[data-vote="still_there"] b').textContent = data.still_there;
        box.querySelector('[data-vote="looks_fixed"] b').textContent = data.looks_fixed;
        box.querySelectorAll(".confirm-btn").forEach((b) => b.classList.toggle("on", b.dataset.vote === data.my_vote));
        box.querySelector(".confirm-note").hidden = !data.needs_check;
        msg.textContent = data.my_vote ? "Thanks, your answer was saved." : "Your answer was removed.";
      } catch (err) {
        msg.className = "confirm-msg error";
        msg.textContent = err.message || "Couldn't save. Try again.";
      } finally {
        box.querySelectorAll(".confirm-btn").forEach((b) => { b.disabled = false; });
      }
    });
  });
}

function severityColor(severity) {
  return SEVERITY_COLORS[severity] || "#999999";
}

function guidanceHtml(rec) {
  if (!rec) return "";
  const tips = (rec.tips || []).map((t) => `<li>${esc(t)}</li>`).join("");
  return `
    <details class="popup-guidance">
      <summary>🛡️ ${esc(rec.headline)}</summary>
      <ul>${tips}</ul>
    </details>
  `;
}

function makeMarker(report) {
  const {
    location, detection, image, report_id, submitted_at,
    route_suggestion, description, recommendation, trust,
  } = report;
  if (!location) return null;

  const clusterSize = report.cluster_size || 1;
  const clusterPeople = report.cluster_people || 1;
  // One pin per spot: it takes the worst severity reported there.
  const severity = report.cluster_severity || (detection ? detection.severity : "None");
  const isFixed = report.status === "fixed";
  const color = isFixed ? SEVERITY_COLORS.Fixed : severityColor(severity);

  // Strong, easy-to-spot pins: big solid dot, thick white ring, and a soft halo
  // (the halo of Severe damage pulses so it stands out from far away).
  const size = { Severe: 15, Moderate: 13, Minor: 11 }[severity] || 10;
  const unconfirmed = trust === "unconfirmed" && !isFixed;
  const marker = L.circleMarker([location.latitude, location.longitude], {
    radius: size,
    fillColor: color,
    color: "#ffffff",
    weight: 3,
    fillOpacity: unconfirmed ? 0.7 : 1,
    dashArray: unconfirmed ? "4 3" : null,
  });
  const halo = L.circleMarker([location.latitude, location.longitude], {
    radius: size + 11,
    stroke: false,
    fillColor: color,
    fillOpacity: 0.28,
    interactive: false,
    className: !isFixed && severity === "Severe" ? "pin-halo pin-halo-pulse" : "pin-halo",
  });

  const imageUrl = image
    ? `${API_BASE_URL.replace("/api", "")}/static/${image.file_path}`
    : null;

  const damageType = detection ? detection.damage_type : "Unknown";
  const confidence = detection ? Math.round(detection.confidence * 100) : "-";
  const date = submitted_at ? new Date(submitted_at).toLocaleDateString() : "";
  const trustTags = {
    verified: ' <span class="verified-tag">✔ Verified by admin</span>',
    likely: ' <span class="likely-tag">📍 Location matches photo</span>',
    unconfirmed: ' <span class="unconfirmed-tag">⚠ Unconfirmed</span>',
  };
  const verified = trustTags[trust] || "";

  const dupTag = clusterSize > 1 && !isFixed
    ? ` <span class="dup-tag">👥 ${clusterPeople > 1 ? `Reported by ${esc(clusterPeople)} people` : `Reported ${esc(clusterSize)} times`}</span>`
    : "";
  const progressTag = report.status === "in_progress"
    ? ' <span class="progress-tag">🔧 Repair in progress</span>'
    : isFixed ? ' <span class="verified-tag">✅ Fixed</span>' : "";
  const afterUrl = report.after_image
    ? `${API_BASE_URL.replace("/api", "")}/static/${report.after_image}`
    : null;
  const afterHtml = isFixed
    ? `<div class="popup-after"><strong>After repair</strong>${report.repair_note ? ` &middot; ${esc(report.repair_note)}` : ""}
         ${afterUrl ? `<img src="${esc(afterUrl)}" alt="After repair" />` : ""}</div>`
    : "";

  const popupHtml = `
    <div class="popup-content">
      ${imageUrl ? `<img src="${esc(imageUrl)}" alt="Report photo" />` : ""}
      <strong>Report #${esc(report_id)}</strong>
      ${(verified + progressTag + dupTag).trim() ? `<div class="popup-tags">${verified}${progressTag}${dupTag}</div>` : ""}
      <span class="badge ${esc(severity.toLowerCase())}">${esc(severity === "None" ? "No damage" : severity)}</span>
      &nbsp;${esc(damageType)} &middot; ${esc(confidence)}% confidence<br/>
      <small>${esc(date)}</small>
      ${description ? `<div class="popup-desc">${esc(description)}</div>` : ""}
      ${afterHtml}
      ${confirmHtml(report, isFixed)}
      ${isFixed ? "" : guidanceHtml(recommendation)}
      ${route_suggestion && !isFixed ? `<div style="margin-top:8px; padding:8px; background:#fdeaea; border-radius:6px; font-size:0.8rem;">⚠️ ${esc(route_suggestion.alternate_route)}</div>` : ""}
    </div>
  `;

  // On phones the filter bar sits at the top, so keep popups clear of it.
  marker.bindPopup(popupHtml, {
    maxWidth: 300,
    autoPanPaddingTopLeft: [10, window.innerWidth <= 720 ? 180 : 10],
    autoPanPaddingBottomRight: [10, window.innerWidth <= 720 ? 70 : 10],
  });
  marker.on("popupopen", (e) => wireConfirm(e.popup.getElement(), report_id));
  return { marker, halo, severity, key: isFixed ? "Fixed" : severity, lat: location.latitude, lng: location.longitude, isFixed, clusterSize };
}

function updateCounts() {
  SEVERITIES.forEach((s) => {
    document.getElementById(`count-${s}`).textContent = counts[s];
  });
  const total = SEVERITIES.reduce((sum, s) => sum + counts[s], 0);
  document.getElementById("map-total").textContent =
    total === 0 ? "No reports yet" : `${total} report${total === 1 ? "" : "s"} on the map`;
}

function isChecked(sev) {
  const box = document.querySelector(`[data-sev="${sev}"]`);
  return !box || box.checked;
}

function visibleBounds() {
  const points = [];
  SEVERITIES.forEach((s) => {
    if (isChecked(s)) {
      layers[s].eachLayer((m) => points.push(m.getLatLng()));
    }
  });
  return points.length ? L.latLngBounds(points) : null;
}

function fitToReports() {
  const bounds = visibleBounds();
  if (bounds) map.fitBounds(bounds.pad(0.2), { maxZoom: 17 });
}

// Show the pins (per the checkboxes) or the hotspot heat layer, never both.
function applyView() {
  SEVERITIES.forEach((s) => {
    if (!heatOn && isChecked(s)) layers[s].addTo(map);
    else map.removeLayer(layers[s]);
  });
  if (heatLayer) {
    if (heatOn) heatLayer.addTo(map);
    else map.removeLayer(heatLayer);
  }
  document.getElementById("heat-legend").style.display = heatOn ? "block" : "none";
}

function wireControls() {
  document.querySelectorAll("[data-sev]").forEach((box) => {
    box.addEventListener("change", applyView);
  });

  const heatToggle = document.getElementById("heat-toggle");
  if (typeof L.heatLayer !== "function") {
    heatToggle.closest("label").style.display = "none"; // plugin couldn't load (offline)
  } else {
    heatToggle.addEventListener("change", () => {
      heatOn = heatToggle.checked;
      applyView();
    });
  }
  document.getElementById("fit-btn").addEventListener("click", fitToReports);
}

async function loadReports() {
  try {
    const id = voterId();
    const response = await fetch(`${API_BASE_URL}/reports`, id ? { headers: { "X-Device-Id": id } } : {});
    if (!response.ok) throw new Error(`Server returned ${response.status}`);
    const data = await response.json();

    data.reports.forEach((report) => {
      // Repeat reports of the same spot are folded into the main pin.
      if (report.cluster_id && report.cluster_id !== report.report_id && report.status !== "fixed") return;
      const made = makeMarker(report);
      if (!made) return;
      const key = SEVERITIES.includes(made.key) ? made.key : "None";
      if (key !== "None") made.halo.addTo(layers[key]);
      made.marker.addTo(layers[key]);
      counts[key] += 1;
      if (!made.isFixed && HEAT_WEIGHT[made.severity]) {
        // More reports of the same spot make it a hotter hotspot (capped).
        heatPoints.push([made.lat, made.lng, HEAT_WEIGHT[made.severity] * Math.min(1 + 0.3 * (made.clusterSize - 1), 2)]);
      }
    });

    if (typeof L.heatLayer === "function") {
      heatLayer = L.heatLayer(heatPoints, {
        radius: 32,
        blur: 24,
        maxZoom: 16,
        gradient: { 0.2: "#ffc800", 0.5: "#ff7a00", 0.8: "#e60023", 1.0: "#7a0010" },
      });
    }

    // "No damage" pins are hidden by default; the rest are shown.
    applyView();
    updateCounts();
    fitToReports();
  } catch (err) {
    console.error("Failed to load reports:", err);
    document.getElementById("map-total").textContent = "Couldn't load reports";
    const note = L.control({ position: "topright" });
    note.onAdd = () => {
      const div = L.DomUtil.create("div", "map-error");
      div.textContent = "Couldn't load reports. Is the backend running?";
      return div;
    };
    note.addTo(map);
  }
}

wireControls();
loadReports();

// Extra pieces loaded by themselves: SOS bubble, sponsored shop pins
["js/sos.js", "js/ads-layer.js"].forEach((src) => {
  const s = document.createElement("script");
  s.src = src;
  document.body.appendChild(s);
});