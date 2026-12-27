/* DocuMind AI web client: a hash-routed single-page app with no build step. */
"use strict";

const app = document.getElementById("app");
const state = { docTypes: [], roles: [], health: null, me: null, pollTimer: null, objectUrls: [] };

// ------------------------------------------------------------------ utilities

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const titleCase = (s) => String(s || "").replace(/[_-]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
const typeLabel = (key) => (state.docTypes.find((t) => t.key === key) || {}).label || titleCase(key || "unclassified");
const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "—");
const fmtNum = (v) => (typeof v === "number" ? v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "—");
const pct = (v) => (typeof v === "number" ? `${Math.round(v * 100)}%` : "—");
const fmtBytes = (n) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);
const initials = (name) => String(name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("");
const can = (what) => Boolean(state.me && state.me.can && state.me.can[what]);

function timeAgo(iso) {
  if (!iso) return "never";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 30) return `${Math.round(s / 86400)} days ago`;
  return fmtDate(iso);
}

class ApiError extends Error { constructor(msg, status) { super(msg); this.status = status; } }

async function api(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.json);
  }
  const res = await fetch(path, Object.assign({ credentials: "same-origin" }, opts, { headers }));
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body.detail) msg = typeof body.detail === "string" ? body.detail : body.detail.map((d) => d.msg).join("; ");
    } catch (_) { /* not JSON */ }
    if (res.status === 401 && !opts.allow401 && state.me) {
      state.me = null;
      sessionStorage.setItem("documind_after_login", location.hash);
      toast("Your session has ended. Please sign in again.", true);
      location.hash = "#/login";
    }
    throw new ApiError(msg, res.status);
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

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("Copied."); }
  catch (_) {
    const ta = Object.assign(document.createElement("textarea"), { value: text });
    document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); toast("Copied."); } catch (__) { toast("Select the text and copy it.", true); }
    ta.remove();
  }
}

// ------------------------------------------------------------------ dialogs

/** Show a dialog. fields: [{name, label, type, value, required, options:[{value,label}], placeholder, help}].
 *  Resolves to the field values (or true when there are none), or null if cancelled. */
function modal({ title, body = "", fields = [], confirm = "OK", cancel = "Cancel", danger = false, wide = false }) {
  return new Promise((resolve) => {
    const root = document.getElementById("modal-root");
    const previous = document.activeElement;
    const fieldHtml = fields.map((f) => {
      const id = `m-${f.name}`;
      const req = f.required ? " required" : "";
      let input;
      if (f.type === "select") {
        input = `<select id="${id}" name="${f.name}"${req}>${f.options.map((o) => `<option value="${esc(o.value)}" ${o.value === f.value ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select>`;
      } else if (f.type === "textarea") {
        input = `<textarea id="${id}" name="${f.name}" rows="3"${req} placeholder="${esc(f.placeholder || "")}">${esc(f.value || "")}</textarea>`;
      } else {
        input = `<input id="${id}" name="${f.name}" type="${f.type || "text"}" value="${esc(f.value || "")}"${req} placeholder="${esc(f.placeholder || "")}" autocomplete="${f.autocomplete || "off"}">`;
      }
      return `<div class="form-row"><label for="${id}">${esc(f.label)}</label>${input}${f.help ? `<div class="help">${esc(f.help)}</div>` : ""}</div>`;
    }).join("");
    root.innerHTML = `
      <div class="modal-backdrop" data-testid="modal">
        <form class="modal ${wide ? "wide" : ""}" role="dialog" aria-modal="true" aria-labelledby="modal-title" novalidate>
          <h2 id="modal-title">${esc(title)}</h2>
          ${body ? `<div class="modal-body">${body}</div>` : ""}
          ${fieldHtml}
          <div class="modal-error note bad" hidden></div>
          <div class="actions end">
            ${cancel ? `<button type="button" data-cancel>${esc(cancel)}</button>` : ""}
            <button type="submit" class="${danger ? "danger-solid" : "primary"}" data-testid="modal-confirm">${esc(confirm)}</button>
          </div>
        </form>
      </div>`;
    const form = root.querySelector("form");
    const close = (value) => { root.innerHTML = ""; document.removeEventListener("keydown", onKey); if (previous) previous.focus(); resolve(value); };
    const onKey = (e) => { if (e.key === "Escape") close(null); };
    document.addEventListener("keydown", onKey);
    root.querySelector(".modal-backdrop").addEventListener("mousedown", (e) => { if (e.target.classList.contains("modal-backdrop")) close(null); });
    const cancelBtn = root.querySelector("[data-cancel]");
    if (cancelBtn) cancelBtn.addEventListener("click", () => close(null));
    root.querySelectorAll("[data-copy]").forEach((b) => b.addEventListener("click", () => copyText(b.dataset.copy)));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const values = {};
      for (const f of fields) {
        const v = form.elements[f.name].value.trim();
        if (f.required && !v) {
          const err = root.querySelector(".modal-error");
          err.textContent = `${f.label} is required.`; err.hidden = false;
          form.elements[f.name].focus();
          return;
        }
        values[f.name] = v;
      }
      close(fields.length ? values : true);
    });
    (form.querySelector("input, select, textarea") || form.querySelector("[type=submit]")).focus();
  });
}

const confirmBox = (title, body, confirm = "Confirm", danger = false) => modal({ title, body: `<p>${body}</p>`, confirm, danger });

function shareLinkDialog({ title, intro, link, email, subject, message }) {
  const text = `${message}\n\n${link}`;
  const mail = `mailto:${encodeURIComponent(email || "")}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(text)}`;
  const wa = `https://wa.me/?text=${encodeURIComponent(text)}`;
  return modal({
    title, confirm: "Done", cancel: "", wide: true,
    body: `<p>${intro}</p>
      <div class="copy-box"><input readonly value="${esc(link)}" data-testid="share-link" aria-label="Link"><button type="button" data-copy="${esc(link)}">Copy</button></div>
      <div class="actions"><a class="btn" href="${esc(mail)}">Send by email</a><a class="btn" href="${esc(wa)}" target="_blank" rel="noopener">Send on WhatsApp</a></div>`,
  });
}

// ------------------------------------------------------------------ router

const publicRoutes = { "": renderLanding, home: renderLanding, login: renderLogin, signup: renderSignup, invite: renderInvite, reset: renderReset };
const routes = {
  dashboard: renderDashboard, upload: renderUpload, documents: renderDocuments, document: renderDocument,
  queues: renderQueues, compare: renderCompare, rules: renderRules, audit: renderAudit,
  team: renderTeam, settings: renderSettings, account: renderAccount,
};

function parseHash() {
  const [, name = "", ...rest] = (location.hash || "#/").split("/");
  const [param, query] = (rest.join("/") || "").split("?");
  return { name, param: decodeURIComponent(param || ""), params: new URLSearchParams(query || "") };
}

async function router() {
  stopPolling();
  releaseUrls();
  closeMenu();
  document.getElementById("modal-root").innerHTML = "";
  const { name, param, params } = parseHash();
  const isPublic = name in publicRoutes;
  if (!isPublic && !state.me) { sessionStorage.setItem("documind_after_login", location.hash); location.hash = "#/login"; return; }
  if (state.me && (name === "" || name === "home" || name === "login" || name === "signup")) { location.hash = "#/dashboard"; return; }
  document.body.classList.toggle("signed-out", isPublic);
  document.body.classList.remove("booting");
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.nav === (name === "document" ? "documents" : name)));
  document.querySelector(".user-card").classList.toggle("active", name === "account");
  const view = isPublic ? publicRoutes[name] : (routes[name] || renderDashboard);
  app.innerHTML = '<p class="sub loading"><span class="spinner"></span> Loading…</p>';
  try {
    await view(param, params);
  } catch (e) {
    if (e.status === 401) return;
    app.innerHTML = `<div class="note bad">Could not load this page: ${esc(e.message)}</div>`;
  }
  if (!isPublic) refreshMe();
  app.focus({ preventScroll: true });
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", router);

function afterLogin(me) {
  state.me = me;
  applyShell();
  const next = sessionStorage.getItem("documind_after_login");
  sessionStorage.removeItem("documind_after_login");
  const target = next && !/^#\/(login|signup|invite|reset|home)?(\/|$)/.test(next) ? next : "#/dashboard";
  if (location.hash === target) router(); else location.hash = target;
}

async function refreshMe() {
  try { state.me = await api("/api/me", { allow401: true }); applyShell(); } catch (_) { /* handled elsewhere */ }
}

function applyShell() {
  const me = state.me;
  if (!me) return;
  document.getElementById("workspace-name").textContent = me.workspace ? me.workspace.name : "";
  document.getElementById("user-name").textContent = me.user ? me.user.name : "API";
  document.getElementById("user-role").textContent = me.role_label;
  document.getElementById("user-avatar").textContent = initials(me.user && me.user.name);
  const count = document.getElementById("review-count");
  count.textContent = me.needs_review; count.hidden = !me.needs_review;
  document.querySelectorAll("[data-need]").forEach((el) => { el.hidden = !can(el.dataset.need); });
}

// mobile menu
function closeMenu() { document.body.classList.remove("menu-open"); document.getElementById("scrim").hidden = true; document.getElementById("menu-toggle").setAttribute("aria-expanded", "false"); }
document.getElementById("menu-toggle").addEventListener("click", () => {
  const open = !document.body.classList.contains("menu-open");
  document.body.classList.toggle("menu-open", open);
  document.getElementById("scrim").hidden = !open;
  document.getElementById("menu-toggle").setAttribute("aria-expanded", String(open));
});
document.getElementById("scrim").addEventListener("click", closeMenu);
// Clicking the link for the page you're on reloads it (the hash doesn't change, so no hashchange fires).
document.getElementById("sidebar").addEventListener("click", (e) => {
  const a = e.target.closest("a[href^='#/']");
  if (a && a.getAttribute("href") === location.hash) { e.preventDefault(); router(); }
});

document.getElementById("sign-out").addEventListener("click", async () => {
  try { await api("/api/auth/logout", { method: "POST" }); } catch (_) { /* already signed out */ }
  state.me = null;
  location.hash = "#/login";
  toast("You have signed out.");
});

// ------------------------------------------------------------------ public pages

const FEATURES = [
  ["Reads any business document", "Invoices, receipts, purchase orders, contracts, bank statements and insurance claims: PDF, Word, text, and scans or phone photos."],
  ["Extracts the data that matters", "Invoice numbers, totals and line items, contract parties and dates, claim amounts, balances and more, with a confidence score for every value."],
  ["Checks it before anyone pays", "Totals that don't add up, missing PO numbers, overdue dates, auto-renewal clauses, duplicate invoices and claims are flagged automatically."],
  ["Routes work to the right team", "Rules you control send each document to accounts payable, legal, claims, finance or an exceptions queue."],
  ["Compares versions and matches POs", "See exactly what changed between two contract versions, and three-way-match invoices to purchase orders."],
  ["Built for regulated teams", "Private workspaces, roles and permissions, and a complete audit trail of every change, approval and rejection."],
];

function authShell(inner) {
  return `<div class="auth-page"><a class="brand public-brand" href="#/"><span class="brand-mark" aria-hidden="true"></span><span class="brand-name">DocuMind AI</span></a>
    <div class="auth-card">${inner}</div></div>`;
}

async function renderLanding() {
  const open = state.health && state.health.signup_open;
  app.innerHTML = `
    <div class="landing">
      <header class="landing-nav">
        <a class="brand public-brand" href="#/"><span class="brand-mark" aria-hidden="true"></span><span class="brand-name">DocuMind AI</span></a>
        <div class="actions"><a class="btn" href="#/login" data-testid="nav-login">Sign in</a>${open ? '<a class="btn primary" href="#/signup">Create workspace</a>' : ""}</div>
      </header>
      <section class="hero">
        <h1>Stop keying documents by hand.</h1>
        <p>DocuMind reads your invoices, contracts, claims and statements, pulls out the data, checks it against your business rules and sends each one to the right team, with a full audit trail.</p>
        <div class="actions center">${open ? '<a class="btn primary big" href="#/signup" data-testid="cta-signup">Create a free workspace</a>' : ""}<a class="btn big" href="#/login">Sign in</a></div>
        <p class="fine">Free to use · No card needed · Your documents stay private to your workspace</p>
      </section>
      <section class="steps">
        <div><span class="step-n">1</span><h3>Upload</h3><p>Drop in PDFs, Word files, scans or photos, one at a time or hundreds at once.</p></div>
        <div><span class="step-n">2</span><h3>Review the exceptions</h3><p>Clean documents go straight through. Your team only looks at the ones DocuMind flags.</p></div>
        <div><span class="step-n">3</span><h3>Export or approve</h3><p>Approve with one click, or export the extracted data to CSV or JSON for your other systems.</p></div>
      </section>
      <section class="features">${FEATURES.map(([t, d]) => `<div class="feature"><h3>${esc(t)}</h3><p>${esc(d)}</p></div>`).join("")}</section>
      <footer class="landing-foot">DocuMind AI · Intelligent document processing</footer>
    </div>`;
}

function formError(form, msg) {
  const el = form.querySelector(".form-error");
  el.textContent = msg; el.hidden = !msg;
}

async function submitting(form, fn) {
  const btn = form.querySelector("[type=submit]");
  btn.disabled = true;
  formError(form, "");
  try { await fn(); } catch (e) { formError(form, e.message); } finally { btn.disabled = false; }
}

async function renderLogin() {
  const open = state.health && state.health.signup_open;
  app.innerHTML = authShell(`
    <h1>Sign in</h1>
    <p class="sub">Welcome back to DocuMind.</p>
    <form id="login-form" class="stack">
      <div class="form-row"><label for="email">Email</label><input id="email" name="email" type="email" autocomplete="username" required data-testid="login-email"></div>
      <div class="form-row"><label for="password">Password</label><input id="password" name="password" type="password" autocomplete="current-password" required data-testid="login-password"></div>
      <div class="form-error note bad" hidden data-testid="form-error"></div>
      <button class="primary full" type="submit" data-testid="login-submit">Sign in</button>
    </form>
    <p class="fine">Forgot your password? Ask an admin of your workspace to send you a reset link.</p>
    ${open ? '<p class="switch">New to DocuMind? <a href="#/signup">Create a workspace</a></p>' : ""}`);
  const form = document.getElementById("login-form");
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    submitting(form, async () => {
      const me = await api("/api/auth/login", { method: "POST", json: { email: form.email.value, password: form.password.value }, allow401: true });
      toast(`Welcome back, ${me.user.name.split(" ")[0]}.`);
      afterLogin(me);
    });
  });
  form.email.focus();
}

async function renderSignup() {
  if (state.health && !state.health.signup_open) {
    app.innerHTML = authShell(`<h1>Sign-ups are closed</h1><p class="sub">This DocuMind server is invite-only. Ask your administrator to invite you, then open the link they send.</p><a class="btn" href="#/login">Sign in</a>`);
    return;
  }
  const first = state.health && state.health.first_run;
  app.innerHTML = authShell(`
    <h1>Create your workspace</h1>
    <p class="sub">${first ? "You're the first person here: you'll be the owner of this DocuMind server's first workspace." : "Free, and ready in a minute. You can invite your team afterwards."}</p>
    <form id="signup-form" class="stack">
      <div class="form-row"><label for="name">Your name</label><input id="name" name="name" autocomplete="name" required data-testid="signup-name"></div>
      <div class="form-row"><label for="workspace">Company or team name</label><input id="workspace" name="workspace" autocomplete="organization" required placeholder="e.g. Acme Insurance, Finance team" data-testid="signup-workspace"></div>
      <div class="form-row"><label for="email">Work email</label><input id="email" name="email" type="email" autocomplete="email" required data-testid="signup-email"></div>
      <div class="form-row"><label for="password">Password</label><input id="password" name="password" type="password" autocomplete="new-password" minlength="8" required data-testid="signup-password"><div class="help">At least 8 characters.</div></div>
      <div class="form-error note bad" hidden data-testid="form-error"></div>
      <button class="primary full" type="submit" data-testid="signup-submit">Create workspace</button>
    </form>
    <p class="switch">Already have an account? <a href="#/login">Sign in</a></p>`);
  const form = document.getElementById("signup-form");
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    submitting(form, async () => {
      const me = await api("/api/auth/signup", { method: "POST", json: {
        name: form.name.value, workspace: form.workspace.value, email: form.email.value, password: form.password.value } });
      toast(`Welcome to DocuMind, ${me.user.name.split(" ")[0]}!`);
      afterLogin(me);
    });
  });
  form.name.focus();
}

async function renderInvite(token) {
  let info;
  try { info = await api(`/api/links/invite/${encodeURIComponent(token)}`); }
  catch (e) { app.innerHTML = authShell(`<h1>Invitation not valid</h1><p class="sub">${esc(e.message)}</p><p>Ask whoever invited you to send a new link.</p><a class="btn" href="#/login">Sign in</a>`); return; }
  if (info.account_exists) {
    app.innerHTML = authShell(`<h1>You already have an account</h1><p class="sub">${esc(info.email)} already belongs to a DocuMind workspace. Each email address can belong to one workspace; ask ${esc(info.invited_by || "the admin")} to invite a different address.</p><a class="btn" href="#/login">Sign in</a>`);
    return;
  }
  app.innerHTML = authShell(`
    <h1>Join ${esc(info.workspace)}</h1>
    <p class="sub">${esc(info.invited_by || "A teammate")} invited <strong>${esc(info.email)}</strong> to join as <strong>${esc(info.role_label)}</strong>.</p>
    <form id="invite-form" class="stack">
      <div class="form-row"><label for="name">Your name</label><input id="name" name="name" autocomplete="name" required data-testid="invite-name"></div>
      <div class="form-row"><label for="password">Choose a password</label><input id="password" name="password" type="password" autocomplete="new-password" minlength="8" required data-testid="invite-password"><div class="help">At least 8 characters.</div></div>
      <div class="form-error note bad" hidden data-testid="form-error"></div>
      <button class="primary full" type="submit" data-testid="invite-submit">Join workspace</button>
    </form>`);
  const form = document.getElementById("invite-form");
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    submitting(form, async () => {
      const me = await api(`/api/links/invite/${encodeURIComponent(token)}`, { method: "POST", json: { name: form.name.value, password: form.password.value } });
      toast(`Welcome to ${me.workspace.name}!`);
      afterLogin(me);
    });
  });
  form.name.focus();
}

async function renderReset(token) {
  let info;
  try { info = await api(`/api/links/reset/${encodeURIComponent(token)}`); }
  catch (e) { app.innerHTML = authShell(`<h1>Link not valid</h1><p class="sub">${esc(e.message)}</p><p>Ask an admin of your workspace for a new reset link.</p><a class="btn" href="#/login">Sign in</a>`); return; }
  app.innerHTML = authShell(`
    <h1>Choose a new password</h1>
    <p class="sub">For ${esc(info.name)} (${esc(info.email)}).</p>
    <form id="reset-form" class="stack">
      <div class="form-row"><label for="password">New password</label><input id="password" name="password" type="password" autocomplete="new-password" minlength="8" required data-testid="reset-password"><div class="help">At least 8 characters.</div></div>
      <div class="form-error note bad" hidden data-testid="form-error"></div>
      <button class="primary full" type="submit" data-testid="reset-submit">Save password and sign in</button>
    </form>`);
  const form = document.getElementById("reset-form");
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    submitting(form, async () => {
      const me = await api(`/api/links/reset/${encodeURIComponent(token)}`, { method: "POST", json: { password: form.password.value } });
      toast("Password updated.");
      afterLogin(me);
    });
  });
  form.password.focus();
}

// ------------------------------------------------------------------ dashboard

function bars(obj, labelFn = titleCase) {
  const entries = Object.entries(obj || {}).sort((a, b) => b[1] - a[1]);
  if (!entries.length) return '<p class="empty small">No data yet.</p>';
  const max = Math.max(...entries.map((e) => e[1]));
  return `<div class="bars">${entries.map(([k, v]) => `
    <div class="bar-row"><span>${esc(labelFn(k))}</span>
      <div class="bar-track"><div class="bar-fill" style="width:${(v / max) * 100}%"></div></div>
      <span class="n">${v}</span></div>`).join("")}</div>`;
}

async function gettingStarted(stats) {
  if (localStorage.getItem(`documind_hide_start_${state.me.workspace.id}`)) return "";
  const reviewed = (stats.by_status.approved || 0) + (stats.by_status.rejected || 0) > 0;
  let teamDone = false;
  try { teamDone = (await api("/api/team")).members.length > 1; } catch (_) { /* viewers etc. */ }
  const steps = [
    [stats.total_documents > 0, "Upload your first documents", "Drop in a few invoices or contracts, or load the sample set.", can("review") ? "#/upload" : null, "Upload"],
    [reviewed, "Review a flagged document", "Open a document that needs review, correct anything wrong, then approve or reject it.", "#/queues", "Open queues"],
    [teamDone, "Invite your team", "Add reviewers and colleagues so work can be shared.", can("admin") ? "#/team" : null, "Invite"],
  ];
  const done = steps.filter((s) => s[0]).length;
  if (done === steps.length) return "";
  return `<div class="panel start" data-testid="getting-started">
    <div class="start-head"><h2>Get started <span class="badge">${done}/${steps.length} done</span></h2><button class="link-btn" id="hide-start">Hide</button></div>
    <ol class="checklist">${steps.map(([ok, t, d, href, label]) => `<li class="${ok ? "done" : ""}"><span class="tick" aria-hidden="true">${ok ? "✓" : ""}</span>
      <div><strong>${esc(t)}</strong><p>${esc(d)}</p></div>${!ok && href ? `<a class="btn" href="${href}">${label}</a>` : ""}</li>`).join("")}</ol></div>`;
}

async function renderDashboard() {
  const [stats, recent] = await Promise.all([api("/api/stats"), api("/api/documents?limit=8")]);
  const firstName = state.me.user ? state.me.user.name.split(" ")[0] : "";
  const start = await gettingStarted(stats);
  app.innerHTML = `
    <div class="page-head"><div><h1>${firstName ? `Hello, ${esc(firstName)}` : "Dashboard"}</h1>
      <p class="sub">${stats.needs_review ? `<a href="#/queues">${stats.needs_review} document${stats.needs_review === 1 ? " needs" : "s need"} review</a>.` : "Nothing is waiting for review."}</p></div>
      ${can("review") ? '<a class="btn primary" href="#/upload">Upload documents</a>' : ""}</div>
    ${start}
    <div class="grid kpis">
      <div class="kpi"><div class="label">Documents processed</div><div class="value" data-testid="kpi-total">${stats.total_documents}</div></div>
      <div class="kpi"><div class="label">Awaiting review</div><div class="value" data-testid="kpi-review">${stats.needs_review}</div></div>
      <div class="kpi"><div class="label">Straight-through rate</div><div class="value">${pct(stats.straight_through_rate)}</div></div>
      <div class="kpi"><div class="label">Avg. classification confidence</div><div class="value">${pct(stats.average_confidence)}</div></div>
      <div class="kpi"><div class="label">Est. hours saved</div><div class="value">${stats.estimated_hours_saved}</div></div>
    </div>
    ${stats.total_documents ? `<div class="grid two">
      <div class="panel"><h2>By document type</h2>${bars(stats.by_type, typeLabel)}</div>
      <div class="panel"><h2>By queue</h2>${bars(stats.by_queue)}</div>
      <div class="panel"><h2>By status</h2>${bars(stats.by_status)}</div>
      <div class="panel"><h2>Validation outcome</h2>${bars(stats.by_validation)}</div>
    </div>` : ""}
    <div class="panel flush"><div class="panel-head"><h2>Recent documents</h2><a href="#/documents">View all</a></div>${docTable(recent.documents)}</div>`;
  bindRows();
  const hide = document.getElementById("hide-start");
  if (hide) hide.addEventListener("click", () => { localStorage.setItem(`documind_hide_start_${state.me.workspace.id}`, "1"); router(); });
  if (recent.documents.some((d) => d.status === "queued" || d.status === "processing")) {
    state.pollTimer = setTimeout(router, 1500);
  }
}

function docTable(docs) {
  if (!docs.length) return `<p class="empty">No documents yet.${can("review") ? ' <a href="#/upload">Upload some</a> to get started.' : ""}</p>`;
  return `<div class="table-wrap"><table data-testid="doc-table"><thead><tr>
      <th>File</th><th>Type</th><th class="num">Confidence</th><th>Validation</th><th>Queue</th><th>Status</th><th>Uploaded</th></tr></thead>
    <tbody>${docs.map((d) => `
      <tr class="clickable" data-href="#/document/${esc(d.id)}" data-testid="doc-row" data-filename="${esc(d.filename)}">
        <td class="file-cell"><a href="#/document/${esc(d.id)}">${esc(d.filename)}</a><div class="cell-sub">${esc(d.summary || d.error || "")}</div></td>
        <td>${d.doc_type ? esc(typeLabel(d.doc_type)) : "—"}</td>
        <td class="num">${pct(d.confidence)}</td>
        <td>${validationBadge(d.validation_status)}</td>
        <td>${d.queue ? `<span class="badge info">${esc(d.queue)}</span>` : "—"}</td>
        <td>${statusBadge(d.status)}</td>
        <td><span title="${esc(fmtDate(d.created_at))}">${esc(timeAgo(d.created_at))}</span>${d.uploaded_by ? `<div class="cell-sub">${esc(d.uploaded_by)}</div>` : ""}</td>
      </tr>`).join("")}</tbody></table></div>`;
}

function bindRows() {
  app.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", (e) => {
    if (e.target.closest("a, button, input, select")) return;
    location.hash = tr.dataset.href;
  }));
}

// ------------------------------------------------------------------ upload

async function renderUpload() {
  if (!can("review")) { app.innerHTML = '<div class="note">Your role is read-only, so you can\'t upload documents. Ask an admin if you need to.</div>'; return; }
  const maxMb = (state.health && state.health.max_upload_mb) || 25;
  const st = state.me.storage;
  app.innerHTML = `
    <h1>Upload documents</h1>
    <p class="sub">Invoices, receipts, purchase orders, contracts, bank statements and insurance claims. PDF, Word, text, CSV, and scans or photos${state.health && state.health.ocr ? " (read with OCR)" : ""}.</p>
    <div class="panel">
      <label class="dropzone" id="drop" for="file-input" data-testid="dropzone">
        <strong>Drop files here or click to choose</strong>
        <span class="sub">Up to ${maxMb} MB each. Several files at once are fine.</span>
      </label>
      <input type="file" id="file-input" multiple hidden accept=".pdf,.txt,.md,.csv,.docx,.png,.jpg,.jpeg,.webp,.gif,.tif,.tiff,.bmp" data-testid="file-input">
      <p class="fine">Storage used: ${fmtBytes(st.used_bytes)} of ${fmtBytes(st.quota_bytes)}.</p>
    </div>
    <div class="panel" id="samples-panel" hidden>
      <h2>No documents to hand?</h2>
      <p class="sub" style="margin-bottom:12px">Load a set of sample invoices, contracts, statements, claims and scans, including a few with deliberate errors, to see how DocuMind handles them.</p>
      <button class="primary" id="load-samples" data-testid="load-samples">Try with sample documents</button>
    </div>
    <div class="panel flush" id="upload-results" hidden><div class="panel-head"><h2>This batch</h2></div><div id="batch"></div></div>`;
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
  document.getElementById("batch").innerHTML = '<p class="sub pad"><span class="spinner"></span> Uploading…</p>';
  try {
    const res = await fetch("/api/documents", { method: "POST", body: form, credentials: "same-origin" });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) { location.hash = "#/login"; return; }
    if (body.rejected && body.rejected.length) toast(body.rejected.map((r) => `${r.filename}: ${r.reason}`).join(" "), true);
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
  } else {
    refreshMe();
  }
}

// ------------------------------------------------------------------ documents list

async function renderDocuments(_, params) {
  const qs = new URLSearchParams();
  ["status", "queue", "doc_type", "q"].forEach((k) => params.get(k) && qs.set(k, params.get(k)));
  const filtered = qs.toString().length > 0;
  qs.set("limit", "200");
  const [data, queues] = await Promise.all([api(`/api/documents?${qs}`), api("/api/queues")]);
  const opt = (val, label, cur) => `<option value="${esc(val)}" ${val === cur ? "selected" : ""}>${esc(label)}</option>`;
  app.innerHTML = `
    <div class="page-head"><div><h1>Documents</h1>
      <p class="sub">${data.total} document${data.total === 1 ? "" : "s"}${filtered ? " match these filters" : ""}.</p></div>
      ${can("review") ? '<a class="btn primary" href="#/upload">Upload</a>' : ""}</div>
    <form class="filters" id="filters">
      <input name="q" type="search" placeholder="Search file, summary or values" value="${esc(params.get("q") || "")}" data-testid="search">
      <select name="doc_type" aria-label="Type">${opt("", "All types", params.get("doc_type") || "")}${state.docTypes.map((t) => opt(t.key, t.label, params.get("doc_type"))).join("")}</select>
      <select name="status" aria-label="Status">${opt("", "All statuses", params.get("status") || "")}${["queued", "processing", "processed", "needs_review", "approved", "rejected", "failed"].map((s) => opt(s, titleCase(s), params.get("status"))).join("")}</select>
      <select name="queue" aria-label="Queue">${opt("", "All queues", params.get("queue") || "")}${queues.map((q) => opt(q.queue, q.queue, params.get("queue"))).join("")}</select>
      <button type="submit">Filter</button>
      ${filtered ? '<a class="btn" href="#/documents">Clear</a>' : ""}
      <button type="button" id="export-csv">Export CSV</button>
    </form>
    <div class="panel flush">${docTable(data.documents)}</div>`;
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

function fieldInput(f, value, conf, readOnly) {
  const missing = value === null || value === undefined || value === "" || (Array.isArray(value) && !value.length);
  const cls = ["field", f.type === "line_items" || f.type === "list" ? "wide" : "", missing && f.required ? "missing" : "", conf > 0 && conf < 0.7 ? "low" : ""].join(" ");
  const confTag = missing ? (f.required ? '<span class="badge bad conf">missing</span>' : "") :
    `<span class="badge conf ${conf >= 0.9 ? "ok" : conf >= 0.7 ? "" : "warn"}">${pct(conf)}</span>`;
  const label = `<label for="f-${f.name}">${esc(f.label)}${f.required ? " *" : ""}${confTag}</label>`;
  const ro = readOnly ? " disabled" : "";
  if (f.type === "line_items") return `<div class="${cls}">${label}${lineItemsTable(value || [], readOnly)}</div>`;
  if (f.type === "boolean") {
    const v = value === true ? "true" : value === false ? "false" : "";
    return `<div class="${cls}">${label}<select id="f-${f.name}" data-field="${f.name}" data-type="boolean"${ro}>
      <option value="" ${v === "" ? "selected" : ""}>Unknown</option><option value="true" ${v === "true" ? "selected" : ""}>Yes</option><option value="false" ${v === "false" ? "selected" : ""}>No</option></select></div>`;
  }
  const display = Array.isArray(value) ? value.join("; ") : value ?? "";
  const type = f.type === "date" ? "date" : f.type === "number" ? "number" : "text";
  const step = f.type === "number" ? ' step="any"' : "";
  const ph = f.type === "list" ? ' placeholder="Separate entries with ;"' : "";
  return `<div class="${cls}">${label}<input id="f-${f.name}" type="${type}"${step}${ph} data-field="${f.name}" data-type="${f.type}" value="${esc(display)}"${ro}></div>`;
}

function lineItemsTable(items, readOnly) {
  const ro = readOnly ? " disabled" : "";
  const row = (it = {}) => `<tr>
      <td><input data-li="description" value="${esc(it.description ?? "")}" aria-label="Description"${ro}></td>
      <td><input data-li="quantity" type="number" step="any" value="${esc(it.quantity ?? "")}" aria-label="Quantity"${ro}></td>
      <td><input data-li="unit_price" type="number" step="any" value="${esc(it.unit_price ?? "")}" aria-label="Unit price"${ro}></td>
      <td><input data-li="amount" type="number" step="any" value="${esc(it.amount ?? "")}" aria-label="Amount"${ro}></td>
      <td>${readOnly ? "" : '<button type="button" class="danger" data-remove-li title="Remove line" aria-label="Remove line">×</button>'}</td></tr>`;
  return `<div class="table-wrap"><table class="line-items" data-testid="line-items"><thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th><th></th></tr></thead>
    <tbody>${items.map(row).join("")}</tbody></table></div>
    ${readOnly ? "" : `<button type="button" id="add-li" style="margin-top:6px">+ Add line</button><template id="li-template">${row()}</template>`}`;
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

const ACTION_TEXT = {
  uploaded: "uploaded the file", processing_started: "started processing", processed: "processed it",
  processing_failed: "processing failed", fields_updated: "edited fields", approved: "approved it", rejected: "rejected it",
  reprocess_requested: "asked to reprocess it", deleted: "deleted it",
};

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
  const review = can("review");
  app.innerHTML = `
    <p class="crumbs"><a href="#/documents">← Documents</a>${doc.queue ? ` · <a href="#/queues/${encodeURIComponent(doc.queue)}">${esc(doc.queue)} queue</a>` : ""}</p>
    <div class="page-head">
      <div><h1 data-testid="doc-title" class="break">${esc(doc.filename)}</h1>
        <p class="sub">${statusBadge(doc.status)} ${validationBadge(doc.validation_status)} ${doc.queue ? `<span class="badge info" data-testid="doc-queue">${esc(doc.queue)}</span>` : ""}</p></div>
      <div class="actions">
        ${review ? `<button class="success" id="approve" data-testid="approve" ${["approved", "failed"].includes(doc.status) ? "disabled" : ""}>Approve</button>
        <button class="danger" id="reject" data-testid="reject" ${doc.status === "rejected" ? "disabled" : ""}>Reject</button>` : ""}
        <details class="menu"><summary class="btn">More ▾</summary><div class="menu-list">
          ${review ? '<button id="reprocess">Reprocess</button>' : ""}
          <button id="export-json">Export JSON</button>
          <button id="export-csv">Export CSV</button>
          ${can("admin") ? '<button class="danger" id="delete">Delete document</button>' : ""}
        </div></details>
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
        ${isPreviewable && doc.text ? `<details class="panel"><summary><h2 style="display:inline">Extracted text</h2></summary><pre class="text">${esc(doc.text)}</pre></details>` : ""}
      </div>
      <div>
        <div class="panel">
          <h2>Summary</h2>
          <p data-testid="doc-summary" style="margin-top:0">${esc(doc.summary || "—")}</p>
          <dl class="meta">
            <dt>Classified as</dt><dd><span data-testid="doc-type">${esc(typeLabel(doc.doc_type))}</span> · ${pct(doc.confidence)} confidence</dd>
            <dt>Routed by</dt><dd>${esc(doc.routing_rule || "Default queue")}</dd>
            <dt>Uploaded</dt><dd>${esc(fmtDate(doc.created_at))}${doc.uploaded_by ? ` by ${esc(doc.uploaded_by)}` : ""}</dd>
            <dt>Pages</dt><dd>${doc.page_count ?? "—"} · ${esc(doc.engine || "—")}</dd>
            ${doc.duplicate_of ? `<dt>Duplicate of</dt><dd><a href="#/document/${esc(doc.duplicate_of)}">another document</a></dd>` : ""}
            ${doc.reviewed_by ? `<dt>Reviewed by</dt><dd>${esc(doc.reviewed_by)}${doc.review_comment ? ` · “${esc(doc.review_comment)}”` : ""}</dd>` : ""}
          </dl>
        </div>
        <div class="panel">
          <h2>Checks ${errors ? `<span class="badge bad">${errors} error${errors === 1 ? "" : "s"}</span>` : ""}</h2>
          ${issues.length ? `<ul class="issues" data-testid="issues">${issues.map((i) => `<li class="${i.severity}" data-code="${esc(i.code)}">${esc(i.message)}</li>`).join("")}</ul>` : '<p class="badge ok" data-testid="no-issues">All checks passed</p>'}
        </div>
        <form class="panel" id="fields-form">
          <div class="panel-head inner">
            <h2>Extracted fields</h2>
            <select id="doc-type-select" style="width:auto" data-testid="doc-type-select" aria-label="Document type"${review ? "" : " disabled"}>${state.docTypes.map((t) => `<option value="${t.key}" ${t.key === doc.doc_type ? "selected" : ""}>${esc(t.label)}</option>`).join("")}</select>
          </div>
          <div class="field-grid">${schema.fields.map((f) => fieldInput(f, (doc.fields || {})[f.name], (doc.field_confidence || {})[f.name] ?? 0, !review)).join("")}</div>
          ${review ? '<div class="actions" style="margin-top:14px"><button class="primary" type="submit" data-testid="save-fields">Save and re-check</button></div>' : ""}
        </form>
        <div class="panel"><h2>Activity</h2><ul class="timeline">${audit.map((a) => `<li><time title="${esc(fmtDate(a.created_at))}">${esc(timeAgo(a.created_at))}</time><span><strong>${esc(a.actor)}</strong> ${esc(ACTION_TEXT[a.action] || titleCase(a.action).toLowerCase())}${a.detail && a.detail.comment ? `: “${esc(a.detail.comment)}”` : ""}</span></li>`).join("")}</ul></div>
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
      toast("Saved. Checks and routing updated.");
      renderDocument(doc.id);
    } catch (err) { toast(err.message, true); }
  });
  document.getElementById("doc-type-select").addEventListener("change", async (e) => {
    const ok = await confirmBox("Change document type?", `Reclassify this document as <strong>${esc(typeLabel(e.target.value))}</strong>? Its fields will be re-mapped to that type.`, "Change type");
    if (!ok) { e.target.value = doc.doc_type; return; }
    try {
      await api(`/api/documents/${doc.id}`, { method: "PATCH", json: { doc_type: e.target.value } });
      toast("Document type changed.");
      renderDocument(doc.id);
    } catch (err) { toast(err.message, true); }
  });
  const act = (btnId, fn) => {
    const el = document.getElementById(btnId);
    if (el) el.addEventListener("click", async () => { el.closest("details")?.removeAttribute("open"); try { await fn(); } catch (err) { toast(err.message, true); } });
  };
  act("approve", async () => {
    let comment = "";
    if (errors) {
      const v = await modal({ title: "Approve despite errors?", body: `<p>This document has ${errors} failed check${errors === 1 ? "" : "s"}. Explain why you're approving it anyway; this is recorded in the audit log.</p>`,
        fields: [{ name: "comment", label: "Reason", type: "textarea", required: true }], confirm: "Approve" });
      if (!v) return;
      comment = v.comment;
    }
    await api(`/api/documents/${doc.id}/approve`, { method: "POST", json: { comment } });
    toast("Document approved.");
    renderDocument(doc.id);
  });
  act("reject", async () => {
    const v = await modal({ title: "Reject document", fields: [{ name: "comment", label: "Reason for rejecting", type: "textarea", required: true, placeholder: "e.g. Duplicate of an invoice already paid" }], confirm: "Reject", danger: true });
    if (!v) return;
    await api(`/api/documents/${doc.id}/reject`, { method: "POST", json: { comment: v.comment } });
    toast("Document rejected.");
    renderDocument(doc.id);
  });
  act("reprocess", async () => { await api(`/api/documents/${doc.id}/reprocess`, { method: "POST" }); toast("Reprocessing…"); renderDocument(doc.id); });
  act("export-json", () => download(`/api/documents/${doc.id}/export?format=json`, `${doc.filename.replace(/\.[^.]+$/, "")}.json`));
  act("export-csv", () => download(`/api/documents/${doc.id}/export?format=csv`, `${doc.filename.replace(/\.[^.]+$/, "")}.csv`));
  act("delete", async () => {
    if (!(await confirmBox("Delete document?", `Delete <strong>${esc(doc.filename)}</strong>? This removes the file and its extracted data. The audit log keeps a record that it was deleted.`, "Delete", true))) return;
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
    <p class="sub">Routing rules send each processed document to a work queue. The number shows open items out of the total.</p>
    <div class="queues-layout">
      <div class="panel queue-list">
        ${queues.map((q) => `<a href="#/queues/${encodeURIComponent(q.queue)}" data-testid="queue-link" class="${q.queue === current ? "active" : ""}">
          <span>${esc(q.queue)}</span><span class="badge ${q.open ? "warn" : ""}">${q.open}/${q.total}</span></a>`).join("") || '<p class="empty">No queues.</p>'}
      </div>
      <div class="panel flush"><div class="panel-head"><h2>${esc(current || "")}</h2></div>${docTable(docs)}</div>
    </div>`;
  bindRows();
}

// ------------------------------------------------------------------ compare

async function renderCompare(_, params) {
  const { documents } = await api("/api/documents?limit=500");
  const done = documents.filter((d) => !["queued", "processing"].includes(d.status));
  if (done.length < 2) {
    app.innerHTML = `<h1>Compare documents</h1><p class="sub">Spot changes between contract versions, or match an invoice to its purchase order.</p>
      <div class="panel empty">You need at least two processed documents to compare.${can("review") ? ' <a href="#/upload">Upload documents</a>' : ""}</div>`;
    return;
  }
  const options = (sel) => done.map((d) => `<option value="${esc(d.id)}" ${d.id === sel ? "selected" : ""}>${esc(d.filename)} (${esc(typeLabel(d.doc_type))})</option>`).join("");
  app.innerHTML = `
    <h1>Compare documents</h1>
    <p class="sub">Spot changes between contract versions, or match an invoice to its purchase order.</p>
    <form class="panel filters" id="compare-form" style="align-items:flex-end">
      <div class="grow"><label for="cmp-a">Document A</label><select id="cmp-a" name="a" data-testid="cmp-a">${options(params.get("a"))}</select></div>
      <div class="grow"><label for="cmp-b">Document B</label><select id="cmp-b" name="b" data-testid="cmp-b">${options(params.get("b") || (done[1] || {}).id)}</select></div>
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
  if (Array.isArray(v)) return esc(v.map((x) => (typeof x === "object" ? x.description || JSON.stringify(x) : x)).join("; "));
  if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString() : fmtNum(v);
  if (typeof v === "boolean") return v ? "Yes" : "No";
  return esc(v);
}

function compareView(r) {
  const changed = r.field_diffs.filter((d) => d.status !== "same").length;
  const match = r.match ? `
    <div class="panel flush" data-testid="match-panel"><div class="panel-head"><h2>Invoice ↔ purchase order match
      <span class="badge ${{ pass: "ok", partial: "warn", fail: "bad" }[r.match.overall]}" data-testid="match-overall">${esc(titleCase(r.match.overall))}</span></h2></div>
      <div class="table-wrap"><table><thead><tr><th>Check</th><th>Result</th><th>Detail</th></tr></thead><tbody>
      ${r.match.checks.map((c) => `<tr><td>${esc(c.check)}</td><td><span class="badge ${{ pass: "ok", fail: "bad", unknown: "" }[c.status]}">${esc(titleCase(c.status))}</span></td><td>${esc(c.detail)}</td></tr>`).join("")}
      </tbody></table></div></div>` : "";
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
    <div class="panel flush"><div class="panel-head"><h2>Field differences</h2></div>
      <div class="table-wrap"><table data-testid="field-diffs"><thead><tr><th>Field</th><th>${esc(r.a.filename)}</th><th>${esc(r.b.filename)}</th><th></th></tr></thead><tbody>
      ${r.field_diffs.map((d) => `<tr class="${d.status !== "same" ? "changed" : ""}"><td>${esc(d.label)}</td><td>${fmtVal(d.a)}</td><td>${fmtVal(d.b)}</td><td>${d.status === "same" ? '<span class="badge ok">Same</span>' : '<span class="badge warn">Changed</span>'}</td></tr>`).join("")}
      </tbody></table></div></div>
    <div class="panel"><h2>Text changes</h2><div class="diff">${diff || "No text differences."}</div></div>`;
}

// ------------------------------------------------------------------ rules

async function renderRules() {
  const { rules, operators, fields } = await api("/api/rules");
  const admin = can("admin");
  app.innerHTML = `
    <h1>Routing rules</h1>
    <p class="sub">Rules run in priority order (lowest number first). The first rule whose conditions all match picks the queue; otherwise documents go to <span class="badge">general-inbox</span>. Changes apply to newly processed or edited documents.${admin ? "" : " Only admins can change rules."}</p>
    <div class="panel flush"><div class="table-wrap">
      <table data-testid="rules-table"><thead><tr><th class="num">Priority</th><th>Name</th><th>Conditions</th><th>Queue</th><th>Enabled</th>${admin ? "<th></th>" : ""}</tr></thead><tbody>
      ${rules.map((r) => `<tr data-rule="${esc(r.id)}">
        <td class="num">${r.priority}</td><td>${esc(r.name)}</td>
        <td>${r.conditions.map((c) => `<code>${esc(c.field)} ${esc(c.op)} ${esc(c.value ?? "")}</code>`).join("<br>")}</td>
        <td><span class="badge info">${esc(r.queue)}</span></td>
        <td><input type="checkbox" data-toggle="${esc(r.id)}" ${r.enabled ? "checked" : ""} ${admin ? "" : "disabled"} style="width:auto" aria-label="Enabled"></td>
        ${admin ? `<td><div class="actions nowrap"><button data-edit="${esc(r.id)}">Edit</button><button class="danger" data-del="${esc(r.id)}">Delete</button></div></td>` : ""}</tr>`).join("")}
      </tbody></table></div>
    </div>
    ${admin ? `<form class="panel" id="rule-form" data-testid="rule-form">
      <h2 id="rule-form-title">New rule</h2>
      <input type="hidden" name="id">
      <div class="rule-grid">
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
    </form>` : ""}`;
  if (!admin) return;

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
    if (!(await confirmBox("Delete rule?", `Delete the rule <strong>${esc(byId[b.dataset.del].name)}</strong>?`, "Delete", true))) return;
    try { await api(`/api/rules/${b.dataset.del}`, { method: "DELETE" }); toast("Rule deleted."); renderRules(); } catch (err) { toast(err.message, true); }
  }));
  app.querySelectorAll("[data-toggle]").forEach((cb) => cb.addEventListener("change", async () => {
    const r = byId[cb.dataset.toggle];
    try { await save(r.id, { ...r, enabled: cb.checked }); toast(cb.checked ? "Rule enabled." : "Rule disabled."); } catch (err) { toast(err.message, true); cb.checked = !cb.checked; }
  }));
}

// ------------------------------------------------------------------ team

async function renderTeam() {
  const team = await api("/api/team");
  const admin = can("admin");
  const meId = state.me.user && state.me.user.id;
  const roleOptions = (current) => state.roles.filter((r) => r.key !== "owner" || state.me.role === "owner")
    .map((r) => `<option value="${r.key}" ${r.key === current ? "selected" : ""}>${esc(r.label)}</option>`).join("");
  const editable = (m) => admin && m.id !== meId && (m.role !== "owner" || state.me.role === "owner");
  app.innerHTML = `
    <div class="page-head"><div><h1>Team</h1><p class="sub">People in ${esc(state.me.workspace.name)}.</p></div>
      ${admin ? '<button class="primary" id="invite-btn" data-testid="invite-btn">Invite teammate</button>' : ""}</div>
    <div class="panel flush"><div class="table-wrap"><table data-testid="members-table"><thead><tr><th>Name</th><th>Role</th><th>Last signed in</th><th>Status</th>${admin ? "<th></th>" : ""}</tr></thead><tbody>
      ${team.members.map((m) => `<tr data-member="${esc(m.email)}" class="${m.active ? "" : "inactive"}">
        <td><div class="person"><span class="avatar">${esc(initials(m.name))}</span><div><strong>${esc(m.name)}</strong>${m.id === meId ? ' <span class="badge">You</span>' : ""}<div class="cell-sub">${esc(m.email)}</div></div></div></td>
        <td>${editable(m) ? `<select data-role="${esc(m.id)}" aria-label="Role for ${esc(m.name)}" style="width:auto">${roleOptions(m.role)}</select>` : esc((state.roles.find((r) => r.key === m.role) || {}).label || m.role)}</td>
        <td>${esc(timeAgo(m.last_login_at))}</td>
        <td>${m.active ? '<span class="badge ok">Active</span>' : '<span class="badge">Deactivated</span>'}</td>
        ${admin ? `<td>${editable(m) ? `<div class="actions nowrap"><button data-reset="${esc(m.id)}">Reset password</button><button class="${m.active ? "danger" : ""}" data-active="${esc(m.id)}" data-to="${m.active ? "0" : "1"}">${m.active ? "Deactivate" : "Reactivate"}</button></div>` : ""}</td>` : ""}
      </tr>`).join("")}
    </tbody></table></div></div>
    ${admin && team.invites.length ? `<div class="panel flush"><div class="panel-head"><h2>Pending invitations</h2></div><div class="table-wrap"><table data-testid="invites-table"><thead><tr><th>Email</th><th>Role</th><th>Invited</th><th>Expires</th><th></th></tr></thead><tbody>
      ${team.invites.map((i) => `<tr><td>${esc(i.email)}</td><td>${esc(titleCase(i.role))}</td><td>${esc(timeAgo(i.created_at))} by ${esc(i.created_by || "—")}</td><td>${esc(fmtDate(i.expires_at))}</td>
        <td><button class="danger" data-cancel-invite="${esc(i.id)}">Cancel</button></td></tr>`).join("")}</tbody></table></div></div>` : ""}
    <div class="panel"><h2>What each role can do</h2><dl class="meta roles">${state.roles.map((r) => `<dt>${esc(r.label)}</dt><dd>${esc(r.help)}</dd>`).join("")}</dl></div>`;
  if (!admin) return;
  document.getElementById("invite-btn").addEventListener("click", async () => {
    const v = await modal({ title: "Invite a teammate", body: "<p>You'll get a link to send them. It works once and expires in 7 days.</p>",
      fields: [{ name: "email", label: "Their email", type: "email", required: true },
               { name: "role", label: "Role", type: "select", value: "reviewer", options: state.roles.filter((r) => r.key !== "owner" || state.me.role === "owner").map((r) => ({ value: r.key, label: `${r.label}: ${r.help}` })) }],
      confirm: "Create invite link" });
    if (!v) return;
    try {
      const res = await api("/api/team/invites", { method: "POST", json: v });
      await shareLinkDialog({ title: "Invitation ready", intro: `Send this link to <strong>${esc(res.email)}</strong>. They'll choose a password and join as ${esc(titleCase(res.role))}.`,
        link: res.link, email: res.email, subject: `Join ${state.me.workspace.name} on DocuMind`,
        message: `${state.me.user.name} invited you to join ${state.me.workspace.name} on DocuMind. Open this link to set up your account (it expires in 7 days):` });
      renderTeam();
    } catch (err) { toast(err.message, true); }
  });
  app.querySelectorAll("[data-role]").forEach((sel) => sel.addEventListener("change", async () => {
    try { await api(`/api/team/members/${sel.dataset.role}`, { method: "PATCH", json: { role: sel.value } }); toast("Role updated."); renderTeam(); }
    catch (err) { toast(err.message, true); renderTeam(); }
  }));
  app.querySelectorAll("[data-active]").forEach((b) => b.addEventListener("click", async () => {
    const m = team.members.find((x) => x.id === b.dataset.active);
    const activate = b.dataset.to === "1";
    if (!activate && !(await confirmBox("Deactivate account?", `${esc(m.name)} will be signed out and won't be able to sign in. Their past work stays in the audit log. You can reactivate them later.`, "Deactivate", true))) return;
    try { await api(`/api/team/members/${m.id}`, { method: "PATCH", json: { active: activate } }); toast(activate ? "Account reactivated." : "Account deactivated."); renderTeam(); }
    catch (err) { toast(err.message, true); }
  }));
  app.querySelectorAll("[data-reset]").forEach((b) => b.addEventListener("click", async () => {
    const m = team.members.find((x) => x.id === b.dataset.reset);
    try {
      const res = await api(`/api/team/members/${m.id}/reset-link`, { method: "POST" });
      await shareLinkDialog({ title: "Password-reset link", intro: `Send this link to <strong>${esc(m.name)}</strong>. It lets them choose a new password, works once, and expires in 24 hours.`,
        link: res.link, email: m.email, subject: "Reset your DocuMind password",
        message: `Here's a link to choose a new DocuMind password (it expires in 24 hours):` });
    } catch (err) { toast(err.message, true); }
  }));
  app.querySelectorAll("[data-cancel-invite]").forEach((b) => b.addEventListener("click", async () => {
    try { await api(`/api/team/invites/${b.dataset.cancelInvite}`, { method: "DELETE" }); toast("Invitation cancelled."); renderTeam(); }
    catch (err) { toast(err.message, true); }
  }));
}

// ------------------------------------------------------------------ settings (admins)

async function renderSettings() {
  if (!can("admin")) { app.innerHTML = '<div class="note">Only admins can change workspace settings.</div>'; return; }
  const keys = await api("/api/api-keys");
  const st = state.me.storage;
  const used = Math.min(100, (st.used_bytes / st.quota_bytes) * 100);
  app.innerHTML = `
    <h1>Settings</h1><p class="sub">Settings for ${esc(state.me.workspace.name)}.</p>
    <form class="panel" id="ws-form"><h2>Workspace</h2>
      <div class="form-row narrow"><label for="ws-name">Workspace name</label><input id="ws-name" name="name" value="${esc(state.me.workspace.name)}" required data-testid="ws-name"></div>
      <button class="primary" type="submit">Save</button></form>
    <div class="panel"><h2>Storage</h2>
      <div class="bar-track big"><div class="bar-fill" style="width:${used}%"></div></div>
      <p class="fine">${fmtBytes(st.used_bytes)} of ${fmtBytes(st.quota_bytes)} used. Deleting documents frees space.</p></div>
    <div class="panel flush"><div class="panel-head"><h2>API keys</h2><button id="new-key" data-testid="new-key">Create API key</button></div>
      <p class="sub pad">Let your other systems upload documents and read results by sending the header <code>X-API-Key</code>. Keys act with Reviewer permissions. See <a href="/docs" target="_blank" rel="noopener">the API reference</a>.</p>
      ${keys.length ? `<div class="table-wrap"><table data-testid="keys-table"><thead><tr><th>Name</th><th>Key</th><th>Created</th><th>Last used</th><th></th></tr></thead><tbody>
        ${keys.map((k) => `<tr><td>${esc(k.name)}</td><td><code>${esc(k.prefix)}…</code></td><td>${esc(timeAgo(k.created_at))} by ${esc(k.created_by || "—")}</td><td>${esc(timeAgo(k.last_used_at))}</td>
          <td><button class="danger" data-revoke="${esc(k.id)}">Revoke</button></td></tr>`).join("")}</tbody></table></div>` : '<p class="empty small">No API keys yet.</p>'}
    </div>`;
  document.getElementById("ws-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try { state.me = await api("/api/workspace", { method: "PATCH", json: { name: e.target.name.value } }); applyShell(); toast("Workspace renamed."); }
    catch (err) { toast(err.message, true); }
  });
  document.getElementById("new-key").addEventListener("click", async () => {
    const v = await modal({ title: "Create API key", fields: [{ name: "name", label: "What is it for?", required: true, placeholder: "e.g. Accounting system import" }], confirm: "Create key" });
    if (!v) return;
    try {
      const res = await api("/api/api-keys", { method: "POST", json: v });
      await modal({ title: "Your new API key", confirm: "I've saved it", cancel: "", wide: true,
        body: `<p>Copy this key now and store it somewhere safe. <strong>It won't be shown again.</strong></p>
          <div class="copy-box"><input readonly value="${esc(res.key)}" data-testid="new-key-value" aria-label="API key"><button type="button" data-copy="${esc(res.key)}">Copy</button></div>` });
      renderSettings();
    } catch (err) { toast(err.message, true); }
  });
  app.querySelectorAll("[data-revoke]").forEach((b) => b.addEventListener("click", async () => {
    if (!(await confirmBox("Revoke API key?", "Systems using this key will stop working immediately.", "Revoke", true))) return;
    try { await api(`/api/api-keys/${b.dataset.revoke}`, { method: "DELETE" }); toast("API key revoked."); renderSettings(); }
    catch (err) { toast(err.message, true); }
  }));
}

// ------------------------------------------------------------------ account

async function renderAccount() {
  const u = state.me.user;
  if (!u) { app.innerHTML = '<div class="note">You are using an API key.</div>'; return; }
  app.innerHTML = `
    <h1>Your account</h1><p class="sub">${esc(u.email)} · ${esc(state.me.role_label)} in ${esc(state.me.workspace.name)}</p>
    <form class="panel" id="profile-form"><h2>Profile</h2>
      <div class="form-row narrow"><label for="p-name">Name</label><input id="p-name" name="name" value="${esc(u.name)}" required autocomplete="name"></div>
      <button class="primary" type="submit">Save</button></form>
    <form class="panel" id="password-form"><h2>Change password</h2>
      <div class="form-row narrow"><label for="cur-pw">Current password</label><input id="cur-pw" name="current" type="password" autocomplete="current-password" required></div>
      <div class="form-row narrow"><label for="new-pw">New password</label><input id="new-pw" name="next" type="password" autocomplete="new-password" minlength="8" required><div class="help">At least 8 characters. You'll stay signed in here; other devices are signed out.</div></div>
      <div class="form-error note bad" hidden></div>
      <button class="primary" type="submit">Change password</button></form>`;
  document.getElementById("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try { state.me = await api("/api/me", { method: "PATCH", json: { name: e.target.name.value } }); applyShell(); toast("Profile saved."); }
    catch (err) { toast(err.message, true); }
  });
  const pw = document.getElementById("password-form");
  pw.addEventListener("submit", (e) => {
    e.preventDefault();
    submitting(pw, async () => {
      await api("/api/me/password", { method: "POST", json: { current_password: pw.current.value, new_password: pw.next.value } });
      pw.reset();
      toast("Password changed.");
    });
  });
}

// ------------------------------------------------------------------ audit

async function renderAudit() {
  const entries = await api("/api/audit?limit=300");
  app.innerHTML = `
    <h1>Audit log</h1>
    <p class="sub">Every sign-in, upload, extraction, edit, approval, team change and rule change in this workspace, newest first.</p>
    <div class="panel flush"><div class="table-wrap"><table data-testid="audit-table"><thead><tr><th>When</th><th>Who</th><th>Action</th><th>Document</th><th>Detail</th></tr></thead><tbody>
    ${entries.map((a) => `<tr><td class="nowrap" title="${esc(fmtDate(a.created_at))}">${esc(fmtDate(a.created_at))}</td><td>${esc(a.actor)}</td><td>${esc(titleCase(a.action))}</td>
      <td>${a.document_id ? `<a href="#/document/${esc(a.document_id)}">Open</a>` : "—"}</td>
      <td><code class="detail-code">${esc(a.detail ? JSON.stringify(a.detail).slice(0, 180) : "")}</code></td></tr>`).join("") || '<tr><td colspan="5" class="empty">No activity yet.</td></tr>'}
    </tbody></table></div></div>`;
}

// ------------------------------------------------------------------ boot

(async function boot() {
  try {
    [state.health, state.docTypes, state.roles] = await Promise.all([api("/api/health"), api("/api/doc-types"), api("/api/roles")]);
    const badge = document.getElementById("engine-badge");
    const engine = state.health.engine === "claude" ? "Claude" : "Offline rules (free)";
    const ocr = state.health.ocr ? `on (Tesseract ${state.health.ocr_version || ""})`.replace(" )", ")") : "off";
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
  try { state.me = await api("/api/me", { allow401: true }); applyShell(); } catch (_) { state.me = null; }
  router();
})();
