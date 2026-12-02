// O1 supervisor console. Talks to the real API: GET /console/queue, GET /console/cases/{id},
// POST /console/cases/{id}/decision. The API key lives in sessionStorage for this tab only.
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const KEY = "cartnova.console.key";
  let selected = null;

  function getKey() { try { return sessionStorage.getItem(KEY) || ""; } catch (e) { return ""; } }
  function setKey(k) { try { sessionStorage.setItem(KEY, k); } catch (e) { /* private mode: keep in memory */ } memKey = k; }
  let memKey = getKey();

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  const inr = (n) => (n == null ? "—" : "₹" + Number(n).toLocaleString("en-IN"));
  const pill = (v) => (v ? `<span class="pill ${esc(v)}">${esc(String(v).replace(/_/g, " "))}</span>` : "—");

  function toast(msg) {
    const t = $("toast"); t.textContent = msg; t.classList.add("show");
    clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 3500);
  }

  async function api(method, path, body) {
    const res = await fetch(path, {
      method,
      headers: Object.assign({ "X-API-Key": memKey }, body ? { "Content-Type": "application/json" } : {}),
      body: body ? JSON.stringify(body) : undefined,
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* empty body */ }
    if (res.status === 401) { showLogin("The API refused the key. Paste it again."); throw new Error("unauthorised"); }
    if (!res.ok) {
      const d = (data && data.detail) || data || {};
      const msg = (d && (d.message || (Array.isArray(d) && d[0] && d[0].msg))) || `HTTP ${res.status}`;
      throw new Error(msg);
    }
    return data;
  }

  function showLogin(err) {
    $("login").hidden = false; $("main").hidden = true; $("loginErr").textContent = err || "";
  }

  async function loadQueue() {
    const q = await api("GET", "/console/queue");
    const k = q.kpis;
    const tiles = [
      ["Waiting for a person", k.waiting], ["Approvals above ₹5,000", k.approvals], ["Risk reviews", k.risk_reviews],
      ["Evidence requested", k.evidence_requested], ["Cases run", k.cases], ["Resolved with no person", k.auto_resolved],
      ["Refund pending (retrying)", k.refund_pending], ["Refunded", inr(k.refunded_inr)],
    ];
    $("kpis").innerHTML = tiles.map(([l, v]) => `<div class="kpi"><b>${esc(v)}</b><span>${esc(l)}</span></div>`).join("");
    $("queue").innerHTML = q.queue.map((r) =>
      `<tr data-id="${esc(r.id)}"${r.id === selected ? ' class="sel"' : ""}><td>${esc(r.id)}</td><td>${pill(r.status)}</td><td>${esc(r.item || "")}</td><td class="num">${inr(r.amount)}</td><td>${pill(r.risk_band)}</td></tr>`).join("");
    $("queueEmpty").hidden = q.queue.length > 0;
    $("decided").innerHTML = q.decided.map((r) =>
      `<tr data-id="${esc(r.id)}"${r.id === selected ? ' class="sel"' : ""}><td>${esc(r.id)}</td><td>${pill(r.status)}</td><td>${esc(r.item || "")}</td><td class="num">${inr(r.amount)}</td><td>${esc(r.decided_by || (r.status === "ineligible" ? "rules" : "auto"))}</td></tr>`).join("");
  }

  function renderCase(c) {
    const s = c.summary, f = c.facts, p = c.policy || {}, r = c.risk || {}, a = c.approval || {};
    const item = f.item || {};
    const runs = (c.langsmith && c.langsmith.runs) || [];
    const canDecide = c.waiting_for_decision;
    $("caseView").innerHTML = `
      <h2>${esc(s.id)} ${pill(s.status)}</h2>
      <p class="muted">${esc(s.customer_id)} · ${esc(s.order_id)} · opened ${esc(new Date(s.created_at).toLocaleString())}</p>
      <h3>Summary</h3>
      <dl>
        <dt>Item</dt><dd>${esc(item.name || "—")} (${esc(item.category || "—")}, ${esc(item.seller_type || "—")})</dd>
        <dt>Amount</dt><dd>${inr(s.amount)} · ${esc(s.resolution || "—")}${s.amount != null && s.amount > 5000 ? " · above the ₹5,000 limit" : ""}</dd>
        <dt>Reason</dt><dd>${esc(f.reason || "—")}${f.symptom ? " · " + esc(f.symptom) : ""}</dd>
        <dt>Condition</dt><dd>${esc(f.condition || "—")} · ${esc(f.photos)} photo(s)</dd>
        <dt>Delivered</dt><dd>${esc((f.order && f.order.delivered) || "—")}</dd>
        <dt>Route</dt><dd>${esc(c.route || "—")}</dd>
      </dl>
      <h3>Policy basis</h3>
      <dl>
        <dt>Eligible</dt><dd>${esc(p.result || "—")}</dd>
        <dt>Clause</dt><dd>${esc(p.clause || "—")} · policy ${esc(p.policy_version || "—")}</dd>
        <dt>Window</dt><dd>day ${esc(p.days_since_delivery ?? "—")} of ${esc(p.window_days ?? "—")}${p.closes_on ? " · closes " + esc(p.closes_on) : ""}</dd>
        <dt>Policy set</dt><dd><code>${esc(p.policy_set || "—")}</code></dd>
      </dl>
      ${p.citation || p.text ? `<div class="quote">${esc(p.citation || p.text)}</div>` : ""}
      <h3>Risk</h3>
      <dl><dt>Band</dt><dd>${pill(r.band)}${r.score != null ? " · score " + esc(r.score) : ""}</dd>
      <dt>Signals</dt><dd>${(r.signals || []).map(esc).join("<br>") || "—"}</dd></dl>
      ${a.by ? `<h3>Decision</h3><dl><dt>By</dt><dd>${esc(a.by)}</dd><dt>Decision</dt><dd>${esc(a.decision || "")}</dd><dt>Reason</dt><dd>${esc(a.reason || "—")}</dd></dl>` : ""}
      <h3>Decision trace</h3>
      <ol class="trace">${c.trace.map((t) => `<li><span class="actor ${esc(t.actor)}">${esc(t.actor)}</span><div><b>${esc(t.title)}</b><br><span class="muted">${esc(t.detail)}</span></div></li>`).join("")}</ol>
      <h3>LangSmith</h3>
      <p class="muted">${c.langsmith.enabled ? `Project <code>${esc(c.langsmith.project)}</code>. ` : "Tracing is off on this server (no key). "}
        ${runs.map((x) => `<code>${esc(x.stage)}</code>`).join(" ")}
        ${c.langsmith.enabled && runs.length ? `<button class="ghost" id="traceLinks" style="color:var(--brand);border-color:var(--line)">Open traces</button>` : ""}</p>
      <div id="traceOut"></div>
      ${canDecide ? `
      <div class="actions">
        <input id="reason" placeholder="Reason (needed to reject or request evidence; the customer sees it)">
        <button class="ok" data-d="approve">Approve</button>
        <button class="bad" data-d="reject">Reject</button>
        <button class="warn" data-d="request_evidence">Request evidence</button>
      </div>` : ""}`;
    $("caseView").querySelectorAll("button[data-d]").forEach((b) => b.addEventListener("click", () => decide(s.id, b.dataset.d)));
    const tl = $("traceLinks");
    if (tl) tl.addEventListener("click", () => traceLinks(s.id));
  }

  async function traceLinks(id) {
    $("traceOut").textContent = "Looking up links…";
    try {
      const t = await api("GET", `/observability/cases/${encodeURIComponent(id)}/traces?links=true`);
      $("traceOut").innerHTML = t.runs.map((r) => r.link
        ? `<a href="${esc(r.link)}" target="_blank" rel="noopener">${esc(r.stage)} trace</a>`
        : `<span class="muted">${esc(r.stage)}: not uploaded yet</span>`).join(" · ");
    } catch (e) { $("traceOut").textContent = e.message; }
  }

  async function openCase(id) {
    selected = id;
    document.querySelectorAll("tbody tr").forEach((tr) => tr.classList.toggle("sel", tr.dataset.id === id));
    try { renderCase(await api("GET", `/console/cases/${encodeURIComponent(id)}`)); }
    catch (e) { toast(e.message); }
  }

  async function decide(id, decision) {
    const reason = ($("reason") && $("reason").value.trim()) || null;
    const by = $("by").value.trim() || "SUP-DEMO";
    if (decision !== "approve" && !reason) { toast("Add a reason first: the customer sees it."); $("reason").focus(); return; }
    document.querySelectorAll(".actions button").forEach((b) => (b.disabled = true));
    try {
      const c = await api("POST", `/console/cases/${encodeURIComponent(id)}/decision`, { decision, by, reason });
      renderCase(c);
      toast(decision === "approve" ? `Approved. Case is now ${c.summary.status.replace(/_/g, " ")}.` : decision === "reject" ? "Rejected. The customer has been told why." : "Evidence requested from the customer.");
      await loadQueue();
    } catch (e) {
      toast(e.message);
      document.querySelectorAll(".actions button").forEach((b) => (b.disabled = false));
    }
  }

  async function start() {
    if (!memKey) { showLogin(); return; }
    try { await loadQueue(); $("login").hidden = true; $("main").hidden = false; if (selected) openCase(selected); }
    catch (e) { if (e.message !== "unauthorised") toast(e.message); }
  }

  $("keyForm").addEventListener("submit", (e) => { e.preventDefault(); setKey($("key").value.trim()); $("key").value = ""; start(); });
  $("refresh").addEventListener("click", start);
  $("seed").addEventListener("click", async () => {
    try {
      const r = await api("POST", "/console/demo/seed");
      toast("Demo returns loaded: " + r.seeded.map((x) => `${x.journey} ${x.status || x.error}`).join(", "));
      await loadQueue();
    } catch (e) { toast(e.message); }
  });
  $("inject").addEventListener("change", async (e) => {
    try {
      await api("POST", "/demo/inject-payment-timeout", { armed: e.target.value === "timeout" });
      toast(e.target.value === "timeout" ? "The next refund call will time out once." : "Payment API back to normal.");
    } catch (err) { toast(err.message); }
  });
  document.addEventListener("click", (e) => {
    const tr = e.target.closest("tbody tr[data-id]");
    if (tr) openCase(tr.dataset.id);
  });
  setInterval(() => { if (!$("main").hidden && document.visibilityState === "visible") loadQueue().catch(() => {}); }, 5000);
  start();
})();
