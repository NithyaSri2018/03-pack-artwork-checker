// Simple single-page UI. All permission decisions are made by the server; this only shows state and asks.
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let me = null, users = [], currentCode = null, currentVersion = null, detail = null;

function toast(msg, kind = "err") {
  const t = $("#toast"); t.textContent = msg; t.className = kind; t.style.display = "block";
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.style.display = "none"), 6000);
}
async function api(path, opts = {}) {
  opts.headers = Object.assign({}, opts.headers || {});
  const tok = sessionStorage.getItem("token"); if (tok) opts.headers.Authorization = "Bearer " + tok;
  const r = await fetch(path, opts);
  const ct = r.headers.get("content-type") || "";
  const body = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error((body && body.detail) ? (Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : body.detail) : "Request failed (" + r.status + ")");
  return body;
}
function dur(s) {
  if (s == null) return "–"; s = Math.max(0, Math.round(s));
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  if (d) return `${d}d ${h}h`; if (h) return `${h}h ${m}m`; if (m) return `${m}m ${x}s`; return `${x}s`;
}
const when = (ts) => new Date(ts).toLocaleString();
const STATUS = { READY_TO_PRINT: "Ready to print", IN_REVIEW: "In review", REJECTED: "Rejected", SUPERSEDED: "Superseded" };

// ---------------------------------------------------------------- session
async function loadUsers() {
  users = await api("/api/users");
  const sel = $("#userSelect");
  sel.innerHTML = users.map((u) => `<option value="${u.id}">${esc(u.name)}</option>`).join("");
  const saved = sessionStorage.getItem("uid");
  sel.value = saved && users.some((u) => String(u.id) === saved) ? saved : users[0].id;
  await signIn(+sel.value);
}
async function signIn(id) {
  const r = await api("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ user_id: id }) });
  sessionStorage.setItem("token", r.token); sessionStorage.setItem("uid", id); me = r.user;
  $("#roleBadge").textContent = me.role_label;
  if (detail) renderDetail();
}
$("#userSelect").addEventListener("change", (e) => signIn(+e.target.value).catch((x) => toast(x.message)));

// ---------------------------------------------------------------- list
async function loadList() {
  const rows = await api("/api/artworks");
  const tb = $("#artworkTable tbody");
  $("#emptyList").hidden = rows.length > 0;
  tb.innerHTML = rows.map((a) => `<tr data-code="${esc(a.code)}" class="${a.code === currentCode ? "sel" : ""}">
    <td><b>${esc(a.code)}</b></td><td>${esc(a.product_name || "?")}</td>
    <td>v${a.latest_version}<br><span class="pill ${a.status}">${STATUS[a.status]}</span></td>
    <td>${a.waiting_on ? esc(a.waiting_on) + `<br><span class="muted small">${dur(a.waiting_for_s)}</span>` : a.status === "READY_TO_PRINT" ? "<span class='muted'>done</span>" : "–"}</td></tr>`).join("");
  tb.querySelectorAll("tr").forEach((tr) => tr.addEventListener("click", () => openArtwork(tr.dataset.code)));
}

// ---------------------------------------------------------------- upload / check
function findingsHtml(findings, hotAttr = true) {
  if (!findings.length) return `<div class="ok-note">No problems found by the automated check.</div>`;
  return findings.map((f, i) => `<div class="finding ${f.severity}" data-i="${i}">
      <div class="t"><span class="chip">Rule ${esc(f.rule)}</span>${esc(f.error_type)} <span class="pill ${f.severity}">${f.severity === "FAIL" ? "Problem" : "Please confirm"}</span></div>
      <div class="d">${esc(f.detail.replace(/^Rule [\d.]+:\s*/, ""))}</div>
      <div class="muted small">${f.bbox ? "Shown on the " + f.panel + " panel" : f.panel ? "Expected on the " + f.panel + " panel" : ""}</div></div>`).join("");
}
function overlayHtml(imgUrl, check) {
  const W = check.image.width, H = check.image.height;
  const boxes = check.findings.map((f, i) => f.bbox ? `<div class="box ${f.severity}" data-i="${i}" style="left:${(f.bbox[0] - 4) / W * 100}%;top:${(f.bbox[1] - 3) / H * 100}%;width:${(f.bbox[2] - f.bbox[0] + 8) / W * 100}%;height:${(f.bbox[3] - f.bbox[1] + 6) / H * 100}%"></div>` : "").join("");
  return `<div class="imgwrap"><img src="${imgUrl}" alt="artwork">${boxes}</div>`;
}
function wireHover(root) {
  root.querySelectorAll(".finding").forEach((el) => {
    const on = (v) => { el.classList.toggle("hot", v); root.querySelectorAll(`.box[data-i="${el.dataset.i}"]`).forEach((b) => b.classList.toggle("hot", v)); };
    el.addEventListener("mouseenter", () => on(true)); el.addEventListener("mouseleave", () => on(false));
  });
}
function summaryPill(c) { return `<span class="pill ${c.verdict}">${c.verdict === "PASS" ? "No automated problems" : c.verdict === "FAIL" ? "Not safe to print as is" : "Needs human confirmation"}</span>`; }

$("#uploadForm").addEventListener("submit", async (e) => {
  e.preventDefault(); const btn = $("#uploadBtn"); btn.disabled = true; $("#uploadMsg").textContent = "Reading and checking the artwork… this can take up to a minute.";
  const fd = new FormData(); fd.append("file", $("#file").files[0]); fd.append("artwork_id", $("#artworkId").value);
  try {
    const r = await api("/api/artworks", { method: "POST", body: fd });
    toast(`Uploaded ${r.artwork} as version ${r.version}`, "ok"); $("#uploadMsg").textContent = ""; $("#uploadForm").reset();
    await loadList(); await openArtwork(r.artwork, r.version);
  } catch (x) { toast(x.message); $("#uploadMsg").textContent = ""; } finally { btn.disabled = false; }
});
$("#checkOnlyBtn").addEventListener("click", async () => {
  const f = $("#file").files[0]; if (!f) return toast("Choose an image first.");
  const btn = $("#checkOnlyBtn"); btn.disabled = true; $("#uploadMsg").textContent = "Checking… (nothing is saved)";
  const fd = new FormData(); fd.append("file", f);
  try {
    const c = await api("/api/check", { method: "POST", body: fd });
    const url = URL.createObjectURL(f);
    const p = $("#checkOnlyPanel"); p.hidden = false; $("#detail").hidden = true; $("#welcome").hidden = true;
    p.innerHTML = `<div class="head"><h2>Check only: ${esc(f.name)}</h2>${summaryPill(c)}</div>
      <p class="muted small">Not saved and not submitted for review. Detected product: ${esc(c.product_name || c.detected_name || "unknown")}.</p>
      <div class="cols"><div>${overlayHtml(url, c)}</div><div>${findingsHtml(c.findings)}</div></div>`;
    wireHover(p); $("#uploadMsg").textContent = "";
  } catch (x) { toast(x.message); $("#uploadMsg").textContent = ""; } finally { btn.disabled = false; }
});

// ---------------------------------------------------------------- detail
async function openArtwork(code, version) {
  currentCode = code; detail = await api("/api/artworks/" + encodeURIComponent(code));
  currentVersion = version || detail.latest_version;
  $("#checkOnlyPanel").hidden = true; $("#welcome").hidden = true; $("#detail").hidden = false;
  renderDetail(); loadList();
}
function chainHtml(v) {
  const steps = detail.steps;
  return `<div class="chain">` + steps.map((s, i) => {
    const a = v.approvals[i]; let cls = "", sub = "waiting";
    if (a) { cls = "done"; sub = `✓ ${esc(a.by.name)} · ${dur(a.duration_s)}`; }
    else if (v.rejection && v.rejection.step === s.key) { cls = "rej"; sub = `✗ ${esc(v.rejection.by.name)} · ${dur(v.rejection.duration_s)}`; }
    else if (v.current_step === s.key) { cls = "now"; sub = "their turn now"; }
    else if (v.status === "REJECTED" || v.status === "SUPERSEDED") sub = "not reached";
    return `<div class="step ${cls}"><b>${i + 1}. ${esc(s.label)}</b><small>${sub}</small></div>`;
  }).join("") + `</div>`;
}
function renderDetail() {
  if (!detail) return;
  const v = detail.versions.find((x) => x.version === currentVersion) || detail.versions[detail.versions.length - 1];
  const url = `/api/artworks/${encodeURIComponent(detail.code)}/versions/${v.version}`;
  const finalNote = detail.ready_version ? `Final (ready to print): <b>version ${detail.ready_version}</b>` : "No version is ready to print yet";
  const isLatest = v.version === detail.latest_version;
  const mine = me && v.status === "IN_REVIEW" && isLatest;
  const myTurn = mine && me.role === v.current_step, own = mine && me.id === v.uploaded_by.id;
  let hint = "";
  if (v.status === "IN_REVIEW" && isLatest) {
    hint = myTurn ? (own ? "You uploaded this version, so you cannot approve it." : "It is your turn.") : `Waiting on <b>${esc(v.waiting_on)}</b>. You are signed in as ${esc(me.role_label)}.`;
  }
  const actions = (v.status === "IN_REVIEW" && isLatest) ? `<div class="act"><b>Your review</b> <span class="muted small">${hint}</span>
      ${v.check.verdict === "FAIL" ? `<div class="small" style="color:var(--bad);margin-top:4px">This version has ${v.check.findings.filter((f) => f.severity === "FAIL").length} open automated problem(s). Approving anyway is recorded in the history.</div>` : ""}
      <textarea id="comment" placeholder="Comment (required to reject)"></textarea>
      <div class="row"><button class="ok" id="approveBtn">Approve</button><button class="bad" id="rejectBtn">Reject</button></div></div>` : "";
  const hist = v.approvals.concat(v.rejection ? [v.rejection] : []);
  $("#detail").innerHTML = `
    <div class="head"><div><h2 style="font-size:19px">${esc(detail.code)} · ${esc(detail.product_name || "Unrecognised product")}</h2>
      <div class="muted">${finalNote}</div></div>
      <div style="text-align:right"><span class="pill ${v.status}">v${v.version}: ${STATUS[v.status]}</span>
      ${v.waiting_on ? `<div class="small muted">Waiting on <b>${esc(v.waiting_on)}</b> for ${dur(v.waiting_for_s)}</div>` : ""}
      ${v.total_review_s != null ? `<div class="small muted">Upload to ready: ${dur(v.total_review_s)}</div>` : ""}</div></div>
    <div class="tabs">${detail.versions.map((x) => `<span class="tab ${x.version === v.version ? "active" : ""}" data-v="${x.version}">v${x.version} · ${STATUS[x.status]}</span>`).join("")}</div>
    ${chainHtml(v)}
    <div class="cols" style="margin-top:14px">
      <div>${overlayHtml(url + "/image", v.check)}
        <p class="small muted">Uploaded by ${esc(v.uploaded_by.name)} (${esc(v.uploaded_by.role.replace("_", " "))}) · ${when(v.uploaded_at)}<br>File <code>${esc(v.filename)}</code> · sha256 <code>${esc(v.sha256.slice(0, 16))}…</code></p></div>
      <div><div class="head"><h3 style="margin:0">Automated check</h3>${summaryPill(v.check)}</div>
        <p class="small muted">Rule-based; supports human reviewers and never approves anything itself.</p>
        <div id="findings">${findingsHtml(v.check.findings)}</div>
        <p class="small"><a href="${url}/report.csv">Download report (CSV)</a> · <a href="${url}/report.json">JSON</a></p>
        ${actions}</div></div>
    <h3>Decisions on this version</h3>
    ${hist.length ? `<table><thead><tr><th>Step</th><th>Decision</th><th>By</th><th>When</th><th>Took</th><th>Comment</th></tr></thead><tbody>${hist.map((h) => `<tr><td>${esc(h.label)}</td><td>${h === v.rejection ? "<b style='color:var(--bad)'>Rejected</b>" : "<b style='color:var(--ok)'>Approved</b>"}${h.open_findings_at_approval ? ` <span class="muted small">(with ${h.open_findings_at_approval} open problem(s))</span>` : ""}</td><td>${esc(h.by.name)}</td><td>${when(h.at)}</td><td>${dur(h.duration_s)}</td><td>${esc(h.comment) || "<span class='muted'>–</span>"}</td></tr>`).join("")}</tbody></table>` : `<p class="muted small">No decisions yet.</p>`}
    <h3>Full history (tamper-evident)</h3>
    <table><thead><tr><th>#</th><th>When</th><th>Version</th><th>Event</th><th>By</th><th>Comment</th><th>Seal</th></tr></thead><tbody>${detail.timeline.map((e) => `<tr><td>${e.seq}</td><td>${when(e.ts)}</td><td>v${e.version}</td><td>${e.type === "UPLOADED" ? "Uploaded" : (e.type === "APPROVED" ? "Approved" : "Rejected") + " (" + esc(detail.steps.find((s) => s.key === e.step)?.label || "") + ")"}</td><td>${esc(e.actor)} <span class="muted small">${esc(e.role)}</span></td><td>${esc(e.comment)}</td><td><code>${e.hash}</code></td></tr>`).join("")}</tbody></table>`;
  wireHover($("#detail"));
  $("#detail").querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => { currentVersion = +t.dataset.v; renderDetail(); }));
  const act = async (kind) => {
    try {
      await api(`${url}/${kind}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ comment: $("#comment").value }) });
      toast(kind === "approve" ? "Approved" : "Rejected and sent back to design", "ok");
      detail = await api("/api/artworks/" + encodeURIComponent(currentCode)); renderDetail(); loadList();
    } catch (x) { toast(x.message); }
  };
  if ($("#approveBtn")) { $("#approveBtn").onclick = () => act("approve"); $("#rejectBtn").onclick = () => act("reject"); }
}

// ---------------------------------------------------------------- integrity
$("#verifyBtn").addEventListener("click", async () => {
  const r = await api("/api/audit/verify"); const b = $("#verifyResult"); b.hidden = false;
  b.className = "banner " + (r.ok ? "ok" : "bad");
  b.innerHTML = r.ok ? `History verified: ${r.events_checked} events, chain intact, all uploaded files match what was uploaded. Head seal <code>${r.head.slice(0, 16)}</code>`
    : `<b>History has been tampered with.</b> ` + r.problems.map((p) => `Event #${p.seq}: ${esc(p.problem)}`).join(" · ");
  clearTimeout(b.h); b.h = setTimeout(() => (b.hidden = true), 15000);
});

(async () => { try { await loadUsers(); await loadList(); } catch (x) { toast(x.message); } })();
setInterval(() => { if (currentCode && !$("#detail").hidden) api("/api/artworks/" + encodeURIComponent(currentCode)).then((d) => { const changed = d.timeline.length !== detail.timeline.length; detail = d; if (changed) renderDetail(); }).catch(() => {}); loadList().catch(() => {}); }, 15000);
