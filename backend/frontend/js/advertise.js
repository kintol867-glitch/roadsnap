// Advertise on RoadSnap: place a pin, pick a plan, pay with GCash / Maya, then follow your ad with a private link.

const app = document.getElementById("app");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const peso = (n) => "₱" + Number(n).toLocaleString("en-PH", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
const TOKEN_KEY = "roadsnap_ad_token";
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } },
};
const params = new URLSearchParams(location.search);
let config = null;

async function api(path, options = {}) {
  const resp = await fetch(`${API_BASE_URL}${path}`, { ...options, headers: { "Content-Type": "application/json", ...(options.headers || {}) } });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) { const e = new Error(data.error || `Request failed (${resp.status})`); e.data = data; throw e; }
  return data;
}
const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body || {}) });
const returnBase = () => location.origin + location.pathname.replace(/\/[^/]*$/, "");

// ---------------------------------------------------------------- new ad form
function renderForm() {
  const plans = config.plans;
  const cats = config.categories;
  const saved = store.get(TOKEN_KEY);
  app.innerHTML = `
    <h1>Put your shop on the RoadSnap map</h1>
    <p class="lead">Riders and drivers see your pin while they ride, with call and directions buttons. Good for vulcanizing, car wash, vendo wash, repair shops and gas stations.</p>
    <ul class="points">
      <li>Your pin shows on the Map and Navigate pages near your shop.</li>
      <li>Featured shops appear first, and to riders who share a <b>breakdown</b> nearby.</li>
      <li>You get a private page with views, calls and direction taps.</li>
    </ul>
    ${saved ? `<div class="notice">You already have an ad. <a href="?token=${esc(saved)}"><b>Open my ad</b></a></div>` : ""}

    <h2>1. Choose a plan</h2>
    <div class="plans" id="plans">
      ${Object.entries(plans).map(([k, p], i) => `
        <label class="plan ${i === 0 ? "on" : ""}" data-plan="${esc(k)}">
          <input type="radio" name="plan" value="${esc(k)}" ${i === 0 ? "checked" : ""}>
          <div><b>${esc(p.label)}</b></div>
          <div class="price">${peso(p.price)} <small>/ ${esc(config.period_days)} days</small></div>
          <ul>${p.features.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>
        </label>`).join("")}
    </div>

    <h2>2. About your shop</h2>
    <div class="field"><label for="f-name">Shop name</label><input id="f-name" maxlength="60" placeholder="Kuya Bert Vulcanizing"></div>
    <div class="row2">
      <div class="field"><label for="f-cat">Type</label><select id="f-cat">${Object.entries(cats).map(([k, c]) => `<option value="${esc(k)}">${esc(c.icon)} ${esc(c.label)}</option>`).join("")}</select></div>
      <div class="field"><label for="f-hours">Open hours</label><input id="f-hours" maxlength="40" placeholder="7am - 9pm daily"></div>
    </div>
    <div class="row2">
      <div class="field"><label for="f-phone">Phone riders can call</label><input id="f-phone" type="tel" inputmode="tel" placeholder="09171234567"></div>
      <div class="field"><label for="f-email">Your email (for your ad link)</label><input id="f-email" type="email" placeholder="you@example.com"></div>
    </div>
    <div class="field"><label for="f-address">Address / landmark</label><input id="f-address" maxlength="120" placeholder="Osmeña Blvd, beside the 7-Eleven"></div>
    <div class="field"><label for="f-desc">Short message (<span id="desc-count">0</span>/120)</label><textarea id="f-desc" rows="2" maxlength="120" placeholder="Flat tire? We fix it fast. Open on holidays."></textarea>
      <div class="hint">No website links please.</div></div>

    <h2>3. Place your pin</h2>
    <div class="hint">Tap the map where your shop is, or press the button to use where you are now.</div>
    <div id="pin-map"></div>
    <button type="button" class="btn-big btn-alt" id="use-loc" style="min-height:42px;margin-top:8px;font-size:.9rem">📍 Use my current location</button>
    <div class="box preview" id="preview"></div>

    <div id="form-msg"></div>
    <button type="button" class="btn-big" id="pay-btn"></button>
    <p class="hint">Ads are checked by the admin before they appear. By paying you confirm the details above are true.</p>
  `;

  let planKey = Object.keys(plans)[0];
  const $ = (id) => document.getElementById(id);
  const pin = { lat: null, lng: null };

  const pinMap = L.map("pin-map").setView([10.3157, 123.8854], 14);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap contributors" }).addTo(pinMap);
  let marker = null;
  function setPin(lat, lng, pan) {
    pin.lat = lat; pin.lng = lng;
    if (!marker) {
      marker = L.marker([lat, lng], { draggable: true }).addTo(pinMap);
      marker.on("dragend", () => { const p = marker.getLatLng(); pin.lat = p.lat; pin.lng = p.lng; });
    } else marker.setLatLng([lat, lng]);
    if (pan) pinMap.setView([lat, lng], 17);
  }
  pinMap.on("click", (e) => setPin(e.latlng.lat, e.latlng.lng, false));
  $("use-loc").addEventListener("click", () => {
    if (!navigator.geolocation) return;
    navigator.geolocation.getCurrentPosition((p) => setPin(p.coords.latitude, p.coords.longitude, true), () => { $("form-msg").innerHTML = '<div class="notice warn">Couldn\'t get your location. Tap the map instead.</div>'; }, { enableHighAccuracy: true, timeout: 10000 });
  });

  function updateButton() {
    const price = plans[planKey].price;
    $("pay-btn").textContent = config.payment_mode === "paymongo" ? `Pay ${peso(price)} with GCash / Maya` : `Continue (${peso(price)})`;
  }
  function updatePreview() {
    const cat = cats[$("f-cat").value];
    $("preview").innerHTML = `<b>Preview</b><div style="margin-top:8px"><span class="ad-pin ${planKey === "featured" ? "featured" : ""}" style="width:${planKey === "featured" ? 42 : 34}px;height:${planKey === "featured" ? 42 : 34}px;background:${planKey === "featured" ? "#d4a017" : "#0f766e"};border-radius:10px;border:2.5px solid #fff;box-shadow:0 2px 8px rgba(0,0,0,.4);display:inline-flex;align-items:center;justify-content:center;font-size:${planKey === "featured" ? 22 : 18}px">${esc(cat.icon)}</span>
      <b>${esc($("f-name").value || "Your shop name")}</b> <span class="hint">${esc(cat.label)}</span><div class="hint">${esc($("f-hours").value)} ${esc($("f-address").value)}</div><div>${esc($("f-desc").value)}</div></div>`;
  }
  app.querySelectorAll(".plan").forEach((el) => el.addEventListener("click", () => {
    planKey = el.dataset.plan;
    app.querySelectorAll(".plan").forEach((x) => x.classList.toggle("on", x === el));
    updateButton(); updatePreview();
  }));
  ["f-name", "f-cat", "f-hours", "f-address", "f-desc"].forEach((id) => $(id).addEventListener("input", () => { $("desc-count").textContent = $("f-desc").value.length; updatePreview(); }));
  updateButton(); updatePreview();

  $("pay-btn").addEventListener("click", async () => {
    const msg = $("form-msg"); msg.innerHTML = "";
    if (pin.lat === null) { msg.innerHTML = '<div class="notice error">Tap the map to place your shop\'s pin.</div>'; return; }
    $("pay-btn").disabled = true;
    const original = $("pay-btn").textContent; $("pay-btn").textContent = "Please wait...";
    try {
      const r = await post("/reports/ads", {
        business_name: $("f-name").value, category: $("f-cat").value, plan: planKey, lat: pin.lat, lng: pin.lng,
        address: $("f-address").value, phone: $("f-phone").value, hours: $("f-hours").value,
        description: $("f-desc").value, email: $("f-email").value, return_base: returnBase(),
      });
      store.set(TOKEN_KEY, r.token);
      if (r.pay.mode === "paymongo") { window.location.href = r.pay.checkout_url; return; }
      location.href = `?token=${r.token}`;
    } catch (err) {
      if (err.data && err.data.token) { store.set(TOKEN_KEY, err.data.token); }
      msg.innerHTML = `<div class="notice error">${esc(err.message)}</div>`;
      $("pay-btn").disabled = false; $("pay-btn").textContent = original;
    }
  });
}

// ---------------------------------------------------------------- manage page (private link)
const STATUS_TEXT = {
  pending_payment: "Waiting for payment",
  pending_review: "Paid. Waiting for the admin to approve your ad",
  active: "Live on the map",
  paused: "Paused by the admin",
  rejected: "Rejected",
  expired: "Expired. Renew to put it back on the map",
};

function renderManage(v, extra) {
  const ad = v.ad;
  const plans = config.plans;
  const manual = v.payment_mode === "manual";
  const needsPay = ["pending_payment", "expired"].includes(v.status);
  const hasSubmitted = v.payments.some((p) => p.status === "submitted");
  app.innerHTML = `
    <h1>${esc(ad.icon)} ${esc(ad.name)}</h1>
    <div><span class="status-pill ${esc(v.status)}">${esc(STATUS_TEXT[v.status] || v.status)}</span></div>
    ${extra || ""}
    ${v.status === "rejected" ? `<div class="notice error">Reason: ${esc(v.reject_reason || "not given")}. Please contact the admin.</div>` : ""}
    ${v.status === "active" ? `<div class="notice ok">Your ad is live. ${v.days_left != null ? `${esc(v.days_left)} day${v.days_left === 1 ? "" : "s"} left.` : ""}</div>` : ""}
    ${v.status === "pending_review" ? '<div class="notice">Thanks! We check every ad before it goes live. This page updates when it is approved.</div>' : ""}

    <div class="stats"><div><b>${esc(v.stats.views)}</b>Views</div><div><b>${esc(v.stats.calls)}</b>Calls</div><div><b>${esc(v.stats.directions)}</b>Directions</div></div>

    ${needsPay || v.status === "active" || v.status === "pending_review" ? `
    <div class="box">
      <b>${needsPay ? "Pay" : "Renew"}</b>
      <div class="plans" style="margin-top:8px" id="plans">
        ${Object.entries(plans).map(([k, p]) => `<label class="plan ${k === ad.plan ? "on" : ""}" data-plan="${esc(k)}"><input type="radio" name="plan" value="${esc(k)}" ${k === ad.plan ? "checked" : ""}>
          <b>${esc(p.label)}</b><div class="price">${peso(p.price)} <small>/ ${esc(config.period_days)} days</small></div></label>`).join("")}
      </div>
      <div id="pay-area"></div>
      <button type="button" class="btn-big" id="pay-btn">${manual ? "Show how to pay" : `Pay with GCash / Maya`}</button>
    </div>` : ""}

    ${manual && (needsPay || hasSubmitted) ? `<div class="box" id="manual-box"></div>` : ""}

    ${v.payments.length ? `<div class="box"><b>Payments</b><table class="pays">${v.payments.map((p) => `<tr><td>${esc(new Date(p.date).toLocaleDateString())}</td><td>${peso(p.amount)}</td><td>${esc(p.method || p.provider)}</td><td>${esc(p.status === "paid" ? "Paid" : p.status === "submitted" ? "Waiting for confirmation" : p.status)}</td></tr>`).join("")}</table></div>` : ""}
    <div class="hint" style="margin-top:14px">Keep this page's link private. It is how you manage your ad.</div>
    <p><a href="advertise.html">← Back</a></p>`;

  let planKey = ad.plan;
  app.querySelectorAll(".plan").forEach((el) => el.addEventListener("click", () => {
    planKey = el.dataset.plan;
    app.querySelectorAll(".plan").forEach((x) => x.classList.toggle("on", x === el));
  }));

  const payBtn = document.getElementById("pay-btn");
  if (payBtn) payBtn.addEventListener("click", async () => {
    payBtn.disabled = true;
    try {
      const r = await post(`/reports/ads/manage/${TOKEN}/pay`, { plan: planKey, return_base: returnBase() });
      if (r.pay.mode === "paymongo") { window.location.href = r.pay.checkout_url; return; }
      showManual(r.pay);
    } catch (err) {
      document.getElementById("pay-area").innerHTML = `<div class="notice error">${esc(err.message)}</div>`;
    }
    payBtn.disabled = false;
  });
  if (manual && (needsPay || hasSubmitted)) showManual({ amount: plans[ad.plan].price, gcash_number: config.gcash_number, gcash_name: config.gcash_name, note: `Use ad number ${ad.ad_id} as the message when you send the payment.` });

  function showManual(info) {
    const box = document.getElementById("manual-box") || document.getElementById("pay-area");
    box.innerHTML = `
      <b>Pay by GCash or Maya</b>
      <p>Send <b>${peso(info.amount)}</b> to <b>${esc(info.gcash_number || "(number not set yet)")}</b>${info.gcash_name ? ` (${esc(info.gcash_name)})` : ""}.<br><span class="hint">${esc(info.note || "")}</span></p>
      <div class="field"><label for="m-ref">Reference number from your receipt</label><input id="m-ref" maxlength="40" placeholder="Example: 1234 567 890"></div>
      <div class="field"><label for="m-method">Paid with</label><select id="m-method"><option value="gcash">GCash</option><option value="maya">Maya</option><option value="other">Other</option></select></div>
      <div id="m-msg"></div>
      <button type="button" class="btn-big" id="m-send">I have paid</button>`;
    document.getElementById("m-send").addEventListener("click", async () => {
      const m = document.getElementById("m-msg"); m.innerHTML = "";
      try { const v2 = await post(`/reports/ads/manage/${TOKEN}/manual`, { reference: document.getElementById("m-ref").value, method: document.getElementById("m-method").value, plan: planKey }); renderManage(v2, '<div class="notice ok">Thanks! The admin will confirm your payment.</div>'); }
      catch (err) { m.innerHTML = `<div class="notice error">${esc(err.message)}</div>`; }
    });
  }
}

let TOKEN = params.get("token");

async function manage() {
  store.set(TOKEN_KEY, TOKEN);
  try {
    let v = await api(`/reports/ads/manage/${TOKEN}`);
    if (params.get("paid") === "1" && config.payment_mode === "paymongo") {
      // Back from the payment page: confirm with PayMongo. A GCash payment can take a few seconds to show up.
      app.innerHTML = '<h1>Confirming your payment...</h1><p class="lead">Please wait a moment.</p>';
      for (let i = 0; i < 8; i++) {
        v = await post(`/reports/ads/manage/${TOKEN}/verify`, {});
        if (v.payments.some((p) => p.status === "paid")) break;
        await new Promise((ok) => setTimeout(ok, 2500));
      }
      history.replaceState(null, "", `?token=${TOKEN}`);
      const paid = v.payments.some((p) => p.status === "paid");
      return renderManage(v, paid ? '<div class="notice ok">Payment received. Thank you!</div>' : '<div class="notice warn">We have not received the payment yet. If you paid, wait a minute and refresh this page.</div>');
    }
    if (params.get("cancelled") === "1") return renderManage(v, '<div class="notice warn">Payment was cancelled. You can try again below.</div>');
    if (v.payment_mode === "paymongo" && v.status === "pending_review") { post(`/reports/ads/manage/${TOKEN}/verify`, {}).catch(() => {}); }
    renderManage(v);
  } catch (err) {
    app.innerHTML = `<h1>Ad not found</h1><div class="notice error">${esc(err.message)}</div><p><a href="advertise.html">Create a new ad</a></p>`;
  }
}

(async function init() {
  try { config = await api("/reports/ads/config"); } catch (err) { app.innerHTML = `<div class="notice error">Can't reach the server. ${esc(err.message)}</div>`; return; }
  if (TOKEN) manage(); else renderForm();
})();