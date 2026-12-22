import { bindCardTilt3D, initAuth3DCanvas, initTelemetryGlobe3D } from "/static/three-scene.js?v=4";

window.addEventListener("unhandledrejection", (e) => {
  toast(e.reason?.message || "Something went wrong", "error");
});

const state = {
  user: null,
  agency: null,
  workspaces: [],
  activeClientId: null,
  projects: [],
  activeProjectId: "",
  activeView: "analytics",
  selectedLpId: null,
  lpPreviewMode: "desktop",
  liveRefresh: false,
  liveTimer: null,
  adminFilter: { q: "", status: "all", category: "all" },
  cleanupAuth3D: null,
  cleanupGlobe3D: null,
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function toast(msg, type = "info") {
  const wrap = $("#toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

function showModal(html) {
  $("#modal-box").innerHTML = html;
  $("#modal-backdrop").classList.remove("hidden");
}

function closeModal() {
  $("#modal-backdrop").classList.add("hidden");
  $("#modal-box").innerHTML = "";
}
window.closeModal = closeModal;

$("#modal-backdrop").addEventListener("click", (e) => {
  if (e.target.id === "modal-backdrop") closeModal();
});

// Mobile Drawer Toggle
function toggleMobileDrawer(forceClose = false) {
  const sb = $("#app-sidebar");
  const bd = $("#sidebar-backdrop");
  if (forceClose) {
    sb.classList.remove("open");
    bd.classList.remove("open");
    return;
  }
  sb.classList.toggle("open");
  bd.classList.toggle("open");
}

$("#mobile-menu-btn")?.addEventListener("click", () => toggleMobileDrawer(false));
$("#sidebar-backdrop")?.addEventListener("click", () => toggleMobileDrawer(true));

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (!(opts.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (state.user?.role === "admin" && state.activeClientId) {
    headers["X-Workspace-Client-Id"] = state.activeClientId;
  }
  const res = await fetch(path, { ...opts, headers, credentials: "same-origin" });
  const text = await res.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { raw: text };
  }
  if (!res.ok) {
    throw new Error(data.detail || data.message || `HTTP ${res.status}`);
  }
  return data;
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme === "light" ? "light" : "dark");
  const btn = $("#theme-toggle-btn");
  if (btn) btn.textContent = theme === "light" ? "Dark Mode" : "Light Mode";
}

function statusBadge(status) {
  const map = {
    active: "badge-success",
    healthy: "badge-success",
    joined: "badge-success",
    sent: "badge-success",
    pending: "badge-warning",
    warning: "badge-warning",
    left: "badge-muted",
    expired: "badge-danger",
    suspended: "badge-danger",
    banned: "badge-danger",
    declined: "badge-danger",
    failed: "badge-danger",
    error: "badge-danger",
    unconfigured: "badge-muted",
  };
  return `<span class="badge ${map[status] || "badge-info"}">${esc(status)}</span>`;
}

function clearViewScenes() {
  if (state.cleanupGlobe3D) {
    state.cleanupGlobe3D();
    state.cleanupGlobe3D = null;
  }
}

// Live Auto-Refresh Toggle
$("#live-refresh-pill")?.addEventListener("click", () => {
  state.liveRefresh = !state.liveRefresh;
  const pill = $("#live-refresh-pill");
  const lbl = $("#live-refresh-label");
  pill.classList.toggle("paused", !state.liveRefresh);
  lbl.textContent = state.liveRefresh ? "LIVE: 10s" : "LIVE: OFF";
  if (state.liveTimer) {
    clearInterval(state.liveTimer);
    state.liveTimer = null;
  }
  if (state.liveRefresh) {
    state.liveTimer = setInterval(() => {
      if (state.user && (state.activeView === "analytics" || state.activeView === "admin" || state.activeView === "members")) {
        renderCurrentView();
      }
    }, 10000);
    toast("Live 10s auto-refresh enabled", "success");
  }
});

// ---------------- AUTH & BOOTSTRAP ----------------
$("#demo-admin-btn").addEventListener("click", () => {
  $("#login-email").value = "admin@telepulse.agency";
  $("#login-password").value = "Admin@12345";
});

$("#demo-client-btn").addEventListener("click", () => {
  $("#login-email").value = "client@apexcrypto.io";
  $("#login-password").value = "Client@12345";
});

$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({
        email: $("#login-email").value.trim(),
        password: $("#login-password").value,
      }),
    });
    await bootstrapSession();
  } catch (err) {
    toast(err.message, "error");
  }
});

$("#logout-btn").addEventListener("click", async () => {
  await api("/api/auth/logout", { method: "POST" });
  state.user = null;
  clearViewScenes();
  $("#app-view").classList.add("hidden");
  $("#auth-view").classList.remove("hidden");
  state.cleanupAuth3D = initAuth3DCanvas($("#auth-3d-canvas"));
});

$("#theme-toggle-btn").addEventListener("click", async () => {
  const cur = document.documentElement.getAttribute("data-theme") || "dark";
  const next = cur === "dark" ? "light" : "dark";
  applyTheme(next);
  try {
    await api("/api/auth/theme", { method: "PATCH", body: JSON.stringify({ theme: next }) });
    if (state.user) state.user.theme = next;
  } catch {}
});

async function bootstrapSession() {
  try {
    const me = await api("/api/auth/me");
    if (state.cleanupAuth3D) {
      state.cleanupAuth3D();
      state.cleanupAuth3D = null;
    }
    state.user = me.user;
    state.agency = me.agency;
    state.workspaces = me.workspaces || [];
    state.activeClientId =
      state.user.role === "admin"
        ? state.activeClientId && state.workspaces.some((w) => w.id === state.activeClientId)
          ? state.activeClientId
          : state.workspaces[0]?.id || null
        : state.user.client_id;

    applyTheme(state.user.theme || "dark");
    $("#auth-view").classList.add("hidden");
    $("#app-view").classList.remove("hidden");

    $("#sidebar-agency-name").textContent = state.agency?.agency_name || "TelePulse OS";
    $("#sidebar-role-label").textContent = state.user.role === "admin" ? "Agency Master Admin" : "Client Workspace";
    $("#user-pill").textContent = state.user.role === "admin" ? "Admin" : state.user.full_name;
    $("#sidebar-tg-link").href = state.agency?.telegram_channel_url || "https://t.me";

    if (state.user.role === "admin") {
      $("#admin-nav-group").classList.remove("hidden");
      $("#workspace-switcher-wrap").classList.remove("hidden");
      renderWorkspaceDropdown();
      if (state.activeView === "analytics" && !sessionStorage.getItem("tp_init_view")) {
        state.activeView = "admin";
        sessionStorage.setItem("tp_init_view", "1");
      }
    } else {
      $("#admin-nav-group").classList.add("hidden");
      $("#workspace-switcher-wrap").classList.add("hidden");
      if (state.activeView === "admin") state.activeView = "analytics";
    }

    await loadProjects();
    renderPlanSidebar();
    setActiveView(state.activeView);
  } catch {
    $("#app-view").classList.add("hidden");
    $("#auth-view").classList.remove("hidden");
    if (!state.cleanupAuth3D) {
      state.cleanupAuth3D = initAuth3DCanvas($("#auth-3d-canvas"));
    }
  }
}

function renderWorkspaceDropdown() {
  const sel = $("#workspace-select");
  sel.innerHTML = state.workspaces
    .map(
      (w) =>
        `<option value="${esc(w.id)}" ${w.id === state.activeClientId ? "selected" : ""}>${esc(w.company_name)} (${esc(w.plan_tier)} • ${esc(w.status)})</option>`
    )
    .join("");
}

function renderPlanSidebar() {
  const ws = state.workspaces.find((w) => w.id === state.activeClientId);
  const el = $("#sidebar-plan-card");
  if (!ws) {
    el.innerHTML = "";
    return;
  }
  el.innerHTML = `
    <div style="font-weight:700;color:var(--text);">${esc(ws.company_name)}</div>
    <div>Plan: <strong>${esc(ws.plan_tier)}</strong> ${statusBadge(ws.status)}</div>
    <div style="font-size:11px;margin-top:3px;">Expires: ${esc((ws.plan_expires_at || "").replace("T", " ").slice(0, 16))} UTC</div>
  `;
}

$("#workspace-select").addEventListener("change", async (e) => {
  state.activeClientId = e.target.value;
  state.activeProjectId = "";
  state.selectedLpId = null;
  await loadProjects();
  renderPlanSidebar();
  setActiveView(state.activeView);
});

$("#project-select").addEventListener("change", (e) => {
  state.activeProjectId = e.target.value;
  renderCurrentView();
});

async function loadProjects() {
  if (!state.activeClientId) {
    state.projects = [];
    $("#project-select").innerHTML = `<option value="">No projects</option>`;
    return;
  }
  const data = await api("/api/projects");
  state.projects = data.projects || [];
  if (state.activeProjectId && !state.projects.some((p) => p.id === state.activeProjectId)) {
    state.activeProjectId = "";
  }
  $("#project-select").innerHTML =
    `<option value="">All Projects (${state.projects.length})</option>` +
    state.projects
      .map((p) => `<option value="${esc(p.id)}" ${p.id === state.activeProjectId ? "selected" : ""}>${esc(p.name)}</option>`)
      .join("");
}

$$(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    toggleMobileDrawer(true);
    setActiveView(btn.dataset.view);
  });
});

function setActiveView(view) {
  state.activeView = view;
  $$(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  renderCurrentView();
}

function renderCurrentView() {
  clearViewScenes();
  const container = $("#view-container");
  const map = {
    admin: renderAdminPanel,
    analytics: renderAnalyticsView,
    "landing-pages": renderLandingPagesView,
    telegram: renderTelegramView,
    meta: renderMetaView,
    members: renderMembersView,
    security: renderSecurityView,
  };
  (map[state.activeView] || renderAnalyticsView)()
    .then(() => bindCardTilt3D(container))
    .catch((err) => {
      container.innerHTML = `<div class="card"><h3>Error</h3><p style="color:var(--danger)">${esc(err.message)}</p></div>`;
    });
}

// ---------------- MODULE 1: ADMIN MASTER PANEL ----------------
async function renderAdminPanel() {
  const data = await api("/api/admin/overview");
  const t = data.totals;
  const allClients = data.clients || [];
  const ag = data.agency || {};

  const filtered = allClients.filter((c) => {
    if (state.adminFilter.status !== "all" && c.status !== state.adminFilter.status) return false;
    if (state.adminFilter.category !== "all" && c.category !== state.adminFilter.category) return false;
    if (state.adminFilter.q) {
      const q = state.adminFilter.q.toLowerCase();
      if (!c.company_name.toLowerCase().includes(q) && !(c.login_email || "").toLowerCase().includes(q)) return false;
    }
    return true;
  });

  $("#view-container").innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:18px;flex-wrap:wrap;gap:12px;">
      <div>
        <h1 style="margin:0;font-size:22px;">Admin Master Panel</h1>
        <p class="card-sub">Live agency operations, 3D telemetry globe, client lifecycle &amp; branding.</p>
      </div>
      <div style="display:flex;gap:10px;flex-wrap:wrap;">
        <button class="btn btn-secondary" id="open-agency-branding-btn">Agency Branding</button>
        <button class="btn btn-primary" id="open-create-client-btn">+ Create Client Account</button>
      </div>
    </div>

    <div class="grid grid-6" style="margin-bottom:18px;">
      <div class="kpi-card"><div class="kpi-label">Total Clients</div><div class="kpi-value">${t.total_clients}</div></div>
      <div class="kpi-card"><div class="kpi-label">Expired Plans</div><div class="kpi-value" style="color:var(--danger)">${t.expired_plans}</div></div>
      <div class="kpi-card"><div class="kpi-label">Landing Pages</div><div class="kpi-value">${t.active_landing_pages} / ${t.total_landing_pages}</div></div>
      <div class="kpi-card"><div class="kpi-label">Active Bots</div><div class="kpi-value" style="color:var(--success)">${t.active_bots}</div></div>
      <div class="kpi-card"><div class="kpi-label">Total Traffic</div><div class="kpi-value">${t.total_traffic}</div><div class="kpi-meta">${t.total_clicks} clicks</div></div>
      <div class="kpi-card"><div class="kpi-label">Leads / CAPI</div><div class="kpi-value">${t.total_leads}</div><div class="kpi-meta">${t.capi_conversions} CAPI sent</div></div>
    </div>

    <div class="grid grid-2" style="margin-bottom:18px;">
      <div class="card card-3d">
        <div class="card-header">
          <div><h3 class="card-title">3D Global Attribution Network</h3><p class="card-sub">Interactive 3D flow across Meta Ads, Edge LPs, Telegram Bots &amp; CAPI.</p></div>
          <span class="badge badge-info">3D LIVE</span>
        </div>
        <div class="globe-wrap"><canvas id="admin-globe-canvas" class="globe-canvas"></canvas></div>
      </div>

      <div class="card card-3d">
        <div class="card-header">
          <div><h3 class="card-title">Agency Branding &amp; Automation Summary</h3><p class="card-sub">Global watermark &amp; official Telegram routing.</p></div>
        </div>
        <div class="grid grid-2" style="margin-bottom:12px;">
          <div class="kpi-card"><div class="kpi-label">Agency Name</div><div style="font-weight:700;margin-top:6px;">${esc(ag.agency_name || "")}</div></div>
          <div class="kpi-card"><div class="kpi-label">Suspended Clients</div><div style="font-weight:800;font-size:22px;margin-top:4px;">${t.suspended_clients || 0}</div></div>
        </div>
        <div class="kpi-card" style="margin-bottom:10px;">
          <div class="kpi-label">Global Footer Watermark</div>
          <div style="margin-top:6px;font-size:13px;"><code class="inline-code">${esc(ag.footer_watermark || "")}</code></div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">Agency Telegram Link</div>
          <div style="margin-top:6px;font-size:13px;"><a href="${esc(ag.telegram_channel_url || "#")}" target="_blank">${esc(ag.telegram_channel_url || "")}</a></div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <div>
          <h3 class="card-title">Client Accounts &amp; Automation Monitor (${filtered.length})</h3>
          <p class="card-sub">Filter clients, quick-renew +30 days, suspend/activate, reset passwords, or manage workspaces.</p>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <input id="adm-q" class="input" style="width:190px;" placeholder="Search client/email..." value="${esc(state.adminFilter.q)}" />
          <select id="adm-cat" class="input" style="width:130px;">
            ${["all", "Gaming", "Gambling", "Forex", "Crypto", "Education", "Other"].map((x) => `<option value="${x}" ${state.adminFilter.category === x ? "selected" : ""}>${x === "all" ? "All Categories" : x}</option>`).join("")}
          </select>
          <select id="adm-st" class="input" style="width:125px;">
            ${["all", "active", "expired", "suspended"].map((x) => `<option value="${x}" ${state.adminFilter.status === x ? "selected" : ""}>${x === "all" ? "All Status" : x.toUpperCase()}</option>`).join("")}
          </select>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Client</th>
              <th>Category</th>
              <th>Plan &amp; Expiry (UTC)</th>
              <th>Status</th>
              <th>LPs / Bots</th>
              <th>Traffic / Leads</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            ${filtered
              .map(
                (c) => `
              <tr>
                <td>
                  <strong>${esc(c.company_name)}</strong>
                  <div style="font-size:11.5px;color:var(--text-muted);">${esc(c.login_email || "")}</div>
                </td>
                <td><span class="badge badge-accent">${esc(c.category)}</span></td>
                <td>
                  <strong>${esc(c.plan_tier)}</strong>
                  <div style="font-size:11.5px;color:var(--text-muted);">${esc(c.plan_expires_at.replace("T", " ").slice(0, 16))}</div>
                </td>
                <td>${statusBadge(c.status)}</td>
                <td>${c.lp_count} LPs • ${c.active_bot_count} Bots</td>
                <td>${c.traffic_count} visits • <strong>${c.joined_count}</strong> joins</td>
                <td>
                  <div style="display:flex;gap:6px;flex-wrap:wrap;">
                    <button class="btn btn-primary btn-sm" data-manage-ws="${esc(c.id)}">Manage</button>
                    <button class="btn btn-success btn-sm" data-renew-client="${esc(c.id)}" title="Extend +30 Days">+30d</button>
                    <button class="btn btn-secondary btn-sm" data-edit-client="${esc(c.id)}">Edit</button>
                    <button class="btn btn-secondary btn-sm" data-reset-pw="${esc(c.id)}">Reset PW</button>
                    <button class="btn btn-danger btn-sm" data-del-client="${esc(c.id)}">Delete</button>
                  </div>
                </td>
              </tr>`
              )
              .join("") || '<tr><td colspan="7">No matching clients.</td></tr>'}
          </tbody>
        </table>
      </div>
    </div>
  `;

  state.cleanupGlobe3D = initTelemetryGlobe3D($("#admin-globe-canvas"), {
    sessions: t.total_traffic,
    joins: t.total_leads,
  });

  $("#adm-q").addEventListener("input", (e) => {
    state.adminFilter.q = e.target.value.trim();
    // Re-render after typing pauses, then put the cursor back in the search box.
    clearTimeout(state.adminSearchTimer);
    state.adminSearchTimer = setTimeout(async () => {
      if (state.activeView !== "admin") return;
      clearViewScenes();
      await renderAdminPanel();
      const box = $("#adm-q");
      box.focus();
      box.setSelectionRange(box.value.length, box.value.length);
    }, 300);
  });
  $("#adm-cat").addEventListener("change", (e) => {
    state.adminFilter.category = e.target.value;
    renderAdminPanel();
  });
  $("#adm-st").addEventListener("change", (e) => {
    state.adminFilter.status = e.target.value;
    renderAdminPanel();
  });

  $("#open-create-client-btn").addEventListener("click", openCreateClientModal);
  $("#open-agency-branding-btn").addEventListener("click", () => openAgencyBrandingModal(ag));

  $$("[data-manage-ws]").forEach((b) =>
    b.addEventListener("click", async () => {
      state.activeClientId = b.dataset.manageWs;
      state.activeProjectId = "";
      renderWorkspaceDropdown();
      await loadProjects();
      renderPlanSidebar();
      setActiveView("landing-pages");
      toast("Switched into client workspace");
    })
  );

  $$("[data-renew-client]").forEach((b) =>
    b.addEventListener("click", async () => {
      const current = allClients.find((x) => x.id === b.dataset.renewClient);
      const from = Math.max(Date.now(), Date.parse(current?.plan_expires_at || "") || 0);
      const nextExp = new Date(from + 30 * 86400 * 1000).toISOString().slice(0, 16);
      await api(`/api/admin/clients/${b.dataset.renewClient}`, {
        method: "PATCH",
        body: JSON.stringify({ status: "active", plan_expires_at: nextExp }),
      });
      toast("Plan extended +30 days & activated", "success");
      renderAdminPanel();
    })
  );

  $$("[data-edit-client]").forEach((b) =>
    b.addEventListener("click", () => {
      const c = allClients.find((x) => x.id === b.dataset.editClient);
      openEditClientModal(c);
    })
  );

  $$("[data-reset-pw]").forEach((b) =>
    b.addEventListener("click", async () => {
      try {
        const res = await api(`/api/admin/clients/${b.dataset.resetPw}/reset-password`, {
          method: "POST",
          body: JSON.stringify({ auto_generate: true }),
        });
        showModal(`
          <h3 style="margin-top:0;">Password Reset Complete</h3>
          <p>Share these new credentials securely with the client:</p>
          <div class="kpi-card" style="margin-bottom:16px;">
            <div><strong>Email:</strong> ${esc(res.email)}</div>
            <div style="margin-top:6px;"><strong>New Password:</strong> <code class="inline-code">${esc(res.new_password)}</code></div>
          </div>
          <button class="btn btn-primary" onclick="closeModal()">Done</button>
        `);
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $$("[data-del-client]").forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("Delete this client and all associated projects, LPs, bots, and member logs?")) return;
      try {
        await api(`/api/admin/clients/${b.dataset.delClient}`, { method: "DELETE" });
        const me = await api("/api/auth/me");
        state.workspaces = me.workspaces || [];
        if (state.activeClientId === b.dataset.delClient) state.activeClientId = state.workspaces[0]?.id || null;
        renderWorkspaceDropdown();
        renderAdminPanel();
        toast("Client deleted", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );
}

function openCreateClientModal() {
  const defaultExp = new Date(Date.now() + 30 * 86400 * 1000).toISOString().slice(0, 16);
  showModal(`
    <h3 style="margin-top:0;">Create Client Account</h3>
    <form id="create-client-form">
      <div class="grid grid-2">
        <div class="form-row"><label class="field-label">Company / Brand Name</label><input name="company_name" class="input" required placeholder="Nova Crypto VIP" /></div>
        <div class="form-row"><label class="field-label">Contact Name</label><input name="contact_name" class="input" placeholder="Jordan Lee" /></div>
      </div>
      <div class="grid grid-2">
        <div class="form-row">
          <label class="field-label">Category</label>
          <select name="category" class="input">
            <option>Gaming</option><option>Gambling</option><option>Forex</option><option selected>Crypto</option><option>Education</option><option>Other</option>
          </select>
        </div>
        <div class="form-row">
          <label class="field-label">Plan Tier</label>
          <select name="plan_tier" class="input">
            <option>Starter</option><option selected>Pro</option><option>Agency</option><option>Custom</option>
          </select>
        </div>
      </div>
      <div class="form-row">
        <label class="field-label">Exact Plan Expiry (Date &amp; Time UTC)</label>
        <input name="plan_expires_at" type="datetime-local" class="input" value="${defaultExp}" required />
      </div>
      <div class="form-row">
        <label style="display:flex;align-items:center;gap:8px;font-size:13px;cursor:pointer;">
          <input type="checkbox" id="auto-cred-chk" name="auto_generate_credentials" />
          Auto-generate login email &amp; strong password
        </label>
      </div>
      <div class="grid grid-2" id="manual-cred-fields">
        <div class="form-row"><label class="field-label">Login Email</label><input name="email" type="email" class="input" placeholder="owner@client.com" /></div>
        <div class="form-row"><label class="field-label">Password</label><input name="password" type="text" class="input" placeholder="Min 6 chars" /></div>
      </div>
      <div style="display:flex;justify-content:flex-end;gap:10px;margin-top:12px;">
        <button type="button" class="btn btn-secondary" id="cancel-modal-btn">Cancel</button>
        <button type="submit" class="btn btn-primary">Create Account</button>
      </div>
    </form>
  `);
  $("#cancel-modal-btn").addEventListener("click", closeModal);
  $("#auto-cred-chk").addEventListener("change", (e) => {
    $("#manual-cred-fields").classList.toggle("hidden", e.target.checked);
  });
  $("#create-client-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      company_name: fd.get("company_name"),
      contact_name: fd.get("contact_name"),
      category: fd.get("category"),
      plan_tier: fd.get("plan_tier"),
      plan_expires_at: fd.get("plan_expires_at"),
      auto_generate_credentials: Boolean(fd.get("auto_generate_credentials")),
      email: fd.get("email") || null,
      password: fd.get("password") || null,
    };
    try {
      const res = await api("/api/admin/clients", { method: "POST", body: JSON.stringify(payload) });
      const me = await api("/api/auth/me");
      state.workspaces = me.workspaces || [];
      renderWorkspaceDropdown();
      showModal(`
        <h3 style="margin-top:0;">Client Created Successfully</h3>
        <p>Save these login credentials:</p>
        <div class="kpi-card" style="margin-bottom:16px;">
          <div><strong>Email:</strong> ${esc(res.credentials.email)}</div>
          <div style="margin-top:6px;"><strong>Password:</strong> <code class="inline-code">${esc(res.credentials.password)}</code></div>
        </div>
        <button class="btn btn-primary" id="done-created-btn">Done</button>
      `);
      $("#done-created-btn").addEventListener("click", () => {
        closeModal();
        renderAdminPanel();
      });
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

function openEditClientModal(c) {
  const expVal = (c.plan_expires_at || "").slice(0, 16);
  showModal(`
    <h3 style="margin-top:0;">Manage ${esc(c.company_name)}</h3>
    <form id="edit-client-form">
      <div class="grid grid-2">
        <div class="form-row">
          <label class="field-label">Category</label>
          <select name="category" class="input">
            ${["Gaming", "Gambling", "Forex", "Crypto", "Education", "Other"].map((cat) => `<option ${c.category === cat ? "selected" : ""}>${cat}</option>`).join("")}
          </select>
        </div>
        <div class="form-row">
          <label class="field-label">Plan Tier</label>
          <select name="plan_tier" class="input">
            ${["Starter", "Pro", "Agency", "Custom"].map((p) => `<option ${c.plan_tier === p ? "selected" : ""}>${p}</option>`).join("")}
          </select>
        </div>
      </div>
      <div class="grid grid-2">
        <div class="form-row">
          <label class="field-label">Status</label>
          <select name="status" class="input">
            ${["active", "suspended", "expired"].map((s) => `<option ${c.status === s ? "selected" : ""}>${s}</option>`).join("")}
          </select>
        </div>
        <div class="form-row">
          <label class="field-label">Exact Plan Expiry (UTC)</label>
          <input name="plan_expires_at" type="datetime-local" class="input" value="${esc(expVal)}" required />
        </div>
      </div>
      <div style="display:flex;justify-content:flex-end;gap:10px;margin-top:12px;">
        <button type="button" class="btn btn-secondary" id="cancel-edit-btn">Cancel</button>
        <button type="submit" class="btn btn-primary">Save Changes</button>
      </div>
    </form>
  `);
  $("#cancel-edit-btn").addEventListener("click", closeModal);
  $("#edit-client-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api(`/api/admin/clients/${c.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          category: fd.get("category"),
          plan_tier: fd.get("plan_tier"),
          status: fd.get("status"),
          plan_expires_at: fd.get("plan_expires_at"),
        }),
      });
      closeModal();
      const me = await api("/api/auth/me");
      state.workspaces = me.workspaces || [];
      renderWorkspaceDropdown();
      renderPlanSidebar();
      renderAdminPanel();
      toast("Client updated", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

function openAgencyBrandingModal(ag) {
  showModal(`
    <h3 style="margin-top:0;">Agency Branding &amp; Watermark</h3>
    <form id="agency-branding-form">
      <div class="form-row"><label class="field-label">Agency Name</label><input name="agency_name" class="input" value="${esc(ag.agency_name || "")}" required /></div>
      <div class="form-row"><label class="field-label">Default Footer Watermark</label><input name="footer_watermark" class="input" value="${esc(ag.footer_watermark || "")}" /></div>
      <div class="form-row"><label class="field-label">Agency Telegram Channel URL</label><input name="telegram_channel_url" class="input" value="${esc(ag.telegram_channel_url || "")}" /></div>
      <div class="form-row"><label class="field-label">Support Telegram URL</label><input name="support_telegram_url" class="input" value="${esc(ag.support_telegram_url || "")}" /></div>
      <div style="display:flex;justify-content:flex-end;gap:10px;">
        <button type="button" class="btn btn-secondary" id="cancel-ag-btn">Cancel</button>
        <button type="submit" class="btn btn-primary">Save Branding</button>
      </div>
    </form>
  `);
  $("#cancel-ag-btn").addEventListener("click", closeModal);
  $("#agency-branding-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const res = await api("/api/admin/agency-settings", {
        method: "PUT",
        body: JSON.stringify(Object.fromEntries(fd.entries())),
      });
      state.agency = res.agency;
      $("#sidebar-agency-name").textContent = state.agency.agency_name;
      $("#sidebar-tg-link").href = state.agency.telegram_channel_url || "#";
      closeModal();
      renderAdminPanel();
      toast("Agency branding updated", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

// ---------------- MODULE 2: LIVE REPORTS & ANALYTICS ----------------
async function renderAnalyticsView() {
  const qs = state.activeProjectId ? `?project_id=${encodeURIComponent(state.activeProjectId)}` : "";
  const [data, lpRes, sharesRes] = await Promise.all([
    api(`/api/analytics/dashboard${qs}`),
    api(`/api/landing-pages${qs}`),
    api(`/api/share-links`),
  ]);

  const s = data.summary;
  const ret = data.retention;
  const maxDay = Math.max(1, ...data.seven_day_trend.map((d) => d.sessions));
  const maxHr = Math.max(1, ...data.hourly_trend.map((h) => h.sessions));
  const lps = lpRes.landing_pages || [];
  const shares = sharesRes.share_links || [];

  $("#view-container").innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:18px;flex-wrap:wrap;gap:12px;">
      <div>
        <h1 style="margin:0;font-size:22px;">Live Reports &amp; 3D Telemetry</h1>
        <p class="card-sub">Interactive 3D attribution globe, conversion funnel, retention &amp; Meta UTM generator.</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button class="btn btn-primary btn-sm" id="sim-traffic-btn">+ Simulate Traffic Burst</button>
        ${["daily", "traffic", "project", "campaign"]
          .map((rt) => `<button class="btn btn-secondary btn-sm" data-export-csv="${rt}">Export ${rt.toUpperCase()} CSV</button>`)
          .join("")}
      </div>
    </div>

    <div class="grid grid-4" style="margin-bottom:18px;">
      <div class="kpi-card"><div class="kpi-label">Total Sessions</div><div class="kpi-value">${s.sessions}</div><div class="kpi-meta">Landing page visits</div></div>
      <div class="kpi-card"><div class="kpi-label">Join Clicks</div><div class="kpi-value">${s.clicks}</div><div class="kpi-meta">CTR: ${s.click_through_rate}%</div></div>
      <div class="kpi-card"><div class="kpi-label">Join Requests</div><div class="kpi-value">${s.join_requests}</div><div class="kpi-meta">Matched Joins: ${s.matched_joins}</div></div>
      <div class="kpi-card"><div class="kpi-label">Conversion Rate</div><div class="kpi-value" style="color:var(--success)">${s.overall_conversion_rate}%</div><div class="kpi-meta">${s.active_joined} currently joined</div></div>
    </div>

    <div class="grid grid-2" style="margin-bottom:18px;">
      <div class="card card-3d">
        <div class="card-header">
          <div><h3 class="card-title">3D Live Attribution Globe</h3><p class="card-sub">Drag to rotate • Live Meta Ads &rarr; LP &rarr; Telegram &rarr; CAPI flow.</p></div>
          <span class="badge badge-info">INTERACTIVE 3D</span>
        </div>
        <div class="globe-wrap"><canvas id="analytics-globe-canvas" class="globe-canvas"></canvas></div>
      </div>

      <div class="card card-3d">
        <div class="card-header"><h3 class="card-title">Conversion Funnel &amp; Drop-Off</h3></div>
        ${data.funnel
          .map(
            (f) => `
          <div class="funnel-row">
            <div class="funnel-head">
              <span>${esc(f.stage)}</span>
              <span>${f.count} <span style="color:var(--text-muted);font-weight:500;">(${f.rate_from_prev}% • drop-off ${f.drop_off_pct}%)</span></span>
            </div>
            <div class="bar-track"><div class="bar-fill" style="width:${f.rate_from_prev}%"></div></div>
          </div>`
          )
          .join("")}
      </div>
    </div>

    <div class="card" style="margin-bottom:18px;">
      <div class="card-header"><h3 class="card-title">Member Retention &amp; Best Insights</h3></div>
      <div class="grid grid-6">
        <div class="kpi-card"><div class="kpi-label">1H Retention</div><div class="kpi-value" style="color:var(--info)">${ret["1h"].rate}%</div><div class="kpi-meta">${ret["1h"].retained}/${ret["1h"].eligible}</div></div>
        <div class="kpi-card"><div class="kpi-label">24H Retention</div><div class="kpi-value" style="color:var(--success)">${ret["24h"].rate}%</div><div class="kpi-meta">${ret["24h"].retained}/${ret["24h"].eligible}</div></div>
        <div class="kpi-card"><div class="kpi-label">7D Retention</div><div class="kpi-value" style="color:var(--accent)">${ret["7d"].rate}%</div><div class="kpi-meta">${ret["7d"].retained}/${ret["7d"].eligible}</div></div>
        <div class="kpi-card"><div class="kpi-label">Best Hour (UTC)</div><div style="font-weight:800;font-size:20px;margin-top:6px;">${esc(data.insights.best_hour.hour)}</div><div class="kpi-meta">${data.insights.best_hour.joins} joins</div></div>
        <div class="kpi-card"><div class="kpi-label">Best Day</div><div style="font-weight:800;font-size:20px;margin-top:6px;">${esc(data.insights.best_day.label)}</div><div class="kpi-meta">${data.insights.best_day.joins} joins</div></div>
        <div class="kpi-card"><div class="kpi-label">Top Campaign</div><div style="font-weight:800;margin-top:6px;font-size:13px;word-break:break-word;">${esc(data.insights.best_campaign.campaign)}</div><div class="kpi-meta">${data.insights.best_campaign.conversion_rate}% conv</div></div>
      </div>
    </div>

    <div class="grid grid-2" style="margin-bottom:18px;">
      <div class="card">
        <div class="card-header">
          <h3 class="card-title">7-Day 3D Traffic &amp; Joins Trend</h3>
          <span class="card-sub"><span style="color:#6366f1;">■</span> Sessions &nbsp; <span style="color:#10b981;">■</span> Joins</span>
        </div>
        <div style="display:flex;align-items:flex-end;gap:10px;height:155px;padding-top:12px;">
          ${data.seven_day_trend
            .map(
              (d) => `
            <div style="flex:1;text-align:center;">
              <div style="height:115px;display:flex;align-items:flex-end;justify-content:center;gap:5px;">
                <div class="bar-3d" title="Sessions: ${d.sessions}" style="width:15px;background:linear-gradient(180deg,#818cf8,#4f46e5);height:${Math.max(5, Math.round((d.sessions / maxDay) * 100))}%"></div>
                <div class="bar-3d" title="Joins: ${d.joins}" style="width:15px;background:linear-gradient(180deg,#34d399,#059669);height:${Math.max(5, Math.round((d.joins / maxDay) * 100))}%"></div>
              </div>
              <div style="font-size:11px;color:var(--text-muted);margin-top:6px;">${esc(d.label)}</div>
            </div>`
            )
            .join("")}
        </div>
      </div>

      <div class="card">
        <div class="card-header"><h3 class="card-title">Hourly Performance (24h UTC)</h3></div>
        <div style="display:flex;align-items:flex-end;gap:4px;height:155px;padding-top:12px;">
          ${data.hourly_trend
            .map(
              (h, idx) => `
            <div style="flex:1;text-align:center;">
              <div style="height:115px;display:flex;align-items:flex-end;justify-content:center;">
                <div class="bar-3d" title="${h.hour}: ${h.sessions} sessions, ${h.joins} joins" style="width:100%;background:linear-gradient(180deg,#22d3ee,#6366f1);height:${Math.max(5, Math.round((h.sessions / maxHr) * 100))}%"></div>
              </div>
              <div style="font-size:9px;color:var(--text-muted);margin-top:6px;">${idx % 4 === 0 ? h.hour.slice(0, 2) : ""}</div>
            </div>`
            )
            .join("")}
        </div>
      </div>
    </div>

    <div class="grid grid-2" style="margin-bottom:18px;">
      <div class="card">
        <div class="card-header"><h3 class="card-title">Traffic Sources &amp; Devices</h3></div>
        <div class="table-wrap" style="margin-bottom:14px;">
          <table class="compact-table">
            <thead><tr><th>Source</th><th>Sess</th><th>Clicks</th><th>Joins</th></tr></thead>
            <tbody>
              ${data.sources.map((r) => `<tr><td><strong>${esc(r.source)}</strong></td><td>${r.sessions}</td><td>${r.clicks}</td><td>${r.joins}</td></tr>`).join("") || '<tr><td colspan="4">No data</td></tr>'}
            </tbody>
          </table>
        </div>
        <div class="grid grid-3">
          ${data.devices.map((d) => `<div class="kpi-card"><div class="kpi-label">${esc(d.device)}</div><div class="kpi-value" style="font-size:20px;">${d.sessions}</div><div class="kpi-meta">${d.joins} joins</div></div>`).join("")}
        </div>
      </div>

      <div class="card">
        <div class="card-header"><h3 class="card-title">Campaign Insights</h3></div>
        <div class="table-wrap">
          <table class="compact-table">
            <thead><tr><th>Campaign</th><th>Source</th><th>Sess</th><th>Joins</th><th>Conv</th></tr></thead>
            <tbody>
              ${data.campaigns.map((c) => `<tr><td><strong>${esc(c.campaign)}</strong></td><td>${esc(c.source)}</td><td>${c.sessions}</td><td>${c.joins}</td><td>${c.conversion_rate}%</td></tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="grid grid-2">
      <div class="card">
        <div class="card-header"><h3 class="card-title">Dynamic Meta Ads UTM Generator</h3></div>
        <div class="grid grid-2">
          <div class="form-row">
            <label class="field-label">Landing Page</label>
            <select id="utm-lp" class="input">
              ${lps.map((lp) => `<option value="${esc(lp.slug)}">${esc(lp.name)} (/lp/${esc(lp.slug)})</option>`).join("")}
            </select>
          </div>
          <div class="form-row"><label class="field-label">utm_source</label><input id="utm-source" class="input" value="meta_ads" /></div>
          <div class="form-row"><label class="field-label">utm_medium</label><input id="utm-medium" class="input" value="paid_social" /></div>
          <div class="form-row"><label class="field-label">utm_campaign</label><input id="utm-campaign" class="input" value="{{campaign.name}}" /></div>
          <div class="form-row"><label class="field-label">utm_content</label><input id="utm-content" class="input" value="{{ad.name}}" /></div>
          <div class="form-row"><label class="field-label">utm_term</label><input id="utm-term" class="input" value="{{adset.name}}" /></div>
        </div>
        <div class="form-row">
          <label class="field-label">Generated Meta Ads Tracking URL</label>
          <div style="display:flex;gap:8px;">
            <input id="utm-output" class="input" readonly />
            <button class="btn btn-primary" id="copy-utm-btn">Copy</button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Expiring Read-Only Share Reports</h3><p class="card-sub">Create client-safe report links with auto-expiry.</p></div>
        </div>
        <form id="create-share-form" style="display:flex;gap:8px;margin-bottom:14px;flex-wrap:wrap;">
          <input name="label" class="input" style="flex:2;min-width:150px;" placeholder="Report title" value="Live Client Performance" required />
          <select name="expires_in_hours" class="input" style="flex:1;min-width:110px;">
            <option value="24">24 Hours</option>
            <option value="168" selected>7 Days</option>
            <option value="720">30 Days</option>
          </select>
          <button type="submit" class="btn btn-primary">Generate</button>
        </form>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Label</th><th>Expires (UTC)</th><th>Actions</th></tr></thead>
            <tbody>
              ${shares
                .map((sh) => {
                  const revoked = Boolean(sh.revoked_at);
                  const url = `${window.location.origin}/r/${sh.token}`;
                  return `<tr>
                    <td><strong>${esc(sh.label)}</strong> ${revoked ? '<span class="badge badge-danger">Revoked</span>' : ""}</td>
                    <td style="font-size:12px;">${esc(sh.expires_at.replace("T", " ").slice(0, 16))}</td>
                    <td>
                      <div style="display:flex;gap:6px;">
                        <a href="${esc(url)}" target="_blank" class="btn btn-secondary btn-sm">Open</a>
                        ${!revoked ? `<button class="btn btn-danger btn-sm" data-revoke-share="${esc(sh.id)}">Revoke</button>` : ""}
                      </div>
                    </td>
                  </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  state.cleanupGlobe3D = initTelemetryGlobe3D($("#analytics-globe-canvas"), {
    sessions: s.sessions,
    joins: s.matched_joins,
  });

  $("#sim-traffic-btn").addEventListener("click", async () => {
    try {
      const res = await api(`/api/analytics/simulate-traffic?count=6${state.activeProjectId ? `&project_id=${encodeURIComponent(state.activeProjectId)}` : ""}`, {
        method: "POST",
      });
      toast(`Simulated ${res.sessions_added} sessions & ${res.clicks_added} clicks!`, "success");
      renderAnalyticsView();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $$("[data-export-csv]").forEach((b) =>
    b.addEventListener("click", () => {
      const rt = b.dataset.exportCsv;
      const p = state.activeProjectId ? `&project_id=${encodeURIComponent(state.activeProjectId)}` : "";
      const c = state.user?.role === "admin" && state.activeClientId ? `&client_id=${encodeURIComponent(state.activeClientId)}` : "";
      window.open(`/api/analytics/export?report_type=${rt}${p}${c}`, "_blank");
    })
  );

  function refreshUtm() {
    const slug = $("#utm-lp")?.value || "";
    const u = new URL(`${window.location.origin}/lp/${slug}`);
    ["source", "medium", "campaign", "content", "term"].forEach((k) => {
      const val = $(`#utm-${k}`).value.trim();
      if (val) u.searchParams.set(`utm_${k}`, val);
    });
    // Keep Meta macros like {{campaign.name}} readable without decoding anything else.
    $("#utm-output").value = u.toString().replace(/%7B/gi, "{").replace(/%7D/gi, "}");
  }
  ["#utm-lp", "#utm-source", "#utm-medium", "#utm-campaign", "#utm-content", "#utm-term"].forEach((id) => {
    $(id)?.addEventListener("input", refreshUtm);
    $(id)?.addEventListener("change", refreshUtm);
  });
  refreshUtm();
  $("#copy-utm-btn")?.addEventListener("click", () => {
    navigator.clipboard?.writeText($("#utm-output").value);
    toast("Tracking URL copied!", "success");
  });

  $("#create-share-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api("/api/share-links", {
        method: "POST",
        body: JSON.stringify({
          project_id: state.activeProjectId || null,
          label: fd.get("label"),
          expires_in_hours: Number(fd.get("expires_in_hours")),
        }),
      });
      toast("Shareable report link created!", "success");
      renderAnalyticsView();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $$("[data-revoke-share]").forEach((b) =>
    b.addEventListener("click", async () => {
      await api(`/api/share-links/${b.dataset.revokeShare}/revoke`, { method: "POST" });
      toast("Share link revoked", "success");
      renderAnalyticsView();
    })
  );
}

// ---------------- MODULE 3: ADVANCED LANDING PAGE BUILDER ----------------
async function renderLandingPagesView() {
  const qs = state.activeProjectId ? `?project_id=${encodeURIComponent(state.activeProjectId)}` : "";
  const data = await api(`/api/landing-pages${qs}`);
  const lps = data.landing_pages || [];
  if (!state.selectedLpId || !lps.some((l) => l.id === state.selectedLpId)) {
    state.selectedLpId = lps[0]?.id || null;
  }
  const activeLp = lps.find((l) => l.id === state.selectedLpId) || null;
  const cfg = activeLp?.config || {
    badge: "VERIFIED TELEGRAM CHANNEL",
    headline: "Join Our Exclusive Channel",
    description: "Real-time insights and verified alerts.",
    cta_text: "Join Telegram Channel",
    subscribers_label: "10,000+ members",
    highlights: ["Instant access", "Verified setups", "Zero spam"],
    bg_color: "#090d16",
    card_color: "#111827",
    accent_color: "#6366f1",
    text_color: "#f8fafc",
    layout: "centered",
    logo_url: "",
    enable_3d: true,
    glass_mode: true,
    show_live_pulse: true,
  };

  $("#view-container").innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:18px;flex-wrap:wrap;gap:12px;">
      <div>
        <h1 style="margin:0;font-size:22px;">Advanced 3D Landing Page Builder</h1>
        <p class="card-sub">5 templates (incl. 3D Holo Sphere), glassmorphism, QR codes, A/B cloning &amp; Desktop/Mobile preview.</p>
      </div>
      <button class="btn btn-primary" id="new-lp-btn">+ Create Landing Page</button>
    </div>

    <div class="card" style="margin-bottom:18px;">
      <div class="table-wrap">
        <table>
          <thead><tr><th>Page Name</th><th>Project</th><th>Mode / Template</th><th>Sessions</th><th>Clicks (CTR)</th><th>Joins (Conv)</th><th>Actions</th></tr></thead>
          <tbody>
            ${lps
              .map(
                (lp) => `
              <tr>
                <td><strong>${esc(lp.name)}</strong><div style="font-size:11.5px;color:var(--text-muted);">/lp/${esc(lp.slug)}</div></td>
                <td>${esc(lp.project_name)}</td>
                <td>${lp.mode === "custom_html" ? '<span class="badge badge-info">Custom HTML</span>' : `<span class="badge badge-accent">${lp.template_id == 5 ? "3D Holo #5" : `Template #${lp.template_id}`}</span>`}</td>
                <td>${lp.total_sessions}</td>
                <td>${lp.total_clicks} (${lp.ctr}%)</td>
                <td><strong>${lp.total_joins}</strong> (${lp.conversion_rate}%)</td>
                <td>
                  <div style="display:flex;gap:6px;flex-wrap:wrap;">
                    <button class="btn btn-primary btn-sm" data-edit-lp="${esc(lp.id)}">Customize</button>
                    <button class="btn btn-secondary btn-sm" data-copy-lp="${esc(lp.slug)}">Copy</button>
                    <button class="btn btn-secondary btn-sm" data-qr-lp="${esc(lp.id)}" data-qr-slug="${esc(lp.slug)}">QR</button>
                    <button class="btn btn-secondary btn-sm" data-clone-lp="${esc(lp.id)}">Clone</button>
                    <a href="/lp/${esc(lp.slug)}" target="_blank" class="btn btn-secondary btn-sm">Open</a>
                    <button class="btn btn-danger btn-sm" data-del-lp="${esc(lp.id)}">Delete</button>
                  </div>
                </td>
              </tr>`
              )
              .join("") || '<tr><td colspan="7">No landing pages yet. Create one above!</td></tr>'}
          </tbody>
        </table>
      </div>
    </div>

    ${
      activeLp
        ? `
    <div class="grid grid-2">
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Editing: ${esc(activeLp.name)}</h3><p class="card-sub">3D Holographic Sphere, Z-depth glass tilt &amp; automatic join tracking.</p></div>
          <button type="button" class="btn btn-secondary btn-sm" id="apply-holo-preset-btn">Apply 3D Holo Preset</button>
        </div>
        <form id="lp-editor-form">
          <div class="grid grid-2">
            <div class="form-row"><label class="field-label">Page Title</label><input name="name" class="input" value="${esc(activeLp.name)}" required /></div>
            <div class="form-row"><label class="field-label">URL Slug</label><input name="slug" class="input" value="${esc(activeLp.slug)}" required /></div>
          </div>
          <div class="grid grid-3">
            <div class="form-row">
              <label class="field-label">Mode</label>
              <select name="mode" id="lp-mode-select" class="input">
                <option value="template" ${activeLp.mode === "template" ? "selected" : ""}>Ready Template</option>
                <option value="custom_html" ${activeLp.mode === "custom_html" ? "selected" : ""}>Custom HTML</option>
              </select>
            </div>
            <div class="form-row">
              <label class="field-label">Template (1-5)</label>
              <select name="template_id" class="input">
                <option value="1" ${activeLp.template_id == 1 ? "selected" : ""}>1. Dark VIP Card</option>
                <option value="2" ${activeLp.template_id == 2 ? "selected" : ""}>2. Split Urgency</option>
                <option value="3" ${activeLp.template_id == 3 ? "selected" : ""}>3. Gold Signal Pro</option>
                <option value="4" ${activeLp.template_id == 4 ? "selected" : ""}>4. Clean Academy</option>
                <option value="5" ${activeLp.template_id == 5 ? "selected" : ""}>5. 3D Holographic Sphere</option>
              </select>
            </div>
            <div class="form-row">
              <label class="field-label">Auto-Redirect (sec, 0=off)</label>
              <input name="redirect_seconds" type="number" min="0" max="120" class="input" value="${activeLp.redirect_seconds}" />
            </div>
          </div>

          <div id="tpl-fields" class="${activeLp.mode === "custom_html" ? "hidden" : ""}">
            <div class="grid grid-2">
              <div class="form-row"><label class="field-label">Badge Text</label><input name="badge" class="input" value="${esc(cfg.badge || "")}" /></div>
              <div class="form-row"><label class="field-label">Subscribers Label</label><input name="subscribers_label" class="input" value="${esc(cfg.subscribers_label || "")}" /></div>
            </div>
            <div class="form-row"><label class="field-label">Headline</label><input name="headline" class="input" value="${esc(cfg.headline || "")}" /></div>
            <div class="form-row"><label class="field-label">Description</label><textarea name="description" class="input" rows="2">${esc(cfg.description || "")}</textarea></div>
            <div class="form-row"><label class="field-label">Bullet Highlights (one per line)</label><textarea name="highlights_text" class="input" rows="3">${esc((cfg.highlights || []).join("\n"))}</textarea></div>
            <div class="grid grid-2">
              <div class="form-row"><label class="field-label">CTA Button Text</label><input name="cta_text" class="input" value="${esc(cfg.cta_text || "")}" /></div>
              <div class="form-row"><label class="field-label">Logo URL (optional)</label><input name="logo_url" class="input" value="${esc(cfg.logo_url || "")}" placeholder="Auto-uses synced channel logo" /></div>
            </div>
            <div class="grid grid-2">
              <div class="form-row">
                <label class="field-label">Layout</label>
                <select name="layout" class="input">
                  <option value="centered" ${cfg.layout === "centered" ? "selected" : ""}>Centered Card</option>
                  <option value="split" ${cfg.layout === "split" ? "selected" : ""}>Split Hero</option>
                </select>
              </div>
              <div class="form-row" style="display:flex;flex-direction:column;justify-content:center;gap:6px;padding-top:12px;">
                <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;cursor:pointer;">
                  <input type="checkbox" name="enable_3d" ${cfg.enable_3d !== false ? "checked" : ""} /> 3D Sphere &amp; Z-Depth Tilt
                </label>
                <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;cursor:pointer;">
                  <input type="checkbox" name="glass_mode" ${cfg.glass_mode !== false ? "checked" : ""} /> Holographic Glass Blur
                </label>
                <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;cursor:pointer;">
                  <input type="checkbox" name="show_live_pulse" ${cfg.show_live_pulse !== false ? "checked" : ""} /> Live Verified Status Pill
                </label>
              </div>
            </div>
            <div class="grid grid-4">
              <div class="form-row"><label class="field-label">Background</label><input name="bg_color" type="color" class="input" style="height:38px;padding:3px;" value="${esc(cfg.bg_color || "#090d16")}" /></div>
              <div class="form-row"><label class="field-label">Card</label><input name="card_color" type="color" class="input" style="height:38px;padding:3px;" value="${esc(cfg.card_color || "#111827")}" /></div>
              <div class="form-row"><label class="field-label">Accent/Btn</label><input name="accent_color" type="color" class="input" style="height:38px;padding:3px;" value="${esc(cfg.accent_color || "#6366f1")}" /></div>
              <div class="form-row"><label class="field-label">Text</label><input name="text_color" type="color" class="input" style="height:38px;padding:3px;" value="${esc(cfg.text_color || "#f8fafc")}" /></div>
            </div>
          </div>

          <div id="custom-html-fields" class="${activeLp.mode === "custom_html" ? "" : "hidden"}">
            <div class="form-row">
              <label class="field-label">Upload .html File</label>
              <input type="file" id="html-upload-input" accept=".html,.htm" class="input" />
            </div>
            <div class="form-row">
              <label class="field-label">Or Edit Custom HTML (add data-join-btn="1" on your CTA)</label>
              <textarea name="custom_html" class="input" rows="8" style="font-family:monospace;font-size:12px;">${esc(activeLp.custom_html || "<!DOCTYPE html><html><body style='background:#0b1120;color:#fff;font-family:sans-serif;text-align:center;padding:60px;'><h1>Custom HTML Landing Page</h1><button data-join-btn='1' style='padding:14px 28px;background:#6366f1;color:#fff;border:none;border-radius:10px;font-size:16px;cursor:pointer;'>Join Telegram Now</button></body></html>")}</textarea>
            </div>
          </div>

          <div class="grid grid-2">
            <div class="form-row">
              <label class="field-label">Custom Watermark Override</label>
              <input name="custom_watermark" class="input" placeholder="Leave blank for agency default" value="${esc(activeLp.custom_watermark || "")}" />
            </div>
            <div class="form-row" style="display:flex;align-items:flex-end;padding-bottom:8px;">
              <label style="display:flex;align-items:center;gap:8px;font-size:13px;cursor:pointer;">
                <input type="checkbox" name="show_watermark" ${activeLp.show_watermark ? "checked" : ""} /> Show Footer Watermark
              </label>
            </div>
          </div>

          <div style="display:flex;gap:10px;justify-content:flex-end;">
            <button type="submit" class="btn btn-primary">Save &amp; Update Live Preview</button>
          </div>
        </form>
      </div>

      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Responsive Live Preview</h3><p class="card-sub">/lp/${esc(activeLp.slug)}</p></div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" class="btn ${state.lpPreviewMode === "desktop" ? "btn-primary" : "btn-secondary"} btn-sm" id="prev-desktop-btn">Desktop</button>
            <button type="button" class="btn ${state.lpPreviewMode === "mobile" ? "btn-primary" : "btn-secondary"} btn-sm" id="prev-mobile-btn">Mobile (390px)</button>
            <a href="/lp/${esc(activeLp.slug)}" target="_blank" class="btn btn-secondary btn-sm">Open Live</a>
          </div>
        </div>
        <div class="preview-stage">
          <iframe id="lp-preview-iframe" class="preview-frame ${state.lpPreviewMode === "mobile" ? "mobile-mode" : ""}" src="/lp/${esc(activeLp.slug)}?preview=1&t=${Date.now()}"></iframe>
        </div>
      </div>
    </div>
    `
        : ""
    }
  `;

  $("#new-lp-btn").addEventListener("click", openCreateLpModal);

  $("#prev-desktop-btn")?.addEventListener("click", () => {
    state.lpPreviewMode = "desktop";
    $("#lp-preview-iframe")?.classList.remove("mobile-mode");
    renderLandingPagesView();
  });
  $("#prev-mobile-btn")?.addEventListener("click", () => {
    state.lpPreviewMode = "mobile";
    $("#lp-preview-iframe")?.classList.add("mobile-mode");
    renderLandingPagesView();
  });

  $$("[data-copy-lp]").forEach((b) =>
    b.addEventListener("click", () => {
      const url = `${window.location.origin}/lp/${b.dataset.copyLp}`;
      navigator.clipboard?.writeText(url);
      toast(`Copied ${url}`, "success");
    })
  );

  $$("[data-clone-lp]").forEach((b) =>
    b.addEventListener("click", async () => {
      try {
        const res = await api(`/api/landing-pages/${b.dataset.cloneLp}/duplicate`, { method: "POST" });
        state.selectedLpId = res.landing_page.id;
        toast("Landing page cloned!", "success");
        renderLandingPagesView();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $$("[data-qr-lp]").forEach((b) =>
    b.addEventListener("click", () => {
      const lpUrl = `${window.location.origin}/lp/${b.dataset.qrSlug}`;
      // <img> and download links cannot send the workspace header, so pass it in the URL.
      const ws = state.user?.role === "admin" && state.activeClientId ? `?client_id=${encodeURIComponent(state.activeClientId)}` : "";
      const qrSrc = `/api/landing-pages/${b.dataset.qrLp}/qr${ws}`;
      showModal(`
        <h3 style="margin-top:0;">QR Code for /lp/${esc(b.dataset.qrSlug)}</h3>
        <div style="text-align:center;background:#fff;padding:18px;border-radius:14px;margin:14px 0;">
          <img src="${esc(qrSrc)}" alt="QR Code" style="width:210px;height:210px;" />
        </div>
        <div style="font-size:12px;margin-bottom:14px;"><code class="inline-code">${esc(lpUrl)}</code></div>
        <div style="display:flex;gap:10px;justify-content:flex-end;">
          <a href="${esc(qrSrc)}" download="qr_${esc(b.dataset.qrSlug)}.svg" class="btn btn-secondary">Download SVG</a>
          <button class="btn btn-primary" onclick="closeModal()">Done</button>
        </div>
      `);
    })
  );

  $("#apply-holo-preset-btn")?.addEventListener("click", () => {
    const f = $("#lp-editor-form");
    if (!f) return;
    f.template_id.value = "5";
    f.bg_color.value = "#040814";
    f.card_color.value = "#0f172a";
    f.accent_color.value = "#6366f1";
    f.text_color.value = "#f8fafc";
    f.enable_3d.checked = true;
    f.glass_mode.checked = true;
    f.show_live_pulse.checked = true;
    toast("3D Holo Preset applied — click Save to update preview!", "info");
  });

  $$("[data-edit-lp]").forEach((b) =>
    b.addEventListener("click", () => {
      state.selectedLpId = b.dataset.editLp;
      renderLandingPagesView();
    })
  );

  $$("[data-del-lp]").forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("Delete this landing page?")) return;
      await api(`/api/landing-pages/${b.dataset.delLp}`, { method: "DELETE" });
      toast("Landing page deleted", "success");
      renderLandingPagesView();
    })
  );

  $("#lp-mode-select")?.addEventListener("change", (e) => {
    const isCustom = e.target.value === "custom_html";
    $("#tpl-fields").classList.toggle("hidden", isCustom);
    $("#custom-html-fields").classList.toggle("hidden", !isCustom);
  });

  $("#html-upload-input")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file || !activeLp) return;
    const fd = new FormData();
    fd.append("file", file);
    try {
      await api(`/api/landing-pages/${activeLp.id}/upload-html`, { method: "POST", body: fd });
      toast("Custom HTML uploaded!", "success");
      renderLandingPagesView();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#lp-editor-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const mode = fd.get("mode");
    const highlights = String(fd.get("highlights_text") || "")
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);

    const payload = {
      name: fd.get("name"),
      slug: fd.get("slug"),
      mode,
      template_id: Number(fd.get("template_id")),
      redirect_seconds: Number(fd.get("redirect_seconds") || 0),
      show_watermark: Boolean(fd.get("show_watermark")),
      custom_watermark: fd.get("custom_watermark") || "",
      config: {
        ...cfg,
        badge: fd.get("badge"),
        subscribers_label: fd.get("subscribers_label"),
        headline: fd.get("headline"),
        description: fd.get("description"),
        highlights: highlights.length ? highlights : cfg.highlights,
        cta_text: fd.get("cta_text"),
        logo_url: fd.get("logo_url") || "",
        layout: fd.get("layout"),
        enable_3d: Boolean(fd.get("enable_3d")),
        glass_mode: Boolean(fd.get("glass_mode")),
        show_live_pulse: Boolean(fd.get("show_live_pulse")),
        bg_color: fd.get("bg_color"),
        card_color: fd.get("card_color"),
        accent_color: fd.get("accent_color"),
        text_color: fd.get("text_color"),
      },
    };
    if (mode === "custom_html") {
      payload.custom_html = fd.get("custom_html");
    }
    try {
      await api(`/api/landing-pages/${activeLp.id}`, { method: "PATCH", body: JSON.stringify(payload) });
      toast("Landing page saved!", "success");
      renderLandingPagesView();
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

function openCreateLpModal() {
  if (!state.projects.length) {
    toast("Create a project first in Security & Workspace", "error");
    return;
  }
  showModal(`
    <h3 style="margin-top:0;">Create New Landing Page</h3>
    <form id="create-lp-form">
      <div class="form-row">
        <label class="field-label">Project</label>
        <select name="project_id" class="input">
          ${state.projects.map((p) => `<option value="${esc(p.id)}" ${p.id === state.activeProjectId ? "selected" : ""}>${esc(p.name)}</option>`).join("")}
        </select>
      </div>
      <div class="grid grid-2">
        <div class="form-row"><label class="field-label">Page Name</label><input name="name" class="input" required placeholder="VIP Signals Promo" /></div>
        <div class="form-row"><label class="field-label">Slug</label><input name="slug" class="input" required placeholder="vip-signals-promo" /></div>
      </div>
      <div class="grid grid-2">
        <div class="form-row">
          <label class="field-label">Template</label>
          <select name="template_id" class="input">
            <option value="1">1. Dark VIP Card</option>
            <option value="2">2. Split Urgency</option>
            <option value="3">3. Gold Signal Pro</option>
            <option value="4">4. Clean Academy</option>
            <option value="5">5. 3D Holographic Sphere</option>
          </select>
        </div>
        <div class="form-row"><label class="field-label">Auto-Redirect (sec)</label><input name="redirect_seconds" type="number" min="0" max="120" value="0" class="input" /></div>
      </div>
      <div style="display:flex;justify-content:flex-end;gap:10px;">
        <button type="button" class="btn btn-secondary" id="cancel-lp-btn">Cancel</button>
        <button type="submit" class="btn btn-primary">Create Page</button>
      </div>
    </form>
  `);
  $("#cancel-lp-btn").addEventListener("click", closeModal);
  $("#create-lp-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const res = await api("/api/landing-pages", {
        method: "POST",
        body: JSON.stringify({
          project_id: fd.get("project_id"),
          name: fd.get("name"),
          slug: fd.get("slug"),
          template_id: Number(fd.get("template_id")),
          redirect_seconds: Number(fd.get("redirect_seconds") || 0),
        }),
      });
      state.selectedLpId = res.landing_page.id;
      closeModal();
      toast("Landing page created!", "success");
      renderLandingPagesView();
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

// ---------------- MODULE 4: TELEGRAM BOT AUTOMATION ----------------
async function renderTelegramView() {
  const pid = state.activeProjectId || state.projects[0]?.id;
  if (!pid) {
    $("#view-container").innerHTML = `<div class="card"><h3>No Projects</h3><p>Create a project first.</p></div>`;
    return;
  }
  const data = await api(`/api/telegram/${pid}`);
  const bot = data.bot;
  const alerts = data.alerts || [];
  const webhookUrl = `${window.location.origin}/webhooks/telegram/${bot.id}`;

  $("#view-container").innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:18px;flex-wrap:wrap;gap:12px;">
      <div>
        <h1 style="margin:0;font-size:22px;">Telegram Bot Automation</h1>
        <p class="card-sub">Connect Bot Token &amp; Channel ID, 0–600s approval delay, Premium user filtering, Welcome DMs &amp; simulation.</p>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button class="btn btn-secondary" id="check-bot-health-btn">Check Bot Health</button>
        <button class="btn btn-secondary" id="sync-logo-btn">Sync Channel Logo</button>
      </div>
    </div>

    <div class="grid grid-2">
      <div class="card">
        <div class="card-header">
          <div style="display:flex;align-items:center;gap:12px;">
            ${bot.channel_logo_url ? `<img src="${esc(bot.channel_logo_url)}?t=${Date.now()}" style="width:44px;height:44px;border-radius:50%;object-fit:cover;" />` : `<div class="brand-badge">TG</div>`}
            <div>
              <h3 class="card-title">${esc(bot.channel_title || "Channel Automation")}</h3>
              <p class="card-sub">${statusBadge(bot.health_status)} &nbsp; ${esc(bot.health_message)}</p>
            </div>
          </div>
        </div>
        <form id="bot-config-form">
          <div class="grid grid-2">
            <div class="form-row"><label class="field-label">Bot Token (masked: ${esc(bot.masked_token || "not set")})</label><input name="bot_token" class="input" placeholder="Paste new BotFather token to update" /></div>
            <div class="form-row"><label class="field-label">Bot Username</label><input name="bot_username" class="input" value="${esc(bot.bot_username || "")}" placeholder="YourGateBot" /></div>
          </div>
          <div class="grid grid-2">
            <div class="form-row"><label class="field-label">Channel ID</label><input name="channel_id" class="input" value="${esc(bot.channel_id || "")}" placeholder="-1001234567890" /></div>
            <div class="form-row"><label class="field-label">Channel Title</label><input name="channel_title" class="input" value="${esc(bot.channel_title || "")}" /></div>
          </div>
          <div class="grid grid-2">
            <div class="form-row">
              <label class="field-label">Approval Delay (0–600 seconds): <strong id="delay-val">${bot.approval_delay_sec}s</strong></label>
              <input name="approval_delay_sec" id="delay-slider" type="range" min="0" max="600" value="${bot.approval_delay_sec}" style="width:100%;" />
            </div>
            <div class="form-row">
              <label class="field-label">Telegram Premium User Policy</label>
              <select name="premium_policy" class="input">
                <option value="allow" ${bot.premium_policy === "allow" ? "selected" : ""}>Allow Premium Users</option>
                <option value="decline" ${bot.premium_policy === "decline" ? "selected" : ""}>Decline Premium Users</option>
                <option value="ban" ${bot.premium_policy === "ban" ? "selected" : ""}>Ban Premium Users</option>
              </select>
            </div>
          </div>
          <div class="form-row" style="display:flex;gap:18px;flex-wrap:wrap;">
            <label style="display:flex;align-items:center;gap:8px;font-size:13px;"><input type="checkbox" name="auto_approve" ${bot.auto_approve ? "checked" : ""} /> Auto-Approve Join Requests</label>
            <label style="display:flex;align-items:center;gap:8px;font-size:13px;"><input type="checkbox" name="welcome_dm_enabled" ${bot.welcome_dm_enabled ? "checked" : ""} /> Send Automated Welcome DM</label>
            <label style="display:flex;align-items:center;gap:8px;font-size:13px;"><input type="checkbox" name="is_active" ${bot.is_active ? "checked" : ""} /> Bot Active</label>
          </div>
          <div class="form-row">
            <label class="field-label">Welcome DM Template ({first_name}, {username})</label>
            <textarea name="welcome_dm_text" class="input" rows="3">${esc(bot.welcome_dm_text || "")}</textarea>
          </div>
          <div class="form-row">
            <label class="field-label">Real-Time Join Alert Chat ID (optional)</label>
            <input name="alert_chat_id" class="input" value="${esc(bot.alert_chat_id || "")}" placeholder="-1009911223344" />
          </div>
          <button type="submit" class="btn btn-primary">Save Bot Settings</button>
        </form>
      </div>

      <div style="display:flex;flex-direction:column;gap:16px;">
        <div class="card">
          <div class="card-header"><h3 class="card-title">Webhook Endpoint &amp; Secret</h3></div>
          <div class="form-row">
            <label class="field-label">Telegram Webhook URL</label>
            <div style="display:flex;gap:8px;"><input class="input" id="wh-url-inp" readonly value="${esc(webhookUrl)}" /><button type="button" class="btn btn-secondary btn-sm" id="copy-wh-btn">Copy</button></div>
          </div>
          <div style="font-size:12px;color:var(--text-muted);">Header <code class="inline-code">X-Telegram-Bot-Api-Secret-Token</code>: <code class="inline-code">${esc(bot.webhook_secret)}</code></div>
        </div>

        <div class="card">
          <div class="card-header"><div><h3 class="card-title">Simulate Join / Leave Testing</h3><p class="card-sub">Test approval delay, Premium filter, Welcome DM &amp; Meta CAPI without real ad spend.</p></div></div>
          <form id="simulate-form">
            <div class="grid grid-2">
              <div class="form-row"><label class="field-label">Simulated User Name</label><input name="full_name" class="input" value="Alex Rivera" /></div>
              <div class="form-row"><label class="field-label">UTM Campaign</label><input name="utm_campaign" class="input" value="Q4_Crypto_Broad_01" /></div>
            </div>
            <div class="form-row">
              <label style="display:flex;align-items:center;gap:8px;font-size:13px;">
                <input type="checkbox" name="is_premium" /> Simulate Telegram Premium User
              </label>
            </div>
            <div style="display:flex;gap:10px;flex-wrap:wrap;">
              <button type="submit" class="btn btn-success">Simulate Join Request</button>
              <button type="button" class="btn btn-secondary" id="sim-leave-btn">Simulate Leave</button>
            </div>
          </form>
        </div>

        <div class="card">
          <div class="card-header"><h3 class="card-title">Real-Time Join Alerts (with UTM Details)</h3></div>
          <div style="max-height:260px;overflow-y:auto;">
            ${alerts
              .map(
                (a) => `
              <div style="padding:10px 12px;border:1px solid var(--border);border-radius:10px;margin-bottom:8px;background:var(--bg-subtle);">
                <div style="font-size:13px;font-weight:600;">${esc(a.message)}</div>
                <div style="font-size:11px;color:var(--text-muted);margin-top:4px;">
                  ${a.is_simulated ? '<span class="badge badge-info">SIMULATED</span> ' : ""}${esc(a.created_at.replace("T", " ").slice(0, 19))} UTC
                </div>
              </div>`
              )
              .join("") || '<p style="color:var(--text-muted);font-size:13px;">No alerts yet.</p>'}
          </div>
        </div>
      </div>
    </div>
  `;

  $("#copy-wh-btn")?.addEventListener("click", () => {
    navigator.clipboard?.writeText($("#wh-url-inp").value);
    toast("Webhook URL copied!", "success");
  });

  $("#delay-slider").addEventListener("input", (e) => {
    $("#delay-val").textContent = `${e.target.value}s`;
  });

  $("#bot-config-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const saved = await api(`/api/telegram/${pid}`, {
        method: "PUT",
        body: JSON.stringify({
          bot_token: fd.get("bot_token") || null,
          bot_username: fd.get("bot_username"),
          channel_id: fd.get("channel_id"),
          channel_title: fd.get("channel_title"),
          approval_delay_sec: Number(fd.get("approval_delay_sec")),
          premium_policy: fd.get("premium_policy"),
          auto_approve: Boolean(fd.get("auto_approve")),
          welcome_dm_enabled: Boolean(fd.get("welcome_dm_enabled")),
          welcome_dm_text: fd.get("welcome_dm_text"),
          alert_chat_id: fd.get("alert_chat_id"),
          is_active: Boolean(fd.get("is_active")),
        }),
      });
      toast("Bot configuration saved!", "success");
      if (saved.webhook && !saved.webhook.ok) toast(saved.webhook.message || "Webhook setup failed", "error");
      renderTelegramView();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#check-bot-health-btn").addEventListener("click", async () => {
    const res = await api(`/api/telegram/${pid}/health-check`, { method: "POST" });
    toast(`Health: ${res.health.health_status} — ${res.health.health_message}`);
    renderTelegramView();
  });

  $("#sync-logo-btn").addEventListener("click", async () => {
    await api(`/api/telegram/${pid}/sync-logo`, { method: "POST" });
    toast("Channel logo synchronized!", "success");
    renderTelegramView();
  });

  $("#simulate-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const res = await api(`/api/telegram/${pid}/simulate`, {
        method: "POST",
        body: JSON.stringify({
          action: "join",
          full_name: fd.get("full_name"),
          utm_campaign: fd.get("utm_campaign"),
          is_premium: Boolean(fd.get("is_premium")),
        }),
      });
      toast(`Simulated join: ${res.result.action}`, "success");
      setTimeout(() => {
        if (state.activeView === "telegram") renderTelegramView();
      }, 2200);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#sim-leave-btn").addEventListener("click", async () => {
    try {
      const res = await api(`/api/telegram/${pid}/simulate`, {
        method: "POST",
        body: JSON.stringify({ action: "leave" }),
      });
      toast(`Simulated leave for ${res.full_name}`, "success");
      renderTelegramView();
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

// ---------------- MODULE 5: META PIXEL & CAPI ----------------
async function renderMetaView() {
  const pid = state.activeProjectId || state.projects[0]?.id;
  if (!pid) {
    $("#view-container").innerHTML = `<div class="card"><h3>No Projects</h3><p>Create a project first.</p></div>`;
    return;
  }
  const data = await api(`/api/meta/${pid}`);
  const m = data.meta;
  const st = data.stats || {};
  const events = data.events || [];

  $("#view-container").innerHTML = `
    <div style="margin-bottom:18px;">
      <h1 style="margin:0;font-size:22px;">Meta Pixel &amp; Conversions API (CAPI)</h1>
      <p class="card-sub">Configure browser Pixel, server-side CAPI tokens, test event codes &amp; monitor delivery logs.</p>
    </div>

    <div class="grid grid-4" style="margin-bottom:18px;">
      <div class="kpi-card"><div class="kpi-label">Total CAPI Events</div><div class="kpi-value">${st.total_events || 0}</div></div>
      <div class="kpi-card"><div class="kpi-label">Sent Successfully</div><div class="kpi-value" style="color:var(--success)">${st.sent_count || 0}</div></div>
      <div class="kpi-card"><div class="kpi-label">Failed</div><div class="kpi-value" style="color:var(--danger)">${st.failed_count || 0}</div></div>
      <div class="kpi-card"><div class="kpi-label">Test Events</div><div class="kpi-value" style="color:var(--info)">${st.test_count || 0}</div></div>
    </div>

    <div class="grid grid-2" style="margin-bottom:18px;">
      <div class="card">
        <div class="card-header"><h3 class="card-title">Pixel &amp; CAPI Integration</h3></div>
        <form id="meta-config-form">
          <div class="form-row"><label class="field-label">Meta Pixel ID</label><input name="pixel_id" class="input" value="${esc(m.pixel_id || "")}" placeholder="104829104829104" /></div>
          <div class="form-row"><label class="field-label">CAPI Access Token (masked: ${esc(m.masked_capi_token || "not set")})</label><input name="capi_token" class="input" placeholder="Paste new EAAG... token to update" /></div>
          <div class="form-row"><label class="field-label">Optional Meta Test Event Code</label><input name="test_event_code" class="input" value="${esc(m.test_event_code || "")}" placeholder="TEST49102" /></div>
          <div class="form-row" style="display:flex;gap:16px;flex-wrap:wrap;">
            <label style="display:flex;align-items:center;gap:8px;font-size:13px;"><input type="checkbox" name="track_pageview" ${m.track_pageview ? "checked" : ""} /> Track PageView</label>
            <label style="display:flex;align-items:center;gap:8px;font-size:13px;"><input type="checkbox" name="track_subscribe" ${m.track_subscribe ? "checked" : ""} /> Track Subscribe on Join</label>
            <label style="display:flex;align-items:center;gap:8px;font-size:13px;"><input type="checkbox" name="is_active" ${m.is_active ? "checked" : ""} /> Active</label>
          </div>
          <button type="submit" class="btn btn-primary">Save Meta Settings</button>
        </form>
      </div>

      <div class="card">
        <div class="card-header"><h3 class="card-title">Send &amp; Test Live CAPI Event</h3></div>
        <form id="test-capi-form">
          <div class="grid grid-2">
            <div class="form-row">
              <label class="field-label">Event Name</label>
              <select name="event_name" class="input"><option>Subscribe</option><option>Lead</option><option>PageView</option></select>
            </div>
            <div class="form-row"><label class="field-label">Test Event Code</label><input name="test_event_code" class="input" value="${esc(m.test_event_code || "")}" placeholder="TEST49102" /></div>
          </div>
          <button type="submit" class="btn btn-success">Send Live CAPI Test Event</button>
        </form>
        <pre id="capi-test-output" style="margin-top:14px;padding:12px;border-radius:10px;background:var(--bg-subtle);border:1px solid var(--border);font-size:12px;overflow:auto;max-height:180px;">Click "Send Live CAPI Test Event" to inspect Meta Graph API response.</pre>
      </div>
    </div>

    <div class="card">
      <div class="card-header"><h3 class="card-title">CAPI Delivery Logs</h3></div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Event</th><th>Event ID</th><th>Mode</th><th>Status</th><th>HTTP</th><th>Time (UTC)</th></tr></thead>
          <tbody>
            ${events
              .map(
                (ev) => `
              <tr>
                <td><strong>${esc(ev.event_name)}</strong></td>
                <td><code class="inline-code">${esc(ev.event_id)}</code></td>
                <td>${ev.is_test ? '<span class="badge badge-info">Test</span>' : '<span class="badge badge-accent">Live</span>'}</td>
                <td>${statusBadge(ev.status)}</td>
                <td>${ev.http_status}</td>
                <td style="font-size:12px;">${esc(ev.created_at.replace("T", " ").slice(0, 19))}</td>
              </tr>`
              )
              .join("") || '<tr><td colspan="6">No CAPI events recorded yet.</td></tr>'}
          </tbody>
        </table>
      </div>
    </div>
  `;

  $("#meta-config-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api(`/api/meta/${pid}`, {
        method: "PUT",
        body: JSON.stringify({
          pixel_id: fd.get("pixel_id"),
          capi_token: fd.get("capi_token") || null,
          test_event_code: fd.get("test_event_code"),
          track_pageview: Boolean(fd.get("track_pageview")),
          track_subscribe: Boolean(fd.get("track_subscribe")),
          is_active: Boolean(fd.get("is_active")),
        }),
      });
      toast("Meta Pixel & CAPI saved!", "success");
      renderMetaView();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#test-capi-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const res = await api(`/api/meta/${pid}/test-event`, {
        method: "POST",
        body: JSON.stringify({
          event_name: fd.get("event_name"),
          test_event_code: fd.get("test_event_code"),
        }),
      });
      $("#capi-test-output").textContent = JSON.stringify(res, null, 2);
      toast(res.ok ? "CAPI test event sent!" : "CAPI returned error/skip", res.ok ? "success" : "error");
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

// ---------------- MODULE 6: MEMBER MANAGEMENT ----------------
let memberFilter = { status: "all", q: "" };

async function renderMembersView() {
  const params = new URLSearchParams();
  if (state.activeProjectId) params.set("project_id", state.activeProjectId);
  if (memberFilter.status !== "all") params.set("status", memberFilter.status);
  if (memberFilter.q) params.set("q", memberFilter.q);

  const data = await api(`/api/members?${params.toString()}`);
  const c = data.counts || {};
  const members = data.members || [];

  $("#view-container").innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:18px;flex-wrap:wrap;gap:12px;">
      <div>
        <h1 style="margin:0;font-size:22px;">Member Management</h1>
        <p class="card-sub">Track joined, left, banned, and pending members with full join/leave &amp; UTM history.</p>
      </div>
      <button id="export-members-btn" class="btn btn-secondary btn-sm">Export Members CSV</button>
    </div>

    <div class="grid grid-4" style="margin-bottom:18px;">
      <div class="kpi-card"><div class="kpi-label">Currently Joined</div><div class="kpi-value" style="color:var(--success)">${c.joined || 0}</div></div>
      <div class="kpi-card"><div class="kpi-label">Left Channel</div><div class="kpi-value">${c.left_count || 0}</div></div>
      <div class="kpi-card"><div class="kpi-label">Banned / Declined</div><div class="kpi-value" style="color:var(--danger)">${(c.banned || 0) + (c.declined || 0)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Pending Requests</div><div class="kpi-value" style="color:var(--warning)">${c.pending || 0}</div></div>
    </div>

    <div class="card">
      <div class="card-header">
        <div style="display:flex;gap:10px;flex-wrap:wrap;width:100%;">
          <input id="mem-search" class="input" style="max-width:300px;" placeholder="Search name, @username, or Telegram ID..." value="${esc(memberFilter.q)}" />
          <select id="mem-status" class="input" style="max-width:190px;">
            ${["all", "joined", "pending", "left", "banned", "declined"].map((st) => `<option value="${st}" ${memberFilter.status === st ? "selected" : ""}>Status: ${st.toUpperCase()}</option>`).join("")}
          </select>
          <button id="mem-search-btn" class="btn btn-primary">Filter</button>
        </div>
      </div>

      <div class="table-wrap">
        <table>
          <thead><tr><th>Member</th><th>Telegram ID</th><th>Project</th><th>UTM Attribution</th><th>Status</th><th>Updated</th><th>Actions</th></tr></thead>
          <tbody>
            ${members
              .map(
                (m) => `
              <tr>
                <td>
                  <strong>${esc(m.full_name)}</strong> ${m.is_premium ? '<span class="badge badge-info">Premium</span>' : ""}
                  <div style="font-size:11.5px;color:var(--text-muted);">@${esc(m.username || "none")}</div>
                </td>
                <td><code class="inline-code">${m.telegram_user_id}</code></td>
                <td>${esc(m.project_name)}</td>
                <td style="font-size:12px;">${esc(m.utm_campaign || "—")}<div style="color:var(--text-muted);">${esc(m.utm_source || "")}</div></td>
                <td>${statusBadge(m.current_status)}</td>
                <td style="font-size:12px;">${esc((m.updated_at || "").replace("T", " ").slice(0, 16))}</td>
                <td>
                  <div style="display:flex;gap:6px;flex-wrap:wrap;">
                    <button class="btn btn-secondary btn-sm" data-mem-history="${esc(m.id)}">History</button>
                    ${m.current_status === "pending" ? `<button class="btn btn-success btn-sm" data-mem-act="approve" data-mem-id="${esc(m.id)}">Approve</button>` : ""}
                    ${m.current_status !== "banned" ? `<button class="btn btn-danger btn-sm" data-mem-act="ban" data-mem-id="${esc(m.id)}">Ban</button>` : `<button class="btn btn-secondary btn-sm" data-mem-act="unban" data-mem-id="${esc(m.id)}">Unban</button>`}
                  </div>
                </td>
              </tr>`
              )
              .join("") || '<tr><td colspan="7">No matching members found.</td></tr>'}
          </tbody>
        </table>
      </div>
    </div>
  `;

  $("#export-members-btn").addEventListener("click", () => {
    const exp = new URLSearchParams(params);
    if (state.user?.role === "admin" && state.activeClientId) exp.set("client_id", state.activeClientId);
    window.open(`/api/members/export?${exp.toString()}`, "_blank");
  });

  $("#mem-search-btn").addEventListener("click", () => {
    memberFilter.q = $("#mem-search").value.trim();
    memberFilter.status = $("#mem-status").value;
    renderMembersView();
  });
  $("#mem-status").addEventListener("change", () => {
    memberFilter.status = $("#mem-status").value;
    renderMembersView();
  });

  $$("[data-mem-act]").forEach((b) =>
    b.addEventListener("click", async () => {
      await api(`/api/members/${b.dataset.memId}/action`, {
        method: "POST",
        body: JSON.stringify({ action: b.dataset.memAct }),
      });
      toast(`Action '${b.dataset.memAct}' applied`, "success");
      renderMembersView();
    })
  );

  $$("[data-mem-history]").forEach((b) =>
    b.addEventListener("click", async () => {
      const res = await api(`/api/members/${b.dataset.memHistory}/history`);
      const m = res.member;
      const evs = res.events || [];
      showModal(`
        <h3 style="margin-top:0;">Member Activity: ${esc(m.full_name)}</h3>
        <p class="card-sub">@${esc(m.username || "none")} • TG ID: ${m.telegram_user_id} • Status: ${esc(m.current_status)}</p>
        ${
          res.session
            ? `<div class="kpi-card" style="margin:12px 0;font-size:12.5px;">
                <strong>Matched Ad Session:</strong> ${esc(res.session.utm_source)} / ${esc(res.session.utm_campaign || "—")} • Device: ${esc(res.session.device_type)} (${esc(res.session.browser)})
              </div>`
            : ""
        }
        <div style="max-height:280px;overflow-y:auto;margin:12px 0;">
          ${evs
            .map(
              (ev) => `
            <div style="padding:8px 10px;border-left:3px solid var(--accent);background:var(--bg-subtle);margin-bottom:8px;border-radius:6px;">
              <strong>${esc(ev.event_type)}</strong>
              <div style="font-size:11px;color:var(--text-muted);">${esc(ev.created_at.replace("T", " ").slice(0, 19))} UTC</div>
            </div>`
            )
            .join("")}
        </div>
        <button class="btn btn-primary" id="close-mem-modal">Close</button>
      `);
      $("#close-mem-modal").addEventListener("click", closeModal);
    })
  );
}

// ---------------- MODULE 7: SECURITY & WORKSPACE ----------------
async function renderSecurityView() {
  const curTheme = document.documentElement.getAttribute("data-theme") || "dark";
  $("#view-container").innerHTML = `
    <div style="margin-bottom:18px;">
      <h1 style="margin:0;font-size:22px;">Security &amp; Workspace Settings</h1>
      <p class="card-sub">Manage isolated workspace projects, account password &amp; theme preferences.</p>
    </div>

    <div class="grid grid-2">
      <div class="card">
        <div class="card-header"><h3 class="card-title">Workspace Projects</h3></div>
        <form id="create-project-form" style="display:flex;gap:8px;margin-bottom:16px;">
          <input name="name" class="input" placeholder="New project / channel name" required />
          <button type="submit" class="btn btn-primary">Add Project</button>
        </form>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Project</th><th>LPs</th><th>Sessions</th><th>Joined</th><th></th></tr></thead>
            <tbody>
              ${state.projects
                .map(
                  (p) => `
                <tr>
                  <td><strong>${esc(p.name)}</strong></td>
                  <td>${p.lp_count}</td>
                  <td>${p.session_count}</td>
                  <td>${p.joined_count}</td>
                  <td><button class="btn btn-danger btn-sm" data-del-proj="${esc(p.id)}">Delete</button></td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div style="display:flex;flex-direction:column;gap:16px;">
        <div class="card">
          <div class="card-header"><h3 class="card-title">Password Management</h3></div>
          <form id="change-pw-form">
            <div class="form-row"><label class="field-label">Current Password</label><input name="current_password" type="password" class="input" required /></div>
            <div class="form-row"><label class="field-label">New Password (min 6 chars)</label><input name="new_password" type="password" class="input" required minlength="6" /></div>
            <button type="submit" class="btn btn-primary">Update Password</button>
          </form>
        </div>

        <div class="card">
          <div class="card-header"><h3 class="card-title">Workspace Appearance</h3></div>
          <p class="card-sub" style="margin-bottom:12px;">Current theme: <strong>${esc(curTheme.toUpperCase())}</strong></p>
          <div style="display:flex;gap:10px;">
            <button class="btn btn-secondary" data-set-theme="dark">Dark Workspace</button>
            <button class="btn btn-secondary" data-set-theme="light">Light Workspace</button>
          </div>
        </div>
      </div>
    </div>
  `;

  $("#create-project-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api("/api/projects", { method: "POST", body: JSON.stringify({ name: fd.get("name") }) });
      await loadProjects();
      toast("Project created!", "success");
      renderSecurityView();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $$("[data-del-proj]").forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("Delete project and all its landing pages, bots, and members?")) return;
      await api(`/api/projects/${b.dataset.delProj}`, { method: "DELETE" });
      await loadProjects();
      toast("Project deleted", "success");
      renderSecurityView();
    })
  );

  $("#change-pw-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify(Object.fromEntries(fd.entries())),
      });
      e.target.reset();
      toast("Password updated!", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $$("[data-set-theme]").forEach((b) =>
    b.addEventListener("click", async () => {
      const th = b.dataset.setTheme;
      applyTheme(th);
      await api("/api/auth/theme", { method: "PATCH", body: JSON.stringify({ theme: th }) });
      renderSecurityView();
    })
  );
}

fetch("/api/public/config")
  .then((r) => r.json())
  .then((c) => $("#demo-logins").classList.toggle("hidden", !c.demo_mode))
  .catch(() => {});

bootstrapSession();
