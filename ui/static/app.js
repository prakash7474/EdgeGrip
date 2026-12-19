"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const TOKEN_KEY = "edgegrip-ui-token";
  const BANNER_TEXT = "SIMULATED DATA - NOT A MEASUREMENT";
  const ROUTES = [
    "home", "providers", "fleet", "vision", "models", "robot-lab", "decisions",
    "tree", "savings", "routing", "runs", "evidence",
    "alerts", "reports", "settings", "help",
  ];
  const state = {
    token: sessionStorage.getItem(TOKEN_KEY) || "",
    csrf: document.querySelector('meta[name="csrf-token"]')?.content || "",
    session: null,
    home: null,
    models: null,
    decisions: null,
    registry: [],
    liveProviders: [],
    selected: null,
    editingProviderId: "",
    lastLatency: null,
    loading: false,
    frameLoading: false,
    started: false,
    lastFrameObjectUrl: null,
    authPromptOpen: false,
    robotLab: null,
    robotLabTasks: null,
    robotLabWired: false,
    robotLabFrameLoading: false,
    robotLabFrameUrl: null,
    robotLabView: { view: "overview", zoom: 1, yaw: 0, pitch: 0 },
    robotLabOrbit: null,
    robotLabViewTimer: null,
    fleet: null,
    fleetMachineId: "",
    fleetJobId: "",
    fleetWired: false,
    fleetEditing: "",
    fleetFingerprint: "",
    fleetPoll: null,
    visionStatus: null,
    visionResult: null,
    visionFile: null,
    visionPreviewUrl: null,
    visionSelected: null,
    visionWired: false,
    visionBusy: false,
    visionFrameLoading: false,
    visionStream: null,
    visionCameraOn: false,
    visionCameraBusy: false,
  };

  const authHeaders = (extra = {}) => {
    const headers = { Accept: "application/json", ...extra };
    if (state.token) headers["X-API-Token"] = state.token;
    return headers;
  };

  const errorText = async (response) => {
    try {
      const body = await response.json();
      if (Array.isArray(body.detail)) {
        return body.detail.map((item) => `${(item.loc || []).join(".")}: ${item.msg}`).join("; ");
      }
      return body.detail || `HTTP ${response.status}`;
    } catch (_) {
      return `HTTP ${response.status}`;
    }
  };

  const showAuth = () => {
    if (state.authPromptOpen) return;
    state.authPromptOpen = true;
    $("auth-token").value = "";
    if (typeof $("auth-dialog").showModal === "function") {
      $("auth-dialog").showModal();
      $("auth-token").focus();
    }
    setConnection("token required", true);
  };

  const setConnection = (text, bad = false) => {
    const element = $("connection");
    if (!element) return;
    element.textContent = text;
    element.classList.toggle("bad", bad);
  };

  const api = async (path, options = {}) => {
    const method = (options.method || "GET").toUpperCase();
    const headers = authHeaders(options.headers || {});
    if (options.body !== undefined) headers["Content-Type"] = "application/json";
    if (method !== "GET" && state.csrf) headers["X-CSRF-Token"] = state.csrf;
    const response = await fetch(path, {
      method,
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      cache: "no-store",
    });
    if (response.status === 401) {
      showAuth();
      throw new Error("API token required");
    }
    if (!response.ok) {
      throw new Error(await errorText(response));
    }
    return response.json();
  };

  const postJson = (path, body) => api(path, { method: "POST", body });

  const addText = (parent, tag, text, className) => {
    const element = document.createElement(tag);
    element.textContent = text;
    if (className) element.className = className;
    parent.appendChild(element);
    return element;
  };

  const term = (parent, text, tip) => {
    const element = document.createElement("span");
    element.className = "term";
    element.textContent = text;
    element.title = tip;
    parent.appendChild(element);
    return element;
  };

  const formatTime = (value) => {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString([], { hour12: false });
  };

  const formatNumber = (value, digits = 0) => {
    if (value === null || value === undefined || Number.isNaN(Number(value))) {
      return "insufficient data";
    }
    return Number(value).toFixed(digits);
  };

  const stateBadge = (name, label) => {
    const normalized = ["healthy", "degraded", "failed"].includes(name) ? name : "unknown";
    const glyph = { healthy: "●", degraded: "▲", failed: "■", unknown: "?" }[normalized];
    const element = document.createElement("span");
    element.className = `state state-${normalized}`;
    element.textContent = `${glyph} ${label || normalized}`;
    return element;
  };

  const setScreenStatus = (text) => {
    const element = $("screen-status");
    if (element) element.textContent = text;
  };

  // --------------------------------------------------------------- chrome
  const ensureDemoBanner = (session) => {
    if (!session || !session.demo) return;
    document.body.dataset.demo = "true";
    if ($("demo-banner")) return;
    const banner = document.createElement("div");
    banner.id = "demo-banner";
    banner.className = "demo-banner";
    banner.setAttribute("role", "status");
    banner.textContent = BANNER_TEXT;
    document.body.insertBefore(banner, document.querySelector(".topbar"));
  };

  const applySession = (session) => {
    state.session = session;
    state.csrf = session.csrf_token || state.csrf;
    document.body.hidden = false; // never let a badge selector hide the whole shell
    const label = session.environment?.label || (session.demo ? "demo" : "unknown");
    ensureDemoBanner(session);
    $("env-pill").textContent = `environment: ${label}`;
    $("env-pill").className = `pill${session.synthetic ? " warn" : ""}`;
    $("env-pill").title = session.environment?.source || "";
    for (const element of document.querySelectorAll("[data-env]:not(body)")) {
      element.textContent = `environment: ${label}`;
    }
    for (const element of document.querySelectorAll("[data-synthetic]:not(body)")) {
      element.hidden = !session.synthetic;
    }
    $("readonly-pill").hidden = !session.read_only;
    document.body.dataset.synthetic = session.synthetic ? "true" : "false";
    applyReadOnly();
  };

  const applyReadOnly = () => {
    const readOnly = Boolean(state.session?.read_only);
    for (const id of [
      "run-start", "run-stop", "runs-run-start", "runs-run-stop",
      "mock-fail", "mock-slow", "mock-reset",
      "actuator-stop", "provider-add", "provider-save", "provider-test",
      "provider-refresh", "provider-back", "filter-apply",
    ]) {
      const element = $(id);
      if (element) element.disabled = readOnly && id !== "filter-apply";
    }
    for (const button of document.querySelectorAll("[data-write]")) {
      button.disabled = readOnly;
    }
    for (const button of document.querySelectorAll("#decision-rows .row-action")) {
      button.disabled = readOnly;
    }
    for (const button of document.querySelectorAll(".label-button")) {
      button.disabled = readOnly;
    }
    if (readOnly) {
      setConnection("read-only: writes disabled");
    }
  };

  // ---------------------------------------------------------------- router
  const currentRoute = () => {
    const value = (location.hash || "").replace(/^#\/?/, "");
    return ROUTES.includes(value) ? value : "home";
  };

  const showRoute = () => {
    const route = currentRoute();
    for (const section of document.querySelectorAll("[data-screen]")) {
      section.hidden = section.dataset.screen !== route;
    }
    for (const link of document.querySelectorAll(".nav-link")) {
      const active = link.dataset.route === route;
      link.classList.toggle("active", active);
      if (active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    document.title = `EdgeGrip console · ${route}`;
    setScreenStatus(`${route} screen`);
    if (route !== "fleet") {
      clearTimeout(state.fleetPoll);
      state.fleetPoll = null;
    }
    if (route !== "vision") stopVisionCamera(true);
    loadRoute(route);
  };

  const loadRoute = async (route) => {
    try {
      if (route === "home") await loadHome();
      else if (route === "providers") await loadProviders();
      else if (route === "fleet") await loadFleet();
      else if (route === "vision") await loadVision();
      else if (route === "models") await loadModels();
      else if (route === "robot-lab") await loadRobotLab();
      else if (route === "decisions") await loadDecisions();
      else if (route === "tree") await loadTree();
      else if (route === "savings") await loadSavings();
      else if (route === "routing") await loadRouting();
      else if (route === "runs") await loadRuns();
      else if (route === "evidence") await loadEvidence();
      else if (route === "alerts") await loadAlerts();
      else if (route === "reports") await loadReports();
      else if (route === "settings") await loadSettings();
      else if (route === "help") await loadHelp();
      setConnection(`updated ${formatTime(new Date().toISOString())}`);
    } catch (error) {
      if (error.message !== "API token required") {
        setConnection(`update failed: ${error.message}`, true);
      }
    }
  };

  // ------------------------------------------------------------ home view
  const fixButton = (check) => {
    const fix = check.fix;
    if (!fix) return null;
    if (fix.kind === "link") {
      const link = document.createElement("a");
      link.className = "button small";
      link.href = fix.href;
      link.textContent = fix.label;
      return link;
    }
    if (fix.kind === "action") {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button small";
      button.textContent = fix.label;
      button.dataset.write = "true";
      button.disabled = Boolean(state.session?.read_only);
      button.addEventListener("click", async () => {
        button.disabled = true;
        setControlMessage("Starting the demo run…");
        try {
          await postJson(fix.path, fix.body || {});
          setControlMessage("Demo run started.", "ok");
          await loadHome();
        } catch (error) {
          setControlMessage(`Action failed: ${error.message}`, "error");
        } finally {
          button.disabled = Boolean(state.session?.read_only);
        }
      });
      return button;
    }
    return null;
  };

  const renderChecklist = (home) => {
    const list = $("checklist");
    list.replaceChildren();
    const checklist = home.checklist || { checks: [], passed: 0, total: 0 };
    for (const check of checklist.checks) {
      const item = document.createElement("li");
      item.className = `check ${check.ok ? "check-pass" : "check-fail"}`;
      const head = document.createElement("div");
      head.className = "check-head";
      head.appendChild(stateBadge(check.ok ? "healthy" : "failed", check.ok ? "done" : "needs action"));
      addText(head, "strong", check.label, "check-label");
      item.appendChild(head);
      addText(item, "p", check.detail, "check-detail");
      const meta = document.createElement("div");
      meta.className = "check-meta";
      addText(meta, "span", `source: ${check.source}`, "muted");
      addText(meta, "span", `next: ${check.next_step}`, "muted");
      item.appendChild(meta);
      const action = fixButton(check);
      if (action) {
        const row = document.createElement("div");
        row.className = "button-row";
        row.appendChild(action);
        item.appendChild(row);
      }
      list.appendChild(item);
    }
    $("checklist-progress").textContent = `${checklist.passed} of ${checklist.total} complete`;
    $("checklist-summary").textContent = checklist.complete
      ? "All checks pass. The console is ready."
      : "Each item links to the screen or action that fixes it.";
  };

  const renderHomeStatus = (home) => {
    const status = home.status || {};
    const broker = status.broker || {};
    const brokerBadge = stateBadge(
      broker.status === "connected" ? "healthy" : broker.status === "unavailable" ? "failed" : "unknown",
      broker.status || "unknown",
    );
    $("broker-state").replaceWith(brokerBadge);
    brokerBadge.id = "broker-state";
    $("broker-source").textContent = `source: TCP ${broker.host || "?"}:${broker.port || "?"}`;

    const counts = status.counts || {};
    $("outbox-depth").textContent = counts.outbox_depth === undefined || counts.outbox_depth === null
      ? "insufficient data" : String(counts.outbox_depth);

    const latency = status.latency || {};
    $("latency-summary").textContent =
      latency.count && latency.p50 !== null
        ? `${formatNumber(latency.p50, 1)} / ${formatNumber(latency.p95, 1)} / ${formatNumber(latency.p99, 1)} ms`
        : "insufficient data";
    $("latency-source").textContent = latency.count
      ? `source: ${latency.source || "latency.csv"} (${latency.count} samples)`
      : "insufficient data: no latency artifact";

    const grid = $("counts");
    grid.replaceChildren();
    for (const [label, value] of [
      ["sent", counts.sent], ["acked", counts.acked], ["applied", counts.applied],
      ["safe default", counts.safe_default], ["unconfirmed", counts.unconfirmed],
      ["duplicate", (counts.discarded || {}).duplicate],
    ]) {
      const tile = document.createElement("div");
      tile.className = "count";
      addText(tile, "div", label, "count-label");
      addText(tile, "div", value === undefined || value === null ? "insufficient data" : formatNumber(value), "count-value");
      grid.appendChild(tile);
    }

    renderProviderCards(status.providers || []);
    const run = status.run || {};
    $("run-pill").textContent = `run: ${run.status || "unknown"}`;
    $("run-pill").className = `pill${run.status === "failed" ? " bad" : run.status === "running" ? " warn" : ""}`;
    const running = run.status === "running" || run.status === "stopping";
    syncRunButtons(running);
  };

  const syncRunButtons = (running) => {
    const readOnly = Boolean(state.session?.read_only);
    for (const id of ["run-start", "runs-run-start"]) {
      const btn = $(id);
      if (btn) btn.disabled = running || readOnly;
    }
    for (const id of ["run-stop", "runs-run-stop"]) {
      const btn = $(id);
      if (btn) btn.disabled = !running || readOnly;
    }
  };

  const renderProviderCards = (providers) => {
    const container = $("providers");
    container.replaceChildren();
    if (!providers.length) {
      addText(container, "p", "No provider state observed yet. Open Providers to configure one.", "empty-state");
    }
    const select = $("mock-provider");
    const previous = select.value;
    select.replaceChildren();
    for (const provider of providers) {
      const card = document.createElement("article");
      card.className = "provider";
      const head = document.createElement("div");
      head.className = "provider-head";
      addText(head, "span", provider.name || "unknown", "provider-name");
      head.appendChild(stateBadge(provider.health || "unknown", provider.health || "unknown"));
      card.appendChild(head);

      const metrics = document.createElement("div");
      metrics.className = "provider-metrics";
      const ewma = document.createElement("span");
      ewma.append("EWMA ");
      addText(ewma, "strong", provider.ewma_ms === null || provider.ewma_ms === undefined
        ? "insufficient data" : `${formatNumber(provider.ewma_ms, 1)} ms`);
      metrics.appendChild(ewma);
      const circuit = document.createElement("span");
      circuit.append("circuit ");
      addText(circuit, "strong", provider.circuit || "unknown");
      metrics.appendChild(circuit);
      card.appendChild(metrics);
      addText(card, "p",
        provider.last_failover ? `Last failover: ${formatTime(provider.last_failover)}` : "No failover observed.",
        "provider-failover");
      container.appendChild(card);

      const option = document.createElement("option");
      option.value = provider.name || "";
      option.textContent = provider.name || "unknown";
      select.appendChild(option);
    }
    if (previous && [...select.options].some((option) => option.value === previous)) {
      select.value = previous;
    }
  };

  const renderLatencySummary = (data) => {
    const summary = $("latency-summary");
    if (!summary) return;
    summary.textContent = data.count
      ? `${formatNumber(data.p50, 1)} / ${formatNumber(data.p95, 1)} / ${formatNumber(data.p99, 1)} ms`
      : "insufficient data";
    const chart = $("latency-chart");
    chart.setAttribute(
      "aria-label",
      `Latency chart. ${data.count || 0} samples. p50 ${formatNumber(data.p50, 1)} milliseconds, ` +
      `p95 ${formatNumber(data.p95, 1)}, p99 ${formatNumber(data.p99, 1)}.`
    );
  };

  const drawChart = (data) => {
    const canvas = $("latency-chart");
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 10) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);

    const points = data.points || [];
    const width = rect.width;
    const height = rect.height;
    const left = 54;
    const right = 16;
    const top = 18;
    const bottom = 34;
    const plotWidth = Math.max(10, width - left - right);
    const plotHeight = Math.max(10, height - top - bottom);

    const light = document.documentElement.classList.contains("light");
    ctx.fillStyle = light ? "#f8fafc" : "#0b1118";
    ctx.fillRect(0, 0, width, height);
    ctx.font = "12px 'Segoe UI', system-ui, sans-serif";
    ctx.textBaseline = "middle";

    if (!points.length) {
      ctx.fillStyle = light ? "#475569" : "#9fb0c0";
      ctx.textAlign = "center";
      ctx.fillText("insufficient data: no latency points", width / 2, height / 2);
      return;
    }

    const values = points.map((point) => Number(point.ms));
    const maxValue = Math.max(...values, data.p99 || 0, 1) * 1.12;
    const xFor = (index) => left + (points.length === 1 ? plotWidth / 2 : (index / (points.length - 1)) * plotWidth);
    const yFor = (value) => top + plotHeight - (Math.max(0, value) / maxValue) * plotHeight;

    ctx.strokeStyle = light ? "#cbd5e1" : "#29394a";
    ctx.fillStyle = light ? "#475569" : "#9fb0c0";
    ctx.lineWidth = 1;
    ctx.textAlign = "right";
    for (let step = 0; step <= 4; step += 1) {
      const value = (maxValue / 4) * step;
      const y = yFor(value);
      ctx.beginPath();
      ctx.moveTo(left, y);
      ctx.lineTo(width - right, y);
      ctx.stroke();
      ctx.fillText(`${value.toFixed(0)}`, left - 8, y);
    }

    ctx.textAlign = "center";
    ctx.fillText("oldest", left, height - 14);
    ctx.fillText("newest", width - right, height - 14);

    const lines = [
      ["p50", data.p50, "#62d99b"],
      ["p95", data.p95, "#f0bd5a"],
      ["p99", data.p99, "#ff7b7b"],
    ];
    ctx.setLineDash([6, 4]);
    for (const [label, value, color] of lines) {
      if (value === null || value === undefined) continue;
      const y = yFor(Number(value));
      ctx.strokeStyle = color;
      ctx.beginPath();
      ctx.moveTo(left, y);
      ctx.lineTo(width - right, y);
      ctx.stroke();
      ctx.fillStyle = color;
      const atLeft = label === "p50";
      ctx.textAlign = atLeft ? "left" : "right";
      ctx.fillText(`${label} ${Number(value).toFixed(1)}`, atLeft ? left + 4 : width - right - 4, label === "p99" ? y + 12 : y - 8);
    }
    ctx.setLineDash([]);

    const gradient = ctx.createLinearGradient(0, top, 0, top + plotHeight);
    gradient.addColorStop(0, "rgba(110,198,255,.28)");
    gradient.addColorStop(1, "rgba(110,198,255,0)");
    ctx.beginPath();
    points.forEach((point, index) => {
      const x = xFor(index);
      const y = yFor(Number(point.ms));
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.lineTo(xFor(points.length - 1), top + plotHeight);
    ctx.lineTo(xFor(0), top + plotHeight);
    ctx.closePath();
    ctx.fillStyle = gradient;
    ctx.fill();

    ctx.beginPath();
    points.forEach((point, index) => {
      const x = xFor(index);
      const y = yFor(Number(point.ms));
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = "#6ec6ff";
    ctx.lineWidth = 2;
    ctx.stroke();
  };

  const loadFrame = async () => {
    if (state.frameLoading || currentRoute() !== "home") return;
    state.frameLoading = true;
    try {
      const response = await fetch("/stream/frame", {
        headers: authHeaders(),
        cache: "no-store",
      });
      if (response.status === 401) {
        showAuth();
        return;
      }
      if (!response.ok) {
        $("frame-status").textContent = `frame HTTP ${response.status}`;
        return;
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const image = $("live-frame");
      image.onload = () => {
        if (state.lastFrameObjectUrl) URL.revokeObjectURL(state.lastFrameObjectUrl);
        state.lastFrameObjectUrl = url;
      };
      image.src = url;
      $("frame-status").textContent = `frame ${formatTime(new Date().toISOString())}`;
    } catch (_) {
      $("frame-status").textContent = "frame unavailable";
    } finally {
      state.frameLoading = false;
    }
  };

  const loadHome = async () => {
    const home = await api("/api/home");
    state.home = home;
    applySession({
      ...state.session,
      environment: home.environment,
      demo: home.synthetic || state.session?.demo,
      synthetic: home.synthetic,
    });
    renderChecklist(home);
    renderHomeStatus(home);
    renderLatencySummary(home.status.latency);
    const latency = await api("/api/latency");
    state.lastLatency = latency;
    drawChart(latency);
    if (currentRoute() === "home") loadFrame();
  };

  // ------------------------------------------------------------- providers
  const loadProviders = async () => {
    const [registry, status] = await Promise.all([api("/api/providers"), api("/api/state")]);
    state.registry = registry.providers || [];
    state.liveProviders = status.providers || [];
    renderProviderTable();
  };

  const observedFor = (providerId) =>
    state.liveProviders.find((item) => item.name === providerId) || {};

  const renderProviderTable = () => {
    const body = $("provider-rows");
    body.replaceChildren();
    $("provider-empty").hidden = state.registry.length > 0;
    for (const provider of state.registry) {
      const observed = observedFor(provider.id);
      const row = document.createElement("tr");

      const name = document.createElement("td");
      addText(name, "strong", provider.id);
      addText(name, "div", provider.url, "muted url");
      row.appendChild(name);

      const health = document.createElement("td");
      health.appendChild(stateBadge(observed.health || (provider.health?.healthy ? "healthy" : "unknown"),
        observed.health || (provider.health?.healthy ? "healthy" : "unknown")));
      row.appendChild(health);

      const latency = document.createElement("td");
      const ewma = observed.ewma_ms ?? observed.last_latency_ms;
      latency.textContent = ewma === null || ewma === undefined ? "insufficient data" : `${formatNumber(ewma, 1)} ms`;
      row.appendChild(latency);

      const circuit = document.createElement("td");
      circuit.textContent = observed.circuit || "unknown";
      row.appendChild(circuit);

      const auth = document.createElement("td");
      const status = provider.auth_status || {};
      auth.appendChild(stateBadge(status.configured ? "healthy" : "failed", status.configured ? "configured" : "missing env"));
      addText(auth, "div", status.secret_env ? `env ${status.secret_env}` : `auth ${provider.auth?.type || "unknown"}`, "muted");
      row.appendChild(auth);

      const tag = document.createElement("td");
      for (const value of provider.tags || []) {
        addText(tag, "span", value, "tag");
      }
      row.appendChild(tag);

      const version = document.createElement("td");
      version.textContent = provider.model_version || "not recorded";
      row.appendChild(version);

      const actions = document.createElement("td");
      actions.className = "row-actions";
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "button small";
      edit.textContent = "Edit";
      edit.addEventListener("click", () => openProviderDialog(provider));
      const test = document.createElement("button");
      test.type = "button";
      test.className = "button small";
      test.textContent = "Test";
      test.dataset.write = "true";
      test.disabled = Boolean(state.session?.read_only);
      test.addEventListener("click", () => testProvider(provider.id));
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "button small danger";
      remove.textContent = "Remove";
      remove.dataset.write = "true";
      remove.disabled = Boolean(state.session?.read_only);
      remove.addEventListener("click", () => removeProvider(provider.id));
      actions.append(edit, test, remove);
      row.appendChild(actions);
      body.appendChild(row);
    }
  };

  const setProviderMessage = (text, kind = "") => {
    const element = $("provider-message");
    element.textContent = text;
    element.className = `control-message${kind ? ` ${kind}` : ""}`;
  };

  const setDialogMessage = (text, kind = "") => {
    const element = $("provider-dialog-message");
    element.textContent = text;
    element.className = `control-message${kind ? ` ${kind}` : ""}`;
  };

  const providerPayload = () => {
    const authType = $("provider-auth-type").value;
    const auth = { type: authType };
    const secretEnv = $("provider-secret-env").value.trim();
    if (secretEnv) auth.secret_env = secretEnv;
    return {
      id: $("provider-id").value.trim(),
      type: $("provider-type").value,
      url: $("provider-url").value.trim(),
      auth,
      tags: [$("provider-tags").value],
      priority: Number($("provider-priority").value),
      region: $("provider-region").value.trim(),
      cost_weight: Number($("provider-cost").value),
      local_only_ok: $("provider-local-only-ok").checked,
      health_url: $("provider-health-url").value.trim(),
    };
  };

  const resetProviderForm = () => {
    state.editingProviderId = "";
    $("provider-form").reset();
    $("provider-id").value = "";
    $("provider-id").disabled = false;
    $("provider-priority").value = "100";
    $("provider-cost").value = "1";
    $("provider-local-only-ok").checked = true;
    $("provider-save").textContent = "Add provider";
    setDialogMessage("");
    showProviderStep(1);
  };

  const showProviderStep = (step) => {
    for (const element of document.querySelectorAll("#provider-dialog .wizard-step")) {
      element.hidden = Number(element.dataset.step) !== step;
    }
    $("provider-next").hidden = step !== 1;
    $("provider-back").hidden = step !== 2;
    $("provider-save").disabled = step !== 2 || Boolean(state.session?.read_only);
    $("provider-dialog-title").textContent = state.editingProviderId
      ? `Edit provider ${state.editingProviderId}` : "Add provider";
  };

  const openProviderDialog = (provider = null) => {
    resetProviderForm();
    if (provider) {
      state.editingProviderId = provider.id;
      $("provider-id").value = provider.id || "";
      $("provider-id").disabled = true;
      $("provider-type").value = provider.type || "edgegrip_http";
      $("provider-url").value = provider.url || "";
      $("provider-auth-type").value = provider.auth?.type || "static_token";
      $("provider-secret-env").value = provider.auth?.secret_env || "";
      $("provider-tags").value = (provider.tags || ["local"])[0];
      $("provider-priority").value = provider.priority ?? 100;
      $("provider-region").value = provider.region || "";
      $("provider-cost").value = provider.cost_weight ?? 1;
      $("provider-local-only-ok").checked = provider.local_only_ok !== false;
      $("provider-health-url").value = provider.health_url || "";
      $("provider-save").textContent = "Save changes";
      showProviderStep(1);
    }
    if (typeof $("provider-dialog").showModal === "function") {
      $("provider-dialog").showModal();
      $("provider-id").focus();
    }
  };

  const saveProvider = async (event) => {
    event.preventDefault();
    if (state.editingProviderId) {
      await sendProvider("PUT");
    } else {
      await sendProvider("POST");
    }
  };

  const sendProvider = async (method) => {
    const payload = providerPayload();
    if (!payload.id) {
      setDialogMessage("Provider ID is required.", "error");
      return;
    }
    try {
      if (method === "PUT") {
        await api(`/api/providers/${encodeURIComponent(state.editingProviderId)}`, { method: "PUT", body: payload });
        setProviderMessage(`Saved ${payload.id}.`, "ok");
      } else {
        await postJson("/api/providers", payload);
        setProviderMessage(`Added ${payload.id}.`, "ok");
      }
      $("provider-dialog").close();
      await loadProviders();
      if (state.home) await loadHome();
    } catch (error) {
      setDialogMessage(`Save rejected: ${error.message}`, "error");
    }
  };

  const testProvider = async (providerId) => {
    try {
      const result = await postJson(`/api/providers/${encodeURIComponent(providerId)}/test`, {});
      setProviderMessage(
        `${providerId}: ${result.ok ? "connection ok" : "connection failed"} · ` +
        `${result.auth?.configured ? "auth configured" : "auth missing"}` +
        `${result.status_code ? ` · HTTP ${result.status_code}` : ""}` +
        `${result.detail ? ` · ${result.detail}` : ""}`,
        result.ok ? "ok" : "error",
      );
      await loadProviders();
    } catch (error) {
      setProviderMessage(`Test failed: ${error.message}`, "error");
    }
  };

  const showConfirm = (text) => new Promise((resolve) => {
    $("confirm-text").textContent = text;
    const dialog = $("confirm-dialog");
    const finish = (value) => {
      dialog.removeEventListener("close", onClose);
      resolve(value === "yes");
    };
    const onClose = () => finish(dialog.returnValue);
    dialog.addEventListener("close", onClose);
    if (typeof dialog.showModal === "function") dialog.showModal();
  });

  const removeProvider = async (providerId) => {
    if (!(await showConfirm(`Remove provider ${providerId}? The environment secret is not deleted.`))) return;
    try {
      await api(`/api/providers/${encodeURIComponent(providerId)}?confirm=true`, { method: "DELETE" });
      setProviderMessage(`Removed ${providerId}.`, "ok");
      await loadProviders();
      if (state.home) await loadHome();
    } catch (error) {
      setProviderMessage(`Remove rejected: ${error.message}`, "error");
    }
  };

  // ---------------------------------------------------------------- models
  const loadModels = async () => {
    const models = await api("/api/models");
    state.models = models;
    renderModels(models);
  };

  const hashText = (status) => ({
    verified: "verified",
    mismatch: "mismatch",
    missing: "artifact missing",
    not_checked: "not checked",
  }[status] || "unknown");

  const renderModels = (payload) => {
    const body = $("model-rows");
    body.replaceChildren();
    const empty = $("model-empty");
    $("model-source").textContent = `source: ${payload.source}`;
    $("model-source-line").textContent = payload.insufficient_data
      ? `${payload.reason} Next step: ${payload.next_step}`
      : `source: /api/models · ${payload.source}`;
    if (payload.insufficient_data) {
      empty.hidden = false;
      empty.textContent = `insufficient data — ${payload.reason} Next step: ${payload.next_step}`;
      return;
    }
    empty.hidden = true;
    for (const model of payload.models || []) {
      const row = document.createElement("tr");
      const name = document.createElement("td");
      addText(name, "strong", model.model_id);
      row.appendChild(name);

      const pinned = document.createElement("td");
      pinned.textContent = model.pinned_version || "not pinned";
      row.appendChild(pinned);

      const versions = document.createElement("td");
      for (const version of model.versions || []) {
        const line = document.createElement("div");
        addText(line, "span", version.version, version.pinned ? "tag pinned" : "muted");
        if (version.pinned) addText(line, "span", " pinned", "muted");
        versions.appendChild(line);
      }
      row.appendChild(versions);

      const hash = document.createElement("td");
      const pinnedVersion = (model.versions || []).find((item) => item.pinned);
      if (!pinnedVersion) {
        hash.textContent = "not pinned";
      } else {
        const good = pinnedVersion.hash_status === "verified";
        hash.appendChild(stateBadge(good ? "healthy" : "failed", hashText(pinnedVersion.hash_status)));
        addText(hash, "div", pinnedVersion.sha256 ? `sha256 ${pinnedVersion.sha256.slice(0, 12)}…` : "", "muted");
      }
      row.appendChild(hash);

      const providers = document.createElement("td");
      for (const item of model.providers || []) {
        const line = document.createElement("div");
        addText(line, "span", item.id, "muted");
        addText(line, "span", ` ${item.version || "version not recorded"}`, "");
        addText(line, "span", ` ${item.status}`, item.status === "match" ? "muted ok-text" : "muted");
        providers.appendChild(line);
      }
      if (!(model.providers || []).length) {
        addText(providers, "div", "no providers configured", "muted");
      }
      row.appendChild(providers);

      const rollback = document.createElement("td");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button small";
      button.dataset.write = "true";
      button.textContent = "Roll back…";
      button.disabled = !model.rollback_to || Boolean(state.session?.read_only);
      button.addEventListener("click", () => openRollback(model));
      rollback.appendChild(button);
      row.appendChild(rollback);
      body.appendChild(row);
    }
  };

  const openRollback = (model) => {
    state.rollbackModel = model;
    $("rollback-text").textContent =
      `Move the pin for ${model.model_id} from ${model.pinned_version} to another version?`;
    const select = $("rollback-version");
    select.replaceChildren();
    for (const version of model.versions || []) {
      if (version.version === model.pinned_version) continue;
      const option = document.createElement("option");
      option.value = version.version;
      option.textContent = version.version;
      if (version.version === model.rollback_to) option.selected = true;
      select.appendChild(option);
    }
    if (typeof $("rollback-dialog").showModal === "function") $("rollback-dialog").showModal();
  };

  const submitRollback = async (event) => {
    event.preventDefault();
    const model = state.rollbackModel;
    if (!model) return;
    try {
      const result = await postJson(`/api/models/${encodeURIComponent(model.model_id)}/rollback`, {
        confirm: true,
        to_version: $("rollback-version").value,
      });
      $("rollback-dialog").close();
      setConnection(`rolled back ${result.model_id} to ${result.version}`);
      await loadModels();
      if (state.home) await loadHome();
    } catch (error) {
      setConnection(`rollback failed: ${error.message}`, true);
    }
  };

  // ------------------------------------------------------------- decisions
  const filterParams = () => {
    const params = new URLSearchParams();
    const q = $("filter-q").value.trim();
    const decider = $("filter-decider").value;
    const outcome = $("filter-outcome").value;
    const action = $("filter-action").value.trim();
    const since = $("filter-since").value;
    const until = $("filter-until").value;
    if (q) params.set("q", q);
    if (decider) params.set("decider", decider);
    if (outcome) params.set("outcome", outcome);
    if (action) params.set("action", action);
    if (since) params.set("since", new Date(since).toISOString());
    if (until) params.set("until", new Date(until).toISOString());
    params.set("limit", "100");
    return params;
  };

  const loadDecisions = async () => {
    const decisions = await api(`/api/decisions?${filterParams().toString()}`);
    state.decisions = decisions;
    renderDecisions(decisions);
  };

  const renderDecisions = (payload) => {
    const body = $("decision-rows");
    const keepTask = state.selected?.task_id;
    body.replaceChildren();
    state.selected = null;
    $("decision-source").textContent = `source: ${payload.source}`;
    $("decision-source-line").textContent = payload.insufficient_data
      ? `${payload.reason} Next step: ${payload.next_step}`
      : `source: ${payload.source} · ${payload.provider_note}`;

    const empty = $("decision-empty");
    if (payload.insufficient_data) {
      empty.hidden = false;
      empty.textContent = `insufficient data — ${payload.reason} Next step: ${payload.next_step}`;
      $("label-progress-text").textContent = "insufficient data";
      $("label-progress-bar").style.width = "0%";
      return;
    }
    empty.hidden = (payload.rows || []).length > 0;
    empty.textContent = (payload.rows || []).length ? "" : "No decisions match these filters yet.";

    const total = payload.total ?? 0;
    if (payload.progress === null || payload.total === 0) {
      $("label-progress-text").textContent = "No decisions recorded yet — insufficient data for a progress bar.";
      $("label-progress-bar").style.width = "0%";
    } else {
      const percent = Math.round((payload.progress || 0) * 100);
      $("label-progress-text").textContent =
        `${payload.labeled} of ${total} labelled · ${percent}%`;
      $("label-progress-bar").style.width = `${percent}%`;
    }
    const progressbar = document.querySelector(".progress-track");
    progressbar.setAttribute("aria-valuenow", String(Math.round((payload.progress || 0) * 100)));

    for (const [index, row] of (payload.rows || []).entries()) {
      const tr = document.createElement("tr");
      tr.tabIndex = 0;
      tr.dataset.index = String(index);
      tr.addEventListener("click", () => selectDecision(row));
      tr.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          selectDecision(row);
        }
      });
      addText(tr, "td", formatTime(row.ts), "nowrap");
      addText(tr, "td", row.task_id, "nowrap");
      addText(tr, "td", row.decider, "");
      addText(tr, "td", row.action, "");
      addText(tr, "td", row.confidence === null || row.confidence === undefined ? "—" : formatNumber(row.confidence, 3), "");
      const outcome = document.createElement("td");
      outcome.appendChild(stateBadge(
        row.outcome === "success" ? "healthy" : row.outcome === "fail" ? "failed" : "unknown",
        row.outcome || "unknown",
      ));
      tr.appendChild(outcome);
      addText(tr, "td", "not recorded", "muted");
      addText(tr, "td", row.tokens_in + row.tokens_out ? String(row.tokens_in + row.tokens_out) : "—", "");
      addText(tr, "td", row.cost ? `$${formatNumber(row.cost, 6)}` : "—", "");
      body.appendChild(tr);
    }
    if (keepTask) {
      const row = (payload.rows || []).find((item) => item.task_id === keepTask);
      if (row) {
        state.selected = row;
        for (const tr of document.querySelectorAll("#decision-rows tr")) {
          tr.classList.toggle("selected", Number(tr.dataset.index) === (payload.rows || []).indexOf(row));
        }
        fillDrawer(row);
      }
    }
  };

  const fillDrawer = (row) => {
    const body = $("drawer-body");
    body.replaceChildren();
    const list = document.createElement("dl");
    list.className = "detail-list";
    for (const [label, value] of [
      ["Task", row.task_id], ["Time", formatTime(row.ts)], ["Decider", row.decider],
      ["Action", row.action], ["Confidence", row.confidence === null ? "—" : formatNumber(row.confidence, 3)],
      ["Outcome", row.outcome], ["Gate result", row.gate_result || "not recorded"],
      ["Tree / leaf", row.tree_version ? `${row.tree_version} · leaf ${row.leaf_id}` : "not recorded"],
      ["Tokens in / out", `${row.tokens_in} / ${row.tokens_out}`],
      ["Cost", `$${formatNumber(row.cost, 6)}`],
      ["Audited", row.audited ? "yes" : "no"],
      ["Audit sampled", row.audit_sampled ? "yes" : "no"],
    ]) {
      addText(list, "dt", label);
      addText(list, "dd", String(value));
    }
    addText(list, "dt", "Features");
    const features = document.createElement("dd");
    addText(features, "pre", JSON.stringify(row.features || {}, null, 2), "features");
    list.appendChild(features);
    addText(list, "dt", "Explanation");
    addText(list, "dd", row.explanation || "not recorded");
    addText(list, "dt", "Provider");
    addText(list, "dd", "not recorded in decision_log");
    body.appendChild(list);
  };

  const selectDecision = (row) => {
    state.selected = row;
    for (const tr of document.querySelectorAll("#decision-rows tr")) {
      tr.classList.toggle("selected", Number(tr.dataset.index) === (state.decisions.rows || []).indexOf(row));
    }
    fillDrawer(row);
    $("drawer-message").textContent = "Select 1, 2 or 3 to label this task.";
    if (typeof $("decision-drawer").showModal === "function") $("decision-drawer").showModal();
  };

  const labelSelected = async (outcome) => {
    if (!state.selected) return;
    const taskId = state.selected.task_id;
    const previous = state.selected.outcome || "unknown";
    try {
      const result = await postJson(`/api/decisions/${encodeURIComponent(taskId)}/outcome`, { outcome });
      $("drawer-message").textContent = `${taskId}: ${result.rows_updated} row(s) labelled ${outcome}.`;
      toast(`Labelled ${taskId} as ${outcome}.`, "ok");
      // undo button
      const container = $("toast-container");
      const undo = document.createElement("button");
      undo.className = "toast toast-undo";
      undo.textContent = "Undo";
      undo.type = "button";
      container.appendChild(undo);
      const timer = setTimeout(() => undo.remove(), 5000);
      undo.onclick = async () => {
        clearTimeout(timer);
        undo.remove();
        try {
          await postJson(`/api/decisions/${encodeURIComponent(taskId)}/outcome`, { outcome: previous });
          toast(`Undid label for ${taskId}.`, "ok");
          await loadDecisions();
          if (state.home) await loadHome();
        } catch (e) { toast(`Undo failed: ${e.message}`, "error"); }
      };
      await loadDecisions();
      if (state.home) await loadHome();
    } catch (error) {
      $("drawer-message").textContent = `Label failed: ${error.message}`;
      toast(`Label failed: ${error.message}`, "error");
    }
  };

  // -------------------------------------------------------------- milestone 3/4 screens
  const toast = (text, kind = "") => {
    const container = $("toast-container");
    if (!container) return;
    const el = document.createElement("div");
    el.className = `toast${kind ? ` toast-${kind}` : ""}`;
    el.textContent = text;
    el.setAttribute("role", "status");
    container.appendChild(el);
    setTimeout(() => { el.classList.add("toast-hide"); setTimeout(() => el.remove(), 300); }, 2500);
  };

  const loadTree = async () => {
    const data = await api("/api/tree");
    const rows = $("tree-rows");
    rows.replaceChildren();
    $("tree-source").textContent = data.insufficient_data ? `${data.reason} Next step: ${data.next_step}` : `source: ${data.source}`;
    $("tree-mode-status").textContent = `mode: ${data.mode || "off"} · audit rate ${data.audit_rate ?? "insufficient data"}`;
    $("tree-coverage").textContent = data.coverage !== null && data.coverage !== undefined ? `coverage ${Math.round(data.coverage * 100)}%` : "insufficient data";
    $("tree-drift").textContent = data.drift_detail || "insufficient data";
    const list = (data.rules || []).concat((data.leaves || []).map((l) => ({ rule: "leaf " + l.leaf_id, support: l.support, confidence: l.confidence, action: l.action })));
    if (!list.length) {
      $("tree-empty").hidden = false;
      $("tree-empty").textContent = data.insufficient_data ? `insufficient data — ${data.reason} Next step: ${data.next_step}` : "No rules yet.";
      return;
    }
    $("tree-empty").hidden = true;
    for (const r of list) {
      const tr = document.createElement("tr");
      addText(tr, "td", r.rule || "—");
      addText(tr, "td", r.support === undefined || r.support === null ? "insufficient data" : String(r.support));
      addText(tr, "td", r.confidence === undefined || r.confidence === null ? "insufficient data" : formatNumber(r.confidence, 3));
      addText(tr, "td", r.action || "—");
      rows.appendChild(tr);
    }
  };

  const loadSavings = async () => {
    const data = await api("/api/savings");
    const rows = $("savings-rows");
    rows.replaceChildren();
    $("savings-source").textContent = data.insufficient_data ? `${data.reason} Next step: ${data.next_step}` : `source: ${data.source}`;
    if (data.insufficient_data) {
      $("savings-empty").hidden = false;
      $("savings-empty").textContent = `insufficient data — ${data.reason} Next step: ${data.next_step}`;
      return;
    }
    $("savings-empty").hidden = true;
    const entries = [
      ["Tree rows", data.tree_rows], ["Agent rows", data.agent_rows], ["Rule rows", data.rule_rows],
      ["Tokens saved", data.tokens_saved], ["Cost saved", data.cost_saved],
      ["Audit cost", data.audit_cost], ["Net savings", data.net_savings],
    ];
    for (const [label, value] of entries) {
      const tr = document.createElement("tr");
      addText(tr, "td", label);
      addText(tr, "td", value === null || value === undefined ? "insufficient data" : String(value));
      rows.appendChild(tr);
    }
  };

  const loadRouting = async () => {
    const data = await api("/api/routing");
    const ewma = $("routing-ewma");
    ewma.replaceChildren();
    for (const p of data.ewma || []) {
      const tr = document.createElement("tr");
      addText(tr, "td", p.provider);
      addText(tr, "td", p.ewma_ms === null || p.ewma_ms === undefined ? "insufficient data" : `${formatNumber(p.ewma_ms, 1)} ms`);
      addText(tr, "td", p.circuit || "unknown");
      ewma.appendChild(tr);
    }
    $("routing-ab").textContent = `A/B: ${data.ab_switch ? "on" : "off"}`;
    $("routing-weights").textContent = data.weights && Object.keys(data.weights).length ? `Weights: ${JSON.stringify(data.weights)}` : "insufficient data: no weights";
    $("routing-replay").textContent = data.replay ? `Replay: ${data.replay.win_rate ?? "insufficient data"} win rate. ${data.replay.bias_caveat}` : "";
    $("routing-source").textContent = data.insufficient_data ? `${data.reason} Next step: ${data.next_step}` : `source: ${data.source}`;
    $("routing-ab-toggle").onclick = async () => {
      try {
        const cur = data.ab_switch;
        const res = await postJson("/api/routing/ab", { enabled: !cur });
        toast(`A/B ${res.enabled ? "enabled" : "disabled"}`, "ok");
        await loadRouting();
      } catch (e) { toast(`Toggle failed: ${e.message}`, "error"); }
    };
  };

  const loadRuns = async () => {
    const data = await api("/api/runs");
    const h = $("runs-history");
    h.replaceChildren();
    $("runs-empty").hidden = (data.runs || []).length > 0;
    for (const r of data.runs || []) {
      const tr = document.createElement("tr");
      addText(tr, "td", r.run_id);
      addText(tr, "td", r.status);
      addText(tr, "td", r.path || "—");
      h.appendChild(tr);
    }
    const d = $("runs-drill");
    d.replaceChildren();
    for (const s of data.fault_drill || []) {
      const tr = document.createElement("tr");
      addText(tr, "td", s.step);
      addText(tr, "td", s.status);
      addText(tr, "td", s.detail || "—");
      d.appendChild(tr);
    }
    try {
      const liveState = await api("/api/state");
      const runStatus = liveState.run?.status || "";
      $("run-pill").textContent = `run: ${runStatus || "unknown"}`;
      syncRunButtons(runStatus === "running" || runStatus === "stopping");
    } catch (_) {
      // Keep the current button state if /api/state is unavailable.
    }
  };

  const loadEvidence = async () => {
    const data = await api("/api/evidence");
    const rows = $("evidence-rows");
    rows.replaceChildren();
    $("evidence-source").textContent = data.insufficient_data ? `${data.reason} Next step: ${data.next_step}` : `source: ${data.source}`;
    $("evidence-empty").hidden = (data.phases || []).length > 0;
    for (const p of data.phases || []) {
      const tr = document.createElement("tr");
      addText(tr, "td", p.phase);
      addText(tr, "td", p.verified ? "verified" : "unverified");
      addText(tr, "td", p.note || "—");
      rows.appendChild(tr);
    }
    try {
      const fleet = await api("/api/fleet/evidence");
      const fleetRows = $("fleet-evidence-rows");
      fleetRows.replaceChildren();
      $("fleet-evidence-empty").hidden = (fleet.deploys || []).length > 0;
      for (const deploy of fleet.deploys || []) {
        const tr = document.createElement("tr");
        addText(tr, "td", deploy.job_id);
        addText(tr, "td", deploy.machine_id);
        addText(tr, "td", deploy.kind);
        addText(tr, "td", deploy.verified ? "verified" : "unverified");
        addText(tr, "td", deploy.status);
        fleetRows.appendChild(tr);
      }
    } catch (error) {
      $("fleet-evidence-source").textContent = `Fleet evidence unavailable: ${error.message}`;
    }
  };

  const loadAlerts = async () => {
    const data = await api("/api/alerts");
    const rows = $("alerts-rows");
    rows.replaceChildren();
    $("alerts-source").textContent = `source: ${data.source}`;
    $("alerts-empty").hidden = (data.alerts || []).length > 0;
    for (const a of data.alerts || []) {
      const tr = document.createElement("tr");
      addText(tr, "td", a.severity);
      addText(tr, "td", a.message);
      const td = document.createElement("td");
      const link = document.createElement("a");
      link.href = a.fix_screen;
      link.textContent = a.fix_label;
      td.appendChild(link);
      tr.appendChild(td);
      rows.appendChild(tr);
    }
  };

  const loadReports = async () => {
    const data = await api("/api/reports");
    const rows = $("reports-rows");
    rows.replaceChildren();
    $("reports-source").textContent = `source: ${data.source}`;
    for (const r of data.reports || []) {
      const tr = document.createElement("tr");
      addText(tr, "td", r.name);
      addText(tr, "td", r.path);
      addText(tr, "td", r.format);
      rows.appendChild(tr);
    }
    const exportReport = async (fmt) => {
      try {
        const res = await postJson("/api/reports/export", { format: fmt });
        $("report-msg").textContent = `Exported ${res.path || fmt}`;
        $("report-msg").className = "control-message ok";
        toast(`Report exported: ${res.path || fmt}`, "ok");
        await loadReports();
      } catch (e) {
        $("report-msg").textContent = `Export failed: ${e.message}`;
        $("report-msg").className = "control-message error";
      }
    };
    $("report-export-md").onclick = () => exportReport("md");
    $("report-export-csv").onclick = () => exportReport("csv");
  };

  const loadSettings = async () => {
    const data = await api("/api/settings");
    const rows = $("settings-rows");
    rows.replaceChildren();
    $("settings-source").textContent = `source: ${data.source}`;
    const entries = [
      ["Retention (days)", data.retention_days],
      ["Thumbnail retention (days)", data.thumbnail_retention_days],
      ["Audit rate", data.audit_rate],
      ["Tree mode", data.tree_mode],
      ["Reward weights", JSON.stringify(data.reward_weights)],
      ["Read-only", data.read_only],
      ["Token status", data.token_status],
    ];
    for (const [label, value] of entries) {
      const tr = document.createElement("tr");
      addText(tr, "td", label);
      addText(tr, "td", value === null || value === undefined ? "insufficient data" : String(value));
      rows.appendChild(tr);
    }
  };

  const loadHelp = async () => {
    const data = await api("/api/help");
    const g = $("help-glossary");
    g.replaceChildren();
    for (const item of data.glossary || []) {
      const tr = document.createElement("tr");
      addText(tr, "td", item.term);
      addText(tr, "td", item.plain);
      g.appendChild(tr);
    }
    const l = $("help-limitations");
    l.replaceChildren();
    for (const lim of data.limitations || []) {
      const li = document.createElement("li");
      li.textContent = lim;
      l.appendChild(li);
    }
  };

  // -------------------------------------------------------------- robot lab
  const rlMessage = (text, kind = "") => {
    const element = $("rl-message");
    if (!element) return;
    element.textContent = text;
    element.className = `control-message${kind ? ` ${kind}` : ""}`;
  };

  const rlCurrentTaskId = () => {
    const tasks = state.robotLabTasks || {};
    if (tasks.active_task_id) return tasks.active_task_id;
    const first = (tasks.tasks || [])[0];
    return first ? first.task_id : "";
  };

  const rlCurrentTask = () => {
    const id = rlCurrentTaskId();
    return ((state.robotLabTasks || {}).tasks || []).find((task) => task.task_id === id) || null;
  };

  const robotLabViewParams = () => {
    const view = state.robotLabView || { view: "overview", zoom: 1, yaw: 0, pitch: 0 };
    const params = new URLSearchParams();
    params.set("view", view.view || "overview");
    params.set("zoom", Number(view.zoom || 1).toFixed(3));
    params.set("orbit_yaw", Number(view.yaw || 0).toFixed(2));
    params.set("orbit_pitch", Number(view.pitch || 0).toFixed(2));
    return params;
  };

  const updateRobotLabViewReadout = () => {
    const view = state.robotLabView || {};
    const names = { overview: "Overview", "top-down": "Top-down", side: "Side", follow: "Follow gripper" };
    const readout = $("rl-view-readout");
    if (readout) {
      const orbit = Math.abs(view.yaw || 0) > 0.01 || Math.abs(view.pitch || 0) > 0.01
        ? ` · orbit ${Number(view.yaw || 0).toFixed(0)}°/${Number(view.pitch || 0).toFixed(0)}°`
        : "";
      readout.textContent = `${names[view.view] || view.view} · zoom ${Number(view.zoom || 1).toFixed(2)}×${orbit}`;
    }
    document.querySelectorAll(".camera-view").forEach((button) => {
      button.classList.toggle("active", button.dataset.view === view.view);
    });
    const zoom = $("rl-zoom");
    if (zoom && document.activeElement !== zoom) zoom.value = String(view.zoom || 1);
  };

  const renderRobotLabOverlay = () => {
    const svg = $("rl-overlay");
    if (!svg) return;
    const image = $("rl-frame");
    const width = image?.naturalWidth || 640;
    const height = image?.naturalHeight || 480;
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.replaceChildren();
    const toggle = $("rl-overlay-toggle");
    if (toggle && !toggle.checked) return;
    const lab = state.robotLab || {};
    const objects = lab.objects?.objects || [];
    const task = rlCurrentTask();
    const selectedTrack = task?.track_id || null;
    const overlay = lab.scene?.overlay || {};
    const ns = "http://www.w3.org/2000/svg";
    const classColors = overlay.class_colors || {};
    let boxes = Array.isArray(overlay.boxes) && overlay.boxes.length
      ? overlay.boxes.map((item) => ({
          track_id: item.track_id,
          label: item.label,
          confidence: item.confidence,
          selected: Boolean(item.selected || (selectedTrack && item.track_id === selectedTrack)),
          reachable: item.reachable !== false,
          color: item.color || classColors[String(item.label || "").replace(/ /g, "_")] || "#6ec6ff",
          box: item.box || { x1: item.x1, y1: item.y1, x2: item.x2, y2: item.y2 },
        }))
      : objects.map((obj) => ({
          track_id: obj.track_id,
          label: obj.label,
          confidence: obj.confidence,
          selected: obj.track_id === selectedTrack,
          reachable: obj.reachable,
          color: classColors[String(obj.label || "").replace(/ /g, "_")] || "#6ec6ff",
          box: obj.bounding_box,
        }));
    boxes = boxes.filter((item) => item.box && item.box.x2 >= 0 && item.box.y2 >= 0 && item.box.x1 <= width && item.box.y1 <= height);
    const placedLabels = [];
    const labelHeight = 16;
    const labelPad = 5;
    const overlaps = (a, b) => a.x1 < b.x2 && a.x2 > b.x1 && a.y1 < b.y2 && a.y2 > b.y1;
    for (const item of boxes) {
      const box = item.box;
      const strokeWidth = item.selected ? 5 : 2.5;
      const rect = document.createElementNS(ns, "rect");
      rect.setAttribute("x", box.x1);
      rect.setAttribute("y", box.y1);
      rect.setAttribute("width", Math.max(1, box.x2 - box.x1));
      rect.setAttribute("height", Math.max(1, box.y2 - box.y1));
      let cls = "box";
      if (item.selected) cls += " selected";
      else if (!item.reachable) cls += " unreachable";
      rect.setAttribute("class", cls);
      rect.setAttribute("stroke", item.color);
      rect.setAttribute("fill", item.color);
      rect.setAttribute("fill-opacity", item.selected ? "0.14" : "0.06");
      rect.setAttribute("stroke-width", String(strokeWidth));
      svg.appendChild(rect);

      const text = `${item.label} ${Number(item.confidence).toFixed(2)}`;
      const labelWidth = Math.max(76, text.length * 7 + labelPad * 2);
      let lx = Math.min(Math.max(2, box.x1), Math.max(2, width - labelWidth - 2));
      let ly = box.y1 - 6;
      let below = false;
      if (ly - labelHeight < 2) {
        ly = box.y2 + labelHeight + 5;
        below = true;
      }
      let labelRect = { x1: lx, y1: ly - labelHeight, x2: lx + labelWidth, y2: ly };
      let guard = 0;
      while (placedLabels.some((other) => overlaps(labelRect, other)) && guard < 12) {
        guard += 1;
        if (below) {
          ly += labelHeight + 3;
        } else {
          ly -= labelHeight + 3;
          if (ly - labelHeight < 2) {
            below = true;
            ly = box.y2 + labelHeight + 5;
          }
        }
        lx = Math.min(Math.max(2, lx + 10), Math.max(2, width - labelWidth - 2));
        labelRect = { x1: lx, y1: ly - labelHeight, x2: lx + labelWidth, y2: ly };
      }
      placedLabels.push(labelRect);
      const anchorX = Math.max(box.x1 + 2, Math.min(box.x2 - 2, lx + labelWidth / 2));
      const anchorY = below ? box.y2 : box.y1;
      const leader = document.createElementNS(ns, "line");
      leader.setAttribute("x1", String(lx + labelWidth / 2));
      leader.setAttribute("y1", String(below ? ly - labelHeight : ly));
      leader.setAttribute("x2", String(anchorX));
      leader.setAttribute("y2", String(anchorY));
      leader.setAttribute("class", "leader");
      leader.setAttribute("stroke", item.color);
      svg.appendChild(leader);
      const bg = document.createElementNS(ns, "rect");
      bg.setAttribute("x", String(lx));
      bg.setAttribute("y", String(ly - labelHeight));
      bg.setAttribute("width", String(labelWidth));
      bg.setAttribute("height", String(labelHeight));
      bg.setAttribute("rx", "3");
      bg.setAttribute("class", "label-bg");
      bg.setAttribute("stroke", item.color);
      svg.appendChild(bg);
      const label = document.createElementNS(ns, "text");
      label.setAttribute("x", String(lx + labelPad));
      label.setAttribute("y", String(ly - 4));
      label.setAttribute("class", "label");
      label.textContent = text;
      svg.appendChild(label);
    }

    if (Array.isArray(overlay.grasp_point_px)) {
      const [x, y] = overlay.grasp_point_px;
      const circle = document.createElementNS(ns, "circle");
      circle.setAttribute("cx", x);
      circle.setAttribute("cy", y);
      circle.setAttribute("r", 7);
      circle.setAttribute("class", "grasp");
      svg.appendChild(circle);
      const line = document.createElementNS(ns, "line");
      line.setAttribute("x1", x);
      line.setAttribute("y1", y);
      line.setAttribute("x2", x);
      line.setAttribute("y2", Math.max(0, y - 46));
      line.setAttribute("class", "approach");
      svg.appendChild(line);
    }
  };

  const loadRobotLabFrame = async (force = false) => {
    if (state.robotLabFrameLoading) return;
    state.robotLabFrameLoading = true;
    try {
      const params = robotLabViewParams();
      if (force) params.set("t", String(Date.now()));
      const response = await fetch(`/api/robot-lab/frame?${params.toString()}`, {
        headers: authHeaders(),
        cache: "no-store",
      });
      if (response.status === 401) {
        showAuth();
        return;
      }
      if (!response.ok) {
        const detail = await errorText(response);
        rlMessage(`Simulation frame unavailable: ${detail}`, "error");
        return;
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const main = $("rl-frame");
      main.onload = () => {
        if (state.robotLabFrameUrl) URL.revokeObjectURL(state.robotLabFrameUrl);
        state.robotLabFrameUrl = url;
        renderRobotLabOverlay();
      };
      main.src = url;
      $("rl-camera").src = url;
      $("rl-frame-time").textContent = `frame ${formatTime(new Date().toISOString())}`;
    } catch (error) {
      rlMessage(`Simulation frame unavailable: ${error.message}`, "error");
    } finally {
      state.robotLabFrameLoading = false;
    }
  };

  const renderRobotLab = () => {
    const lab = state.robotLab;
    if (!lab) return;
    const { status, objects, tasks, scene } = lab;
    const backend = status.backend || {};
    const safety = status.safety || {};
    const labels = backend.labels || {};
    $("rl-backend-badge").textContent = `backend: ${labels.backend || backend.backend || "unknown"}`;
    $("rl-perception-badge").textContent = status.perception?.label || "perception: unknown";
    $("rl-simulation").textContent = `${backend.backend || "?"}${backend.connected ? " (connected)" : " (not connected)"}`;
    $("rl-physics").textContent = backend.physics ? "rigid-body physics" : "no physics (mock)";
    $("rl-autonomy").textContent = safety.mode || "?";
    $("rl-ground-truth").textContent = "evaluation only";
    $("rl-frame-source").textContent = `${status.frame?.source || "camera"} · ${status.camera?.width || "?"}×${status.camera?.height || "?"}`;
    $("rl-frame-note").textContent = backend.physics
      ? "PyBullet render. Ground-truth poses are evaluation-only and never enter RGB-only planning."
      : "Mock render: geometry only, not a physics image. Ground-truth poses are evaluation-only.";

    const pill = $("rl-estop-pill");
    pill.className = `state ${safety.estop ? "state-failed" : safety.paused ? "state-degraded" : "state-healthy"}`;
    pill.textContent = safety.estop ? "■ STOPPED" : safety.paused ? "▲ PAUSED" : "● READY";
    $("rl-estop-pill").title = safety.estop_reason || safety.pause_reason || "";
    $("rl-mode").value = safety.mode || "OBSERVE_ONLY";

    const joints = $("rl-joints");
    joints.replaceChildren();
    const names = status.arm?.joint_names || [];
    names.forEach((name, index) => {
      const tr = document.createElement("tr");
      addText(tr, "td", name);
      addText(tr, "td", `${formatNumber(status.arm?.joint_positions_deg?.[index], 1)}°`);
      addText(tr, "td", `${status.arm?.joint_limits_deg?.[index]?.[0]}° … ${status.arm?.joint_limits_deg?.[index]?.[1]}°`);
      joints.appendChild(tr);
    });

    const jointInputs = $("rl-joint-inputs");
    if (jointInputs && jointInputs.children.length === 0) {
      names.forEach((name, index) => {
        const label = document.createElement("label");
        label.className = "joint-input";
        label.textContent = name;
        const input = document.createElement("input");
        input.type = "number";
        input.step = "0.01";
        input.id = `rl-joint-${index}`;
        input.value = Number(status.arm?.joint_positions?.[index] ?? 0).toFixed(3);
        label.appendChild(input);
        jointInputs.appendChild(label);
      });
    } else if (jointInputs) {
      names.forEach((_, index) => {
        const input = $(`rl-joint-${index}`);
        if (input && document.activeElement !== input) {
          input.value = Number(status.arm?.joint_positions?.[index] ?? 0).toFixed(3);
        }
      });
    }

    const ee = status.arm?.end_effector || {};
    const eePos = ee.position || {};
    const tip = status.arm?.tool_tip || {};
    $("rl-ee-pose").textContent = ee.position
      ? `x ${formatNumber(eePos.x, 3)} · y ${formatNumber(eePos.y, 3)} · z ${formatNumber(eePos.z, 3)} m · tip z ${formatNumber(tip.z, 3)} m`
      : "unavailable";
    const tool = status.tool || {};
    $("rl-tool-status").textContent = tool.attached
      ? `${tool.tool_name} (attached${tool.attachment_valid ? "" : ", invalid"})`
      : "no tool attached";
    if (tool.attached && tool.tool_name) $("rl-tool-select").value = tool.tool_name;

    const workcell = $("rl-workcell");
    if (workcell) {
      workcell.replaceChildren();
      for (const item of scene?.evaluation?.objects || []) {
        const tr = document.createElement("tr");
        addText(tr, "td", item.label || item.object);
        const pos = item.position || {};
        addText(tr, "td", `${formatNumber(pos.x, 3)}, ${formatNumber(pos.y, 3)}, ${formatNumber(pos.z, 3)}`);
        addText(tr, "td", item.attached ? "yes" : "no");
        workcell.appendChild(tr);
      }
    }

    const taskList = tasks?.tasks || [];
    const current = rlCurrentTask();
    const rows = $("rl-objects");
    rows.replaceChildren();
    $("rl-objects-empty").hidden = (objects?.objects || []).length > 0;
    for (const obj of objects?.objects || []) {
      const tr = document.createElement("tr");
      addText(tr, "td", obj.label);
      addText(tr, "td", Number(obj.confidence).toFixed(2));
      addText(tr, "td", `${obj.location.x.toFixed(3)}, ${obj.location.y.toFixed(3)}`);
      const stateCell = document.createElement("td");
      addText(stateCell, "span", obj.status, `state ${obj.reachable ? "state-healthy" : "state-degraded"}`);
      const button = document.createElement("button");
      button.className = "button ghost row-action";
      button.type = "button";
      button.dataset.write = "true";
      button.textContent = "Pick";
      button.disabled = Boolean(state.session?.read_only);
      button.addEventListener("click", () => {
        $("rl-instruction").value = `Pick the ${obj.label}.`;
        createRobotLabTask();
      });
      stateCell.appendChild(document.createTextNode(" "));
      stateCell.appendChild(button);
      tr.appendChild(stateCell);
      if (current?.track_id === obj.track_id) tr.classList.add("selected-row");
      rows.appendChild(tr);
    }

    $("rl-selected").textContent = current?.track_id
      ? `${current.label || "?"} (${current.track_id})`
      : "none";
    const grasp = current?.grasp_plan;
    const selectedGrasp = grasp?.selected;
    $("rl-grasp").textContent = selectedGrasp
      ? `${selectedGrasp.candidate_id} · ${(selectedGrasp.opening_m * 1000).toFixed(0)} mm · q=${selectedGrasp.quality}`
      : grasp ? grasp.status : "no plan";
    const execution = current?.result?.execution;
    $("rl-verification").textContent = execution
      ? `${execution.status} · lift ${(execution.object_lift_m * 1000).toFixed(1)} mm · contacts ${execution.contacts}`
      : "not run";

    const taskRows = $("rl-tasks");
    taskRows.replaceChildren();
    $("rl-tasks-empty").hidden = taskList.length > 0;
    for (const task of taskList) {
      const tr = document.createElement("tr");
      addText(tr, "td", task.task_id);
      const stateCell = document.createElement("td");
      addText(stateCell, "span", task.state, `state ${["COMPLETED"].includes(task.state) ? "state-healthy" : ["NO_TARGET", "AMBIGUOUS_TARGET", "UNREACHABLE", "COLLISION", "GRASP_FAILED", "TIMEOUT", "CANCELLED", "SAFETY_STOP"].includes(task.state) ? "state-failed" : "state-degraded"}`);
      tr.appendChild(stateCell);
      addText(tr, "td", task.instruction);
      addText(tr, "td", task.label || "—");
      addText(tr, "td", formatTime(task.updated_at));
      taskRows.appendChild(tr);
    }

    $("rl-task-state").textContent = current
      ? `${current.task_id} · ${current.state}`
      : "no task";
    const timeline = $("rl-timeline");
    timeline.replaceChildren();
    for (const event of current?.history || []) {
      const li = document.createElement("li");
      const time = document.createElement("time");
      time.textContent = formatTime(event.timestamp);
      li.appendChild(time);
      li.appendChild(document.createTextNode(`${event.state}${event.detail ? ` — ${event.detail}` : ""}`));
      timeline.appendChild(li);
    }

    const events = $("rl-events");
    events.replaceChildren();
    const metrics = status.metrics || {};
    const lines = [];
    lines.push(`Simulated grasp trials: ${metrics.grasp_trials ?? 0}, successes: ${metrics.grasp_successes ?? 0}`);
    for (const [name, metric] of Object.entries(metrics.metrics || {})) {
      if (metric.p50_ms === null || metric.p50_ms === undefined) continue;
      lines.push(`${name}: p50 ${metric.p50_ms} ms · p95 ${metric.p95_ms} ms (${metric.count} samples)`);
    }
    for (const event of (status.telemetry?.events || safety.events || []).slice(-6)) {
      lines.push(`${formatTime(event.timestamp)} ${event.kind}${event.detail ? ` — ${event.detail}` : ""}`);
    }
    for (const line of lines) {
      const li = document.createElement("li");
      li.textContent = line;
      events.appendChild(li);
    }

    const warnings = [...(status.warnings || [])];
    if (scene?.evaluation?.ground_truth) {
      warnings.push("Simulator ground truth is shown on /api/robot-lab/scene for evaluation only.");
    }
    $("rl-warnings").textContent = warnings.join(" ");
    renderLocalControl(lab.localStatus);
    updateRobotLabViewReadout();
    renderRobotLabOverlay();
  };

  const localMessage = (text, kind = "") => {
    const el = $("rl-local-message");
    if (!el) return;
    el.textContent = text;
    el.className = `control-message${kind ? ` ${kind}` : ""}`;
  };

  const renderLocalControl = (local) => {
    const llmPill = $("rl-local-llm-pill");
    const cachePill = $("rl-local-cache-pill");
    const tierPill = $("rl-local-tier-pill");
    const meta = $("rl-local-meta");
    if (!local || !llmPill) return;
    const llm = local.llm || {};
    llmPill.textContent = llm.enabled
      ? `LLM: ${llm.status} (${llm.model || "?"})`
      : "LLM: disabled (T1/T2 active)";
    llmPill.className = `pill${llm.status === "online" ? "" : llm.status === "offline" ? " bad" : " warn"}`;

    const gate = local.perception_gate || {};
    const stats = gate.stats || {};
    const hitPct = Math.round(Number(stats.hit_rate || 0) * 100);
    const savedMs = Number(stats.saved_ms_estimate || 0).toFixed(0);
    if (cachePill) {
      cachePill.textContent = `cache: ${hitPct}% hit (${stats.cache_hits || 0}/${stats.total_requests || 0})`;
      cachePill.title = stats.saved_ms_estimate ? `Estimated saved inference: ${savedMs} ms` : "Frame-gated perception cache";
    }
    const counts = local.routing?.tier_counts || {};
    if (tierPill) {
      tierPill.textContent = `T1:${counts.tier1_fast || 0} · T2:${counts.tier2_tree || 0} · T3:${counts.tier3_llm || 0}`;
    }
    if (meta) {
      const last = local.routing?.last_tier
        ? `last: ${local.routing.last_tier} (${local.routing.last_latency_ms ?? "?"} ms)`
        : "ready";
      meta.textContent = `${local.local_only ? "loopback-only" : "remote-allowed"} · ${last}`;
    }
  };

  const runLocalCommand = async () => {
    const input = $("rl-local-input");
    const instruction = input ? input.value.trim() : "";
    if (!instruction) {
      localMessage("Enter a local command.", "error");
      return;
    }
    localMessage(`Routing locally: ${instruction}…`);
    try {
      const res = await postJson("/api/robot-lab/local/command", {
        instruction,
        execute: Boolean($("rl-local-execute")?.checked),
        force_perceive: Boolean($("rl-local-force-perceive")?.checked),
      });
      const cacheTag = res.perception_cache ? ` · cache ${res.perception_cache}` : "";
      localMessage(
        `[${res.tier}] ${res.message} (${res.latency_ms} ms${cacheTag})`,
        res.ok ? "ok" : "error",
      );
      toast(`${res.tier}: ${res.intent?.action || "done"}`, res.ok ? "ok" : "error");
      await loadRobotLab();
    } catch (error) {
      localMessage(`Local command failed: ${error.message}`, "error");
    }
  };

  const scheduleRobotLabViewRefresh = (delay = 100) => {
    if (state.robotLabViewTimer) clearTimeout(state.robotLabViewTimer);
    state.robotLabViewTimer = setTimeout(async () => {
      state.robotLabViewTimer = null;
      await refreshRobotLabView();
    }, delay);
  };

  const refreshRobotLabView = async () => {
    if (!state.robotLab) return;
    try {
      const query = robotLabViewParams().toString();
      const scene = await api(`/api/robot-lab/scene?${query}`);
      state.robotLab.scene = scene;
      updateRobotLabViewReadout();
      renderRobotLab();
      await loadRobotLabFrame(true);
    } catch (error) {
      rlMessage(`Camera view unavailable: ${error.message}`, "error");
    }
  };

  const loadRobotLab = async () => {
    wireRobotLab();
    try {
      const query = robotLabViewParams().toString();
      const [status, objects, tasks, scene, telemetry, localStatus] = await Promise.all([
        api("/api/robot-lab/status"),
        api("/api/robot-lab/objects"),
        api("/api/robot-lab/tasks"),
        api(`/api/robot-lab/scene?${query}`),
        api("/api/robot-lab/telemetry").catch(() => null),
        api("/api/robot-lab/local/status?probe=true").catch(() => null),
      ]);
      state.robotLab = { status, objects, tasks, scene, telemetry, localStatus };
      state.robotLabTasks = tasks;
      renderRobotLab();
      await loadRobotLabFrame();
    } catch (error) {
      if (error.message !== "API token required") {
        rlMessage(`Robot Lab unavailable: ${error.message}`, "error");
      }
    }
  };

  const createRobotLabTask = async () => {
    const instruction = $("rl-instruction").value.trim();
    if (!instruction) {
      rlMessage("Enter an operator instruction.", "error");
      return;
    }
    rlMessage(`Creating task: ${instruction}`);
    try {
      const data = await postJson("/api/robot-lab/tasks", { instruction });
      const task = data.task;
      const ok = task.state === "OBJECT_SELECTED" || task.state === "COMPLETED";
      const detail = task.reasons?.[0] || task.selection?.reason || task.state;
      rlMessage(`${task.task_id}: ${task.state} — ${detail}`, ok ? "ok" : "error");
      toast(`${task.task_id} ${task.state}`, ok ? "ok" : "error");
      await loadRobotLab();
    } catch (error) {
      rlMessage(`Task rejected: ${error.message}`, "error");
    }
  };

  const robotLabAction = async (label, action) => {
    rlMessage(`${label}…`);
    try {
      await action();
      rlMessage(`${label}: ok`, "ok");
      toast(`${label}: ok`, "ok");
      await loadRobotLab();
    } catch (error) {
      rlMessage(`${label} failed: ${error.message}`, "error");
      await loadRobotLab().catch(() => {});
    }
  };

  const wireRobotLab = () => {
    if (state.robotLabWired) return;
    state.robotLabWired = true;
    $("rl-instruction-form").addEventListener("submit", (event) => {
      event.preventDefault();
      createRobotLabTask();
    });
    $("rl-perception").addEventListener("click", () => robotLabAction("Perception run", () => postJson("/api/robot-lab/perception/run", {})));
    $("rl-capture").addEventListener("click", () => loadRobotLabFrame(true));
    $("rl-plan").addEventListener("click", () => {
      const id = rlCurrentTaskId();
      if (!id) { rlMessage("Create a task first.", "error"); return; }
      robotLabAction("Grasp + motion plan", () => postJson(`/api/robot-lab/tasks/${encodeURIComponent(id)}/plan`, {}));
    });
    $("rl-execute").addEventListener("click", () => {
      const id = rlCurrentTaskId();
      if (!id) { rlMessage("Create a task first.", "error"); return; }
      robotLabAction("Execution", () => postJson(`/api/robot-lab/tasks/${encodeURIComponent(id)}/execute`, { approved: false }));
    });
    $("rl-approve").addEventListener("click", () => {
      const id = rlCurrentTaskId();
      if (!id) { rlMessage("Create a task first.", "error"); return; }
      if (!window.confirm("Approve this simulated pick? Motion runs in the simulation only.")) return;
      robotLabAction("Approved execution", () => postJson(`/api/robot-lab/tasks/${encodeURIComponent(id)}/execute`, { approved: true }));
    });
    $("rl-stop").addEventListener("click", () => {
      if (!window.confirm("Stop the simulation? This is not a hardware emergency stop.")) return;
      robotLabAction("Simulation stop", () => postJson("/api/robot-lab/stop", {}));
    });
    $("rl-pause").addEventListener("click", () => robotLabAction("Pause", () => postJson("/api/robot-lab/pause", {})));
    $("rl-resume").addEventListener("click", () => robotLabAction("Resume", () => postJson("/api/robot-lab/resume", {})));
    $("rl-reset").addEventListener("click", () => {
      if (!window.confirm("Reset the simulated world and cancel active tasks?")) return;
      robotLabAction("Reset", () => postJson("/api/robot-lab/reset", {}));
    });
    $("rl-apply-mode").addEventListener("click", () => {
      const mode = $("rl-mode").value;
      if (mode === "AUTO_SIMULATION" && !window.confirm("AUTO_SIMULATION runs validated picks without a second approval. Simulation only. Continue?")) return;
      robotLabAction("Mode change", () => postJson("/api/robot-lab/mode", { mode, confirm: true }));
    });
    $("rl-apply-joints").addEventListener("click", () => {
      const count = (state.robotLab?.status?.arm?.joint_names || []).length || 6;
      const joints = [];
      for (let index = 0; index < count; index += 1) {
        const value = Number($(`rl-joint-${index}`)?.value);
        if (!Number.isFinite(value)) { rlMessage("All joint targets must be numbers.", "error"); return; }
        joints.push(value);
      }
      robotLabAction("Joint command", () => postJson("/api/robot-lab/joints", { joints }));
    });
    $("rl-attach-tool").addEventListener("click", () => {
      const tool = $("rl-tool-select").value;
      robotLabAction(`Attach ${tool}`, () => postJson("/api/robot-lab/tool", { tool }));
    });
    $("rl-detach-tool").addEventListener("click", () => robotLabAction("Detach tool", () => postJson("/api/robot-lab/tool/detach", {})));
    $("rl-gripper-open").addEventListener("click", () => robotLabAction("Open gripper", () => postJson("/api/robot-lab/gripper", { action: "open" })));
    $("rl-gripper-close").addEventListener("click", () => robotLabAction("Close gripper", () => postJson("/api/robot-lab/gripper", { action: "close" })));
    document.querySelectorAll(".camera-view").forEach((button) => {
      button.addEventListener("click", () => {
        state.robotLabView = { view: button.dataset.view || "overview", zoom: 1, yaw: 0, pitch: 0 };
        updateRobotLabViewReadout();
        refreshRobotLabView();
      });
    });
    $("rl-overlay-toggle").addEventListener("change", () => renderRobotLabOverlay());
    $("rl-zoom").addEventListener("input", () => {
      state.robotLabView.zoom = Number($("rl-zoom").value) || 1;
      updateRobotLabViewReadout();
      scheduleRobotLabViewRefresh(80);
    });
    $("rl-orbit-reset").addEventListener("click", () => {
      const view = state.robotLabView.view || "overview";
      state.robotLabView = { view, zoom: 1, yaw: 0, pitch: 0 };
      updateRobotLabViewReadout();
      refreshRobotLabView();
    });
    const frameWrap = $("rl-frame-wrap");
    if (frameWrap) {
      frameWrap.addEventListener("pointerdown", (event) => {
        if (event.button !== 0 || !state.robotLabView) return;
        state.robotLabOrbit = {
          x: event.clientX, y: event.clientY,
          yaw: Number(state.robotLabView.yaw || 0),
          pitch: Number(state.robotLabView.pitch || 0),
        };
        if (typeof frameWrap.setPointerCapture === "function") {
          frameWrap.setPointerCapture(event.pointerId);
        }
        event.preventDefault();
      });
      frameWrap.addEventListener("pointermove", (event) => {
        const drag = state.robotLabOrbit;
        if (!drag) return;
        state.robotLabView.yaw = Math.max(-180, Math.min(180, drag.yaw + (event.clientX - drag.x) * 0.45));
        state.robotLabView.pitch = Math.max(-60, Math.min(60, drag.pitch + (event.clientY - drag.y) * 0.35));
        updateRobotLabViewReadout();
      });
      const endOrbit = () => {
        if (!state.robotLabOrbit) return;
        state.robotLabOrbit = null;
        scheduleRobotLabViewRefresh(0);
      };
      frameWrap.addEventListener("pointerup", endOrbit);
      frameWrap.addEventListener("pointercancel", endOrbit);
      frameWrap.addEventListener("wheel", (event) => {
        if (!state.robotLabView) return;
        event.preventDefault();
        const delta = event.deltaY < 0 ? 0.1 : -0.1;
        state.robotLabView.zoom = Math.max(0.6, Math.min(2.4, Number(state.robotLabView.zoom || 1) + delta));
        updateRobotLabViewReadout();
        scheduleRobotLabViewRefresh(80);
      }, { passive: false });
    }
    $("rl-pose-home").addEventListener("click", () => robotLabAction("Home pose", () => postJson("/api/robot-lab/pose", { pose: "home" })));
    $("rl-pose-ready").addEventListener("click", () => robotLabAction("Ready pose", () => postJson("/api/robot-lab/pose", { pose: "ready" })));
    const localForm = $("rl-local-form");
    if (localForm) {
      localForm.addEventListener("submit", (event) => {
        event.preventDefault();
        runLocalCommand();
      });
    }
    const clearCacheBtn = $("rl-local-clear-cache");
    if (clearCacheBtn) {
      clearCacheBtn.addEventListener("click", async () => {
        try {
          await postJson("/api/robot-lab/local/cache/clear", {});
          localMessage("Perception frame cache cleared.", "ok");
          await loadRobotLab();
        } catch (error) {
          localMessage(`Cache clear failed: ${error.message}`, "error");
        }
      });
    }
  };

  // -------------------------------------------------------------- run/mock
  const setControlMessage = (text, kind = "", prefix = "") => {
    const targets = prefix ? [`${prefix}control-message`] : ["control-message", "runs-control-message"];
    for (const id of targets) {
      const element = $(id);
      if (!element) continue;
      element.textContent = text;
      element.className = `control-message${kind ? ` ${kind}` : ""}`;
    }
  };

  const runPayload = (prefix = "") => ({
    source: $(`${prefix}run-source`).value,
    fps: Number($(`${prefix}run-fps`).value),
    deadline_ms: Number($(`${prefix}run-deadline`).value),
    duration: Number($(`${prefix}run-duration`).value),
    camera: Number($(`${prefix}run-camera`).value),
    endpoints: $(`${prefix}run-endpoints`).value
      .split(/[\n,]+/).map((value) => value.trim()).filter(Boolean),
  });

  const bindRunControls = (prefix = "") => {
    const form = $(`${prefix}run-form`);
    if (form) {
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        setControlMessage("Starting run…", "", prefix);
        try {
          const result = await postJson("/api/run/start", runPayload(prefix));
          setControlMessage(`Run ${result.run_id || ""} is ${result.status}.`, "ok", prefix);
          if (currentRoute() === "runs") await loadRuns();
          else await loadHome();
        } catch (error) {
          setControlMessage(`Start rejected: ${error.message}`, "error", prefix);
        }
      });
    }
    const stopBtn = $(`${prefix}run-stop`);
    if (stopBtn) {
      stopBtn.addEventListener("click", async () => {
        if (!window.confirm("Stop the active run? In-flight work may be abandoned.")) return;
        try {
          const result = await postJson("/api/run/stop", {});
          setControlMessage(`Run is now ${result.status}.`, "ok", prefix);
          if (currentRoute() === "runs") await loadRuns();
          else await loadHome();
        } catch (error) {
          setControlMessage(`Stop rejected: ${error.message}`, "error", prefix);
        }
      });
    }
  };

  const bindControls = () => {
    bindRunControls("");
    bindRunControls("runs-");

    document.querySelectorAll("[data-tree-mode]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const mode = btn.dataset.treeMode;
        if (mode === "live") {
          if (!(await showConfirm("Switch decision tree to LIVE? It will start acting on predictions."))) return;
        }
        try {
          const res = await postJson("/api/tree/mode", { mode, confirm: mode === "live" });
          toast(`Tree mode: ${res.mode}`, "ok");
          await loadTree();
        } catch (e) { toast(`Mode change failed: ${e.message}`, "error"); }
      });
    });
    const retrainBtn = $("tree-retrain");
    if (retrainBtn) {
      retrainBtn.addEventListener("click", async () => {
        const msg = $("tree-retrain-msg");
        if (msg) { msg.textContent = "Retraining…"; msg.className = "control-message"; }
        try {
          const res = await postJson("/api/tree/retrain", {});
          const text = `Retrained: accuracy ${res.accuracy ?? "n/a"}`;
          if (msg) { msg.textContent = text; msg.className = "control-message ok"; }
          toast(text, "ok");
          await loadTree();
        } catch (e) {
          const text = `Retrain failed: ${e.message}`;
          if (msg) { msg.textContent = text; msg.className = "control-message error"; }
          toast(text, "error");
        }
      });
    }

    const mock = async (action) => {
      const provider = $("mock-provider").value;
      if (!provider) {
        setControlMessage("No mock provider selected.", "error");
        return;
      }
      if (!window.confirm(`Apply ${action} to ${provider}? This control is for local mocks only.`)) return;
      try {
        await postJson(`/api/mock/${encodeURIComponent(provider)}/${action}`, { confirm: true, ms: 1500 });
        setControlMessage(`Mock ${provider}: ${action} applied.`, "ok");
        await loadHome();
      } catch (error) {
        setControlMessage(`Mock control refused: ${error.message}`, "error");
      }
    };
    $("mock-fail").addEventListener("click", () => mock("fail"));
    $("mock-slow").addEventListener("click", () => mock("slow"));
    $("mock-reset").addEventListener("click", () => mock("reset"));

    $("actuator-stop").addEventListener("click", async () => {
      if (!window.confirm("Send a software stop? This is NOT an emergency stop and does not cut servo power. Continue?")) return;
      try {
        const result = await api("/api/stop", { method: "POST" });
        setControlMessage(
          `${result.message || "Software stop requested."} (not an emergency stop: ${result.not_an_emergency_stop ? "yes" : "see response"})`,
          result.ok ? "ok" : "error",
        );
        await loadHome();
      } catch (error) {
        setControlMessage(`Software stop failed: ${error.message}`, "error");
      }
    });

    $("provider-add").addEventListener("click", () => openProviderDialog());
    $("provider-next").addEventListener("click", () => {
      const step = document.querySelector("#provider-dialog .wizard-step[data-step='1']");
      for (const input of step.querySelectorAll("input, select")) {
        if (!input.checkValidity()) {
          input.reportValidity();
          return;
        }
      }
      showProviderStep(2);
    });
    $("provider-back").addEventListener("click", () => showProviderStep(1));
    $("provider-cancel").addEventListener("click", () => $("provider-dialog").close());
    $("provider-form").addEventListener("submit", saveProvider);
    $("provider-test").addEventListener("click", async () => {
      const providerId = state.editingProviderId || $("provider-id").value.trim();
      if (!providerId) {
        setDialogMessage("Enter a provider ID first.", "error");
        return;
      }
      setDialogMessage("Testing…");
      try {
        const result = await postJson(`/api/providers/${encodeURIComponent(providerId)}/test`, {});
        setDialogMessage(
          `${result.ok ? "Connection ok" : "Connection failed"}${result.detail ? ` · ${result.detail}` : ""}`,
          result.ok ? "ok" : "error",
        );
      } catch (error) {
        setDialogMessage(`Test failed: ${error.message}`, "error");
      }
    });
    $("provider-refresh").addEventListener("click", async () => {
      const providerId = state.editingProviderId || $("provider-id").value.trim();
      if (!providerId) {
        setDialogMessage("Enter a provider ID first.", "error");
        return;
      }
      setDialogMessage("Refreshing credentials…");
      try {
        const result = await postJson(`/api/providers/${encodeURIComponent(providerId)}/refresh`, {});
        setDialogMessage(
          `Credentials ${result.ok ? "refreshed" : "not refreshed"}.`,
          result.ok ? "ok" : "error",
        );
      } catch (error) {
        setDialogMessage(`Refresh failed: ${error.message}`, "error");
      }
    });

    $("rollback-form").addEventListener("submit", submitRollback);
    $("rollback-cancel").addEventListener("click", () => $("rollback-dialog").close());

    $("decision-filters").addEventListener("submit", (event) => {
      event.preventDefault();
      loadDecisions().catch((error) => setConnection(`filters failed: ${error.message}`, true));
    });
    $("filter-clear").addEventListener("click", () => {
      $("decision-filters").reset();
      loadDecisions().catch((error) => setConnection(`filters failed: ${error.message}`, true));
    });
    $("drawer-close").addEventListener("click", () => $("decision-drawer").close());
    for (const button of document.querySelectorAll("[data-label]")) {
      button.addEventListener("click", () => labelSelected(button.dataset.label));
    }

    document.addEventListener("keydown", (event) => {
      if (!$("decision-drawer").open) return;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(event.target.tagName)) return;
      const outcome = { "1": "success", "2": "fail", "3": "unknown" }[event.key];
      if (outcome) {
        event.preventDefault();
        labelSelected(outcome);
      }
    });

    $("auth-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      state.token = $("auth-token").value.trim();
      if (!state.token) return;
      sessionStorage.setItem(TOKEN_KEY, state.token);
      $("auth-token").value = "";
      state.authPromptOpen = false;
      $("auth-dialog").close();
      $("auth-button").hidden = false;
      await startConsole();
    });
    $("auth-cancel").addEventListener("click", () => {
      $("auth-token").value = "";
      $("auth-dialog").close();
    });
    $("auth-dialog").addEventListener("close", () => {
      state.authPromptOpen = false;
      $("auth-token").value = "";
    });
    $("auth-button").addEventListener("click", showAuth);
    $("theme-toggle").addEventListener("click", () => {
      document.documentElement.classList.toggle("light");
      try { localStorage.setItem("eg-theme", document.documentElement.classList.contains("light") ? "light" : "dark"); } catch (e) {}
      if (state.lastLatency) drawChart(state.lastLatency);
    });
    try { if (localStorage.getItem("eg-theme") === "light") document.documentElement.classList.add("light"); } catch (e) {}

    window.addEventListener("hashchange", showRoute);
    window.addEventListener("resize", () => {
      if (state.lastLatency) drawChart(state.lastLatency);
    });
  };

  // ------------------------------------------------------------- fleet view
  const fleetBytes = (value) => {
    const number = Number(value);
    if (!Number.isFinite(number) || number <= 0) return "—";
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let amount = number;
    let index = 0;
    while (amount >= 1024 && index < units.length - 1) { amount /= 1024; index += 1; }
    return `${amount.toFixed(index ? 1 : 0)} ${units[index]}`;
  };

  const fleetMessage = (text, kind = "") => {
    const element = $("fleet-message");
    if (!element) return;
    element.textContent = text;
    element.className = `control-message${kind ? ` ${kind}` : ""}`;
  };

  const fleetMachine = () => (state.fleet?.machines || []).find((m) => m.id === state.fleetMachineId) || null;

  const FLEET_HELP = {
    aws: "AWS: default user ec2-user (Amazon Linux) or ubuntu (Ubuntu AMI). The key is the .pem/.rsa key pair you downloaded. Restrict ports 22 and 8001 in the security group to YOUR_IP/32. GPU instances (g5/p3) need a Service Quotas increase.",
    azure: "Azure: default user azureuser. The public key is in ~/.ssh on the VM; keep the private key local. Restrict 22 and 8001 in the NSG to YOUR_IP/32. GPU sizes (NCasT4_v3, NVadsA10_v5) need a regional vCPU quota.",
    gcp: "GCP: the default user is the Google account that created the VM, or a user you add via metadata SSH keys. Restrict 22 and 8001 with a VPC firewall rule for YOUR_IP/32. GPU quota (L4/A100) is requested per region in IAM quotas.",
    local: "Local: no SSH and no host key. The same allowlisted runbook runs against Docker on this workstation.",
    other: "Other host: add the console's public key to the deploy user, restrict 22 and 8001 to your address, and confirm the host-key fingerprint before connecting.",
  };

  const fleetJob = () => {
    const jobs = state.fleet?.jobs || [];
    return jobs.find((job) => job.job_id === state.fleetJobId) || jobs[0] || null;
  };

  const fillFleetForm = (machine) => {
    if (!machine) return;
    state.fleetEditing = machine.id;
    $("fleet-name").value = machine.name || "";
    $("fleet-host").value = machine.host || "";
    $("fleet-port").value = machine.port || 22;
    $("fleet-user").value = machine.user || "edgegrip";
    $("fleet-key").value = machine.key_path || "";
    $("fleet-tag").value = machine.tag || "other";
    $("fleet-region").value = machine.region || "";
    $("fleet-notes").value = machine.notes || "";
    $("fleet-add").textContent = "Save changes";
    $("fleet-cancel-edit").hidden = false;
  };

  const resetFleetForm = () => {
    state.fleetEditing = "";
    $("fleet-machine-form").reset();
    $("fleet-port").value = 22;
    $("fleet-user").value = "edgegrip";
    $("fleet-tag").value = "other";
    $("fleet-add").textContent = "Add machine";
    $("fleet-cancel-edit").hidden = true;
  };

  const renderFleet = () => {
    const data = state.fleet;
    if (!data) return;
    const readOnly = Boolean(state.session?.read_only);
    const machines = data.machines || [];
    const table = $("fleet-machines");
    table.replaceChildren();
    $("fleet-machines-empty").hidden = machines.length > 0;
    for (const machine of machines) {
      const tr = document.createElement("tr");
      addText(tr, "td", machine.name);
      addText(tr, "td", machine.tag);
      addText(tr, "td", `${machine.host}:${machine.port}`);
      const stateCell = document.createElement("td");
      const status = machine.monitor.available
        ? (machine.monitor.stale ? "stale" : "online")
        : (machine.monitor.sampled_at ? "unreachable" : "never sampled");
      addText(stateCell, "span", status,
        `fleet-state-${status === "online" ? "ok" : status === "stale" ? "stale" : "down"}`);
      tr.appendChild(stateCell);
      const actions = document.createElement("td");
      const select = document.createElement("button");
      select.className = "button ghost row-action";
      select.type = "button";
      select.textContent = "Select";
      select.addEventListener("click", () => {
        state.fleetMachineId = machine.id;
        state.fleetJobId = "";
        state.fleetFingerprint = "";
        renderFleet();
      });
      const edit = document.createElement("button");
      edit.className = "button ghost row-action";
      edit.type = "button";
      edit.textContent = "Edit";
      edit.disabled = readOnly;
      edit.addEventListener("click", () => fillFleetForm(machine));
      const remove = document.createElement("button");
      remove.className = "button danger row-action";
      remove.type = "button";
      remove.textContent = "Remove";
      remove.disabled = readOnly || machine.local;
      remove.addEventListener("click", () => fleetRemove(machine));
      actions.append(select, document.createTextNode(" "), edit, document.createTextNode(" "), remove);
      tr.appendChild(actions);
      if (machine.id === state.fleetMachineId) tr.classList.add("selected-row");
      table.appendChild(tr);
    }

    const selected = fleetMachine();
    $("fleet-selected").textContent = selected
      ? `${selected.name} · ${selected.user}@${selected.host}:${selected.port}`
      : "select a machine";
    $("fleet-fingerprint").textContent = state.fleetFingerprint
      ? `Fingerprint ${state.fleetFingerprint} — confirm to save it.`
      : (selected?.key_path ? `key path: ${selected.key_path}` : "uses ssh-agent (no key path set)");
    $("fleet-trust").hidden = !state.fleetFingerprint;
    const monitor = selected?.monitor || {};
    $("fleet-last-seen").textContent = monitor.sampled_at
      ? `sampled ${formatTime(new Date(monitor.sampled_at * 1000).toISOString())}`
      : "not sampled";
    $("fleet-cpu").textContent = monitor.cpu_percent == null ? "—" : `${monitor.cpu_percent}%`;
    $("fleet-memory").textContent = monitor.memory?.available
      ? `${monitor.memory.percent}% · ${fleetBytes(monitor.memory.used_bytes)} / ${fleetBytes(monitor.memory.total_bytes)}`
      : (monitor.memory?.reason || "—");
    $("fleet-disk").textContent = monitor.disk?.available
      ? `${monitor.disk.percent}% of ${fleetBytes(monitor.disk.total_bytes)}`
      : (monitor.disk?.reason || "—");
    $("fleet-gpu-remote").textContent = monitor.gpu?.available
      ? monitor.gpu.gpus.map((gpu) => `${gpu.name} ${gpu.utilization_percent}%`).join(" · ")
      : (monitor.gpu?.reason || "—");
    $("fleet-uptime").textContent = monitor.uptime_hours == null ? "—" : `${monitor.uptime_hours} h`;
    $("fleet-containers").textContent = (monitor.containers || []).length
      ? `${monitor.containers.length} running` : (monitor.docker_error || "none");

    const localGpu = data.local_gpu || {};
    $("fleet-local-gpu").textContent = localGpu.available
      ? localGpu.gpus.map((gpu) => `${gpu.name}: ${gpu.memory_used_mb}/${gpu.memory_total_mb} MiB, ${gpu.utilization_percent}%`).join(" · ")
      : (localGpu.reason || "no NVIDIA GPU detected");

    const alerts = $("fleet-alerts");
    alerts.replaceChildren();
    const rows = selected ? selected.alerts : data.alerts;
    if (!rows.length) addText(alerts, "li", "no active alerts", "muted");
    for (const alert of rows) addText(alerts, "li", `${alert.code}: ${alert.message}`, alert.severity);

    const hours = selected?.monitor?.uptime_hours;
    $("fleet-banner").textContent = hours != null
      ? `${selected.name}: running for ${hours} hours — ${data.price_note}`
      : `${data.cost_reminder || "uptime not sampled yet"} — ${data.price_note}`;
    const tag = selected?.tag || $("fleet-tag").value;
    $("fleet-help").textContent = FLEET_HELP[tag] || FLEET_HELP.other;

    const job = fleetJob();
    $("fleet-job-state").textContent = job
      ? `${job.job_id} · ${job.status}${job.verified ? " · verified" : ""}` : "no job";
    const steps = $("fleet-steps");
    steps.replaceChildren();
    for (const step of job?.steps || []) {
      const box = document.createElement("div");
      box.className = `step ${step.status}`;
      addText(box, "strong", `${step.title || step.id}`);
      addText(box, "span", `${step.id} · ${step.status}${step.duration_ms ? ` · ${step.duration_ms} ms` : ""}`);
      if (step.detail) addText(box, "span", step.detail);
      steps.appendChild(box);
    }
    const jobs = $("fleet-jobs");
    jobs.replaceChildren();
    for (const row of data.jobs || []) {
      const tr = document.createElement("tr");
      addText(tr, "td", row.job_id);
      addText(tr, "td", row.machine_id);
      addText(tr, "td", row.kind);
      addText(tr, "td", row.status);
      addText(tr, "td", row.verified ? "yes" : "no");
      addText(tr, "td", formatTime(new Date(row.updated_at * 1000).toISOString()));
      const cell = document.createElement("td");
      if (row.status === "running") {
        const cancel = document.createElement("button");
        cancel.className = "button danger row-action";
        cancel.type = "button";
        cancel.textContent = "Cancel";
        cancel.disabled = readOnly;
        cancel.addEventListener("click", () => fleetCancel(row.job_id));
        cell.appendChild(cancel);
      }
      tr.appendChild(cell);
      tr.addEventListener("click", () => { state.fleetJobId = row.job_id; renderFleet(); });
      jobs.appendChild(tr);
    }

    for (const button of [$("fleet-add"), $("fleet-deploy"), $("fleet-rollback"),
                          $("fleet-stop"), $("fleet-scan"), $("fleet-test"), $("fleet-trust")]) {
      if (button) button.disabled = readOnly;
    }
  };

  const loadFleet = async () => {
    wireFleet();
    try {
      state.fleet = await api("/api/fleet/status");
      const machine = fleetMachine();
      if (!machine && state.fleet.machines?.length) {
        state.fleetMachineId = state.fleet.machines[0].id;
      }
      renderFleet();
      const running = (state.fleet.jobs || []).some((job) => job.status === "running");
      clearTimeout(state.fleetPoll);
      if (running) state.fleetPoll = setTimeout(loadFleet, 1500);
    } catch (error) {
      fleetMessage(`Fleet unavailable: ${error.message}`, "error");
    }
  };

  const fleetRemove = async (machine) => {
    if (!window.confirm(`Remove ${machine.name}? The SSH known-hosts key stays on disk.`)) return;
    try {
      await api(`/api/fleet/machines/${encodeURIComponent(machine.id)}?confirm=true`, { method: "DELETE" });
      if (state.fleetMachineId === machine.id) state.fleetMachineId = "";
      fleetMessage(`${machine.name} removed.`, "ok");
      await loadFleet();
    } catch (error) {
      fleetMessage(`Remove failed: ${error.message}`, "error");
    }
  };

  const fleetScan = async () => {
    const machine = fleetMachine();
    if (!machine) { fleetMessage("Select a machine first.", "error"); return; }
    try {
      const scan = await postJson(`/api/fleet/machines/${encodeURIComponent(machine.id)}/scan`, {});
      const first = (scan.keys || [])[0];
      state.fleetFingerprint = first?.fingerprint || "";
      fleetMessage(first
        ? `Host key ${first.key_type}: ${first.fingerprint}${first.known ? " (already trusted)" : " — confirm it before connecting"}`
        : "The local machine has no SSH host key.", first ? "ok" : "");
      renderFleet();
    } catch (error) {
      fleetMessage(`Scan failed: ${error.message}`, "error");
    }
  };

  const fleetTest = async (trust = false) => {
    const machine = fleetMachine();
    if (!machine) { fleetMessage("Select a machine first.", "error"); return; }
    try {
      const body = trust && state.fleetFingerprint
        ? { fingerprint: state.fleetFingerprint, trust: true } : {};
      const result = await postJson(`/api/fleet/machines/${encodeURIComponent(machine.id)}/test`, body);
      state.fleetFingerprint = "";
      fleetMessage(result.local ? "Local runbook is reachable." : "SSH connection verified.", "ok");
      await loadFleet();
    } catch (error) {
      fleetMessage(`Connection test: ${error.message}`, "error");
    }
  };

  const fleetDeploy = async () => {
    const machine = fleetMachine();
    if (!machine) { fleetMessage("Select a machine first.", "error"); return; }
    const image = $("fleet-image").value.trim();
    if (!image) { fleetMessage("A digest-pinned image is required.", "error"); return; }
    if (!window.confirm(`Deploy ${image} to ${machine.name}? This only changes the remote simulation container.`)) return;
    try {
      const data = await postJson(`/api/fleet/machines/${encodeURIComponent(machine.id)}/deploy`, {
        image,
        container: $("fleet-container").value.trim(),
        port: Number($("fleet-deploy-port").value),
        gpu: $("fleet-gpu").checked,
        model_id: $("fleet-model").value.trim(),
        confirm: true,
      });
      state.fleetJobId = data.job.job_id;
      fleetMessage(`Deploy started: ${data.job.job_id}`, "ok");
      await loadFleet();
    } catch (error) {
      fleetMessage(`Deploy failed: ${error.message}`, "error");
    }
  };

  const fleetRollback = async () => {
    const machine = fleetMachine();
    if (!machine) { fleetMessage("Select a machine first.", "error"); return; }
    if (!window.confirm(`Restore the previous container on ${machine.name}?`)) return;
    try {
      const data = await postJson(`/api/fleet/machines/${encodeURIComponent(machine.id)}/rollback`, { confirm: true });
      state.fleetJobId = data.job.job_id;
      fleetMessage(`Rollback started: ${data.job.job_id}`, "ok");
      await loadFleet();
    } catch (error) {
      fleetMessage(`Rollback failed: ${error.message}`, "error");
    }
  };

  const fleetStop = async () => {
    const machine = fleetMachine();
    if (!machine) { fleetMessage("Select a machine first.", "error"); return; }
    if (!window.confirm(`Stop the inference container on ${machine.name}?`)) return;
    try {
      await postJson(`/api/fleet/machines/${encodeURIComponent(machine.id)}/stop`, { confirm: true });
      fleetMessage("Container stopped.", "ok");
      await loadFleet();
    } catch (error) {
      fleetMessage(`Stop failed: ${error.message}`, "error");
    }
  };

  const fleetPrepare = async () => {
    const machine = fleetMachine();
    if (!machine) { fleetMessage("Select a machine first.", "error"); return; }
    try {
      const data = await postJson(`/api/fleet/machines/${encodeURIComponent(machine.id)}/prepare-vm`, {});
      const script = $("fleet-script");
      script.textContent = data.script;
      script.hidden = false;
      fleetMessage("Reviewed script shown below; the dashboard does not run root installs.", "ok");
    } catch (error) {
      fleetMessage(`Prepare VM failed: ${error.message}`, "error");
    }
  };

  const fleetCancel = async (jobId) => {
    try {
      await postJson(`/api/fleet/jobs/${encodeURIComponent(jobId)}/cancel`, {});
      fleetMessage(`Cancellation requested for ${jobId}.`, "ok");
      await loadFleet();
    } catch (error) {
      fleetMessage(`Cancel failed: ${error.message}`, "error");
    }
  };

  const wireFleet = () => {
    if (state.fleetWired) return;
    state.fleetWired = true;
    $("fleet-refresh").addEventListener("click", () => {
      const machine = fleetMachine();
      if (machine) postJson(`/api/fleet/machines/${encodeURIComponent(machine.id)}/monitor`, {})
        .then(() => loadFleet()).catch((error) => fleetMessage(`Refresh failed: ${error.message}`, "error"));
      else loadFleet();
    });
    $("fleet-machine-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      if (state.session?.read_only) { fleetMessage("Read-only console: writes are disabled.", "error"); return; }
      const body = {
        name: $("fleet-name").value.trim(),
        host: $("fleet-host").value.trim(),
        port: Number($("fleet-port").value),
        user: $("fleet-user").value.trim(),
        key_path: $("fleet-key").value.trim(),
        tag: $("fleet-tag").value,
        region: $("fleet-region").value.trim(),
        notes: $("fleet-notes").value.trim(),
      };
      try {
        const path = state.fleetEditing
          ? `/api/fleet/machines/${encodeURIComponent(state.fleetEditing)}` : "/api/fleet/machines";
        const method = state.fleetEditing ? "PUT" : "POST";
        const data = await api(path, { method, body });
        state.fleetMachineId = data.id || state.fleetMachineId;
        resetFleetForm();
        fleetMessage("Machine saved.", "ok");
        await loadFleet();
      } catch (error) {
        fleetMessage(`Save failed: ${error.message}`, "error");
      }
    });
    $("fleet-cancel-edit").addEventListener("click", resetFleetForm);
    $("fleet-tag").addEventListener("change", () => {
      const tag = $("fleet-tag").value;
      $("fleet-help").textContent = FLEET_HELP[tag] || FLEET_HELP.other;
    });
    $("fleet-scan").addEventListener("click", fleetScan);
    $("fleet-test").addEventListener("click", () => fleetTest(false));
    $("fleet-trust").addEventListener("click", () => fleetTest(true));
    $("fleet-deploy").addEventListener("click", fleetDeploy);
    $("fleet-rollback").addEventListener("click", fleetRollback);
    $("fleet-stop").addEventListener("click", fleetStop);
    $("fleet-prepare").addEventListener("click", fleetPrepare);
  };

  // ------------------------------------------------------ vision intelligence
  const visionMessage = (text, kind = "") => {
    const element = $("vision-message");
    if (!element) return;
    element.textContent = text;
    element.className = `control-message${kind ? ` ${kind}` : ""}`;
  };

  const visionEnabled = () => Boolean(state.visionStatus?.enabled);

  const syncVisionButtons = () => {
    const disabled = Boolean(state.session?.read_only) || state.visionBusy;
    if ($("vision-analyze")) {
      $("vision-analyze").disabled = disabled || !state.visionFile || !visionEnabled();
    }
    if ($("vision-capture")) $("vision-capture").disabled = state.visionBusy || state.visionCameraBusy;
    if ($("vision-browser")) $("vision-browser").disabled = state.visionBusy || state.visionCameraBusy;
    if ($("vision-shot")) $("vision-shot").disabled = state.visionBusy || state.visionCameraBusy;
    if ($("vision-clear")) $("vision-clear").disabled = state.visionBusy;
  };

  const renderVisionStatus = () => {
    const status = state.visionStatus;
    if (!status) return;
    const badge = $("vision-model-badge");
    badge.textContent = `model: ${status.model || "mirage"} · ${status.loaded ? "loaded" : "lazy"}`;
    badge.className = `badge${status.error ? " warn" : ""}`;
    if (status.error) {
      $("vision-status").textContent = status.error;
      $("vision-status").className = "control-message error";
    } else if (!status.enabled) {
      $("vision-status").textContent = "Mirage is disabled. Set MIRAGE_ENABLED=true and restart the console.";
      $("vision-status").className = "control-message";
    } else {
      $("vision-status").textContent =
        `Local ${status.model} on ${status.device}. The model loads on first analysis and is reused. ` +
        `Confidence threshold ${Number(status.confidence_threshold).toFixed(2)}. No cloud key is used.`;
      $("vision-status").className = "muted";
    }
    $("vision-model-info").textContent = status.loaded
      ? `model: ${status.model} · loaded${status.load_time_ms ? ` in ${formatNumber(status.load_time_ms, 0)} ms` : ""}`
      : `model: ${status.model} · not loaded`;
    syncVisionButtons();
  };

  const loadVision = async () => {
    wireVision();
    try {
      state.visionStatus = await api("/api/vision/status");
      renderVisionStatus();
      if (state.visionResult) renderVisionResult();
    } catch (error) {
      if (error.message !== "API token required") {
        visionMessage(`Vision service unavailable: ${error.message}`, "error");
      }
    }
  };

  const setVisionFile = (file) => {
    if (!file) return;
    if (!String(file.type || "").startsWith("image/")) {
      visionMessage("Choose a JPEG, PNG, WebP or BMP image.", "error");
      return;
    }
    if (state.visionCameraOn) stopVisionCamera(true);
    state.visionFile = file;
    if (state.visionPreviewUrl) URL.revokeObjectURL(state.visionPreviewUrl);
    state.visionPreviewUrl = URL.createObjectURL(file);
    const preview = $("vision-preview");
    preview.src = state.visionPreviewUrl;
    preview.hidden = false;
    $("vision-empty").hidden = true;
    $("vision-file-name").textContent = `${file.name || "image"} · ${(file.size / 1024).toFixed(0)} KB`;
    state.visionResult = null;
    state.visionSelected = null;
    renderVisionOverlay();
    $("vision-summary").textContent = "No analysis yet.";
    $("vision-scene").textContent = "";
    $("vision-objects").replaceChildren();
    $("vision-objects-empty").hidden = true;
    $("vision-text").replaceChildren();
    $("vision-text-empty").hidden = false;
    $("vision-relationships").replaceChildren();
    $("vision-relationships-empty").hidden = false;
    $("vision-object-detail").hidden = true;
    $("vision-inference").textContent = "inference: not run";
    $("vision-warnings").replaceChildren();
    $("vision-mask-count").textContent = "no masks";
    visionMessage("Image ready. Click Analyze image.", "ok");
    syncVisionButtons();
  };

  const clearVision = () => {
    stopVisionCamera(true);
    state.visionFile = null;
    state.visionResult = null;
    state.visionSelected = null;
    if (state.visionPreviewUrl) URL.revokeObjectURL(state.visionPreviewUrl);
    state.visionPreviewUrl = null;
    $("vision-preview").removeAttribute("src");
    $("vision-preview").hidden = true;
    $("vision-overlay").replaceChildren();
    $("vision-empty").hidden = false;
    $("vision-file-name").textContent = "no image selected";
    $("vision-file").value = "";
    $("vision-summary").textContent = "No analysis yet.";
    $("vision-scene").textContent = "";
    $("vision-objects").replaceChildren();
    $("vision-objects-empty").hidden = true;
    $("vision-text").replaceChildren();
    $("vision-text-empty").hidden = false;
    $("vision-relationships").replaceChildren();
    $("vision-relationships-empty").hidden = false;
    $("vision-object-detail").hidden = true;
    $("vision-inference").textContent = "inference: not run";
    $("vision-warnings").replaceChildren();
    $("vision-mask-count").textContent = "no masks";
    visionMessage("");
    syncVisionButtons();
  };

  const captureVisionFrame = async () => {
    if (state.visionFrameLoading) return;
    state.visionFrameLoading = true;
    visionMessage("Capturing the current camera frame…");
    try {
      const response = await fetch(`/stream/frame?t=${Date.now()}`, {
        headers: authHeaders(),
        cache: "no-store",
      });
      if (response.status === 401) { showAuth(); return; }
      if (!response.ok) throw new Error(await errorText(response));
      const blob = await response.blob();
      setVisionFile(new File([blob], `camera-${Date.now()}.jpg`, { type: blob.type || "image/jpeg" }));
    } catch (error) {
      visionMessage(`Camera frame unavailable: ${error.message}`, "error");
    } finally {
      state.visionFrameLoading = false;
    }
  };

  const analyzeVision = async () => {
    if (state.visionBusy || !state.visionFile) return;
    state.visionBusy = true;
    syncVisionButtons();
    $("vision-analyze").textContent = "Analyzing…";
    visionMessage("Running the local Mirage model…");
    try {
      const headers = authHeaders({
        "Content-Type": state.visionFile.type || "application/octet-stream",
        "X-Image-Name": state.visionFile.name || "image",
      });
      if (state.csrf) headers["X-CSRF-Token"] = state.csrf;
      const response = await fetch("/api/vision/analyze", {
        method: "POST",
        headers,
        body: state.visionFile,
        cache: "no-store",
      });
      if (response.status === 401) { showAuth(); return; }
      if (!response.ok) throw new Error(await errorText(response));
      state.visionResult = await response.json();
      state.visionSelected = null;
      renderVisionResult();
      visionMessage(`Analysis complete in ${formatNumber(state.visionResult.inference_ms, 0)} ms.`, "ok");
      state.visionStatus = await api("/api/vision/status");
      renderVisionStatus();
    } catch (error) {
      visionMessage(`Analysis failed: ${error.message}`, "error");
      try {
        state.visionStatus = await api("/api/vision/status");
        renderVisionStatus();
      } catch (_) {
        // The upload error above is the useful message.
      }
    } finally {
      state.visionBusy = false;
      $("vision-analyze").textContent = "Analyze image";
      syncVisionButtons();
    }
  };

  const visionAttributes = (attributes) => {
    const entries = Object.entries(attributes || {});
    if (!entries.length) return "—";
    return entries.map(([key, value]) => `${key}: ${value}`).join(" · ");
  };

  const renderVisionOverlay = () => {
    const svg = $("vision-overlay");
    if (!svg) return;
    svg.replaceChildren();
    const result = state.visionResult;
    if (!result?.image) return;
    const width = result.image.width || 1;
    const height = result.image.height || 1;
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    const ns = "http://www.w3.org/2000/svg";
    const showMasks = $("vision-show-masks").checked;

    if (showMasks) {
      for (const mask of result.segmentation || []) {
        for (const polygon of mask.polygons || []) {
          if (!Array.isArray(polygon) || polygon.length < 3) continue;
          const shape = document.createElementNS(ns, "polygon");
          shape.setAttribute("points", polygon.map((point) => `${point[0]},${point[1]}`).join(" "));
          shape.setAttribute(
            "class",
            `vision-mask${mask.object_id === state.visionSelected ? " selected" : ""}`,
          );
          svg.appendChild(shape);
        }
      }
    }

    for (const obj of result.objects || []) {
      const box = obj.bbox;
      if (!box) continue;
      const rect = document.createElementNS(ns, "rect");
      rect.setAttribute("x", box.x1);
      rect.setAttribute("y", box.y1);
      rect.setAttribute("width", Math.max(1, box.x2 - box.x1));
      rect.setAttribute("height", Math.max(1, box.y2 - box.y1));
      rect.setAttribute(
        "class",
        `vision-box${obj.id === state.visionSelected ? " selected" : ""}`,
      );
      svg.appendChild(rect);
      const label = document.createElementNS(ns, "text");
      label.setAttribute("x", box.x1 + 4);
      label.setAttribute("y", Math.max(14, box.y1 - 6));
      label.setAttribute("class", "vision-label");
      label.textContent = obj.confidence === null || obj.confidence === undefined
        ? obj.label
        : `${obj.label} ${Number(obj.confidence).toFixed(2)}`;
      svg.appendChild(label);
    }
  };

  const renderVisionResult = () => {
    const result = state.visionResult;
    if (!result) return;
    $("vision-empty").hidden = true;
    $("vision-summary").textContent = result.scene_summary || "The model returned no scene description.";
    const scene = Object.entries(result.scene || {});
    $("vision-scene").textContent = scene.length
      ? scene.map(([key, value]) => `${key}: ${value}`).join(" · ")
      : "";

    const warnings = $("vision-warnings");
    warnings.replaceChildren();
    for (const warning of result.warnings || []) {
      const item = document.createElement("li");
      item.textContent = warning;
      warnings.appendChild(item);
    }

    const rows = $("vision-objects");
    rows.replaceChildren();
    const objects = result.objects || [];
    $("vision-objects-empty").hidden = objects.length > 0;
    for (const obj of objects) {
      const tr = document.createElement("tr");
      addText(tr, "td", `${obj.label}${obj.id === state.visionSelected ? " ◂" : ""}`);
      addText(tr, "td", obj.confidence === null || obj.confidence === undefined
        ? "n/a" : Number(obj.confidence).toFixed(3));
      addText(tr, "td", obj.position || "—");
      addText(tr, "td", visionAttributes(obj.attributes));
      tr.tabIndex = 0;
      tr.style.cursor = "pointer";
      tr.addEventListener("click", () => {
        state.visionSelected = obj.id;
        renderVisionResult();
      });
      tr.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          state.visionSelected = obj.id;
          renderVisionResult();
        }
      });
      if (obj.id === state.visionSelected) tr.classList.add("selected-row");
      rows.appendChild(tr);
    }

    const detail = $("vision-object-detail");
    const selected = objects.find((obj) => obj.id === state.visionSelected);
    detail.replaceChildren();
    detail.hidden = !selected;
    if (selected) {
      addText(detail, "h4", `${selected.label} · ${selected.id}`, "lab-subhead");
      const facts = document.createElement("dl");
      facts.className = "lab-facts";
      const fact = (label, value) => {
        const row = document.createElement("div");
        addText(row, "dt", label);
        addText(row, "dd", String(value));
        facts.appendChild(row);
      };
      fact("Confidence", selected.confidence === null ? "not reported" : Number(selected.confidence).toFixed(3));
      fact("Bounding box (px)", selected.bbox
        ? `${selected.bbox.x1}, ${selected.bbox.y1} → ${selected.bbox.x2}, ${selected.bbox.y2}`
        : "not reported");
      fact("Normalized box", (selected.bbox_normalized || []).map((v) => Number(v).toFixed(3)).join(", ") || "not reported");
      fact("Position", selected.position || "not reported");
      for (const [key, value] of Object.entries(selected.attributes || {})) {
        fact(key, value);
      }
      detail.appendChild(facts);
    }

    const textRows = $("vision-text");
    textRows.replaceChildren();
    const texts = result.text || [];
    $("vision-text-empty").hidden = texts.length > 0;
    for (const row of texts) {
      const item = document.createElement("li");
      item.textContent = `${row.text} · ${row.confidence === null ? "score n/a" : Number(row.confidence).toFixed(2)}`;
      textRows.appendChild(item);
    }

    const relations = $("vision-relationships");
    relations.replaceChildren();
    const items = result.relationships || [];
    $("vision-relationships-empty").hidden = items.length > 0;
    for (const relation of items) {
      const item = document.createElement("li");
      item.textContent = relation.description;
      relations.appendChild(item);
    }

    const masks = result.segmentation || [];
    $("vision-mask-count").textContent = masks.length
      ? `${masks.length} mask(s) for ${masks.map((mask) => mask.label).join(", ")}`
      : "no masks";
    $("vision-inference").textContent =
      `inference: ${formatNumber(result.inference_ms, 0)} ms · backend ${result.backend} · ` +
      `${result.image.width}×${result.image.height} px · ` +
      `memory: ${result.process_memory_mb === null || result.process_memory_mb === undefined ? "not measured" : `${result.process_memory_mb} MB`}`;
    $("vision-model-info").textContent =
      `model: ${result.model_info?.name || result.model} · ${result.model_info?.device || "cpu"}`;
    renderVisionOverlay();
  };

  const visionCameraError = (error) => {
    if (error?.name === "NotAllowedError") {
      return "Camera permission was denied. Allow camera access for this page and try again.";
    }
    if (error?.name === "NotFoundError") {
      return "No camera was found on this machine.";
    }
    if (error?.name === "NotReadableError") {
      return "The camera is busy or could not be started. Close other apps using it and retry.";
    }
    return `Browser camera unavailable: ${error?.message || error}`;
  };

  const stopVisionCamera = (quiet = false) => {
    if (state.visionStream) {
      for (const track of state.visionStream.getTracks()) {
        try { track.stop(); } catch (_) { /* already stopped */ }
      }
    }
    state.visionStream = null;
    state.visionCameraOn = false;
    const video = $("vision-video");
    if (video) {
      video.srcObject = null;
      video.hidden = true;
    }
    const preview = $("vision-preview");
    if (preview) preview.hidden = !state.visionFile;
    const empty = $("vision-empty");
    if (empty) empty.hidden = Boolean(state.visionFile);
    const toggle = $("vision-browser");
    if (toggle) toggle.textContent = "Use browser camera";
    const shot = $("vision-shot");
    if (shot) shot.hidden = true;
    if (state.visionResult) renderVisionOverlay();
    if (!quiet) {
      visionMessage(state.visionFile
        ? "Browser camera stopped. Image preview restored."
        : "Browser camera stopped.");
    }
    syncVisionButtons();
  };

  const startVisionCamera = async () => {
    if (state.visionCameraBusy) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      visionMessage("This browser cannot open a camera. The server frame button still works.", "error");
      return;
    }
    if (window.isSecureContext === false) {
      visionMessage("The browser camera needs localhost or HTTPS. Use the server frame button over plain HTTP.", "error");
      return;
    }
    state.visionCameraBusy = true;
    syncVisionButtons();
    visionMessage("Requesting browser camera permission…");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" } },
        audio: false,
      });
      state.visionStream = stream;
      state.visionCameraOn = true;
      const video = $("vision-video");
      video.srcObject = stream;
      video.hidden = false;
      $("vision-preview").hidden = true;
      $("vision-overlay").replaceChildren();
      $("vision-empty").hidden = true;
      $("vision-browser").textContent = "Stop browser camera";
      $("vision-shot").hidden = false;
      video.play().catch(() => {});
      visionMessage("Browser camera is live. Frame the scene, then click Take photo.", "ok");
    } catch (error) {
      state.visionStream = null;
      state.visionCameraOn = false;
      visionMessage(visionCameraError(error), "error");
    } finally {
      state.visionCameraBusy = false;
      syncVisionButtons();
    }
  };

  const takeVisionPhoto = () => {
    const video = $("vision-video");
    if (!state.visionStream || !video || !video.videoWidth) {
      visionMessage("The camera has no frame yet. Wait a moment and try again.", "error");
      return;
    }
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0);
    canvas.toBlob((blob) => {
      if (!blob) {
        visionMessage("The camera frame could not be captured. Try again.", "error");
        return;
      }
      setVisionFile(new File(
        [blob],
        `browser-camera-${Date.now()}.jpg`,
        { type: "image/jpeg" },
      ));
      visionMessage("Photo captured. Click Analyze image.", "ok");
    }, "image/jpeg", 0.92);
  };

  const toggleVisionCamera = () => {
    if (state.visionCameraOn) stopVisionCamera();
    else startVisionCamera();
  };

  const wireVision = () => {
    if (state.visionWired) return;
    state.visionWired = true;
    $("vision-file").addEventListener("change", (event) => {
      setVisionFile(event.target.files?.[0]);
    });
    $("vision-capture").addEventListener("click", captureVisionFrame);
    $("vision-browser").addEventListener("click", toggleVisionCamera);
    $("vision-shot").addEventListener("click", takeVisionPhoto);
    $("vision-analyze").addEventListener("click", analyzeVision);
    $("vision-clear").addEventListener("click", clearVision);
    $("vision-show-masks").addEventListener("change", renderVisionOverlay);
    window.addEventListener("pagehide", () => stopVisionCamera(true));
  };

  // ---------------------------------------------------------------- startup
  const poll = async () => {
    if (currentRoute() !== "home" || state.loading) return;
    state.loading = true;
    try {
      await loadHome();
    } catch (error) {
      if (error.message !== "API token required") setConnection(`update failed: ${error.message}`, true);
    } finally {
      state.loading = false;
    }
  };

  const startConsole = async () => {
    const session = await api("/api/session");
    applySession(session);
    showRoute();
    if (!state.started) {
      state.started = true;
      setInterval(poll, 4000);
      setInterval(loadFrame, 1000);
    }
  };

  const boot = async () => {
    bindControls();
    try {
      const health = await fetch("/healthz", { cache: "no-store" }).then((response) => response.json());
      if (health.auth_required) {
        $("auth-button").hidden = false;
        if (!state.token) {
          showAuth();
          return;
        }
      }
    } catch (_) {
      // The session call below reports the failure.
    }
    try {
      await startConsole();
    } catch (error) {
      if (error.message !== "API token required") {
        setConnection(`console unavailable: ${error.message}`, true);
      }
    }
  };

  boot();
})();
