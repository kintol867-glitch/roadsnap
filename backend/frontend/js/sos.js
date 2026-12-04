// SOS signal for riders (loaded by map.js and navigate.js).
//  - A red bubble you can drag anywhere, like a chat head. Tap it to open the SOS sheet.
//  - Start sharing: your live location is shown to RoadSnap users within 1 km and to the admin.
//  - Press Done when you are safe. Nothing is shared after that.
//  - If someone nearby is sharing, you get a banner and a red pulsing marker on the map.

(function () {
  if (window.__roadsnapSos) return;
  window.__roadsnapSos = true;

  const KEY_ALERT = "roadsnap_sos_alert";
  const KEY_POS = "roadsnap_sos_pos";
  const SIZE = 56;
  const UPDATE_MS = 10000;      // how often your location is sent while sharing
  const NEARBY_MS = 10000;      // how often we look for people nearby
  const TYPE_NAMES = { accident: "Accident", breakdown: "Breakdown", danger: "Dangerous road", other: "Needs help" };

  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } },
    del(k) { try { localStorage.removeItem(k); } catch (e) { /* ignore */ } },
  };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtDist = (m) => (m < 1000 ? `${m} m` : `${(m / 1000).toFixed(1)} km`);

  function deviceId() {
    try { if (typeof getDeviceId === "function") return getDeviceId(); } catch (e) { /* fall through */ }
    let id = store.get("roadsnap_voter_id");
    if (!id) {
      id = (window.crypto && crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}${Math.random().toString(16).slice(2)}0000000000000000`).replace(/[^A-Za-z0-9-]/g, "").slice(0, 60);
      store.set("roadsnap_voter_id", id);
    }
    return id;
  }

  async function api(path, options = {}) {
    const resp = await fetch(`${API_BASE_URL}${path}`, { ...options, headers: { "Content-Type": "application/json", "X-Device-Id": deviceId(), ...(options.headers || {}) } });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || `Request failed (${resp.status})`);
    return data;
  }

  // ------------------------------------------------------------------ styles
  const style = document.createElement("style");
  style.textContent = `
    .sos-fab { position: fixed; left: 8px; top: 140px; z-index: 1900; width: ${SIZE}px; height: ${SIZE}px; border-radius: 50%; border: 3px solid #fff;
      background: #d62828; color: #fff; font: 800 15px/1 system-ui, sans-serif; letter-spacing: .5px; box-shadow: 0 3px 12px rgba(0,0,0,.4);
      cursor: grab; touch-action: none; user-select: none; -webkit-user-select: none; padding: 0; }
    .sos-fab.dragging { cursor: grabbing; transform: scale(1.1); transition: none !important; }
    .sos-fab.snap { transition: left .22s ease, top .22s ease; }
    .sos-fab.active { animation: sosPulse 1.4s infinite; }
    .sos-fab small { display: block; font-size: 9px; font-weight: 700; margin-top: 2px; }
    @keyframes sosPulse { 0% { box-shadow: 0 0 0 0 rgba(214,40,40,.75); } 100% { box-shadow: 0 0 0 18px rgba(214,40,40,0); } }
    .sos-overlay { position: fixed; inset: 0; z-index: 5000; background: rgba(15,20,35,.6); display: none; align-items: flex-end; justify-content: center; }
    .sos-overlay.open { display: flex; }
    .sos-card { background: #fff; width: 100%; max-width: 460px; max-height: 92vh; overflow-y: auto; border-radius: 18px 18px 0 0; padding: 16px 16px 22px; font-family: system-ui, sans-serif; color: #1f2a44; }
    .sos-card h2 { margin: 0 0 6px; font-size: 1.2rem; }
    .sos-info { background: #eef3ff; color: #1b3a7a; border-radius: 10px; padding: 9px 11px; font-size: .85rem; margin-bottom: 10px; }
    .sos-label { font-size: .8rem; font-weight: 700; margin: 10px 0 5px; }
    .sos-chips { display: flex; flex-wrap: wrap; gap: 6px; }
    .sos-chip, .sos-chip:hover, .sos-chip:focus { border: 1.5px solid #cfd6e4; background: #fff; color: #1f2a44; border-radius: 999px; padding: 8px 12px; font: inherit; font-size: .85rem; cursor: pointer; }
    .sos-chip.on, .sos-chip.on:hover, .sos-chip.on:focus { background: #fde8e8; border-color: #d62828; color: #a11; font-weight: 700; }
    .sos-card textarea { width: 100%; box-sizing: border-box; border: 1.5px solid #cfd6e4; border-radius: 10px; padding: 9px 10px; font: inherit; font-size: .9rem; }
    .sos-btn { display: block; width: 100%; min-height: 50px; border-radius: 12px; border: 0; font: inherit; font-weight: 800; font-size: 1rem; cursor: pointer; margin-top: 12px; }
    .sos-start { background: #d62828; color: #fff; } .sos-done { background: #1e8e3e; color: #fff; }
    .sos-quiet { background: #eef1f6; color: #1f2a44; font-weight: 700; font-size: .9rem; min-height: 42px; }
    .sos-btn[disabled] { opacity: .55; }
    .sos-live { background: #fde8e8; color: #8f1b1b; border-radius: 12px; padding: 11px 12px; font-size: .92rem; }
    .sos-live b { display: block; font-size: 1rem; margin-bottom: 2px; }
    .sos-msg { margin-top: 10px; border-radius: 10px; padding: 8px 10px; font-size: .85rem; background: #eef1f6; }
    .sos-msg.error { background: #fdeaea; color: #b02a2a; }
    .sos-link { background: none; border: 0; color: #5b6478; text-decoration: underline; font: inherit; font-size: .85rem; margin-top: 10px; cursor: pointer; display: block; width: 100%; text-align: center; }
    .sos-banner { position: fixed; left: 8px; right: 8px; top: 108px; z-index: 1950; background: #b71c1c; color: #fff; border-radius: 14px; padding: 10px 12px;
      font-family: system-ui, sans-serif; box-shadow: 0 4px 16px rgba(0,0,0,.4); display: none; align-items: center; gap: 10px; }
    .sos-banner.show { display: flex; }
    .sos-banner .txt { flex: 1; font-size: .9rem; line-height: 1.25; } .sos-banner .txt b { font-size: .98rem; }
    .sos-banner button { border: 0; border-radius: 10px; padding: 8px 11px; font: inherit; font-weight: 700; cursor: pointer; }
    .sos-banner .show-btn { background: #fff; color: #b71c1c; } .sos-banner .x-btn { background: rgba(255,255,255,.2); color: #fff; }
    .sos-help { margin-top: 12px; }
    .sos-help h3 { margin: 0 0 6px; font-size: .9rem; }
    .sos-help small { color: #8a93a6; font-weight: 600; }
    .sos-shop { display: flex; gap: 8px; align-items: center; border: 1.5px solid #e3e8f1; border-radius: 12px; padding: 8px 10px; margin-bottom: 6px; }
    .sos-shop .info { flex: 1; min-width: 0; font-size: .85rem; } .sos-shop .info b { display: block; }
    .sos-shop .sub { color: #5b6478; font-size: .75rem; }
    .sos-shop a { text-decoration: none; font-weight: 700; font-size: .8rem; padding: 8px 10px; border-radius: 10px; color: #fff; background: #0f766e; }
    .sos-shop a.dir { background: #1f2a44; }
    .sos-pop b { font-size: .95rem; } .sos-pop div { margin-top: 3px; font-size: .85rem; } .sos-pop a { font-weight: 700; }
  `;
  document.head.appendChild(style);

  // ------------------------------------------------------------------ elements
  const fab = document.createElement("button");
  fab.type = "button"; fab.className = "sos-fab"; fab.setAttribute("aria-label", "SOS: share your location with people nearby");
  fab.innerHTML = "SOS";

  const banner = document.createElement("div");
  banner.className = "sos-banner";
  banner.innerHTML = '<div class="txt"></div><button type="button" class="show-btn">Show</button><button type="button" class="x-btn" aria-label="Dismiss">✕</button>';

  const overlay = document.createElement("div");
  overlay.className = "sos-overlay";
  overlay.innerHTML = `
    <div class="sos-card" role="dialog" aria-label="SOS">
      <div id="sos-idle">
        <h2>Signal people nearby</h2>
        <div class="sos-info">Press Start and your <b>live location</b> is shown to RoadSnap users within 1 km, and to the admin, until you press <b>Done</b>.</div>
        <div class="sos-label">What's happening?</div>
        <div class="sos-chips" id="sos-chips">
          <button type="button" class="sos-chip on" data-type="accident">Accident</button>
          <button type="button" class="sos-chip" data-type="breakdown">Breakdown</button>
          <button type="button" class="sos-chip" data-type="danger">Dangerous road</button>
          <button type="button" class="sos-chip" data-type="other">Other</button>
        </div>
        <div class="sos-label">Short message (optional, nearby users can read it)</div>
        <textarea id="sos-note" rows="2" maxlength="120" placeholder="Example: flat tire near the bridge"></textarea>
        <button type="button" class="sos-btn sos-start" id="sos-start">Start sharing my location</button>
        <button type="button" class="sos-link" id="sos-share">Send my location by message instead</button>
      </div>
      <div id="sos-live" hidden>
        <h2>You are sharing your location</h2>
        <div class="sos-live"><b>🔴 LIVE</b><span id="sos-live-text">Sending...</span></div>
        <div id="sos-help" hidden></div>
        <button type="button" class="sos-btn sos-done" id="sos-done">✔ Done</button>
        <button type="button" class="sos-btn sos-quiet" id="sos-hide">Hide this (keeps sharing)</button>
      </div>
      <div class="sos-msg" id="sos-msg" hidden></div>
      <button type="button" class="sos-link" id="sos-close">Close</button>
    </div>`;
  document.body.appendChild(fab);
  document.body.appendChild(banner);
  document.body.appendChild(overlay);
  const $ = (id) => overlay.querySelector("#" + id);

  // ------------------------------------------------------------------ draggable bubble (like a chat head)
  let userMoved = false;
  function clampPos(x, y) {
    const maxX = window.innerWidth - SIZE - 4, maxY = window.innerHeight - SIZE - 4;
    return { x: Math.min(Math.max(4, x), maxX), y: Math.min(Math.max(60, y), maxY) };
  }
  function applySaved() {
    let saved = null;
    try { saved = JSON.parse(store.get(KEY_POS) || "null"); } catch (e) { saved = null; }
    if (!saved) return;
    userMoved = true;
    const y = saved.yFrac * window.innerHeight;
    const p = clampPos(saved.side === "right" ? window.innerWidth - SIZE - 8 : 8, y);
    fab.style.left = p.x + "px"; fab.style.top = p.y + "px";
  }
  function savePos() {
    const r = fab.getBoundingClientRect();
    const side = r.left + SIZE / 2 > window.innerWidth / 2 ? "right" : "left";
    store.set(KEY_POS, JSON.stringify({ side, yFrac: r.top / window.innerHeight }));
  }

  let drag = null;
  fab.addEventListener("pointerdown", (e) => {
    drag = { sx: e.clientX, sy: e.clientY, ox: fab.offsetLeft, oy: fab.offsetTop, moved: false };
    try { fab.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
    fab.classList.remove("snap");
  });
  fab.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
    if (!drag.moved && Math.hypot(dx, dy) < 8) return;     // small wobble is still a tap
    drag.moved = true;
    fab.classList.add("dragging");
    const p = clampPos(drag.ox + dx, drag.oy + dy);
    fab.style.left = p.x + "px"; fab.style.top = p.y + "px";
    e.preventDefault();
  });
  function endDrag(e) {
    if (!drag) return;
    const wasDrag = drag.moved;
    drag = null;
    fab.classList.remove("dragging");
    if (wasDrag) {
      const r = fab.getBoundingClientRect();
      const toRight = r.left + SIZE / 2 > window.innerWidth / 2;
      fab.classList.add("snap");                           // glide to the nearest edge
      fab.style.left = (toRight ? window.innerWidth - SIZE - 8 : 8) + "px";
      userMoved = true;
      setTimeout(savePos, 260);
    } else if (e && e.type === "pointerup") {
      openSheet();
    }
  }
  fab.addEventListener("pointerup", endDrag);
  fab.addEventListener("pointercancel", () => endDrag(null));
  window.addEventListener("resize", () => { if (userMoved) applySaved(); });

  // Until you drag it yourself, keep the bubble clear of the turn banner and the "someone needs help" banner.
  function autoPlace() {
    placeBanner();
    if (userMoved) return;
    let top = 140;
    const hud = document.getElementById("nav-hud");
    if (hud && !hud.hidden) { const r = hud.getBoundingClientRect(); if (r.height > 0) top = Math.max(top, Math.round(r.bottom + 12)); }
    if (banner.classList.contains("show")) top = Math.max(top, Math.round(banner.getBoundingClientRect().bottom + 10));
    fab.style.top = top + "px";
    // The Map page has a filter panel on the left: start on the right edge there.
    fab.style.left = (document.querySelector(".map-panel") ? window.innerWidth - SIZE - 8 : 8) + "px";
  }
  function placeBanner() {
    let top = 108;
    const hud = document.getElementById("nav-hud");
    if (hud && !hud.hidden) { const r = hud.getBoundingClientRect(); if (r.height > 0) top = Math.max(top, Math.round(r.bottom + 8)); }
    banner.style.top = top + "px";
  }
  applySaved();
  autoPlace();
  setInterval(autoPlace, 700);

  // ------------------------------------------------------------------ location
  let lastPos = null;   // {lat, lng, accuracy, time}
  let watchId = null;
  // Idle: a light, battery-friendly watch (enough to know who is nearby).
  // Sharing: a precise watch, so every update uses a fresh GPS reading without waiting.
  function startWatch(precise) {
    if (!navigator.geolocation) return;
    if (watchId !== null) navigator.geolocation.clearWatch(watchId);
    watchId = navigator.geolocation.watchPosition(
      (p) => { lastPos = { lat: p.coords.latitude, lng: p.coords.longitude, accuracy: p.coords.accuracy, time: Date.now() }; },
      () => { /* stay quiet: SOS tells the user if it needs a location */ },
      { enableHighAccuracy: !!precise, maximumAge: precise ? 2000 : 15000, timeout: 30000 }
    );
  }
  startWatch(false);
  function bestKnown() {
    try { if (typeof meLastFix !== "undefined" && meLastFix && (!lastPos || meLastFix.time > lastPos.time)) return { lat: meLastFix.lat, lng: meLastFix.lng, accuracy: null, time: meLastFix.time }; } catch (e) { /* none */ }
    return lastPos;
  }
  function getLocation() {
    return new Promise((resolve, reject) => {
      const fallback = () => {
        const k = bestKnown();
        if (k && Date.now() - k.time < 60000) return resolve(k);
        reject(new Error("Couldn't get your location. Turn on location for this page and try again."));
      };
      if (lastPos && Date.now() - lastPos.time < 8000) return resolve(lastPos);   // fresh enough: no waiting
      if (!navigator.geolocation) return fallback();
      navigator.geolocation.getCurrentPosition(
        (p) => resolve({ lat: p.coords.latitude, lng: p.coords.longitude, accuracy: p.coords.accuracy, time: Date.now() }),
        fallback,
        { enableHighAccuracy: true, timeout: 9000, maximumAge: 4000 }
      );
    });
  }

  // ------------------------------------------------------------------ sharing
  let type = "accident";
  let updateTimer = null;
  let lastSent = null;
  let failures = 0;

  function setMsg(text, error) {
    const m = $("sos-msg");
    m.hidden = !text; m.textContent = text || ""; m.className = "sos-msg" + (error ? " error" : "");
  }
  function showMode(sharing) {
    $("sos-idle").hidden = sharing; $("sos-live").hidden = !sharing;
    fab.classList.toggle("active", sharing);
    startWatch(sharing);
    fab.innerHTML = sharing ? "SOS<small>LIVE</small>" : "SOS";
  }
  function liveText() {
    if (!lastSent) return "Sending...";
    const s = Math.max(0, Math.round((Date.now() - lastSent) / 1000));
    return `People within 1 km and the admin can see where you are. Last update ${s < 5 ? "just now" : s + " s ago"}.`;
  }
  setInterval(() => { if (!$("sos-live").hidden) $("sos-live-text").textContent = liveText(); }, 2000);

  function stopSharing(message) {
    clearInterval(updateTimer); updateTimer = null;
    store.del(KEY_ALERT); lastSent = null; failures = 0;
    showMode(false);
    if (message) setMsg(message, false);
  }

  async function sendUpdate(first) {
    const alertId = store.get(KEY_ALERT);
    let loc;
    try { loc = await getLocation(); } catch (err) {
      failures++; if (first) throw err;
      setMsg("Can't get your location right now. Still trying...", true); return;
    }
    try {
      const body = { lat: loc.lat, lng: loc.lng, accuracy: loc.accuracy, type, note: $("sos-note").value.trim() };
      if (alertId) body.alert_id = Number(alertId);
      const a = await api("/reports/sos", { method: "POST", body: JSON.stringify(body) });
      if (a.closed || (a.status && a.status !== "open" && a.status !== "acknowledged")) {
        stopSharing("The admin closed your SOS, so sharing has stopped. Open SOS again if you still need help.");
        return;
      }
      store.set(KEY_ALERT, String(a.alert_id));
      lastSent = Date.now(); failures = 0; setMsg("");
      $("sos-live-text").textContent = liveText();
    } catch (err) {
      failures++;
      if (first) throw err;
      setMsg(failures >= 3 ? "Can't reach the server. Your location is not being shared right now." : "Connection problem. Retrying...", true);
    }
  }

  function beginUpdates() {
    clearInterval(updateTimer);
    updateTimer = setInterval(() => sendUpdate(false), UPDATE_MS);
  }

  $("sos-start").addEventListener("click", async () => {
    const btn = $("sos-start");
    btn.disabled = true; setMsg("Getting your location...", false);
    try {
      await sendUpdate(true);
      showMode(true); setMsg(""); beginUpdates(); loadHelp();
    } catch (err) {
      setMsg(err.message, true);
    } finally {
      btn.disabled = false;
    }
  });

  $("sos-done").addEventListener("click", async () => {
    const id = store.get(KEY_ALERT);
    $("sos-done").disabled = true;
    try { if (id) await api(`/reports/sos/${id}/done`, { method: "POST" }); } catch (err) { /* the 5-minute timeout hides it anyway */ }
    $("sos-done").disabled = false;
    stopSharing("");
    closeSheet();
    toast("SOS ended. You are no longer sharing your location.");
  });

  $("sos-share").addEventListener("click", async () => {
    try {
      const loc = await getLocation();
      const text = `I need help. My location: https://www.google.com/maps?q=${loc.lat},${loc.lng}`;
      if (navigator.share) await navigator.share({ title: "My location", text });
      else if (navigator.clipboard) { await navigator.clipboard.writeText(text); setMsg("Location link copied. Paste it in a message.", false); }
      else setMsg(text, false);
    } catch (err) {
      if (err && err.name !== "AbortError") setMsg(err.message || "Couldn't share.", true);
    }
  });

  $("sos-chips").addEventListener("click", (e) => {
    const b = e.target.closest(".sos-chip"); if (!b) return;
    type = b.dataset.type;
    overlay.querySelectorAll(".sos-chip").forEach((c) => c.classList.toggle("on", c === b));
  });

  function openSheet() { overlay.classList.add("open"); }
  function closeSheet() { overlay.classList.remove("open"); }
  $("sos-close").addEventListener("click", closeSheet);
  $("sos-hide").addEventListener("click", closeSheet);
  overlay.addEventListener("click", (e) => { if (e.target === overlay) closeSheet(); });

  function toast(text) {
    try { if (window.UI && typeof UI.toast === "function") return UI.toast(text, "info", 3500); } catch (e) { /* fall through */ }
    const t = document.createElement("div");
    t.textContent = text;
    t.style.cssText = "position:fixed;left:50%;bottom:30px;transform:translateX(-50%);background:#1f2a44;color:#fff;padding:10px 16px;border-radius:12px;z-index:6000;font:600 .9rem system-ui";
    document.body.appendChild(t); setTimeout(() => t.remove(), 3500);
  }

  // ------------------------------------------------------------------ nearby repair help (sponsored shops) for a breakdown
  async function loadHelp() {
    const box = $("sos-help");
    if (type !== "breakdown") { box.hidden = true; return; }
    const k = bestKnown();
    if (!k) return;
    try {
      const d = await api(`/reports/ads?lat=${k.lat}&lng=${k.lng}&radius=6000&categories=vulcanizing,repair&limit=3`);
      const shops = d.ads || [];
      if (!shops.length) { box.hidden = true; return; }
      box.innerHTML = `<div class="sos-help"><h3>Nearby repair help <small>· sponsored</small></h3>${shops.map((a) => `
        <div class="sos-shop">
          <div class="info"><b>${esc(a.icon)} ${esc(a.name)}</b><span class="sub">${esc(fmtDist(a.distance_m))}${a.hours ? " · " + esc(a.hours) : ""}</span></div>
          ${a.phone ? `<a href="tel:${esc(a.phone)}" data-ad="${esc(a.ad_id)}" data-kind="call">Call</a>` : ""}
          <a class="dir" href="navigate.html?to_lat=${a.latitude}&to_lng=${a.longitude}&to_name=${encodeURIComponent(a.name)}" data-ad="${esc(a.ad_id)}" data-kind="directions" data-lat="${esc(a.latitude)}" data-lng="${esc(a.longitude)}" data-name="${esc(a.name)}">Go</a>
        </div>`).join("")}</div>`;
      box.hidden = false;
      box.querySelectorAll("a[data-kind]").forEach((l) => l.addEventListener("click", () => {
        try { fetch(`${API_BASE_URL}/reports/ads/${l.dataset.ad}/event`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind: l.dataset.kind }), keepalive: true }).catch(() => {}); } catch (e) { /* ignore */ }
      }));
    } catch (e) { box.hidden = true; }
  }

  // ------------------------------------------------------------------ people nearby who need help
  const markers = new Map();        // alert_id -> {halo, dot}
  const dismissed = new Set();
  const announced = new Set();
  let nearby = [];
  let audioCtx = null;

  function beep() {
    try {
      audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.3].forEach((t) => {
        const o = audioCtx.createOscillator(), g = audioCtx.createGain();
        o.type = "square"; o.frequency.value = 760;
        g.gain.setValueAtTime(0.12, audioCtx.currentTime + t);
        g.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + t + 0.22);
        o.connect(g); g.connect(audioCtx.destination); o.start(audioCtx.currentTime + t); o.stop(audioCtx.currentTime + t + 0.25);
      });
    } catch (e) { /* sound is optional */ }
  }

  function popupHtml(a) {
    return `<div class="sos-pop"><b>🆘 ${esc(TYPE_NAMES[a.type] || "Needs help")}</b>
      <div>${esc(fmtDist(a.distance_m))} from you</div>
      ${a.note ? `<div>“${esc(a.note)}”</div>` : ""}
      <div><a target="_blank" rel="noopener" href="https://www.google.com/maps?q=${a.latitude},${a.longitude}">Open in Google Maps</a></div>
      <div style="color:#8a5a00">Only help if it is safe to do so.</div></div>`;
  }

  function syncMarkers() {
    let mapRef = null, leaflet = null;
    try { mapRef = typeof map !== "undefined" ? map : null; leaflet = typeof L !== "undefined" ? L : null; } catch (e) { /* none */ }
    if (!mapRef || !leaflet) return;
    const ids = new Set(nearby.map((a) => a.alert_id));
    for (const [id, m] of markers) {
      if (!ids.has(id)) { mapRef.removeLayer(m.halo); mapRef.removeLayer(m.dot); markers.delete(id); }
    }
    nearby.forEach((a) => {
      const ll = [a.latitude, a.longitude];
      const existing = markers.get(a.alert_id);
      if (existing) { existing.halo.setLatLng(ll); existing.dot.setLatLng(ll); existing.dot.setPopupContent(popupHtml(a)); return; }
      const halo = leaflet.circle(ll, { radius: Math.max(a.accuracy || 0, 40), color: "#d62828", weight: 1, fillColor: "#d62828", fillOpacity: 0.18, interactive: false }).addTo(mapRef);
      const dot = leaflet.circleMarker(ll, { radius: 11, color: "#fff", weight: 3, fillColor: "#d62828", fillOpacity: 1 }).addTo(mapRef).bindPopup(popupHtml(a));
      markers.set(a.alert_id, { halo, dot });
    });
  }

  function renderBanner() {
    const visible = nearby.filter((a) => !dismissed.has(a.alert_id));
    if (!visible.length) { banner.classList.remove("show"); return; }
    const a = visible[0];
    banner.querySelector(".txt").innerHTML = `<b>🆘 ${esc(TYPE_NAMES[a.type] || "Someone")} nearby</b><br>${esc(fmtDist(a.distance_m))} away${visible.length > 1 ? ` · +${visible.length - 1} more` : ""}`;
    banner.dataset.id = a.alert_id;
    banner.classList.add("show");
    placeBanner();
  }

  banner.querySelector(".show-btn").addEventListener("click", () => {
    const a = nearby.find((x) => String(x.alert_id) === banner.dataset.id);
    if (!a) return;
    try {
      if (typeof setFollow === "function") setFollow(false);   // Navigate: stop auto-following so the map can move
      map.setView([a.latitude, a.longitude], 17, { animate: true });
      const m = markers.get(a.alert_id); if (m) m.dot.openPopup();
    } catch (e) { /* the page has no map */ }
  });
  banner.querySelector(".x-btn").addEventListener("click", () => {
    dismissed.add(Number(banner.dataset.id));
    renderBanner();
  });

  async function checkNearby() {
    if (document.hidden) return;
    const k = bestKnown();
    if (!k || Date.now() - k.time > 120000) return;
    try {
      const d = await api(`/reports/sos/nearby?lat=${k.lat}&lng=${k.lng}`);
      nearby = d.alerts || [];
      const fresh = nearby.filter((a) => !announced.has(a.alert_id));
      if (fresh.length) {
        fresh.forEach((a) => announced.add(a.alert_id));
        beep();
        try { if (navigator.vibrate) navigator.vibrate([300, 150, 300]); } catch (e) { /* ignore */ }
      }
      renderBanner();
      syncMarkers();
    } catch (err) { /* quiet: the next check tries again */ }
  }
  setInterval(checkNearby, NEARBY_MS);
  setTimeout(checkNearby, 2500);

  // ------------------------------------------------------------------ pick up where we left off (page reload)
  (async function resume() {
    const id = store.get(KEY_ALERT);
    if (!id) return;
    try {
      const a = await api(`/reports/sos/${id}`);
      if (a.status === "open" || a.status === "acknowledged") {
        showMode(true); beginUpdates(); sendUpdate(false); loadHelp();
      } else {
        stopSharing("");
      }
    } catch (err) {
      store.del(KEY_ALERT);
    }
  })();
})();