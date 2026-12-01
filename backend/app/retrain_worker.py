// Retrain the AI from inside the system (admin only).

const $ = (id) => document.getElementById(id);
const esc = (v) => UI.esc(v);
let timer = null;
let lastState = null;

function goToLogin() { window.location.href = "admin-login.html"; }

async function api(path, options = {}) {
  const resp = await fetch(`${API_BASE_URL}${path}`, { credentials: "include", ...options });
  if (resp.status === 401) { goToLogin(); throw new Error("Not logged in"); }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.error || `Request failed (${resp.status})`);
  return data;
}
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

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

const RUNNING = ["preparing", "training", "evaluating"];

function renderData(d) {
  const r = d.readiness;
  if (RUNNING.includes(d.state) || !r) {
    const ds = d.dataset || {};
    $("data-panel").innerHTML = `<h3>Training photos</h3><p>Using <b>${esc(ds.train ?? "?")}</b> photos to learn from and <b>${esc(ds.val ?? "?")}</b> to test on.</p>`;
    return;
  }
  const perClass = Object.entries(r.per_class || {}).map(([k, v]) => `${esc(k)}: ${esc(v)}`).join(" · ") || "none";
  const skipped = r.skipped || {};
  const skipBits = [];
  if (skipped.no_box) skipBits.push(`${skipped.no_box} without a box`);
  if (skipped.unknown_class) skipBits.push(`${skipped.unknown_class} with a class the model doesn't have`);
  if (skipped.missing_file) skipBits.push(`${skipped.missing_file} with a missing photo`);
  $("data-panel").innerHTML = `
    <h3>Training photos</h3>
    <div class="stat-value">${esc(r.ready ?? 0)}</div>
    <div class="stat-label">selected photos ready to use</div>
    <p class="rt-note">By class: ${perClass}</p>
    <p class="rt-note">Model classes: ${esc((r.classes || []).join(", ") || "-")}</p>
    ${skipBits.length ? `<div class="rt-warn">Not used: ${esc(skipBits.join(", "))}.</div>` : ""}
    ${r.ok ? "" : `<div class="rt-warn">${esc(r.reason || "Not ready yet.")} <a href="admin-dataset.html">Open Dataset</a></div>`}`;
}

function renderRun(d) {
  const running = RUNNING.includes(d.state);
  if (running) {
    const pct = d.state === "evaluating" ? 95 : Math.min(94, Math.round(((d.epoch || 0) / (d.epochs || 1)) * 94));
    $("run-panel").innerHTML = `
      <h3>Retraining is running</h3>
      <div class="rt-bar"><span style="width:${pct}%"></span></div>
      <div>${esc(d.message || "")}</div>
      <p class="rt-note">Device: ${d.device === "cpu" ? "CPU (slower)" : "GPU"}. Keep this page open or come back later. You can leave it running.</p>
      <div class="rt-actions"><button type="button" class="btn-secondary" id="cancel-btn">Stop</button></div>`;
    $("cancel-btn").addEventListener("click", async () => {
      try { UI.toast((await post("/admin/retrain/cancel")).message, "info", 2500); } catch (e) { UI.toast(e.message, "error"); }
      poll();
    });
    return;
  }
  const r = d.readiness || {};
  const presets = d.presets || {};
  const cpu = d.device === "cpu";
  const options = Object.entries(presets).map(([key, p], i) => `
    <label class="rt-preset">
      <input type="radio" name="preset" value="${esc(key)}" ${key === "quick" ? "checked" : ""}>
      <b>${esc(p.label)}</b>
      <small>${esc(p.epochs)} rounds, image size ${esc(p.imgsz)}${p.max_images ? `, up to ${esc(p.max_images)} photos` : ", all photos"}${
        cpu ? (key === "quick" ? " · a few minutes on this computer" : key === "standard" ? " · can take an hour or more on CPU" : " · too slow on CPU, use Colab") : ""}</small>
    </label>`).join("");
  const note = d.state === "failed" ? `<div class="rt-err">${esc(d.error || "Retraining failed.")}</div>`
    : d.state === "cancelled" ? `<div class="rt-warn">${esc(d.message || "Stopped.")}</div>` : "";
  $("run-panel").innerHTML = `
    <h3>Start retraining</h3>
    ${options}
    ${cpu ? '<div class="rt-warn">This computer has no GPU, so only the Quick demo is practical here.</div>' : ""}
    ${note}
    <div class="rt-actions"><button type="button" class="btn-primary" id="start-btn" ${r.ok ? "" : "disabled"}>▶ Start retraining</button></div>`;
  $("start-btn").addEventListener("click", async () => {
    const preset = document.querySelector('input[name="preset"]:checked').value;
    $("start-btn").disabled = true;
    try { await post("/admin/retrain/start", { preset }); UI.toast("Retraining started.", "success", 2500); } catch (e) { UI.toast(e.message, "error", 6000); }
    poll();
  });
}

function scoreBox(title, value, cls) {
  return `<div class="rt-score ${cls || ""}"><div class="stat-label">${esc(title)}</div><b>${esc(Math.round(value * 100))}%</b><span class="stat-label">mAP50</span></div>`;
}

function renderResult(d) {
  const p = $("result-panel");
  if (d.state === "installed") {
    p.hidden = false;
    p.innerHTML = `<h3>✅ New model installed</h3><p>${esc(d.message)}</p>
      <div class="rt-compare">${scoreBox("Before", d.base.map50)}${scoreBox("Now live", d.candidate.map50, "better")}</div>`;
    return;
  }
  if (d.state !== "done" || !d.candidate) { p.hidden = true; return; }
  const diff = d.candidate.map50 - d.base.map50;
  p.hidden = false;
  p.innerHTML = `
    <h3>Result: ${d.better ? "the new model scored as well or better" : "the new model scored lower"}</h3>
    <div class="rt-compare">
      ${scoreBox("Current model", d.base.map50)}
      ${scoreBox("New model", d.candidate.map50, d.better ? "better" : "worse")}
    </div>
    <p>Difference: <b>${diff >= 0 ? "+" : ""}${(diff * 100).toFixed(1)} points</b>. Precision ${esc(Math.round(d.candidate.precision * 100))}%, recall ${esc(Math.round(d.candidate.recall * 100))}%.</p>
    <p class="rt-note">The test photos are few, so treat the scores as a guide. Also try a few real photos after installing.${
      d.better ? "" : " Installing a lower score is not recommended."}</p>
    <div class="rt-actions">
      <button type="button" class="btn-primary" id="install-btn">✔ Install new model</button>
      <button type="button" class="btn-secondary" id="discard-btn">Discard</button>
    </div>`;
  $("install-btn").addEventListener("click", async () => {
    if (!(await UI.confirm("Put the new model live now? The current model is backed up first."))) return;
    try { UI.toast((await post("/admin/retrain/install")).message, "success", 4000); } catch (e) { UI.toast(e.message, "error", 6000); }
    poll();
  });
  $("discard-btn").addEventListener("click", async () => {
    try { await post("/admin/retrain/discard"); } catch (e) { UI.toast(e.message, "error"); }
    poll();
  });
}

function renderHistory(d) {
  const rows = (d.history || []).map((e) => {
    const what = e.type === "rollback" ? "Rolled back" : "Retrained";
    const extra = e.map50 != null ? ` · mAP50 ${Math.round(e.map50 * 100)}%` : "";
    return `<tr><td>${esc((e.date || "").replace("T", " "))}</td><td>${what}${esc(extra)}</td><td>${esc(e.note || "")}</td></tr>`;
  }).join("");
  const backups = d.backups || [];
  $("history-panel").innerHTML = `
    <h3>History</h3>
    ${rows ? `<table class="prio-table" style="width:100%;border-collapse:collapse"><tbody>${rows}</tbody></table>` : '<p class="rt-note">No retraining yet.</p>'}
    <div class="rt-actions">
      <button type="button" class="btn-secondary" id="rollback-btn" ${backups.length && !RUNNING.includes(d.state) ? "" : "disabled"}>↩ Roll back to the previous model</button>
    </div>
    <p class="rt-note">${backups.length} backup${backups.length === 1 ? "" : "s"} saved next to the model file.</p>`;
  $("rollback-btn").addEventListener("click", async () => {
    if (!(await UI.confirm("Go back to the previous model?"))) return;
    try { UI.toast((await post("/admin/retrain/rollback")).message, "success", 4000); } catch (e) { UI.toast(e.message, "error", 6000); }
    poll();
  });
}

async function poll() {
  clearTimeout(timer);
  try {
    const d = await api("/admin/retrain");
    // Don't rebuild the form while the admin is choosing a preset.
    const busy = RUNNING.includes(d.state);
    if (busy || lastState !== d.state || d.state === "done") {
      renderData(d); renderRun(d); renderResult(d); renderHistory(d);
    }
    lastState = d.state;
    if (busy) timer = setTimeout(poll, 2500);
  } catch (err) {
    $("run-panel").innerHTML = `<div class="rt-err">${esc(err.message)}</div>`;
  }
}

$("refresh-btn").addEventListener("click", () => { lastState = null; poll(); });
$("logout-link").addEventListener("click", async (e) => {
  e.preventDefault();
  await fetch(`${API_BASE_URL}/admin/logout`, { method: "POST", credentials: "include" }).catch(() => {});
  goToLogin();
});
checkAuth().then((ok) => { if (ok) poll(); });