/* DocuMind AI web client: a small hash-routed single-page app with no build step. */
"use strict";

const app = document.getElementById("app");
const state = { docTypes: [], health: null, pollTimer: null, objectUrls: [] };

// ------------------------------------------------------------------ utilities

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const titleCase = (s) => String(s || "").replace(/[_-]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
const typeLabel = (key) => (state.docTypes.find((t) => t.key === key) || {}).label || titleCase(key || "unclassified");
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString() : "—");
const fmtNum = (v) => (typeof v === "number" ? v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "—");
const pct = (v) => (typeof v === "number" ? `${Math.round(v * 100)}%` : "—");

function apiKey() { return localStorage.getItem("documind_api_key") || ""; }

async function api(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  if (apiKey()) headers["X-API-Key"] = apiKey();
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.json);
  }
  const res = await fetch(path, Object.assign({}, opts, { headers }));
  if (res.status === 401) {
    const key = prompt("This DocuMind server requires an API key:");
    if (key) { localStorage.setItem("documind_api_key", key); return api(path, opts); }
  }
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body.detail) msg = typeof body.detail === "string" ? body.detail : body.detail.map((d) => d.msg).join("; ");
    } catch (_) { /* not JSON */ }
    throw new Error(msg);
  }
  if (res.status === 204) return null;
  const type = res.headers.get("content-type") || "";
  return type.includes("application/json") ? res.json() : res;
}

function toast(msg, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = `show${isError ? " error" : ""}`;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (el.className = ""), isError ? 6000 : 3000);
}

function statusBadge(status) {
  const cls = { processed: "ok", approved: "ok", needs_review: "warn", rejected: "bad", failed: "bad", processing: "info", queued: "info" }[status] || "";
  const spin = status === "processing" || status === "queued" ? '<span class="spinner"></span> ' : "";
  return `<span class="badge ${cls}" data-testid="status-badge">${spin}${esc(titleCase(status))}</span>`;
}
function validationBadge(v) {
  if (!v) return '<span class="badge">—</span>';
  const cls = { passed: "ok", warnings: "warn", failed: "bad" }[v];
  return `<span class="badge ${cls}">${esc(titleCase(v))}</span>`;
}

function stopPolling() { clearTimeout(state.pollTimer); state.pollTimer = null; }
function releaseUrls() { state.objectUrls.forEach((u) => URL.revokeObjectURL(u)); state.objectUrls = []; }

async function download(path, filename) {
  const res = await api(path);
  const blob = res instanceof Response ? await res.blob() : new Blob([JSON.stringify(res, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ------------------------------------------------------------------ router

const routes = {
  dashboard: renderDashboard,
  upload: renderUpload,
  documents: renderDocuments,
  document: renderDocument,
  queues: renderQueues,
  compare: renderCompare,
  rules: renderRules,
  audit: renderAudit,
};

async function router() {
  stopPolling();
  releaseUrls();
  const [, name = "dashboard", ...rest] = (location.hash || "#/dashboard").split("/");
  const [param, query] = (rest.join("/") || "").split("?");
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.nav === (name === "document" ? "documents" : name)));
  const view = routes[name] || renderDashboard;
  app.innerHTML = '<p class="sub"><span class="spinner"></span> Loading…</p>';
  try {
    await view(decodeURIComponent(param || ""), new URLSearchParams(query || ""));
  } catch (e) {
    app.innerHTML = `<div class="note bad">Could not load this page: ${esc(e.message)}</div>`;
  }
  app.focus({ preventScroll: true });
}
window.addEventListener("hashchange", router);

// ------------------------------------------------------------------ dashboard

function bars(obj, labelFn = titleCase) {
  const entries = Object.entries(obj || {}).sort((a, b) => b[1] - a[1]);
  if (!entries.length) return '<p class="empty">No data yet.</p>';
  const max = Math.max(...entries.map((e) => e[1]));
  return `<div class="bars">${entries.map(([k, v]) => `
    <div class="bar-row"><span>${esc(labelFn(k))}</span>
      <div class="bar-track"><div class="bar-fill" style="width:${(v / max) * 100}%"></div></div>
      <span class="n">${v}</span></div>`).join("")}</div>`;
}

async function renderDashboard() {
  const [stats, recent] = await Promise.all([api("/api/stats"), api("/api/documents?limit=8")]);
  app.innerHTML = `
    <h1>Dashboard</h1>
    <p class="sub">Documents read, extracted, validated and routed by DocuMind.</p>
    <div class="grid kpis">
      <div class="kpi"><div class="label">Documents processed</div><div class="value" data-testid="kpi-total">${stats.total_documents}</div></div>
      <div class="kpi"><div class="label">Awaiting review</div><div class="value" data-testid="kpi-review">${stats.needs_review}</div></div>
      <div class="kpi"><div class="label">Straight-through rate</div><div class="value">${pct(stats.straight_through_rate)}</div></div>
      <div class="kpi"><div class="label">Avg. classification confidence</div><div class="value">${pct(stats.average_confidence)}</div></div>
      <div class="kpi"><div class="label">Est. hours saved</div><div class="value">${stats.estimated_hours_saved}</div></div>
    </div>
    <div class="grid two">
      <div class="panel"><h2>By document type</h2>${bars(stats.by_type, typeLabel)}</div>
      <div class="panel"><h2>By queue</h2>${bars(stats.by_queue)}</div>
      <div class="panel"><h2>By status</h2>${bars(stats.by_status)}</div>
      <div class="panel"><h2>Validation outcome</h2>${bars(stats.by_validation)}</div>
    </div>
    <div class="panel"><h2>Recent documents</h2>${docTable(recent.documents)}</div>`;
  bindRows();
  if (recent.documents.some((d) => d.status === "queued" || d.status === "processing")) {
    state.pollTimer = setTimeout(router, 1500);
  }
}

function docTable(docs) {
  if (!docs.length) return '<p class="empty">No documents yet. <a href="#/upload">Upload some</a> to get started.</p>';
  return `<table data-testid="doc-table"><thead><tr>
      <th>File</th><th>Type</th><th>Confidence</th><th>Validation</th><th>Queue</th><th>Status</th><th>Uploaded</th></tr></thead>
    <tbody>${docs.map((d) => `
      <tr class="clickable" data-href="#/document/${esc(d.id)}" data-testid="doc-row" data-filename="${esc(d.filename)}">
        <td><a href="#/document/${esc(d.id)}">${esc(d.filename)}</a><div class="sub" style="margin:2px 0 0;font-size:12px">${esc(d.summary || d.error || "")}</div></td>
        <td>${d.doc_type ? esc(typeLabel(d.doc_type)) : "—"}</td>
        <td class="num">${pct(d.confidence)}</td>
        <td>${validationBadge(d.validation_status)}</td>
        <td>${d.queue ? `<span class="badge info">${esc(d.queue)}</span>` : "—"}</td>
        <td>${statusBadge(d.status)}</td>
        <td>${esc(fmtDate(d.created_at))}</td>
      </tr>`).join("")}</tbody></table>`;
}

function bindRows() {
  app.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", (e) => {
    if (e.target.closest("a, button, input, select")) return;
    location.hash = tr.dataset.href;
  }));
}

// ------------------------------------------------------------------ upload

async function renderUpload() {
  app.innerHTML = `
    <h1>Upload documents</h1>
    <p class="sub">Invoices, receipts, purchase orders, contracts, bank statements and insurance claims. PDF, Word, text, CSV, and scans or photos (read with OCR).</p>
    <div class="panel">
      <label class="dropzone" id="drop" for="file-input" data-testid="dropzone">
        <strong>Drop files here or click to choose</strong>
        <span class="sub">Up to 25 MB each. Several files at once are fine.</span>
      </label>
      <input type="file" id="file-input" multiple hidden accept=".pdf,.txt,.md,.csv,.docx,.png,.jpg,.jpeg,.webp,.gif,.tif,.tiff,.bmp" data-testid="file-input">
    </div>
    <div class="panel" id="samples-panel" hidden>
      <h2>No documents to hand?</h2>
      <p class="sub" style="margin-bottom:12px">Load a set of sample invoices, contracts, statements, claims and scans, including a few with deliberate errors.</p>
      <button class="primary" id="load-samples" data-testid="load-samples">Try with sample documents</button>
    </div>
    <div class="panel" id="upload-results" hidden><h2>This batch</h2><div id="batch"></div></div>`;
  const drop = document.getElementById("drop");
  const input = document.getElementById("file-input");
  input.addEventListener("change", () => input.files.length && uploadFiles(input.files));
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => e.dataTransfer.files.length && uploadFiles(e.dataTransfer.files));
  api("/api/samples").then((names) => {
    if (!names.length) return;
    document.getElementById("samples-panel").hidden = false;
    document.getElementById("load-samples").addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const body = await api("/api/samples/load", { method: "POST" });
        document.getElementById("upload-results").hidden = false;
        toast(`${body.documents.length} sample documents loaded. Processing…`);
        pollBatch(body.documents.map((d) => d.id));
      } catch (err) { toast(err.message, true); e.target.disabled = false; }
    });
  }).catch(() => {});
}

async function uploadFiles(fileList) {
  const form = new FormData();
  [...fileList].forEach((f) => form.append("files", f));
  const results = document.getElementById("upload-results");
  results.hidden = false;
  document.getElementById("batch").innerHTML = '<p class="sub"><span class="spinner"></span> Uploading…</p>';
  try {
    const res = await fetch("/api/documents", { method: "POST", body: form, headers: apiKey() ? { "X-API-Key": apiKey() } : {} });
    const body = await res.json();
    if (body.rejected && body.rejected.length) {
      toast(body.rejected.map((r) => `${r.filename}: ${r.reason}`).join(" "), true);
    }
    if (!res.ok && !(body.documents || []).length) {
      document.getElementById("batch").innerHTML = `<div class="note bad" data-testid="upload-error">${esc(body.detail || "Upload failed")}</div>`;
      return;
    }
    const ids = body.documents.map((d) => d.id);
    toast(`${ids.length} document${ids.length === 1 ? "" : "s"} uploaded. Processing…`);
    pollBatch(ids);
  } catch (e) {
    toast(`Upload failed: ${e.message}`, true);
  }
}

async function pollBatch(ids) {
  const docs = await Promise.all(ids.map((id) => api(`/api/documents/${id}`)));
  const batch = document.getElementById("batch");
  if (!batch) return;
  batch.innerHTML = docTable(docs);
  bindRows();
  if (docs.some((d) => d.status === "queued" || d.status === "processing")) {
    state.pollTimer = setTimeout(() => pollBatch(ids), 1000);
  }
}

// ------------------------------------------------------------------ documents list

async function renderDocuments(_, params) {
  const qs = new URLSearchParams();
  ["status", "queue", "doc_type", "q"].forEach((k) => params.get(k) && qs.set(k, params.get(k)));
  qs.set("limit", "200");
  const [data, queues] = await Promise.all([api(`/api/documents?${qs}`), api("/api/queues")]);
  const opt = (val, label, cur) => `<option value="${esc(val)}" ${val === cur ? "selected" : ""}>${esc(label)}</option>`;
  app.innerHTML = `
    <h1>Documents</h1>
    <p class="sub">${data.total} document${data.total === 1 ? "" : "s"}${qs.toString().length > 9 ? " match these filters" : ""}.</p>
    <form class="filters" id="filters">
      <input name="q" placeholder="Search file, summary or values" value="${esc(params.get("q") || "")}" data-testid="search">
      <select name="doc_type">${opt("", "All types", params.get("doc_type") || "")}${state.docTypes.map((t) => opt(t.key, t.label, params.get("doc_type"))).join("")}</select>
      <select name="status">${opt("", "All statuses", params.get("status") || "")}${["queued", "processing", "processed", "needs_review", "approved", "rejected", "failed"].map((s) => opt(s, titleCase(s), params.get("status"))).join("")}</select>
      <select name="queue">${opt("", "All queues", params.get("queue") || "")}${queues.map((q) => opt(q.queue, q.queue, params.get("queue"))).join("")}</select>
      <button type="submit">Filter</button>
      <button type="button" id="export-csv">Export CSV</button>
    </form>
    <div class="panel" style="padding:0;overflow:auto">${docTable(data.documents)}</div>`;
  bindRows();
  document.getElementById("filters").addEventListener("submit", (e) => {
    e.preventDefault();
    const f = new URLSearchParams(new FormData(e.target));
    [...f.keys()].forEach((k) => !f.get(k) && f.delete(k));
    location.hash = `#/documents/?${f}`;
  });
  document.getElementById("filters").querySelectorAll("select").forEach((s) => s.addEventListener("change", () => s.form.requestSubmit()));
  document.getElementById("export-csv").addEventListener("click", () => {
    const f = new URLSearchParams(qs); f.delete("limit"); f.delete("q");
    download(`/api/export.csv?${f}`, "documind-export.csv").catch((e) => toast(e.message, true));
  });
  if (data.documents.some((d) => d.status === "queued" || d.status === "processing")) state.pollTimer = setTimeout(router, 1500);
}

// ------------------------------------------------------------------ document detail

function fieldInput(f, value, conf) {
  const missing = value === null || value === undefined || value === "" || (Array.isArray(value) && !value.length);
  const cls = ["field", f.type === "line_items" || f.type === "list" ? "wide" : "", missing && f.required ? "missing" : "", conf > 0 && conf < 0.7 ? "low" : ""].join(" ");
  const confTag = missing ? (f.required ? '<span class="badge bad conf">missing</span>' : "") :
    `<span class="badge conf ${conf >= 0.9 ? "ok" : conf >= 0.7 ? "" : "warn"}">${pct(conf)}</span>`;
  const label = `<label for="f-${f.name}">${esc(f.label)}${f.required ? " *" : ""}${confTag}</label>`;
  if (f.type === "line_items") return `<div class="${cls}">${label}${lineItemsTable(value || [])}</div>`;
  if (f.type === "boolean") {
    const v = value === true ? "true" : value === false ? "false" : "";
    return `<div class="${cls}">${label}<select id="f-${f.name}" data-field="${f.name}" data-type="boolean">
      <option value="" ${v === "" ? "selected" : ""}>Unknown</option><option value="true" ${v === "true" ? "selected" : ""}>Yes</option><option value="false" ${v === "false" ? "selected" : ""}>No</option></select></div>`;
  }
  const display = Array.isArray(value) ? value.join("; ") : value ?? "";
  const type = f.type === "date" ? "date" : f.type === "number" ? "number" : "text";
  const step = f.type === "number" ? ' step="any"' : "";
  const ph = f.type === "list" ? ' placeholder="Separate entries with ;"' : "";
  return `<div class="${cls}">${label}<input id="f-${f.name}" type="${type}"${step}${ph} data-field="${f.name}" data-type="${f.type}" value="${esc(display)}"></div>`;
}

function lineItemsTable(items) {
  const row = (it = {}) => `<tr>
      <td><input data-li="description" value="${esc(it.description ?? "")}"></td>
      <td><input data-li="quantity" type="number" step="any" value="${esc(it.quantity ?? "")}"></td>
      <td><input data-li="unit_price" type="number" step="any" value="${esc(it.unit_price ?? "")}"></td>
      <td><input data-li="amount" type="number" step="any" value="${esc(it.amount ?? "")}"></td>
      <td><button type="button" class="danger" data-remove-li title="Remove line">×</button></td></tr>`;
  return `<table class="line-items" data-testid="line-items"><thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th><th></th></tr></thead>
    <tbody>${items.map(row).join("")}</tbody></table>
    <button type="button" id="add-li" style="margin-top:6px">+ Add line</button>
    <template id="li-template">${row()}</template>`;
}

function collectFields(schema) {
  const out = {};
  for (const f of schema.fields) {
    if (f.type === "line_items") {
      const rows = [...app.querySelectorAll(".line-items tbody tr")].map((tr) => {
        const get = (k) => tr.querySelector(`[data-li="${k}"]`).value;
        const num = (k) => (get(k) === "" ? null : Number(get(k)));
        return { description: get("description"), quantity: num("quantity"), unit_price: num("unit_price"), amount: num("amount") };
      }).filter((r) => r.description || r.amount !== null);
      out[f.name] = rows.length ? rows : null;
      continue;
    }
    const el = app.querySelector(`[data-field="${f.name}"]`);
    if (!el) continue;
    const v = el.value.trim();
    if (f.type === "boolean") out[f.name] = v === "" ? null : v === "true";
    else if (f.type === "number") out[f.name] = v === "" ? null : Number(v);
    else if (f.type === "list") out[f.name] = v ? v.split(";").map((s) => s.trim()).filter(Boolean) : null;
    else out[f.name] = v || null;
  }
  return out;
}

async function renderDocument(id) {
  const doc = await api(`/api/documents/${encodeURIComponent(id)}`);
  if (doc.status === "queued" || doc.status === "processing") {
    app.innerHTML = `<p><a href="#/documents">← Documents</a></p><h1>${esc(doc.filename)}</h1>
      <div class="panel">${statusBadge(doc.status)} DocuMind is reading this document…</div>`;
    state.pollTimer = setTimeout(() => renderDocument(id), 1000);
    return;
  }
  const audit = await api(`/api/documents/${encodeURIComponent(id)}/audit`);
  const schema = doc.schema;
  const issues = doc.validation || [];
  const errors = issues.filter((i) => i.severity === "error").length;
  const notes = (doc.notes || []).map((n) => `<div class="note">${esc(n)}</div>`).join("");
  const isPreviewable = /^(application\/pdf|image\/(png|jpeg|webp|gif|bmp))/.test(doc.media_type || "");
  app.innerHTML = `
    <p><a href="#/documents">← Documents</a></p>
    <div style="display:flex;justify-content:space-between;gap:16px;align-items:flex-start;flex-wrap:wrap">
      <div><h1 data-testid="doc-title">${esc(doc.filename)}</h1>
        <p class="sub">${statusBadge(doc.status)} ${validationBadge(doc.validation_status)} ${doc.queue ? `<span class="badge info" data-testid="doc-queue">${esc(doc.queue)}</span>` : ""}</p></div>
      <div class="actions">
        <button class="success" id="approve" data-testid="approve" ${["approved", "failed"].includes(doc.status) ? "disabled" : ""}>Approve</button>
        <button class="danger" id="reject" data-testid="reject" ${doc.status === "rejected" ? "disabled" : ""}>Reject</button>
        <button id="reprocess">Reprocess</button>
        <button id="export-json">Export JSON</button>
        <button id="export-csv">Export CSV</button>
        <button class="danger" id="delete">Delete</button>
      </div>
    </div>
    ${doc.error ? `<div class="note bad">Processing failed: ${esc(doc.error)}</div>` : ""}
    ${notes}
    <div class="detail">
      <div>
        <div class="panel">
          <h2>Original</h2>
          ${isPreviewable ? '<iframe class="preview" id="preview" title="Original document"></iframe>' : `<pre class="text">${esc(doc.text || "(no text)")}</pre>`}
        </div>
        ${isPreviewable && doc.text ? `<div class="panel"><h2>Extracted text</h2><pre class="text">${esc(doc.text)}</pre></div>` : ""}
      </div>
      <div>
        <div class="panel">
          <h2>Summary</h2>
          <p data-testid="doc-summary" style="margin-top:0">${esc(doc.summary || "—")}</p>
          <dl class="meta">
            <dt>Classified as</dt><dd><span data-testid="doc-type">${esc(typeLabel(doc.doc_type))}</span> · ${pct(doc.confidence)} confidence</dd>
            <dt>Routed by</dt><dd>${esc(doc.routing_rule || "Default queue")}</dd>
            <dt>Engine</dt><dd>${esc(doc.engine || "—")}</dd>
            <dt>Pages</dt><dd>${doc.page_count ?? "—"}</dd>
            ${doc.duplicate_of ? `<dt>Duplicate of</dt><dd><a href="#/document/${esc(doc.duplicate_of)}">${esc(doc.duplicate_of)}</a></dd>` : ""}
            ${doc.reviewed_by ? `<dt>Reviewed by</dt><dd>${esc(doc.reviewed_by)}${doc.review_comment ? ` · “${esc(doc.review_comment)}”` : ""}</dd>` : ""}
          </dl>
        </div>
        <div class="panel">
          <h2>Validation ${errors ? `<span class="badge bad">${errors} error${errors === 1 ? "" : "s"}</span>` : ""}</h2>
          ${issues.length ? `<ul class="issues" data-testid="issues">${issues.map((i) => `<li class="${i.severity}" data-code="${esc(i.code)}">${esc(i.message)}</li>`).join("")}</ul>` : '<p class="badge ok" data-testid="no-issues">All checks passed</p>'}
        </div>
        <form class="panel" id="fields-form">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;gap:10px">
            <h2 style="margin:0">Extracted fields</h2>
            <select id="doc-type-select" style="width:auto" data-testid="doc-type-select">${state.docTypes.map((t) => `<option value="${t.key}" ${t.key === doc.doc_type ? "selected" : ""}>${esc(t.label)}</option>`).join("")}</select>
          </div>
          <div class="field-grid">${schema.fields.map((f) => fieldInput(f, (doc.fields || {})[f.name], (doc.field_confidence || {})[f.name] ?? 0)).join("")}</div>
          <div class="actions" style="margin-top:14px"><button class="primary" type="submit" data-testid="save-fields">Save and re-validate</button></div>
        </form>
        <div class="panel"><h2>Activity</h2><ul class="timeline">${audit.map((a) => `<li><time>${esc(fmtDate(a.created_at))}</time><span><strong>${esc(titleCase(a.action))}</strong> by ${esc(a.actor)}</span></li>`).join("")}</ul></div>
      </div>
    </div>`;

  if (isPreviewable) {
    api(`/api/documents/${doc.id}/file`).then(async (res) => {
      const url = URL.createObjectURL(await res.blob());
      state.objectUrls.push(url);
      const frame = document.getElementById("preview");
      if (frame) frame.src = url;
    }).catch(() => {});
  }

  const form = document.getElementById("fields-form");
  form.addEventListener("click", (e) => {
    if (e.target.id === "add-li") {
      const tpl = document.getElementById("li-template");
      form.querySelector(".line-items tbody").appendChild(tpl.content.cloneNode(true));
    }
    if (e.target.matches("[data-remove-li]")) e.target.closest("tr").remove();
  });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api(`/api/documents/${doc.id}`, { method: "PATCH", json: { fields: collectFields(schema) } });
      toast("Saved. Validation and routing updated.");
      renderDocument(doc.id);
    } catch (err) { toast(err.message, true); }
  });
  document.getElementById("doc-type-select").addEventListener("change", async (e) => {
    if (!confirm(`Reclassify this document as ${typeLabel(e.target.value)}? Fields will be re-mapped to that type.`)) { e.target.value = doc.doc_type; return; }
    try {
      await api(`/api/documents/${doc.id}`, { method: "PATCH", json: { doc_type: e.target.value } });
      toast("Document type changed.");
      renderDocument(doc.id);
    } catch (err) { toast(err.message, true); }
  });
  const act = (btnId, fn) => document.getElementById(btnId).addEventListener("click", async () => {
    try { await fn(); } catch (err) { toast(err.message, true); }
  });
  act("approve", async () => {
    let comment = "";
    if (errors) {
      comment = prompt(`This document has ${errors} validation error(s). Explain why you are approving it anyway:`) || "";
      if (!comment.trim()) return;
    }
    await api(`/api/documents/${doc.id}/approve`, { method: "POST", json: { comment } });
    toast("Document approved.");
    renderDocument(doc.id);
  });
  act("reject", async () => {
    const comment = prompt("Reason for rejecting this document:") || "";
    if (!comment.trim()) return;
    await api(`/api/documents/${doc.id}/reject`, { method: "POST", json: { comment } });
    toast("Document rejected.");
    renderDocument(doc.id);
  });
  act("reprocess", async () => { await api(`/api/documents/${doc.id}/reprocess`, { method: "POST" }); toast("Reprocessing…"); renderDocument(doc.id); });
  act("export-json", () => download(`/api/documents/${doc.id}/export?format=json`, `${doc.filename.replace(/\.[^.]+$/, "")}.json`));
  act("export-csv", () => download(`/api/documents/${doc.id}/export?format=csv`, `${doc.filename.replace(/\.[^.]+$/, "")}.csv`));
  act("delete", async () => {
    if (!confirm(`Delete ${doc.filename}? This removes the file and its extracted data.`)) return;
    await api(`/api/documents/${doc.id}`, { method: "DELETE" });
    toast("Document deleted.");
    location.hash = "#/documents";
  });
}

// ------------------------------------------------------------------ queues

async function renderQueues(name) {
  const queues = await api("/api/queues");
  const current = name || (queues.find((q) => q.open) || queues[0] || {}).queue;
  const docs = current ? (await api(`/api/documents?queue=${encodeURIComponent(current)}&limit=200`)).documents : [];
  app.innerHTML = `
    <h1>Review queues</h1>
    <p class="sub">Routing rules send each processed document to a work queue.</p>
    <div class="grid" style="grid-template-columns:240px 1fr;align-items:start">
      <div class="panel" style="padding:8px">
        ${queues.map((q) => `<a href="#/queues/${encodeURIComponent(q.queue)}" data-testid="queue-link" style="display:flex;justify-content:space-between;padding:8px 10px;border-radius:6px;${q.queue === current ? "background:var(--accent-soft);" : ""}">
          <span>${esc(q.queue)}</span><span class="badge ${q.open ? "warn" : ""}">${q.open}/${q.total}</span></a>`).join("") || '<p class="empty">No queues.</p>'}
      </div>
      <div class="panel" style="padding:0;overflow:auto"><div style="padding:14px 16px 0"><h2>${esc(current || "")}</h2></div>${docTable(docs)}</div>
    </div>`;
  bindRows();
}

// ------------------------------------------------------------------ compare

async function renderCompare(_, params) {
  const { documents } = await api("/api/documents?limit=500");
  const done = documents.filter((d) => !["queued", "processing"].includes(d.status));
  const options = (sel) => done.map((d) => `<option value="${esc(d.id)}" ${d.id === sel ? "selected" : ""}>${esc(d.filename)} (${esc(typeLabel(d.doc_type))})</option>`).join("");
  app.innerHTML = `
    <h1>Compare documents</h1>
    <p class="sub">Spot changes between contract versions, or match an invoice to its purchase order.</p>
    <form class="panel filters" id="compare-form" style="align-items:flex-end">
      <div style="flex:1"><label for="cmp-a">Document A</label><select id="cmp-a" name="a" data-testid="cmp-a">${options(params.get("a"))}</select></div>
      <div style="flex:1"><label for="cmp-b">Document B</label><select id="cmp-b" name="b" data-testid="cmp-b">${options(params.get("b") || (done[1] || {}).id)}</select></div>
      <button class="primary" type="submit" data-testid="cmp-run">Compare</button>
    </form>
    <div id="cmp-result"></div>`;
  document.getElementById("compare-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const a = document.getElementById("cmp-a").value, b = document.getElementById("cmp-b").value;
    const out = document.getElementById("cmp-result");
    try {
      const r = await api("/api/compare", { method: "POST", json: { a, b } });
      out.innerHTML = compareView(r);
    } catch (err) { out.innerHTML = `<div class="note bad">${esc(err.message)}</div>`; }
  });
}

function fmtVal(v) {
  if (v === null || v === undefined || v === "") return '<span class="sub">—</span>';
  if (Array.isArray(v)) return esc(v.join("; "));
  if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString() : fmtNum(v);
  if (typeof v === "boolean") return v ? "Yes" : "No";
  return esc(v);
}

function compareView(r) {
  const changed = r.field_diffs.filter((d) => d.status !== "same").length;
  const match = r.match ? `
    <div class="panel" data-testid="match-panel"><h2>Invoice ↔ purchase order match
      <span class="badge ${{ pass: "ok", partial: "warn", fail: "bad" }[r.match.overall]}" data-testid="match-overall">${esc(titleCase(r.match.overall))}</span></h2>
      <table><thead><tr><th>Check</th><th>Result</th><th>Detail</th></tr></thead><tbody>
      ${r.match.checks.map((c) => `<tr><td>${esc(c.check)}</td><td><span class="badge ${{ pass: "ok", fail: "bad", unknown: "" }[c.status]}">${esc(titleCase(c.status))}</span></td><td>${esc(c.detail)}</td></tr>`).join("")}
      </tbody></table></div>` : "";
  const diff = r.text_diff.map((ln) => {
    const cls = ln.startsWith("@@") ? "hunk" : ln.startsWith("+") && !ln.startsWith("+++") ? "add" : ln.startsWith("-") && !ln.startsWith("---") ? "del" : "";
    return cls ? `<span class="${cls}">${esc(ln)}</span>` : `${esc(ln)}\n`;
  }).join("");
  return `
    <div class="grid kpis">
      <div class="kpi"><div class="label">Text similarity</div><div class="value" data-testid="similarity">${pct(r.text_similarity)}</div></div>
      <div class="kpi"><div class="label">Fields changed</div><div class="value" data-testid="fields-changed">${changed}</div></div>
      <div class="kpi"><div class="label">Lines added / removed</div><div class="value">+${r.lines_added} / −${r.lines_removed}</div></div>
    </div>
    ${r.same_type ? "" : `<div class="note">These are different document types (${esc(typeLabel(r.a.doc_type))} and ${esc(typeLabel(r.b.doc_type))}).</div>`}
    ${match}
    <div class="panel" style="padding:0;overflow:auto"><div style="padding:14px 16px 0"><h2>Field differences</h2></div>
      <table data-testid="field-diffs"><thead><tr><th>Field</th><th>${esc(r.a.filename)}</th><th>${esc(r.b.filename)}</th><th></th></tr></thead><tbody>
      ${r.field_diffs.map((d) => `<tr class="${d.status !== "same" ? "changed" : ""}"><td>${esc(d.label)}</td><td>${fmtVal(d.a)}</td><td>${fmtVal(d.b)}</td><td>${d.status === "same" ? '<span class="badge ok">Same</span>' : '<span class="badge warn">Changed</span>'}</td></tr>`).join("")}
      </tbody></table></div>
    <div class="panel"><h2>Text changes</h2><div class="diff">${diff || "No text differences."}</div></div>`;
}

// ------------------------------------------------------------------ rules

async function renderRules() {
  const { rules, operators, fields } = await api("/api/rules");
  app.innerHTML = `
    <h1>Routing rules</h1>
    <p class="sub">Rules run in priority order (lowest first). The first rule whose conditions all match picks the queue; otherwise documents go to <span class="badge">general-inbox</span>. Changes apply to newly processed or edited documents.</p>
    <div class="panel" style="padding:0;overflow:auto">
      <table data-testid="rules-table"><thead><tr><th>Priority</th><th>Name</th><th>Conditions</th><th>Queue</th><th>Enabled</th><th></th></tr></thead><tbody>
      ${rules.map((r) => `<tr data-rule="${esc(r.id)}">
        <td class="num">${r.priority}</td><td>${esc(r.name)}</td>
        <td>${r.conditions.map((c) => `<code>${esc(c.field)} ${esc(c.op)} ${esc(c.value ?? "")}</code>`).join("<br>")}</td>
        <td><span class="badge info">${esc(r.queue)}</span></td>
        <td><input type="checkbox" data-toggle="${esc(r.id)}" ${r.enabled ? "checked" : ""} style="width:auto" aria-label="Enabled"></td>
        <td><div class="actions"><button data-edit="${esc(r.id)}">Edit</button><button class="danger" data-del="${esc(r.id)}">Delete</button></div></td></tr>`).join("")}
      </tbody></table>
    </div>
    <form class="panel" id="rule-form" data-testid="rule-form">
      <h2 id="rule-form-title">New rule</h2>
      <input type="hidden" name="id">
      <div class="grid" style="grid-template-columns:2fr 1fr 1fr;gap:12px;margin-bottom:12px">
        <div><label for="r-name">Name</label><input id="r-name" name="name" required data-testid="rule-name"></div>
        <div><label for="r-queue">Queue</label><input id="r-queue" name="queue" required list="queue-list" data-testid="rule-queue"></div>
        <div><label for="r-priority">Priority</label><input id="r-priority" name="priority" type="number" value="25" data-testid="rule-priority"></div>
      </div>
      <datalist id="queue-list">${[...new Set(rules.map((r) => r.queue))].map((q) => `<option value="${esc(q)}">`).join("")}</datalist>
      <datalist id="field-list">${fields.map((f) => `<option value="${esc(f)}">`).join("")}</datalist>
      <label>Conditions (all must match)</label>
      <div id="conds"></div>
      <div class="actions"><button type="button" id="add-cond">+ Condition</button>
        <button class="primary" type="submit" data-testid="rule-save">Save rule</button>
        <button type="button" id="rule-reset">Clear</button></div>
    </form>`;

  const conds = document.getElementById("conds");
  const condRow = (c = { field: "doc_type", op: "eq", value: "" }) => {
    const div = document.createElement("div");
    div.className = "cond-row";
    div.innerHTML = `<input list="field-list" data-c="field" value="${esc(c.field)}" aria-label="Field">
      <select data-c="op" aria-label="Operator">${operators.map((o) => `<option ${o === c.op ? "selected" : ""}>${o}</option>`).join("")}</select>
      <input data-c="value" value="${esc(c.value ?? "")}" aria-label="Value"><button type="button" class="danger" aria-label="Remove condition">×</button>`;
    div.querySelector("button").addEventListener("click", () => div.remove());
    conds.appendChild(div);
  };
  const form = document.getElementById("rule-form");
  const reset = () => { form.reset(); form.id.value = ""; conds.innerHTML = ""; condRow(); document.getElementById("rule-form-title").textContent = "New rule"; };
  reset();
  document.getElementById("add-cond").addEventListener("click", () => condRow());
  document.getElementById("rule-reset").addEventListener("click", reset);
  const byId = Object.fromEntries(rules.map((r) => [r.id, r]));
  const save = async (id, body) => {
    await api(id ? `/api/rules/${id}` : "/api/rules", { method: id ? "PUT" : "POST", json: body });
  };
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const conditions = [...conds.children].map((row) => {
      let value = row.querySelector('[data-c="value"]').value.trim();
      if (value !== "" && !isNaN(Number(value))) value = Number(value);
      return { field: row.querySelector('[data-c="field"]').value.trim(), op: row.querySelector('[data-c="op"]').value, value };
    });
    try {
      await save(form.id.value, { name: form.name.value, queue: form.queue.value, priority: Number(form.priority.value || 100), enabled: true, conditions });
      toast("Rule saved.");
      renderRules();
    } catch (err) { toast(err.message, true); }
  });
  app.querySelectorAll("[data-edit]").forEach((b) => b.addEventListener("click", () => {
    const r = byId[b.dataset.edit];
    form.id.value = r.id; form.name.value = r.name; form.queue.value = r.queue; form.priority.value = r.priority;
    conds.innerHTML = ""; r.conditions.forEach(condRow);
    document.getElementById("rule-form-title").textContent = `Edit rule: ${r.name}`;
    form.scrollIntoView({ behavior: "smooth" });
  }));
  app.querySelectorAll("[data-del]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm(`Delete rule “${byId[b.dataset.del].name}”?`)) return;
    try { await api(`/api/rules/${b.dataset.del}`, { method: "DELETE" }); toast("Rule deleted."); renderRules(); } catch (err) { toast(err.message, true); }
  }));
  app.querySelectorAll("[data-toggle]").forEach((cb) => cb.addEventListener("change", async () => {
    const r = byId[cb.dataset.toggle];
    try { await save(r.id, { ...r, enabled: cb.checked }); toast(cb.checked ? "Rule enabled." : "Rule disabled."); } catch (err) { toast(err.message, true); cb.checked = !cb.checked; }
  }));
}

// ------------------------------------------------------------------ audit

async function renderAudit() {
  const entries = await api("/api/audit?limit=300");
  app.innerHTML = `
    <h1>Audit log</h1>
    <p class="sub">Every upload, extraction, edit, approval and rule change, newest first.</p>
    <div class="panel" style="padding:0;overflow:auto"><table data-testid="audit-table"><thead><tr><th>When</th><th>Action</th><th>Actor</th><th>Document</th><th>Detail</th></tr></thead><tbody>
    ${entries.map((a) => `<tr><td>${esc(fmtDate(a.created_at))}</td><td>${esc(titleCase(a.action))}</td><td>${esc(a.actor)}</td>
      <td>${a.document_id ? `<a href="#/document/${esc(a.document_id)}">${esc(a.document_id)}</a>` : "—"}</td>
      <td><code style="font-size:12px">${esc(a.detail ? JSON.stringify(a.detail).slice(0, 180) : "")}</code></td></tr>`).join("") || '<tr><td colspan="5" class="empty">No activity yet.</td></tr>'}
    </tbody></table></div>`;
}

// ------------------------------------------------------------------ boot

(async function boot() {
  try {
    state.health = await api("/api/health");
    state.docTypes = await api("/api/doc-types");
    const badge = document.getElementById("engine-badge");
    const engine = state.health.engine === "claude" ? "Claude" : "Offline rules (free)";
    const ocr = state.health.ocr ? `on (Tesseract ${state.health.ocr_version || ""})`.replace(" )", ")") : "off (install Tesseract to read scans)";
    badge.innerHTML = `<div>Engine: ${esc(engine)}</div><div>OCR: ${esc(ocr)}</div>`;
    if (state.health.ephemeral_storage) {
      const warn = document.createElement("div");
      warn.className = "banner";
      warn.dataset.testid = "ephemeral-banner";
      warn.textContent = state.health.storage_error
        ? `Saving is not working (${state.health.storage_error}). Changes made now are lost when the server restarts.`
        : "Demo server: uploaded documents are deleted when the server restarts or goes to sleep. Don't upload sensitive documents.";
      document.body.prepend(warn);
    }
  } catch (e) {
    document.getElementById("engine-badge").textContent = `Server unavailable: ${e.message}`;
  }
  router();
})();
