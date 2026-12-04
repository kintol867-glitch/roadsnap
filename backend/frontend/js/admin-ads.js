// Sponsored ads (admin only): approve, reject, pause, confirm manual GCash/Maya payments, see revenue.

const $ = (id) => document.getElementById(id);
const esc = (v) => UI.esc(v);
const peso = (n) => "₱" + Number(n || 0).toLocaleString("en-PH", { maximumFractionDigits: 2 });
let filter = "needs_action";
let typing = false;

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

const STATUS = { active: "Live", pending_review: "Needs approval", pending_payment: "Unpaid", paused: "Paused", rejected: "Rejected", expired: "Expired" };

function render(d) {
  const s = d.summary || {};
  $("mode-note").textContent = s.payment_mode === "paymongo"
    ? "Payments: PayMongo (GCash / Maya / card). Paid ads arrive here automatically."
    : "Payments: manual. Owners send money to your GCash and type the reference number. Check your GCash app, then press Confirm payment.";
  $("summary").innerHTML = [
    ["Needs action", s.needs_action ?? 0, "tile-flagged"], ["Live ads", s.active ?? 0, "tile-fixed"],
    ["Expired", s.expired ?? 0, "tile-total"], ["Revenue this month", peso(s.revenue_month), "tile-verified"], ["Revenue total", peso(s.revenue_total), "tile-progress"],
  ].map(([l, v, c]) => `<div class="stat-tile ${c}"><div class="stat-value">${esc(v)}</div><div class="stat-label">${esc(l)}</div></div>`).join("");

  if (!d.ads.length) { $("list").innerHTML = `<div class="ad-empty">${filter === "needs_action" ? "Nothing needs action right now." : "No ads here yet."}</div>`; return; }
  $("list").innerHTML = d.ads.map((a) => {
    const maps = `https://www.google.com/maps?q=${a.latitude},${a.longitude}`;
    const manual = (a.manual_pending || []).map((m) => `
      <div class="manual">💸 Says they paid <b>${esc(peso(m.amount))}</b> by <b>${esc(m.method)}</b>, reference <b>${esc(m.reference)}</b> (${esc(m.plan)} plan)
        <div class="ad-actions"><button type="button" class="btn-fixed" data-act="mark_paid" data-pay="${esc(m.payment_id)}">✔ Confirm payment</button>
        <button type="button" class="btn-flag" data-act="reject_payment" data-pay="${esc(m.payment_id)}">Not received</button></div></div>`).join("");
    const canApprove = a.raw_status === "pending_review";
    return `
    <div class="ad-item ${a.needs_action ? "needs" : ""} ${esc(a.status)}" data-id="${esc(a.ad_id)}">
      <div class="ad-top">
        <span><span class="ad-name">${esc(a.icon)} ${esc(a.name)}</span>
          <span class="pill ${esc(a.status)}">${esc(STATUS[a.status] || a.status)}</span>
          ${a.featured ? '<span class="pill featured">Featured</span>' : ""}</span>
        <span class="ad-meta">Ad #${esc(a.ad_id)} · paid ${esc(peso(a.paid_total))}</span>
      </div>
      <div class="ad-meta">${esc(a.category_label)} · ${esc(a.address)} · ${esc(a.hours)} · <a target="_blank" rel="noopener" href="${esc(maps)}">📍 map</a></div>
      <div class="ad-meta">📞 ${esc(a.phone)} · ✉ ${esc(a.email)}</div>
      ${a.description ? `<div class="ad-meta">“${esc(a.description)}”</div>` : ""}
      <div class="ad-meta">👁 ${esc(a.stats.views)} views · 📞 ${esc(a.stats.calls)} calls · 🧭 ${esc(a.stats.directions)} directions${a.expires_at ? ` · expires ${esc(new Date(a.expires_at).toLocaleDateString())}` : ""}</div>
      ${a.reject_reason ? `<div class="ad-meta">Rejected: ${esc(a.reject_reason)}</div>` : ""}
      ${manual}
      <div class="ad-actions">
        ${canApprove ? '<button type="button" class="btn-fixed" data-act="approve">✔ Approve</button>' : ""}
        ${a.status === "active" ? '<button type="button" class="btn-progress" data-act="pause">Pause</button>' : ""}
        ${a.raw_status === "paused" ? '<button type="button" class="btn-fixed" data-act="resume">Resume</button>' : ""}
        ${a.raw_status !== "rejected" ? `<input type="text" maxlength="200" placeholder="Reason (to reject)" data-reason><button type="button" class="btn-flag" data-act="reject">Reject</button>` : ""}
      </div>
    </div>`;
  }).join("");
}

async function load() {
  try { const d = await api(`/admin/ads?status=${filter}`); if (!typing) render(d); }
  catch (err) { $("list").innerHTML = `<div class="ad-empty">Couldn't load: ${esc(err.message)}</div>`; }
}

$("list").addEventListener("focusin", (e) => { if (e.target.matches("[data-reason]")) typing = true; });
$("list").addEventListener("focusout", () => { typing = false; });
$("list").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-act]");
  if (!btn) return;
  const item = btn.closest(".ad-item");
  const body = { action: btn.dataset.act };
  if (btn.dataset.pay) body.payment_id = Number(btn.dataset.pay);
  if (btn.dataset.act === "reject") body.reason = item.querySelector("[data-reason]").value;
  if (btn.dataset.act === "mark_paid" && !(await UI.confirm("Did you really receive this payment in your GCash/Maya?"))) return;
  btn.disabled = true;
  try { await api(`/admin/ads/${item.dataset.id}`, { method: "PATCH", body: JSON.stringify(body) }); UI.toast("Saved", "success", 1800); }
  catch (err) { UI.toast(err.message, "error", 5000); }
  typing = false;
  load();
});
document.querySelectorAll(".filters button").forEach((b) => b.addEventListener("click", () => {
  filter = b.dataset.f;
  document.querySelectorAll(".filters button").forEach((x) => x.classList.toggle("on", x === b));
  load();
}));
$("refresh-btn").addEventListener("click", load);
$("export-btn").addEventListener("click", () => { window.location.href = `${API_BASE_URL}/admin/ads/export`; });
$("logout-link").addEventListener("click", async (e) => {
  e.preventDefault();
  await fetch(`${API_BASE_URL}/admin/logout`, { method: "POST", credentials: "include" }).catch(() => {});
  goToLogin();
});

checkAuth().then((ok) => { if (ok) { load(); setInterval(load, 15000); } });