// Sponsored shop pins (vulcanizing, car wash, vendo wash, ...) on the Map and Navigate pages.
// Loaded automatically by map.js and navigate.js. Needs the page's `map`, Leaflet `L` and `API_BASE_URL`.

(function () {
  if (window.__roadsnapAds) return;
  window.__roadsnapAds = true;

  const PREF_KEY = "roadsnap_show_shops";
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } },
  };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtDist = (m) => (m < 1000 ? `${m} m` : `${(m / 1000).toFixed(1)} km`);

  let mapRef, leaflet;
  try { mapRef = map; leaflet = L; } catch (e) { return; }      // page without a map: nothing to do
  if (!mapRef || !leaflet) return;

  const style = document.createElement("style");
  style.textContent = `
    .ad-pin { width: 34px; height: 34px; border-radius: 10px; background: #0f766e; border: 2.5px solid #fff; box-shadow: 0 2px 8px rgba(0,0,0,.4);
      display: flex; align-items: center; justify-content: center; font-size: 18px; position: relative; }
    .ad-pin::after { content: "AD"; position: absolute; right: -6px; top: -7px; background: #fff; color: #0f766e; font: 800 8px/1 system-ui, sans-serif; border-radius: 6px; padding: 2px 3px; box-shadow: 0 1px 3px rgba(0,0,0,.3); }
    .ad-pin.featured { width: 42px; height: 42px; background: #d4a017; font-size: 22px; border-radius: 12px; }
    .ad-pin.featured::after { color: #9a6f00; }
    .ad-pop { min-width: 190px; font-family: system-ui, sans-serif; }
    .ad-pop .tag { display: inline-block; font-size: 10px; font-weight: 800; letter-spacing: .6px; color: #0f766e; background: #e0f5f2; border-radius: 6px; padding: 2px 6px; }
    .ad-pop .tag.featured { color: #8a5f00; background: #fdf1cf; }
    .ad-pop h4 { margin: 6px 0 2px; font-size: 1rem; }
    .ad-pop .sub { color: #5b6478; font-size: .8rem; }
    .ad-pop .desc { margin: 6px 0; font-size: .85rem; }
    .ad-pop .btns { display: flex; gap: 6px; margin-top: 8px; }
    .ad-pop .btns a { flex: 1; text-align: center; padding: 8px 6px; border-radius: 10px; font-weight: 700; font-size: .85rem; text-decoration: none; color: #fff; background: #0f766e; }
    .ad-pop .btns a.dir { background: #1f2a44; }
    .ad-pop .more { display: block; margin-top: 8px; font-size: .72rem; color: #8a93a6; }
    .ad-toggle { width: 44px; height: 44px; border: 0; border-radius: 12px; background: #fff; font-size: 21px; box-shadow: 0 2px 8px rgba(0,0,0,.3); cursor: pointer; }
    .ad-toggle.off { opacity: .45; }
  `;
  document.head.appendChild(style);

  let showing = store.get(PREF_KEY) !== "0";
  const layer = leaflet.layerGroup();
  const pins = new Map();       // ad_id -> marker
  const viewed = new Set();

  const Toggle = leaflet.Control.extend({
    // The Map page has a filter panel at the top; keep the button clear of it.
    options: { position: document.querySelector(".map-panel") ? "bottomleft" : "topright" },
    onAdd() {
      const b = leaflet.DomUtil.create("button", "ad-toggle" + (showing ? "" : " off"));
      b.type = "button"; b.textContent = "🛞"; b.title = "Show or hide sponsored shops"; b.setAttribute("aria-label", "Show or hide sponsored shops");
      leaflet.DomEvent.disableClickPropagation(b);
      b.addEventListener("click", () => {
        showing = !showing; store.set(PREF_KEY, showing ? "1" : "0");
        b.classList.toggle("off", !showing);
        if (showing) { layer.addTo(mapRef); load(); } else { mapRef.removeLayer(layer); }
      });
      return b;
    },
  });
  new Toggle().addTo(mapRef);
  if (showing) layer.addTo(mapRef);

  function track(id, kind) {
    try { fetch(`${API_BASE_URL}/reports/ads/${id}/event`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind }), keepalive: true }).catch(() => {}); } catch (e) { /* ignore */ }
  }

  function popupHtml(a) {
    const dirUrl = `navigate.html?to_lat=${a.latitude}&to_lng=${a.longitude}&to_name=${encodeURIComponent(a.name)}`;
    return `<div class="ad-pop" data-ad="${esc(a.ad_id)}">
      <span class="tag ${a.featured ? "featured" : ""}">SPONSORED${a.featured ? " · FEATURED" : ""}</span>
      <h4>${esc(a.icon)} ${esc(a.name)}</h4>
      <div class="sub">${esc(a.category_label)}${a.distance_m != null ? ` · ${esc(fmtDist(a.distance_m))} away` : ""}</div>
      ${a.address ? `<div class="sub">${esc(a.address)}</div>` : ""}
      ${a.hours ? `<div class="sub">Open: ${esc(a.hours)}</div>` : ""}
      ${a.description ? `<div class="desc">${esc(a.description)}</div>` : ""}
      <div class="btns">
        ${a.phone ? `<a class="call" href="tel:${esc(a.phone)}" data-kind="call">📞 Call</a>` : ""}
        <a class="dir" href="${esc(dirUrl)}" data-kind="directions" data-lat="${esc(a.latitude)}" data-lng="${esc(a.longitude)}" data-name="${esc(a.name)}">🧭 Directions</a>
      </div>
      <a class="more" href="advertise.html">Advertise your shop here</a>
    </div>`;
  }

  function addPin(a) {
    const size = a.featured ? 42 : 34;
    const marker = leaflet.marker([a.latitude, a.longitude], {
      icon: leaflet.divIcon({ className: "", html: `<div class="ad-pin${a.featured ? " featured" : ""}">${esc(a.icon)}</div>`, iconSize: [size, size], iconAnchor: [size / 2, size / 2] }),
      zIndexOffset: a.featured ? -50 : -100,
      title: a.name,
    }).bindPopup(popupHtml(a));
    marker.on("popupopen", (e) => {
      if (!viewed.has(a.ad_id)) { viewed.add(a.ad_id); track(a.ad_id, "view"); }
      const el = e.popup.getElement();
      if (el) el.querySelectorAll("a[data-kind]").forEach((link) => link.addEventListener("click", () => track(a.ad_id, link.dataset.kind)));
    });
    marker.addTo(layer);
    pins.set(a.ad_id, marker);
  }

  async function load() {
    if (!showing) return;
    const c = mapRef.getCenter();
    const b = mapRef.getBounds();
    const radius = Math.round(Math.min(10000, Math.max(1500, c.distanceTo(b.getNorthEast()))));
    try {
      const resp = await fetch(`${API_BASE_URL}/reports/ads?lat=${c.lat}&lng=${c.lng}&radius=${radius}&limit=40`);
      if (!resp.ok) return;
      const data = await resp.json();
      const ids = new Set((data.ads || []).map((a) => a.ad_id));
      for (const [id, m] of pins) if (!ids.has(id)) { layer.removeLayer(m); pins.delete(id); }
      (data.ads || []).forEach((a) => { if (!pins.has(a.ad_id)) addPin(a); });
    } catch (e) { /* offline or server busy: keep what is on the map */ }
  }

  let timer = null;
  mapRef.on("moveend", () => { clearTimeout(timer); timer = setTimeout(load, 700); });
  setTimeout(load, 800);
})();