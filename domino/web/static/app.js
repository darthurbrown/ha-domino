const KIND_LABEL = {
  device: "Device",
  physical_device: "Physical device",
  entity: "Entity",
  automation: "Automation",
  script: "Script",
  scene: "Scene",
  helper: "Helper",
  area: "Area",
  floor: "Floor",
  label: "Label",
  integration: "Integration",
  config_entry: "Config entry",
  dashboard: "Dashboard",
  view: "Dashboard view",
  app: "App",
  blueprint: "Blueprint",
  person: "Person",
  zone: "Zone",
  event: "Event",
  dynamic: "Dynamic",
};

const KIND_ORDER = [
  "physical_device", "device", "entity", "automation", "script", "scene", "helper", "person", "zone",
  "area", "floor", "label", "integration", "config_entry", "dashboard", "view",
  "app", "blueprint", "event",
];

const GROUP_LABEL = {
  triggers: "Triggers",
  conditions: "Conditions",
  actions: "Actions",
  templates: "Read inside templates",
  scripts: "Scripts called",
  scenes: "Scenes",
  events: "Events",
  dynamic: "Dynamic references, not guessed",
  helpers: "Helpers",
  devices: "Devices",
  integrations: "Integrations",
  areas: "Areas",
  apps: "Apps",
  dashboards: "Dashboards",
  blueprints: "Blueprints",
};

const CHANGE_LABEL = {
  added: "Added",
  removed: "Removed",
  updated: "Updated",
  unavailable: "Became unavailable",
  edge_added: "New relationship",
  edge_removed: "Relationship removed",
};

let status = null;

const main = document.querySelector("#main");
const searchInput = document.querySelector("#q");

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

function kindLabel(kind) {
  return KIND_LABEL[kind] || kind || "";
}

function pluralKind(kind, count) {
  const label = kindLabel(kind);
  if (Number(count) === 1) return label;
  if (label === "Entity") return "Entities";
  if (label === "Config entry") return "Config entries";
  if (label === "Physical device") return "Grouped hardware";
  if (label.endsWith("y") && !label.endsWith("ay")) return `${label.slice(0, -1)}ies`;
  return `${label}s`;
}

function when(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function looksLikeIsoTimestamp(value) {
  return /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$/.test(String(value || "").trim());
}

function formatStateValue(value) {
  const text = String(value || "").trim();
  if (!looksLikeIsoTimestamp(text)) return text;
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) return text;
  return date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function deviceCountLabel(count) {
  const n = Number(count) || 0;
  return n === 1 ? "1 device" : `${n} devices`;
}

function itemHref(nodeId) {
  return `#/item/${encodeURIComponent(nodeId)}`;
}

function chip(kind) {
  return `<span class="chip">${esc(kindLabel(kind))}</span>`;
}

function stateBadge(state) {
  if (!state) return "";
  const label = formatStateValue(state);
  const slug = String(state).replace(/[^a-z0-9_]+/gi, "_");
  return `<span class="badge state-${esc(slug)}">${esc(label)}</span>`;
}

function statusPill(label, extraClass) {
  if (!label) return "";
  const slug = String(label).replace(/[^a-z0-9_]+/gi, "_");
  return `<span class="badge ${extraClass || ""} state-${esc(slug)}">${esc(label)}</span>`;
}

function confidenceBadge(item) {
  if (!item || !item.confidence || item.confidence === "explicit") return "";
  return `<span class="badge conf-${esc(item.confidence)}">${esc(item.confidence_label || item.confidence)}</span>`;
}

function nodeLink(node, options) {
  if (!node) return "";
  const opts = options || {};
  const missing = node.present === false ? " <span class=\"meta\">not in the latest refresh</span>" : "";
  const parent = parentBeside(node);
  const kind = opts.hideKind ? "" : ` ${chip(node.kind)}`;
  const state = opts.hideState ? "" : (stateBadge(node.state_summary) ? " " + stateBadge(node.state_summary) : "");
  return `<a href="${itemHref(node.node_id)}">${esc(node.name)}</a>${parent}${kind}${state}${missing}`;
}

function alignedTable(headers, rows, empty, options) {
  if (!rows || !rows.length) return `<p class="empty">${esc(empty || "Nothing recorded.")}</p>`;
  const opts = options || {};
  const tableClass = opts.className ? `aligned-table ${opts.className}` : "aligned-table";
  const head = headers.map((header) => {
    if (header && typeof header === "object") {
      const cls = header.className ? ` class="${esc(header.className)}"` : "";
      return `<th${cls}>${esc(header.label)}</th>`;
    }
    return `<th>${esc(header)}</th>`;
  }).join("");
  return `<div class="table-wrap"><table class="${tableClass}"><thead><tr>${head}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}

function nodeTable(items, empty, options) {
  const opts = options || {};
  if (!items || !items.length) return `<p class="empty">${esc(empty || "Nothing recorded.")}</p>`;
  const rows = items.map((item) => {
    const node = item.node || item;
    const pill = opts.pill
      ? opts.pill(item, node)
      : statusPill(node.state_summary || item.finding || kindLabel(node.kind), node.state_summary ? "" : "");
    const detail = item.detail ? `<span class="meta">${esc(item.detail)}</span>` : "";
    const where = item.where_found ? `<span class="meta">${esc(item.where_found)}</span>` : "";
    return `<tr>
      <td class="col-status col-fit">${pill}</td>
      <td class="col-main">${nodeLink(node, { hideKind: true, hideState: true })} ${confidenceBadge(item)} ${detail} ${where}</td>
      <td class="col-kind col-fit">${esc(kindLabel(node.kind))}</td>
    </tr>`;
  });
  return alignedTable([
    { label: "Status", className: "col-status col-fit" },
    { label: "Name", className: "col-main" },
    { label: "Kind", className: "col-kind col-fit" },
  ], rows, empty);
}

function parentBeside(node) {
  if (!node) return "";
  const bits = [];
  if (node.device_name && node.device_name !== node.name) {
    bits.push(node.device_id
      ? `<a class="meta" href="${itemHref(node.device_id)}">${esc(node.device_name)}</a>`
      : `<span class="meta">${esc(node.device_name)}</span>`);
  }
  if (node.physical_name && node.physical_name !== node.name && node.physical_name !== node.device_name) {
    bits.push(node.physical_id
      ? `<a class="meta" href="${itemHref(node.physical_id)}">${esc(node.physical_name)}</a>`
      : `<span class="meta">${esc(node.physical_name)}</span>`);
  }
  if (node.integration) bits.push(`<span class="meta">${esc(node.integration)}</span>`);
  return bits.length ? ` <span class="parent-beside">${bits.join(" · ")}</span>` : "";
}

function manufacturerModel(item) {
  if (!item) return "";
  if (item.manufacturer_model) return item.manufacturer_model;
  const brand = String(item.manufacturer || "").trim();
  const model = String(item.model || "").trim();
  if (brand && model && model.toLowerCase().startsWith(brand.toLowerCase())) return model;
  return [brand, model].filter(Boolean).join(" ");
}

function cadenceLabel(status) {
  const cadence = (status && status.refresh_cadence) || "daily";
  const time = (status && status.refresh_time) || "03:00";
  if (cadence === "manual") return "manual refresh only";
  if (cadence === "weekly") {
    const days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
    const day = days[Number(status.refresh_weekday || 0)] || "Monday";
    return `weekly on ${day} at ${time}`;
  }
  if (cadence === "monthly") return `monthly on day ${status.refresh_monthday || "1"} at ${time}`;
  return `daily at ${time}`;
}

function formatBytes(value) {
  const size = Number(value) || 0;
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function haLink(path) {
  if (!path) return "";
  return `<a href="${esc(path)}" target="_top" rel="noopener">Open in Home Assistant</a>`;
}

function whatIfLink(node, data) {
  if (!node) return "";
  let source = "";
  if (node.kind === "device" || node.kind === "physical_device") source = node.node_id;
  else if (data && data.parent_device && data.parent_device.node_id) source = data.parent_device.node_id;
  if (!source) return "";
  return `<a class="tool" href="#/whatif?action=upgrade&source=${encodeURIComponent(source)}">What-if</a>`;
}

function printHref(kind, id) {
  if (kind === "loops") return "print/loops";
  if (kind === "inventory") return "print/inventory";
  if (kind === "loop") return `print/loop?id=${encodeURIComponent(id)}`;
  if (kind === "whatif") return `print/whatif?${id}`;
  return `print/impact?id=${encodeURIComponent(id)}`;
}

function printButton(kind, id) {
  return `<a class="tool" href="${esc(printHref(kind, id))}">Print / Save as PDF</a>`;
}

async function api(path, options) {
  const response = await fetch(path, options);
  const type = response.headers.get("content-type") || "";
  const body = type.includes("json") ? await response.json() : await response.text();
  if (!response.ok) {
    const message = body && body.error ? body.error : "Request failed";
    throw new Error(message);
  }
  return body;
}

function parseHash() {
  const raw = (location.hash || "#/").replace(/^#/, "");
  const splitAt = raw.indexOf("?");
  const path = splitAt === -1 ? raw : raw.slice(0, splitAt);
  const params = new URLSearchParams(splitAt === -1 ? "" : raw.slice(splitAt + 1));
  return { parts: path.split("/").filter(Boolean), params };
}

function go(hash) {
  if (location.hash === hash) route();
  else location.hash = hash;
}

function setNav(name) {
  document.querySelectorAll(".nav a").forEach((link) => {
    if (link.dataset.nav === name) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
}

function showError(message) {
  const banner = document.querySelector("#error-banner");
  if (!message) {
    banner.classList.add("hidden");
    banner.textContent = "";
    return;
  }
  banner.textContent = message;
  banner.classList.remove("hidden");
}

async function loadStatus() {
  status = await api("api/status");
  const pill = document.querySelector("#demo-pill");
  if (status.demo_name) {
    pill.textContent = status.demo_name;
    pill.classList.remove("hidden");
  } else {
    pill.classList.add("hidden");
  }
  const privacy = document.querySelector("#privacy");
  privacy.setAttribute("aria-pressed", status.privacy_mode ? "true" : "false");
  privacy.textContent = status.privacy_mode ? "Sharing" : "Share mode";
  document.querySelector("#privacy-banner").classList.toggle("hidden", !status.privacy_mode);
  const bits = [];
  if (status.ha_version) bits.push(`Home Assistant ${status.ha_version}`);
  if (status.last_refresh) bits.push(`refreshed ${when(status.last_refresh)}`);
  bits.push(cadenceLabel(status));
  document.querySelector("#status-line").textContent = bits.join(" · ");
  showError(status.last_error || "");
}

function page(title, body, nav) {
  document.title = title ? `${title} · Domino` : "Domino";
  setNav(nav || "");
  if ((nav || "") !== "search") searchInput.value = "";
  main.classList.toggle("wide", nav === "inventory" || nav === "search" || nav === "changes");
  main.innerHTML = body;
}

function linkRows(items) {
  if (!items || !items.length) return `<p class="empty">Nothing recorded.</p>`;
  const rows = items.map((item) => {
    const node = item.node || {};
    const extra = [
      confidenceBadge(item),
      item.where_found && item.where_found !== item.confidence ? `<span class="meta">${esc(item.where_found)}</span>` : "",
      item.detail ? `<span class="mono meta">${esc(item.detail)}</span>` : "",
    ].filter(Boolean).join(" ");
    return `<tr>
      <td class="col-main">${nodeLink(node, { hideKind: true, hideState: true })}${extra ? ` ${extra}` : ""}</td>
      <td class="col-how col-fit">${esc(item.rel_label || item.rel || "")}</td>
      <td class="col-kind col-fit">${chip(node.kind)}</td>
      <td class="col-status col-fit">${stateBadge(node.state_summary)}</td>
    </tr>`;
  });
  return alignedTable([
    { label: "Name", className: "col-main" },
    { label: "How", className: "col-how col-fit" },
    { label: "Kind", className: "col-kind col-fit" },
    { label: "Status", className: "col-status col-fit" },
  ], rows, "Nothing recorded.", { className: "rel-table" });
}

async function renderOverview() {
  const data = await api("api/overview");
  const physical = data.physical || {};
  const physicalTile = `
    <a class="stat" href="#/physical">
      <b>${esc(physical.physical_devices || physical.hardware || 0)}</b>
      <span>Physical devices</span>
      <span class="meta">${esc(physical.grouped_hardware || physical.grouped || 0)} grouped hardware · ${esc(physical.standalone_ha_devices || physical.ungrouped || 0)} standalone</span>
    </a>`;
  const counts = KIND_ORDER.filter((kind) => kind !== "physical_device" && data.counts[kind]).map((kind) => `
    <a class="stat" href="#/search?kind=${encodeURIComponent(kind)}">
      <b>${esc(data.counts[kind])}</b>
      <span>${esc(pluralKind(kind, data.counts[kind]))}</span>
    </a>`).join("") + physicalTile;
  const change = data.changes || {};
  const changeLine = ["added", "removed", "updated", "unavailable"]
    .filter((key) => change[key])
    .map((key) => `${change[key]} ${key}`)
    .join(", ");
  const attention = data.attention.length
    ? nodeTable(data.attention.map((node) => ({ node })), "Every config entry is loaded.", {
        pill: (_item, node) => statusPill(node.state_summary || "not_loaded"),
      })
    : `<p class="empty">Every config entry is loaded.</p>`;
  const unavailable = data.unavailable.length
    ? nodeTable(data.unavailable.map((node) => ({ node })), "Nothing is unavailable.", {
        pill: (_item, node) => statusPill(node.state_summary || "unavailable"),
      })
    : `<p class="empty">Nothing is unavailable.</p>`;
  const expectedCount = data.expected_offline_count || 0;
  const expectedNote = expectedCount
    ? `<p class="meta"><a href="#/health">${esc(expectedCount)} expected offline</a>, not counted as a problem.</p>`
    : "";
  const warrantyList = (items, label) => items.length
    ? alignedTable([
        { label: "Name", className: "col-main" },
        { label: "Warranty", className: "col-status col-fit" },
      ], items.map((item) => `<tr class="${esc(item.warranty_state)}">
        <td class="col-main"><a href="${itemHref(item.node_id)}">${esc(item.name)}</a></td>
        <td class="col-status col-fit"><span class="badge ${esc(item.warranty_state)}">${esc(label)} ${esc(item.warranty_end)}</span></td>
      </tr>`), "None.")
    : `<p class="empty">None.</p>`;
  const unused = data.unused.hints.length
    ? unusedTable(data.unused.hints)
    : `<p class="empty">No unused helpers, scripts or scenes in the sample.</p>`;
  const loopCounts = data.loops || {};
  const loopTotal = loopCounts.total || 0;
  const loopNote = loopTotal
    ? `<p><a href="#/loops">${esc(loopTotal)} circular trigger loop${loopTotal === 1 ? "" : "s"}</a>${loopCounts.high ? `, ${esc(loopCounts.high)} likely unguarded` : ""}.</p>`
    : `<p class="empty">No circular trigger loops in this refresh.</p>`;
  const warnings = (data.warnings || []).map((item) => `<li>${esc(item)}</li>`).join("");
  page("Overview", `
    <div class="page-head">
      <div>
        <h1>Overview</h1>
        <p class="lede">What is installed, what it depends on, and what changed at the last refresh.</p>
      </div>
    </div>
    <div class="grid">${counts}</div>
    <section class="section">
      <h2>Since the previous refresh</h2>
      <p>${changeLine ? `<a href="#/changes">${esc(changeLine)}</a>` : "This refresh is the baseline. The next one will show what changed."}</p>
    </section>
    <div class="layout section">
      <article class="card">
        <h2>Integrations that are not loaded</h2>
        ${attention}
        ${ignoredSection(data.ignored)}
        <h2>Unavailable</h2>
        ${unavailable}
        ${expectedNote}
      </article>
      <div class="stack">
        <article class="card">
          <h2>Warranties</h2>
          <h3>Expiring within 6 months</h3>
          ${warrantyList(data.warranties.soon, "Soon")}
          <h3>Expired</h3>
          ${warrantyList(data.warranties.expired, "Expired")}
        </article>
        <article class="card">
          <h2>Circular trigger loops</h2>
          ${loopNote}
        </article>
        <article class="card">
          <h2>Nothing points at these</h2>
          <p class="meta">${esc(data.unused.hint_count)} helpers, scripts or scenes, and ${esc(data.unused.entities)} other entities, have no recorded user.</p>
          ${unused}
        </article>
      </div>
    </div>
    ${warnings ? `<section class="section card"><h2>Reading notes</h2><ul class="list">${warnings}</ul></section>` : ""}
  `, "overview");
}

function findingRows(items, empty) {
  if (!items.length) return `<p class="empty">${esc(empty)}</p>`;
  return nodeTable(items, empty, {
    pill: (item, node) => statusPill(node.state_summary || item.finding || "unavailable"),
  });
}

function unusedTable(hints) {
  const rows = (hints || []).map((node) => {
    const state = formatStateValue(node.state_summary || node.display_state || "");
    return `<tr>
      <td class="col-status col-fit">${statusPill(kindLabel(node.kind))}</td>
      <td class="col-main">${nodeLink(node, { hideKind: true, hideState: true })}</td>
      <td class="col-state col-fit">${esc(state)}</td>
    </tr>`;
  });
  return alignedTable([
    { label: "Type", className: "col-status col-fit" },
    { label: "Name", className: "col-main" },
    { label: "State", className: "col-state col-fit" },
  ], rows, "No unused helpers, scripts or scenes in the sample.");
}

function ignoredSection(items) {
  if (!items || !items.length) return "";
  const rows = nodeTable(items.map((item) => ({
    node: item.node || item,
    finding: item.finding,
    detail: item.detail,
  })), "None.", {
    pill: (item, node) => statusPill(node.state_summary || item.finding || "Ignored"),
  });
  return `<details class="fold section">
    <summary>Ignored discoveries <span class="meta">${esc(items.length)}</span></summary>
    <p class="meta">Discovered, then ignored. They are not counted as failures.</p>
    ${rows}
  </details>`;
}

function expectedOfflineSection(items) {
  return `<details class="fold section">
    <summary>Expected offline <span class="meta">${esc(items.length)}</span></summary>
    <p class="meta">These carry an expected-offline label, or sit on a device that does. They are not counted as problems.</p>
    ${findingRows(items, "None.")}
  </details>`;
}

function severityBadge(loop) {
  const severity = loop.severity || "";
  return `<span class="badge sev-${esc(severity)}">${esc(loop.severity_label || severity)}</span>`;
}

function loopList(loops, empty) {
  if (!loops || !loops.length) return `<p class="empty">${esc(empty)}</p>`;
  const rows = loops.map((loop) => `<tr>
      <td class="col-status col-fit">${severityBadge(loop)}</td>
      <td class="col-main"><a href="#/loops/${encodeURIComponent(loop.id)}">${esc(loop.summary)}</a></td>
      <td class="col-steps col-fit">${esc(loop.length)} step${loop.length === 1 ? "" : "s"}</td>
    </tr>`);
  return alignedTable([
    { label: "Status", className: "col-status col-fit" },
    { label: "Loop", className: "col-main" },
    { label: "Steps", className: "col-steps col-fit" },
  ], rows, empty);
}

function loopChain(loop) {
  const steps = loop.chain || [];
  if (!steps.length) return `<p class="empty">No chain recorded.</p>`;
  return `<ol class="loop-chain">${steps.map((step) => `
    <li>
      ${nodeLink(step.from)}
      <span class="meta">${esc(step.verb_label || step.verb || "")}</span>
      ${nodeLink(step.to)}
    </li>`).join("")}</ol>`;
}

function loopGuards(loop) {
  const guards = loop.guards || [];
  if (!guards.length) return "";
  return `<ul class="list loop-guards">${guards.map((guard) => `
    <li>
      ${guard.node ? nodeLink(guard.node) : ""}
      ${(guard.notes || []).map((note) => `<span class="chip">${esc(note)}</span>`).join(" ")}
    </li>`).join("")}</ul>`;
}

async function renderHealth() {
  const data = await api("api/findings");
  const loops = (data.loops && data.loops.loops) || [];
  page("Health", `
    <div class="page-head">
      <div>
        <h1>Health</h1>
        <p class="lede">${esc(data.problems.length)} problem${data.problems.length === 1 ? "" : "s"} right now. Expected offline is separate.</p>
      </div>
    </div>
    <section class="section card">
      <h2>Problems</h2>
      ${findingRows(data.problems, "Nothing is unexpectedly unavailable.")}
      <h2>Integrations that are not loaded</h2>
      ${findingRows(data.integrations, "Every config entry is loaded.")}
      ${ignoredSection(data.ignored)}
    </section>
    <section class="section card">
      <h2>Circular trigger loops <span class="meta">${esc(loops.length)}</span></h2>
      <p class="row-actions">${printButton("loops")}</p>
      <p class="meta">A loop is a chain that can fire itself again: a write, a script call, or a custom event that leads back to an automation already in the chain. Mode, conditions, delays and disabled automations are listed on each loop.</p>
      ${loopList(loops, "No circular trigger loops in this refresh.")}
    </section>
    ${expectedOfflineSection(data.expected_offline)}
  `, "health");
}

async function renderLoops() {
  const data = await api("api/loops");
  const loops = data.loops || [];
  const counts = data.counts || {};
  page("Loops", `
    <div class="page-head">
      <div>
        <h1>Circular trigger loops</h1>
        <p class="lede">${loops.length ? `${esc(loops.length)} loop${loops.length === 1 ? "" : "s"} in this refresh. ${esc(counts.high || 0)} likely unguarded.` : "No circular trigger loops in this refresh."}</p>
      </div>
      ${printButton("loops")}
    </div>
    <section class="section card">
      ${loopList(loops, "No circular trigger loops. A write that cannot satisfy the next trigger, such as turning a light off when the other automation waits for on, is not counted.")}
    </section>
  `, "loops");
}

async function renderLoop(loopId) {
  let loop;
  try {
    loop = await api(`api/loop?id=${encodeURIComponent(loopId)}`);
  } catch (error) {
    page("Not found", `<h1>Not found</h1><p class="empty">${esc(error.message)}</p>`, "loops");
    return;
  }
  page("Loop", `
    <div class="page-head">
      <div>
        <p class="meta"><a href="#/loops">Loops</a></p>
        <h1>Circular trigger loop</h1>
        <p>${severityBadge(loop)}</p>
      </div>
      ${printButton("loop", loop.id)}
    </div>
    <p class="callout">${esc(loop.summary)}</p>
    <div class="stack section">
      <article class="card">
        <h2>Chain</h2>
        ${loopChain(loop)}
      </article>
      <article class="card">
        <h2>Guards</h2>
        <p class="meta">Mode, conditions, delays and disabled status for each automation or script in the cycle.</p>
        ${loopGuards(loop)}
      </article>
    </div>
  `, "loops");
}

async function renderFindings() {
  const data = await api("api/findings");
  const findings = data.problems.concat(data.integrations);
  const loops = (data.loops && data.loops.loops) || [];
  page("Findings", `
    <div class="page-head">
      <div>
        <h1>Findings</h1>
        <p class="lede">What the last refresh found. Expected offline stays out of the problem list.</p>
      </div>
    </div>
    <section class="section card">
      <h2>Problems <span class="meta">${esc(findings.length)}</span></h2>
      ${findingRows(findings, "No problems in this refresh.")}
      ${ignoredSection(data.ignored)}
    </section>
    <section class="section card">
      <h2>Circular trigger loops <span class="meta">${esc(loops.length)}</span></h2>
      <p class="row-actions">${printButton("loops")}</p>
      ${loopList(loops, "No circular trigger loops in this refresh.")}
    </section>
    ${expectedOfflineSection(data.expected_offline)}
  `, "findings");
}

function filtersHtml(filters, params) {
  const option = (value, label, selected) => `<option value="${esc(value)}"${selected === value ? " selected" : ""}>${esc(label)}</option>`;
  return `
    <div class="filters">
      <select id="filter-kind" aria-label="Kind">
        ${option("", "All kinds", params.get("kind") || "")}
        ${filters.kinds.map((kind) => option(kind, kind === "physical_device" ? "Grouped hardware" : kindLabel(kind), params.get("kind") || "")).join("")}
      </select>
      <select id="filter-area" aria-label="Area">
        ${option("", "All areas", params.get("area") || "")}
        ${filters.areas.map((area) => option(area.node_id, area.name, params.get("area") || "")).join("")}
      </select>
      <select id="filter-integration" aria-label="Integration">
        ${option("", "All integrations", params.get("integration") || "")}
        ${filters.integrations.map((item) => option(item.node_id, item.name, params.get("integration") || "")).join("")}
      </select>
    </div>`;
}

async function renderSearch(params) {
  const q = params.get("q") || "";
  searchInput.value = q;
  const filters = await api("api/filters");
  const query = new URLSearchParams();
  if (q) query.set("q", q);
  ["kind", "area", "domain", "integration"].forEach((key) => {
    if (params.get(key)) query.set(key, params.get(key));
  });
  const includeDisabled = params.get("disabled") === "1";
  if (includeDisabled) query.set("include_disabled", "true");
  const data = await api(`api/search?${query.toString()}`);
  const rows = data.results.length
    ? searchTable(data.results)
    : `<p class="empty">No matches.</p>`;
  page("Search", `
    <div class="page-head"><div><h1>Search</h1><p class="lede">${esc(data.total)} match${data.total === 1 ? "" : "es"}${q ? ` for “${esc(q)}”` : ""}.</p></div></div>
    ${filtersHtml(filters, params)}
    <div class="toggle-row">
      <label><input type="checkbox" id="include-disabled"${includeDisabled ? " checked" : ""}> Include disabled devices</label>
    </div>
    ${rows}
  `, "search");
  document.querySelector("#include-disabled").addEventListener("change", (event) => {
    const next = new URLSearchParams(params);
    if (event.target.checked) next.set("disabled", "1");
    else next.delete("disabled");
    const text = next.toString();
    go(`#/search${text ? `?${text}` : ""}`);
  });
  document.querySelectorAll(".filters select").forEach((select) => {
    select.addEventListener("change", () => {
      const next = new URLSearchParams(params);
      const key = select.id.replace("filter-", "");
      if (select.value) next.set(key, select.value);
      else next.delete(key);
      const text = next.toString();
      go(`#/search${text ? `?${text}` : ""}`);
    });
  });
}

function searchContext(node) {
  const bits = [];
  if (node.device_name && node.device_name !== node.name) {
    bits.push(node.device_id
      ? `<a class="meta" href="${itemHref(node.device_id)}">${esc(node.device_name)}</a>`
      : `<span class="meta">${esc(node.device_name)}</span>`);
  }
  if (node.physical && node.physical.name && node.physical.name !== node.name && node.physical.name !== node.device_name) {
    bits.push(`<a class="meta" href="${itemHref(node.physical.node_id)}">${esc(node.physical.name)}</a>`);
  }
  if (node.integration) {
    bits.push(`<span class="meta">${esc(node.integration)}</span>`);
  }
  if (node.area) bits.push(`<span class="meta">${esc(node.area)}</span>`);
  const model = (node.kind === "device" || node.kind === "physical_device") ? manufacturerModel(node) : "";
  if (model) bits.push(`<span class="meta">${esc(model)}</span>`);
  if (node.labels && node.labels.length) {
    bits.push(node.labels.map((label) => `<a class="chip" href="${itemHref(label.node_id)}">${esc(label.name)}</a>`).join(" "));
  }
  if (!bits.length && (node.domain_label || node.domain)) {
    bits.push(`<span class="meta">${esc(node.domain_label || node.domain)}</span>`);
  }
  if (!bits.length && node.node_id) {
    const ident = String(node.node_id).split(":").slice(1).join(":");
    if (ident) bits.push(`<span class="mono meta">${esc(ident)}</span>`);
  }
  return bits.join(" · ");
}

function searchTable(results) {
  const rows = (results || []).map((node) => `<tr>
      <td class="col-main"><a href="${itemHref(node.node_id)}">${esc(node.name)}</a>${node.present === false ? ` <span class="meta">not in the latest refresh</span>` : ""}</td>
      <td class="col-context">${searchContext(node)}</td>
      <td class="col-kind col-fit">${chip(node.kind)}</td>
      <td class="col-status col-fit">${stateBadge(node.state_summary)}</td>
    </tr>`);
  return alignedTable([
    { label: "Name", className: "col-main" },
    { label: "Context", className: "col-context" },
    { label: "Kind", className: "col-kind col-fit" },
    { label: "Status", className: "col-status col-fit" },
  ], rows, "No matches.", { className: "search-table" });
}

function labelChips(labels) {
  if (!labels || !labels.length) return "";
  return labels.map((label) => `<a class="chip" href="${itemHref(label.node_id)}">${esc(label.name)}</a>${label.inherited ? ` <span class="meta">from the device</span>` : ""}`).join(" ");
}

function fact(label, value) {
  if (value === undefined || value === null || value === "") return "";
  return `<dt>${esc(label)}</dt><dd>${esc(value)}</dd>`;
}

async function renderItem(nodeId) {
  let data;
  try {
    data = await api(`api/node?id=${encodeURIComponent(nodeId)}`);
  } catch (error) {
    page("Not found", `<h1>Not found</h1><p class="empty">${esc(error.message)}</p>`);
    return;
  }
  const node = data.node;
  const attrs = node.attrs || {};
  const facts = [
    fact("State", node.state_summary),
    fact("Domain", node.domain),
    fact("Platform", node.platform),
    fact("Manufacturer", attrs.manufacturer),
    fact("Model", attrs.model),
    fact("Software", attrs.sw_version),
    fact("IP address", attrs.ip_address),
    fact("MAC address", attrs.mac),
    fact("Serial number", attrs.serial_number),
    fact("Id", node.node_id),
  ].join("");
  const manual = data.manual;
  const warranty = manual && manual.warranty_end
    ? `<p><span class="badge ${esc(manual.warranty_state || "")}">Warranty ${esc(manual.warranty_state || "recorded")} ${esc(manual.warranty_end)}</span></p>`
    : "";
  const purchase = node.kind === "device" || node.kind === "physical_device" ? `
    <article class="card">
      <h2>Purchase and warranty</h2>
      ${warranty || `<p class="meta">Optional. Discovery never fills these in.</p>`}
      ${data.physical && node.kind === "device" ? `<p class="meta">Stored on the physical device <a href="${itemHref(data.physical.physical_id)}">${esc(data.physical.name)}</a>.</p>` : ""}
      <dl class="facts">
        ${fact("Purchased", manual && manual.purchase_date)}
        ${fact("Store", manual && manual.store)}
        ${fact("Order", manual && manual.order_number)}
        ${fact("Price", manual && manual.price)}
        ${fact("Warranty ends", manual && manual.warranty_end)}
        ${fact("Notes", manual && manual.notes)}
      </dl>
      <p><button type="button" class="tool" id="edit-purchase">Edit</button></p>
    </article>` : "";
  const grouping = groupingCard(node, data);
  const impactId = data.physical ? data.physical.physical_id : node.node_id;
  const actions = `
    <div class="row-actions">
      <a class="tool" href="#/impact/${encodeURIComponent(impactId)}">What breaks</a>
      <a class="tool" href="#/involved/${encodeURIComponent(node.node_id)}">Everything involved</a>
      ${whatIfLink(node, data)}
      ${printButton("impact", impactId)}
      ${haLink(node.ha_path)}
    </div>`;
  page(node.name, `
    <div class="page-head">
      <div>
        <p class="meta"><a href="#/search">Search</a></p>
        <h1>${esc(node.name)}</h1>
        <p>${chip(node.kind)} ${stateBadge(node.state_summary)} ${labelChips(data.labels)}</p>
      </div>
      ${actions}
    </div>
    <div class="stack">
      <div class="stack">
        ${(data.loops || []).length ? `<article class="card"><h2>Circular trigger loops</h2>${loopList(data.loops, "")}</article>` : ""}
        <article class="card"><h2>Uses</h2>${linkRows(data.uses)}</article>
        <article class="card"><h2>Used by</h2>${
          data.used_by.length
            ? linkRows(data.used_by)
            : node.kind === "device"
              ? `<p class="empty">Nothing uses this device directly. What breaks follows the devices and entities attached to it.</p>`
              : linkRows(data.used_by)
        }</article>
      </div>
      <div class="stack">
        <article class="card"><h2>Where it sits</h2>${data.structure.length ? linkRows(data.structure) : `<dl class="facts">${facts}</dl>`}
          ${data.structure.length ? `<dl class="facts">${facts}</dl>` : ""}
        </article>
        ${grouping}
        ${purchase}
      </div>
    </div>
  `);
  const edit = document.querySelector("#edit-purchase");
  if (edit) edit.addEventListener("click", () => openEditor(node, manual || {}));
  bindGrouping(node, data);
}

function groupingCard(node, data) {
  const physical = data.physical;
  const suggestions = data.suggestions || [];
  if (node.kind !== "device" && node.kind !== "physical_device" && !physical && !suggestions.length) return "";
  const members = physical && physical.members
    ? alignedTable([
        { label: "Name", className: "col-main" },
        { label: "Kind", className: "col-kind col-fit" },
        { label: "Status", className: "col-status col-fit" },
        { label: "", className: "col-fit" },
      ], physical.members.map((member) => `<tr>
        <td class="col-main">${nodeLink(member, { hideKind: true, hideState: true })}</td>
        <td class="col-kind col-fit">${chip(member.kind)}</td>
        <td class="col-status col-fit">${stateBadge(member.state_summary)}</td>
        <td class="col-fit">${node.kind === "physical_device" ? `<button type="button" class="tool unlink-member" data-device="${esc(member.node_id)}">Remove</button>` : ""}</td>
      </tr>`), "This HA device is not grouped yet.")
    : `<p class="empty">This HA device is not grouped yet.</p>`;
  const suggestionRows = suggestions.length
    ? suggestions.map((item) => suggestionHtml(item)).join("")
    : "";
  const rename = node.kind === "physical_device"
    ? `<form id="rename-physical" class="row-actions"><label class="field"><span>Name</span><input id="physical-name" type="text" value="${esc(node.name)}"></label><button type="submit" class="tool">Rename</button></form>
       <p class="row-actions"><button type="button" class="tool" id="split-physical">Split back out</button></p>`
    : "";
  const linkForm = node.kind === "device" || node.kind === "physical_device"
    ? `<form id="link-physical" class="stack">${devicePickerHtml({
        formId: "link-physical",
        label: node.kind === "physical_device" ? "Add HA device" : "Link with HA device",
        submit: node.kind === "physical_device" ? "Add" : "Link",
        multiple: false,
        exclude: node.kind === "physical_device"
          ? ((physical && physical.members) || []).map((member) => member.node_id)
          : [node.node_id],
      })}</form>`
    : "";
  return `<article class="card">
    <h2>Physical device</h2>
    ${physical ? `<p><a href="${itemHref(physical.physical_id)}">${esc(physical.name)}</a> groups ${esc(physical.member_count)} HA device record${physical.member_count === 1 ? "" : "s"}.</p>` : `<p class="meta">One piece of hardware can appear as more than one HA device record.</p>`}
    ${members}
    ${rename}
    ${linkForm}
    ${suggestionRows}
  </article>`;
}

function suggestionHtml(item) {
  const devices = (item.devices || []).filter(Boolean);
  const deviceTable = devices.length
    ? alignedTable([
        { label: "Name", className: "col-main" },
        { label: "Kind", className: "col-kind col-fit" },
        { label: "Status", className: "col-status col-fit" },
      ], devices.map((device) => `<tr>
        <td class="col-main">${nodeLink(device, { hideKind: true, hideState: true })}</td>
        <td class="col-kind col-fit">${chip(device.kind)}</td>
        <td class="col-status col-fit">${stateBadge(device.state_summary)}</td>
      </tr>`), "")
    : "";
  return `<div class="suggestion">
    <p>Suggested grouping by ${esc(item.reason)} <span class="mono">${esc(item.identifier)}</span></p>
    ${deviceTable}
    <p class="row-actions">
      <button type="button" class="tool accent accept-suggestion" data-id="${esc(item.suggestion_id)}">Accept</button>
      <button type="button" class="tool dismiss-suggestion" data-id="${esc(item.suggestion_id)}">Dismiss</button>
    </p>
  </div>`;
}

function bindGrouping(node, data) {
  document.querySelectorAll(".accept-suggestion").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        const group = await api("api/physical/suggestions/accept", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ suggestion_id: button.dataset.id }),
        });
        go(`#/item/${encodeURIComponent(group.physical_id)}`);
      } catch (error) {
        showError(error.message);
      }
    });
  });
  document.querySelectorAll(".dismiss-suggestion").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await api("api/physical/suggestions/dismiss", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ suggestion_id: button.dataset.id }),
        });
        route();
      } catch (error) {
        showError(error.message);
      }
    });
  });
  document.querySelectorAll(".unlink-member").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await api("api/physical/unlink", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ physical_id: data.physical.physical_id, device_id: button.dataset.device }),
        });
        route();
      } catch (error) {
        showError(error.message);
      }
    });
  });
  const rename = document.querySelector("#rename-physical");
  if (rename) rename.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      await api("api/physical/rename", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ physical_id: node.node_id, name: document.querySelector("#physical-name").value }),
      });
      route();
    } catch (error) {
      showError(error.message);
    }
  });
  const split = document.querySelector("#split-physical");
  if (split) split.addEventListener("click", async () => {
    try {
      await api("api/physical/unlink", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ physical_id: node.node_id }),
      });
      go("#/physical");
    } catch (error) {
      showError(error.message);
    }
  });
  bindDevicePicker("link-physical");
  const link = document.querySelector("#link-physical");
  if (link) link.addEventListener("submit", async (event) => {
    event.preventDefault();
    const selected = selectedPickerIds("link-physical");
    const fallback = (document.querySelector("#link-physical-raw") || {}).value || "";
    const other = selected[0] || fallback.trim();
    const payload = node.kind === "physical_device"
      ? { physical_id: node.node_id, device_ids: [other] }
      : { device_ids: [node.node_id, other] };
    try {
      const group = await api("api/physical/link", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      go(`#/item/${encodeURIComponent(group.physical_id)}`);
    } catch (error) {
      showError(error.message);
    }
  });
}

function openEditor(node, manual) {
  const dialog = document.querySelector("#editor");
  const fields = [
    ["purchase_date", "Purchase date", "date"],
    ["store", "Store", "text"],
    ["order_number", "Order number", "text"],
    ["price", "Price", "text"],
    ["warranty_end", "Warranty end", "date"],
  ];
  dialog.innerHTML = `
    <form id="edit-form">
      <h2>Purchase details</h2>
      <p class="meta">${esc(node.name)}</p>
      ${fields.map(([key, label, type]) => `
        <label class="field"><span>${esc(label)}</span>
          <input name="${esc(key)}" type="${esc(type)}" value="${esc(manual[key] || "")}">
        </label>`).join("")}
      <label class="field"><span>Notes</span>
        <textarea name="notes">${esc(manual.notes || "")}</textarea>
      </label>
      <div class="row-actions">
        <button type="submit" class="tool accent">Save</button>
        <button type="button" class="tool" id="edit-cancel">Cancel</button>
      </div>
    </form>`;
  dialog.showModal();
  dialog.querySelector("#edit-cancel").addEventListener("click", () => dialog.close());
  dialog.querySelector("#edit-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    const payload = { node_id: node.node_id };
    for (const [key, value] of form.entries()) payload[key] = value;
    try {
      await api("api/inventory", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      dialog.close();
      route();
    } catch (error) {
      showError(error.message);
    }
  });
}

function impactTable(rows) {
  if (!rows.length) return `<p class="empty">None.</p>`;
  const html = rows.map((row) => {
    const node = row.node || {};
    const extra = [
      confidenceBadge(row),
      row.detail ? `<span class="mono meta">${esc(row.detail)}</span>` : "",
    ].filter(Boolean).join(" ");
    return `<tr>
      <td class="col-main">${nodeLink(node, { hideKind: true, hideState: true })}${extra ? ` ${extra}` : ""}</td>
      <td class="col-fit">${esc(row.rel_label || "")}</td>
      <td class="col-kind col-fit">${chip(node.kind)}</td>
      <td class="col-status col-fit">${stateBadge(node.state_summary)}</td>
    </tr>`;
  });
  return alignedTable([
    { label: "Name", className: "col-main" },
    { label: "How", className: "col-fit" },
    { label: "Kind", className: "col-kind col-fit" },
    { label: "Status", className: "col-status col-fit" },
  ], html, "None.");
}

function linkTable(rows) {
  if (!rows.length) return `<p class="empty">None.</p>`;
  const html = rows.map((row) => {
    const node = row.node || {};
    return `<tr>
      <td class="col-main">${nodeLink(node, { hideKind: true, hideState: true })}</td>
      <td class="col-kind col-fit">${chip(node.kind)}</td>
      <td class="col-status col-fit">${stateBadge(node.state_summary)}</td>
      <td class="col-fit">${esc(String(row.depth || ""))}</td>
      <td>${esc(row.detail || "")}</td>
    </tr>`;
  });
  return alignedTable([
    { label: "Page", className: "col-main" },
    { label: "Kind", className: "col-kind col-fit" },
    { label: "Status", className: "col-status col-fit" },
    { label: "Hops", className: "col-fit" },
    { label: "Path", className: "col-context" },
  ], html, "None.");
}

async function renderImpact(nodeId) {
  const data = await api(`api/impact?id=${encodeURIComponent(nodeId)}`);
  const physical = data.physical;
  const requested = data.requested && data.requested.node_id !== data.root.node_id
    ? `<p class="meta">Opened from <a href="${itemHref(data.requested.node_id)}">${esc(data.requested.name)}</a>. Combined blast radius for the physical device.</p>`
    : "";
  const members = physical && physical.members
    ? `<p class="meta">HA device records: ${physical.members.map((member) => `<a href="${itemHref(member.node_id)}">${esc(member.name)}</a>`).join(", ")}</p>`
    : "";
  page("What breaks", `
    <div class="page-head">
      <div>
        <p class="meta"><a href="${itemHref(data.root.node_id)}">${esc(data.root.name)}</a> ${chip(data.root.kind)}</p>
        <h1>What breaks if this goes away</h1>
        ${physical ? `<p class="lede">Physical device at the top of the hierarchy. Everything below is the combined blast radius of its HA device records.</p>` : ""}
        ${requested}
        ${members}
      </div>
      <div class="row-actions">
        ${printButton("impact", data.root.node_id)}
        ${haLink(data.root.ha_path)}
      </div>
    </div>
    <p class="callout">${esc(data.summary)}</p>
    <section class="section"><h2>Goes offline with it</h2>${impactTable(data.lost.map((node) => ({ node })))}</section>
    <section class="section"><h2>Affected directly</h2>${impactTable(data.direct)}</section>
    <section class="section"><h2>Further along the chain</h2>${impactTable(data.chain)}</section>
    ${(data.links || []).length ? `<section class="section"><h2>Links to affected pages</h2><p class="meta">These pages reach an affected page by navigation, including through other links. They do not use this item, so they are not part of what breaks.</p>${linkTable(data.links)}</section>` : ""}
  `);
}

function whatifQuery(params) {
  const query = new URLSearchParams();
  ["action", "source", "target", "area", "name", "entities", "map", "keep_ids", "steps"].forEach((key) => {
    const value = params.get(key);
    if (value) query.set(key, value);
  });
  return query;
}

function whatifPickerHtml(id, label) {
  return `<div class="whatif-picker" data-whatif-picker="${esc(id)}">
    <label class="field"><span>${esc(label)}</span><input class="whatif-search" type="search" placeholder="Search hardware" autocomplete="off"></label>
    <ul class="picker-results" hidden></ul>
    <p class="meta whatif-chosen" hidden></p>
    <input type="hidden" class="whatif-id" id="${esc(id)}" value="">
  </div>`;
}

function hardwareChoiceMeta(item) {
  return [kindLabel(item.kind), item.integration, item.area, item.manufacturer_model].filter(Boolean).join(" · ");
}

function bindWhatifPicker(id, initialId, initialName, onChange) {
  const root = document.querySelector(`[data-whatif-picker="${id}"]`);
  if (!root) return null;
  const search = root.querySelector(".whatif-search");
  const results = root.querySelector(".picker-results");
  const chosen = root.querySelector(".whatif-chosen");
  const hidden = root.querySelector(".whatif-id");
  const showChosen = (nodeId, name, notify = true) => {
    hidden.value = nodeId || "";
    if (!nodeId) {
      chosen.hidden = true;
      chosen.textContent = "";
      if (notify && onChange) onChange("", "");
      return;
    }
    chosen.hidden = false;
    chosen.innerHTML = `<a href="${itemHref(nodeId)}">${esc(name || nodeId)}</a> <button type="button" class="tool whatif-clear">Clear</button>`;
    chosen.querySelector(".whatif-clear").addEventListener("click", () => showChosen("", ""));
    if (notify && onChange) onChange(nodeId, name || nodeId);
  };
  if (initialId) showChosen(initialId, initialName || initialId, false);
  let searchSeq = 0;
  const load = async () => {
    const q = search.value.trim();
    const mine = ++searchSeq;
    const data = await api(`api/whatif/hardware?q=${encodeURIComponent(q)}`);
    if (mine !== searchSeq) return;
    const rows = data.devices || [];
    results.hidden = !rows.length;
    results.innerHTML = rows.map((item) => `
      <li data-id="${esc(item.node_id)}" data-name="${esc(item.name)}">
        <strong>${esc(item.name)}</strong>
        <span class="meta">${esc(hardwareChoiceMeta(item))}</span>
      </li>`).join("");
    results.querySelectorAll("li").forEach((row) => {
      row.addEventListener("click", () => {
        showChosen(row.dataset.id, row.dataset.name);
        results.hidden = true;
        search.value = "";
      });
    });
  };
  search.addEventListener("focus", () => { load().catch((error) => showError(error.message)); });
  search.addEventListener("input", () => { load().catch((error) => showError(error.message)); });
  return { showChosen, getId: () => hidden.value };
}

function hideWhatifSuggestions() {
  const block = document.querySelector("#whatif-suggestions");
  if (!block) return;
  block.hidden = true;
  const list = block.querySelector(".whatif-suggest-list");
  if (list) list.innerHTML = "";
}

async function loadWhatifSuggestions(sourceId, targetPicker) {
  const block = document.querySelector("#whatif-suggestions");
  const action = document.querySelector("#whatif-action");
  if (!block) return;
  if (!sourceId || (action && action.value === "add")) {
    hideWhatifSuggestions();
    return;
  }
  const mine = (loadWhatifSuggestions.seq = (loadWhatifSuggestions.seq || 0) + 1);
  let data;
  try {
    data = await api(`api/whatif/suggestions?source=${encodeURIComponent(sourceId)}`);
  } catch (error) {
    hideWhatifSuggestions();
    return;
  }
  if (mine !== loadWhatifSuggestions.seq) return;
  const rows = data.devices || [];
  if (!rows.length) {
    hideWhatifSuggestions();
    return;
  }
  const list = block.querySelector(".whatif-suggest-list");
  list.innerHTML = rows.map((item) => `
    <li data-id="${esc(item.node_id)}" data-name="${esc(item.name)}">
      <strong>${esc(item.name)}</strong>
      <span class="meta">${esc(hardwareChoiceMeta(item))}</span>
    </li>`).join("");
  list.querySelectorAll("li").forEach((row) => {
    row.addEventListener("click", () => {
      if (targetPicker) targetPicker.showChosen(row.dataset.id, row.dataset.name);
    });
  });
  block.hidden = false;
}

function remapTable(rows, empty) {
  const html = (rows || []).map((row) => {
    const node = row.node || {};
    const oldId = (row.old_entity && (row.old_entity.entity_id || row.old_entity.node_id)) || "";
    const newId = (row.new_entity && (row.new_entity.entity_id || row.new_entity.node_id)) || "";
    return `<tr>
      <td class="col-main">${nodeLink(node, { hideKind: true, hideState: true })}</td>
      <td class="col-fit">${esc(row.rel_label || "")}</td>
      <td class="mono">${esc(oldId)}${newId ? ` → ${esc(newId)}` : ""}</td>
      <td>${esc(row.reason || "")}</td>
      <td class="col-kind col-fit">${chip(node.kind)}</td>
    </tr>`;
  });
  return alignedTable([
    { label: "Name", className: "col-main" },
    { label: "How", className: "col-fit" },
    { label: "Entity", className: "col-context" },
    { label: "Remap", className: "col-context" },
    { label: "Kind", className: "col-kind col-fit" },
  ], html, empty);
}

function mappingTable(rows) {
  const html = (rows || []).map((row) => {
    const old = row.from || {};
    const next = row.to || {};
    const oldLabel = old.node_id
      ? `${nodeLink(old, { hideKind: true, hideState: true })} <span class="mono meta">${esc(old.entity_id || old.node_id)}</span>`
      : `<span class="meta">—</span>`;
    const newLabel = next.hypothetical || !next.node_id
      ? `<span class="mono">${esc(next.entity_id || next.name || "—")}</span>`
      : `${nodeLink(next, { hideKind: true, hideState: true })} <span class="mono meta">${esc(next.entity_id || next.node_id)}</span>`;
    return `<tr>
      <td class="col-main">${oldLabel}</td>
      <td class="col-main">${newLabel}</td>
      <td class="col-fit">${esc(row.status || "")}</td>
      <td>${esc(row.reason || "")}</td>
    </tr>`;
  });
  return alignedTable([
    { label: "Current", className: "col-main" },
    { label: "Replacement", className: "col-main" },
    { label: "Status", className: "col-fit" },
    { label: "Why", className: "col-context" },
  ], html, "No entities to map.");
}

function whatifSteps(steps) {
  if (!steps || !steps.length) return "";
  return steps.map((step) => {
    const items = (step.items || []).length
      ? `<ul class="list">${step.items.map((item) => `<li>${item.node_id ? `<a href="${itemHref(item.node_id)}">${esc(item.name)}</a>` : esc(item.name)}${item.detail ? ` <span class="meta">${esc(item.detail)}</span>` : ""}</li>`).join("")}</ul>`
      : "";
    return `<article class="whatif-step"><h3>${esc(step.n)}. ${esc(step.title)}</h3><p class="meta">${esc(step.detail || "")}</p>${items}</article>`;
  }).join("");
}

async function renderWhatIf(params) {
  const filters = await api("api/filters");
  const action = params.get("action") || "swap";
  const source = params.get("source") || "";
  const target = params.get("target") || "";
  const area = params.get("area") || "";
  const name = params.get("name") || "";
  const entities = params.get("entities") || "";
  const map = params.get("map") || "";
  const keepIds = params.get("keep_ids");
  const steps = params.get("steps") === "1" || params.get("steps") === "true";
  const ran = Boolean(params.get("action") && (source || name || entities || action === "add"));
  let sourceName = source;
  let targetName = target;
  if (source) {
    try {
      const detail = await api(`api/node?id=${encodeURIComponent(source)}`);
      sourceName = detail.node.name;
    } catch (error) { /* keep the id */ }
  }
  if (target) {
    try {
      const detail = await api(`api/node?id=${encodeURIComponent(target)}`);
      targetName = detail.node.name;
    } catch (error) { /* keep the id */ }
  }
  const areaOptions = [`<option value="">Any area</option>`].concat(
    (filters.areas || []).map((item) => `<option value="${esc(item.node_id)}"${item.node_id === area ? " selected" : ""}>${esc(item.name)}</option>`)
  ).join("");
  page("What-if", `
    <div class="page-head">
      <div>
        <h1>What-if simulator</h1>
        <p class="lede">Simulate adding, swapping, or upgrading a device or its entities. Domino shows what would be affected and what would need remapping. Home Assistant is not changed.</p>
      </div>
    </div>
    <article class="card">
      <form id="whatif-form" class="whatif-form">
        <div class="whatif-actions" role="group" aria-label="What-if action">
          <button type="button" class="tool" data-action="add" aria-pressed="${action === "add" ? "true" : "false"}">Add</button>
          <button type="button" class="tool" data-action="swap" aria-pressed="${action === "swap" ? "true" : "false"}">Swap</button>
          <button type="button" class="tool" data-action="upgrade" aria-pressed="${action === "upgrade" ? "true" : "false"}">Upgrade</button>
        </div>
        <input type="hidden" id="whatif-action" value="${esc(action)}">
        <div class="whatif-grid">
          ${whatifPickerHtml("whatif-source", action === "add" ? "Similar hardware (optional)" : "Current hardware")}
          <div id="whatif-target-wrap"${action === "add" ? " hidden" : ""}>
            <div id="whatif-suggestions" class="whatif-suggestions" hidden>
              <div class="whatif-suggest-head">
                <strong>Suggested replacements</strong>
                <span class="meta">Same type · No references found</span>
              </div>
              <ul class="picker-results whatif-suggest-list"></ul>
              <p class="meta">Pick a suggestion, or search all hardware below.</p>
            </div>
            ${whatifPickerHtml("whatif-target", "Replacement hardware (optional)")}
          </div>
          <label class="field whatif-add-only"${action === "add" ? "" : " hidden"}><span>New device name</span><input id="whatif-name" type="text" value="${esc(name)}" placeholder="Kitchen lamp"></label>
          <label class="field whatif-add-only"${action === "add" ? "" : " hidden"}><span>Area</span><select id="whatif-area">${areaOptions}</select></label>
        </div>
        <label class="field whatif-add-only"${action === "add" ? "" : " hidden"}><span>Entity ids (optional, comma-separated)</span><input id="whatif-entities" type="text" value="${esc(entities)}" placeholder="light.kitchen_lamp, sensor.kitchen_lamp_power"></label>
        <label class="field"${action === "add" ? " hidden" : ""} id="whatif-map-wrap"><span>Manual entity map (optional, old=new)</span><input id="whatif-map" type="text" value="${esc(map)}" placeholder="light.kitchen_main=light.kitchen_lamp"></label>
        <div class="toggle-row">
          <label><input type="checkbox" id="whatif-keep"${(keepIds === null ? action === "upgrade" : keepIds === "1" || keepIds === "true") ? " checked" : ""}> Keep entity ids on upgrade</label>
          <label><input type="checkbox" id="whatif-steps"${steps ? " checked" : ""}> Include Home Assistant replacement steps</label>
        </div>
        <p class="row-actions"><button type="submit" class="tool accent">Run simulation</button></p>
      </form>
    </article>
    <div id="whatif-result"></div>
  `, "whatif");
  const targetPicker = bindWhatifPicker("whatif-target", target, targetName);
  const sourcePicker = bindWhatifPicker("whatif-source", source, sourceName, (nodeId) => {
    loadWhatifSuggestions(nodeId, targetPicker).catch((error) => showError(error.message));
  });
  if (action !== "add" && source) {
    loadWhatifSuggestions(sourcePicker ? sourcePicker.getId() : source, targetPicker).catch((error) => showError(error.message));
  }
  document.querySelectorAll(".whatif-actions [data-action]").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelector("#whatif-action").value = button.dataset.action;
      document.querySelectorAll(".whatif-actions [data-action]").forEach((item) => {
        item.setAttribute("aria-pressed", item === button ? "true" : "false");
      });
      const adding = button.dataset.action === "add";
      document.querySelectorAll(".whatif-add-only").forEach((field) => { field.hidden = !adding; });
      const targetWrap = document.querySelector("#whatif-target-wrap");
      if (targetWrap) targetWrap.hidden = adding;
      const mapWrap = document.querySelector("#whatif-map-wrap");
      if (mapWrap) mapWrap.hidden = adding;
      const sourceLabel = document.querySelector('[data-whatif-picker="whatif-source"] .field span');
      if (sourceLabel) sourceLabel.textContent = adding ? "Similar hardware (optional)" : "Current hardware";
      const keep = document.querySelector("#whatif-keep");
      if (button.dataset.action === "upgrade") keep.checked = true;
      if (button.dataset.action !== "upgrade") keep.checked = false;
      const sourceId = sourcePicker ? sourcePicker.getId() : "";
      if (adding) hideWhatifSuggestions();
      else loadWhatifSuggestions(sourceId, targetPicker).catch((error) => showError(error.message));
    });
  });
  document.querySelector("#whatif-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const query = new URLSearchParams();
    query.set("action", document.querySelector("#whatif-action").value || "swap");
    const sourceId = document.querySelector("#whatif-source").value;
    const targetId = document.querySelector("#whatif-target").value;
    if (sourceId) query.set("source", sourceId);
    if (targetId) query.set("target", targetId);
    const nextName = document.querySelector("#whatif-name").value.trim();
    const nextArea = document.querySelector("#whatif-area").value;
    const nextEntities = document.querySelector("#whatif-entities").value.trim();
    const nextMap = document.querySelector("#whatif-map").value.trim();
    if (nextName) query.set("name", nextName);
    if (nextArea) query.set("area", nextArea);
    if (nextEntities) query.set("entities", nextEntities);
    if (nextMap) query.set("map", nextMap);
    query.set("keep_ids", document.querySelector("#whatif-keep").checked ? "1" : "0");
    query.set("steps", document.querySelector("#whatif-steps").checked ? "1" : "0");
    go(`#/whatif?${query.toString()}`);
  });
  if (!ran || (action !== "add" && !source)) return;
  const query = whatifQuery(params);
  if (!query.get("action")) query.set("action", action);
  let data;
  try {
    data = await api(`api/whatif?${query.toString()}`);
  } catch (error) {
    document.querySelector("#whatif-result").innerHTML = `<p class="empty">${esc(error.message)}</p>`;
    return;
  }
  const physical = data.physical;
  const members = physical && physical.members
    ? `<p class="meta">HA device records: ${physical.members.map((member) => `<a href="${itemHref(member.node_id)}">${esc(member.name)}</a>`).join(", ")}</p>`
    : "";
  const printQuery = whatifQuery(params).toString();
  const lost = ((data.affected || {}).lost || []).map((node) => ({ node }));
  document.querySelector("#whatif-result").innerHTML = `
    <div class="page-head section">
      <div>
        <h2>${esc(data.source && data.source.name ? data.source.name : (data.target && data.target.name) || "Simulation")}</h2>
        ${physical ? `<p class="lede">Physical device at the top. The simulation covers every grouped HA device record.</p>` : ""}
        ${members}
      </div>
      <div class="row-actions">
        <a class="tool" href="${esc(printHref("whatif", printQuery))}">Print / Save as PDF</a>
        ${data.source && data.source.node_id ? `<a class="tool" href="#/impact/${encodeURIComponent(data.source.node_id)}">What breaks</a>` : ""}
      </div>
    </div>
    <p class="callout">${esc(data.summary)}</p>
    ${(data.notes || []).map((note) => `<p class="meta">${esc(note)}</p>`).join("")}
    <section class="section"><h2>Entity mapping</h2>${mappingTable((data.entities || {}).mapping)}</section>
    <section class="section"><h2>Needs remapping</h2>${remapTable(data.needs_remap, "Nothing recorded needs a remap.")}</section>
    ${(data.survives || []).length ? `<section class="section"><h2>Survives if the entity ids stay</h2>${remapTable(data.survives, "None.")}</section>` : ""}
    ${data.action !== "add" ? `
      <section class="section"><h2>Goes offline with it</h2>${impactTable(lost)}</section>
      <section class="section"><h2>Affected directly</h2>${impactTable((data.affected || {}).direct)}</section>
      <section class="section"><h2>Further along the chain</h2>${impactTable((data.affected || {}).chain)}</section>
    ` : `<section class="section"><h2>Places that may need the new device</h2>${remapTable(data.include, "Nothing recorded uses a similar entity.")}</section>`}
    ${(data.steps || []).length ? `<section class="section card"><h2>Home Assistant steps</h2><p class="meta">These steps are a checklist. Domino does not carry them out.</p>${whatifSteps(data.steps)}</section>` : ""}
  `;
}

async function renderInvolved(nodeId) {
  const data = await api(`api/involved?id=${encodeURIComponent(nodeId)}`);
  const order = Object.keys(GROUP_LABEL).filter((key) => data.groups[key]);
  const sections = order.map((key) => `
    <section class="section card">
      <h2>${esc(GROUP_LABEL[key])}</h2>
      ${linkRows(data.groups[key])}
    </section>`).join("");
  page("Everything involved", `
    <div class="page-head">
      <div>
        <p class="meta"><a href="${itemHref(data.root.node_id)}">${esc(data.root.name)}</a></p>
        <h1>Everything involved</h1>
      </div>
      ${printButton("impact", data.root.node_id)}
    </div>
    <p class="callout">${esc(data.summary)}</p>
    ${sections || `<p class="empty">Nothing else is recorded.</p>`}
  `);
}

function changeItemCell(row) {
  const bits = [];
  if (row.node_id) {
    bits.push(`<a href="${itemHref(row.node_id)}">${esc(row.node_name || row.node_id)}</a>`);
  }
  if (row.device_name && row.device_name !== row.node_name) {
    bits.push(row.device_id
      ? `<a class="meta" href="${itemHref(row.device_id)}">${esc(row.device_name)}</a>`
      : `<span class="meta">${esc(row.device_name)}</span>`);
  }
  if (row.integration) bits.push(`<span class="meta">${esc(row.integration)}</span>`);
  if (row.entity_id) bits.push(`<span class="mono meta">${esc(row.entity_id)}</span>`);
  if (row.node_kind === "device" && row.manufacturer_model) {
    bits.push(`<span class="meta">${esc(row.manufacturer_model)}</span>`);
  }
  return bits.join(" ") || `<span class="meta">${esc(row.summary || "")}</span>`;
}

function changeTable(rows, empty) {
  const html = (rows || []).map((row) => `<tr>
      <td class="col-kind col-fit">${chip(row.node_kind)}</td>
      <td class="col-main">${changeItemCell(row)}</td>
      <td class="col-change">${esc(changeSummary(row.change_type, row))}</td>
    </tr>`);
  return alignedTable([
    { label: "Kind", className: "col-kind col-fit" },
    { label: "Item", className: "col-main" },
    { label: "Change", className: "col-change" },
  ], html, empty, { className: "changes-table" });
}

async function renderChanges(params) {
  const since = params.get("since") || "";
  const data = await api(since ? `api/changes?since=${encodeURIComponent(since)}` : "api/changes");
  const showTicks = inventoryPref("domino-changes-ticks", false);
  const ticks = (data.changes || []).filter((row) => row.routine_tick);
  const visible = showTicks ? (data.changes || []) : (data.changes || []).filter((row) => !row.routine_tick);
  const groups = {};
  visible.forEach((row) => {
    groups[row.change_type] = groups[row.change_type] || [];
    groups[row.change_type].push(row);
  });
  const blocks = Object.keys(CHANGE_LABEL).filter((key) => groups[key]).map((key) => `
    <section class="section card">
      <h2>${esc(CHANGE_LABEL[key])} <span class="meta">${groups[key].length}</span></h2>
      ${changeTable(groups[key], "None.")}
    </section>`).join("");
  const hiddenNote = ticks.length
    ? `<p class="meta">${esc(ticks.length)} live sensor value change${ticks.length === 1 ? "" : "s"} ${showTicks ? "shown" : "hidden"}.</p>`
    : "";
  const taken = (data.snapshots || []).map((item) => when(item.taken_at)).join(", ");
  page("Changes", `
    <div class="page-head">
      <div>
        <h1>What changed</h1>
        <p class="lede">${taken ? `Compared using the refresh${data.snapshots.length === 1 ? "" : "es"} at ${esc(taken)}.` : "No refresh has been stored yet."}</p>
      </div>
      <form id="since-form" class="since-form">
        <label class="field"><span>Since</span><input id="since" type="date" value="${esc(since.slice(0, 10))}"></label>
        <button type="submit" class="tool">Show</button>
      </form>
    </div>
    <div class="toggle-row">
      <label><input type="checkbox" id="changes-ticks"${showTicks ? " checked" : ""}> Show live sensor value changes</label>
      ${hiddenNote}
    </div>
    ${blocks || `<p class="empty">${ticks.length && !showTicks ? "No structural changes in this window. Live sensor value changes are hidden." : "No differences in this window. The first refresh is a baseline and does not list everything as new."}</p>`}
  `, "changes");
  document.querySelector("#since-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const value = document.querySelector("#since").value;
    go(value ? `#/changes?since=${encodeURIComponent(value)}` : "#/changes");
  });
  document.querySelector("#changes-ticks").addEventListener("change", (event) => {
    setInventoryPref("domino-changes-ticks", event.target.checked);
    renderChanges(params);
  });
}

function changeSummary(kind, row) {
  const summary = row.summary || "";
  if (kind === "added" && / appeared$/.test(summary)) return "Appeared";
  if (kind === "added" && / came back$/.test(summary)) return "Came back";
  if (kind === "removed" && / disappeared$/.test(summary)) return "Disappeared";
  return summary;
}

function warrantyClass(state) {
  if (state === "soon" || state === "expired") return `row-${state}`;
  return "";
}

function inventoryPref(key, fallback) {
  try {
    const stored = localStorage.getItem(key);
    if (stored === "1") return true;
    if (stored === "0") return false;
  } catch (error) { /* private mode */ }
  return fallback;
}

function setInventoryPref(key, value) {
  try { localStorage.setItem(key, value ? "1" : "0"); } catch (error) { /* private mode */ }
}

function groupInventoryByArea(items) {
  const grouped = new Map();
  const unassigned = [];
  const byId = new Map(items.map((device) => [device.node_id, device]));
  const areaFor = (device) => {
    let current = device;
    const seen = new Set();
    while (current && current.parent_id && byId.has(current.parent_id) && !seen.has(current.node_id)) {
      seen.add(current.node_id);
      current = byId.get(current.parent_id);
    }
    return String((current && current.area) || device.area || "").split(";")[0].trim();
  };
  items.forEach((device) => {
    const area = areaFor(device);
    if (!area) unassigned.push(device);
    else {
      if (!grouped.has(area)) grouped.set(area, []);
      grouped.get(area).push(device);
    }
  });
  const names = Array.from(grouped.keys()).sort((a, b) => a.localeCompare(b, undefined, { sensitivity: "base" }));
  const sections = names.map((name) => ({ name, items: grouped.get(name) }));
  if (unassigned.length) sections.push({ name: "Unassigned", items: unassigned });
  return sections;
}

async function renderInventory() {
  const data = await api("api/inventory");
  const showDisabled = inventoryPref("domino-inventory-disabled", false);
  const groupByArea = inventoryPref("domino-inventory-areas", false);
  const visible = (device) => showDisabled || !device.disabled;
  const hardware = data.devices.filter((device) => device.present && !device.service && visible(device));
  const services = data.devices.filter((device) => device.present && device.service && visible(device));
  const stale = data.devices.filter((device) => !device.present);
  const grouped = hardware.filter((device) => device.kind === "physical_device").length;
  const standalone = hardware.filter((device) => device.kind !== "physical_device").length;
  const rowHtml = (device, options) => {
    const opts = options || {};
    const dismiss = opts.dismiss
      ? ` <button type="button" class="tool dismiss-stale" data-node-id="${esc(device.node_id)}">Dismiss</button>`
      : "";
    return `
    <tr class="${warrantyClass(device.warranty_state)}${device.depth ? " inventory-child" : ""}">
      <td>${device.depth ? "↳ " : ""}<a href="${itemHref(device.node_id)}">${esc(device.name)}</a>${device.kind === "physical_device" ? ` ${chip("physical_device")}` : ""}${device.disabled ? ` ${statusPill("disabled")}` : ""}${device.present ? "" : " <span class=\"meta\">not in the latest refresh</span>"}${dismiss}</td>
      ${opts.hideArea ? "" : `<td>${esc(device.area)}</td>`}
      <td>${esc(device.labels)}</td>
      <td>${esc(manufacturerModel(device))}</td>
      <td class="col-fit">${device.warranty_end ? `<span class="badge ${esc(device.warranty_state)}">${esc(device.warranty_end)}</span>` : ""}</td>
      <td>${esc(device.store)}</td>
      <td class="mono">${esc(device.ip_address)}</td>
      <td class="mono">${esc(device.serial_number)}</td>
    </tr>`;
  };
  const table = (items, empty, options) => {
    const opts = options || {};
    const areaHead = opts.hideArea ? "" : "<th>Area</th>";
    return items.length
      ? `<div class="table-wrap card"><table>
        <thead><tr><th>Device</th>${areaHead}<th>Labels</th><th>Model</th><th class="col-fit">Warranty</th><th>Store</th><th>IP</th><th>Serial</th></tr></thead>
        <tbody>${items.map((device) => rowHtml(device, opts)).join("")}</tbody>
      </table></div>`
      : `<p class="empty">${esc(empty)}</p>`;
  };
  const hardwareHtml = groupByArea
    ? groupInventoryByArea(hardware).map((section) => `
        <section class="inventory-area">
          <h2>${esc(section.name)} · ${esc(deviceCountLabel(section.items.length))}</h2>
          ${table(section.items, "None.", { hideArea: true })}
        </section>`).join("")
    : table(hardware, "No physical hardware in this refresh.");
  page("Inventory", `
    <div class="page-head">
      <div>
        <h1>Purchase and warranty</h1>
        <p class="lede">${esc(hardware.length)} physical devices: ${esc(grouped)} grouped hardware and ${esc(standalone)} standalone HA devices. Services and software stay separate so warranty tracking stays about hardware. Warranties that end within six months are highlighted.</p>
      </div>
      <div class="row-actions">
        ${printButton("inventory")}
        <a class="tool" href="api/inventory.csv">Export CSV</a>
        <button type="button" class="tool" id="import-open">Import CSV</button>
      </div>
    </div>
    <div class="toggle-row">
      <label><input type="checkbox" id="inventory-group-area"${groupByArea ? " checked" : ""}> Group by Area</label>
      <label><input type="checkbox" id="inventory-disabled"${showDisabled ? " checked" : ""}> Show disabled devices</label>
    </div>
    ${hardwareHtml}
    <section class="section inventory-section">
      <h2>Services and software <span class="meta">${esc(services.length)}</span></h2>
      <p class="meta">Home Assistant services, Supervisor add-ons, HomeKit bridges, and other virtual records. They are left out of the physical-device and warranty counts.</p>
      ${table(services, "No service or software records.")}
    </section>
    ${stale.length ? `<section class="section inventory-section">
      <h2>Not in the latest refresh · ${esc(deviceCountLabel(stale.length))}</h2>
      <p class="meta">Devices seen in earlier snapshots that are no longer in Home Assistant.</p>
      <p class="row-actions"><button type="button" class="tool" id="clear-stale">Clear retired records</button></p>
      ${table(stale, "", { dismiss: true })}
    </section>` : ""}
    <section class="section card hidden" id="import-panel">
      <h2>Import</h2>
      <p class="meta">Match a row by node id or by a unique device name. Columns you leave out are kept. A blank cell clears that field.</p>
      <label class="field"><span>CSV</span><textarea id="csv"></textarea></label>
      <button type="button" class="tool accent" id="import-go">Import</button>
      <p id="import-result" class="meta"></p>
    </section>
  `, "inventory");
  document.querySelector("#inventory-group-area").addEventListener("change", (event) => {
    setInventoryPref("domino-inventory-areas", event.target.checked);
    renderInventory();
  });
  document.querySelector("#inventory-disabled").addEventListener("change", (event) => {
    setInventoryPref("domino-inventory-disabled", event.target.checked);
    renderInventory();
  });
  document.querySelector("#import-open").addEventListener("click", () => {
    document.querySelector("#import-panel").classList.remove("hidden");
  });
  document.querySelectorAll(".dismiss-stale").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await api("api/inventory/dismiss", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ node_id: button.dataset.nodeId }),
        });
        renderInventory();
      } catch (error) {
        showError(error.message);
      }
    });
  });
  const clearStale = document.querySelector("#clear-stale");
  if (clearStale) {
    clearStale.addEventListener("click", async () => {
      try {
        await api("api/inventory/dismiss", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ all: true }),
        });
        renderInventory();
      } catch (error) {
        showError(error.message);
      }
    });
  }
  document.querySelector("#import-go").addEventListener("click", async () => {
    const result = document.querySelector("#import-result");
    try {
      const body = await api("api/inventory/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ csv: document.querySelector("#csv").value }),
      });
      const extra = body.unmatched && body.unmatched.length ? ` Unmatched: ${body.unmatched.join(", ")}.` : "";
      result.textContent = `Updated ${body.updated}.${extra}`;
      if (body.updated) route();
    } catch (error) {
      result.textContent = error.message;
    }
  });
}

async function renderPhysical() {
  const data = await api("api/physical");
  const counts = data.counts || {};
  const suggestions = (data.suggestions || []).length
    ? (data.suggestions || []).map((item) => suggestionHtml(item)).join("")
    : `<p class="empty">No pending grouping suggestions.</p>`;
  const groups = (data.groups || []).length
    ? alignedTable([
        { label: "Name", className: "col-main" },
        { label: "Kind", className: "col-kind col-fit" },
        { label: "Records", className: "col-fit" },
        { label: "HA devices", className: "col-context" },
      ], data.groups.map((group) => `<tr>
        <td class="col-main"><a href="${itemHref(group.physical_id)}">${esc(group.name)}</a></td>
        <td class="col-kind col-fit">${chip("physical_device")}</td>
        <td class="col-fit">${esc(group.member_count)}</td>
        <td class="col-context">${(group.members || []).map((member) => `<a href="${itemHref(member.node_id)}">${esc(member.name)}</a>`).join(" · ")}</td>
      </tr>`), "No physical devices are grouped yet.")
    : `<p class="empty">No physical devices are grouped yet. Accept a suggestion, or link two HA device records.</p>`;
  page("Physical devices", `
    <div class="page-head">
      <div>
        <h1>Physical devices</h1>
        <p class="lede">${esc(counts.physical_devices || counts.hardware || 0)} physical devices from ${esc(counts.ha_devices || 0)} HA device records. ${esc(counts.grouped_hardware || counts.grouped || 0)} grouped hardware, ${esc(counts.standalone_ha_devices || counts.ungrouped || 0)} standalone HA devices.${counts.services ? ` ${esc(counts.services)} services and software.` : ""}${counts.stale ? ` ${esc(counts.stale)} not in the latest refresh.` : ""}</p>
      </div>
      <div class="row-actions">
        ${printButton("inventory")}
      </div>
    </div>
    <section class="section card">
      <h2>Suggested groupings <span class="meta">${esc((data.suggestions || []).length)}</span></h2>
      <p class="meta">Domino suggests a group when HA device records share a MAC address or another hardware identifier from the device registry.</p>
      ${suggestions}
    </section>
    <section class="section card">
      <h2>Grouped hardware</h2>
      ${groups}
    </section>
    <section class="section card">
      <h2>Link HA devices</h2>
      <p class="meta">Search by device name, integration, or area, then select two or more HA device records. A raw id still works as a fallback.</p>
      <form id="manual-link" class="stack">
        ${devicePickerHtml({ formId: "manual-link", label: "HA devices", submit: "", multiple: true, exclude: [] })}
        <label class="field"><span>Name (optional)</span><input id="manual-name" type="text"></label>
        <p><button type="submit" class="tool accent">Link</button></p>
      </form>
    </section>
  `, "physical");
  bindGrouping({ kind: "physical_page", node_id: "" }, { physical: null });
  bindDevicePicker("manual-link");
  document.querySelector("#manual-link").addEventListener("submit", async (event) => {
    event.preventDefault();
    const ids = selectedPickerIds("manual-link");
    const raw = ((document.querySelector("#manual-link-raw") || {}).value || "").split(",").map((item) => item.trim()).filter(Boolean);
    raw.forEach((item) => { if (!ids.includes(item)) ids.push(item); });
    const name = document.querySelector("#manual-name").value.trim();
    try {
      const group = await api("api/physical/link", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ device_ids: ids, name: name || undefined }),
      });
      go(`#/item/${encodeURIComponent(group.physical_id)}`);
    } catch (error) {
      showError(error.message);
    }
  });
}

function devicePickerHtml({ formId, label, submit, multiple, exclude }) {
  const excludeAttr = esc((exclude || []).join(","));
  return `<div class="device-picker" data-picker="${esc(formId)}" data-multiple="${multiple ? "1" : "0"}" data-exclude="${excludeAttr}">
    <label class="field"><span>${esc(label)}</span><input class="picker-search" type="search" placeholder="Search by name, integration, or area" autocomplete="off"></label>
    <ul class="picker-results" hidden></ul>
    <div class="picker-chosen"></div>
    <label class="field"><span>Raw HA device id (optional fallback)</span><input id="${esc(formId)}-raw" class="picker-raw" type="text" placeholder="device:…"></label>
    ${submit ? `<button type="submit" class="tool">${esc(submit)}</button>` : ""}
  </div>`;
}

function selectedPickerIds(formId) {
  const root = document.querySelector(`[data-picker="${formId}"]`);
  if (!root) return [];
  return Array.from(root.querySelectorAll("[data-device-id]")).map((item) => item.dataset.deviceId);
}

function bindDevicePicker(formId) {
  const root = document.querySelector(`[data-picker="${formId}"]`);
  if (!root) return;
  const search = root.querySelector(".picker-search");
  const results = root.querySelector(".picker-results");
  const chosen = root.querySelector(".picker-chosen");
  const multiple = root.dataset.multiple === "1";
  const exclude = (root.dataset.exclude || "").split(",").filter(Boolean);
  const selected = new Map();
  const renderChosen = () => {
    chosen.innerHTML = Array.from(selected.values()).map((device) => `
      <button type="button" class="chip" data-device-id="${esc(device.node_id)}">${esc(device.name)} ×</button>
    `).join("");
    chosen.querySelectorAll("[data-device-id]").forEach((button) => {
      button.addEventListener("click", () => {
        selected.delete(button.dataset.deviceId);
        renderChosen();
      });
    });
  };
  const load = async () => {
    const query = new URLSearchParams();
    if (search.value.trim()) query.set("q", search.value.trim());
    if (exclude.length) query.set("exclude", exclude.join(","));
    const data = await api(`api/devices?${query.toString()}`);
    const devices = (data.devices || []).filter((device) => !selected.has(device.node_id));
    results.hidden = !devices.length;
    results.innerHTML = devices.slice(0, 40).map((device) => `
      <li data-id="${esc(device.node_id)}">
        <strong>${esc(device.name)}</strong>
        <span class="meta">${esc([device.integration, device.area, manufacturerModel(device)].filter(Boolean).join(" · "))}</span>
      </li>`).join("");
    results.querySelectorAll("li").forEach((row) => {
      row.addEventListener("click", () => {
        const device = devices.find((item) => item.node_id === row.dataset.id);
        if (!device) return;
        if (!multiple) selected.clear();
        selected.set(device.node_id, device);
        renderChosen();
        results.hidden = true;
        search.value = "";
      });
    });
  };
  search.addEventListener("focus", () => { load().catch((error) => showError(error.message)); });
  search.addEventListener("input", () => { load().catch((error) => showError(error.message)); });
}

async function renderSettings() {
  page("Settings", `
    <div class="page-head"><div><h1>Settings</h1></div></div>
    <div class="columns">
      <article class="card">
        <h2>Share mode</h2>
        <p>IP addresses, MAC addresses and serial numbers are stored, because they are useful on your own network. Share mode masks them wherever they are shown or exported, including names, entity ids, paths and states. The same address always gets the same stand-in, so links still match. A product code such as M2-b7060e or 03A52B is left as written, and so is a dynamic: reference id. The database is unchanged, so turning it off shows the addresses again.</p>
        <button type="button" class="tool" id="privacy-setting" aria-pressed="${status.privacy_mode ? "true" : "false"}">${status.privacy_mode ? "Sharing" : "Share mode"}</button>
      </article>
      <article class="card">
        <h2>Expected offline</h2>
        <p>Label ids, separated by commas. An unavailable entity or device with one of these labels is expected to be offline, not a problem. An entity inherits the labels on its device. The default is occasional.</p>
        <form id="offline-form" class="row-actions">
          <label class="field"><span>Label ids</span><input id="offline-labels" type="text" value="${esc((status.expected_offline_labels || ["occasional"]).join(", "))}" placeholder="occasional"></label>
          <button type="submit" class="tool accent">Save</button>
        </form>
      </article>
      <article class="card">
        <h2>Scheduled refresh</h2>
        <p>Local time, using the browser clock. On demand refresh is the button in the header. The first refresh is a baseline; later ones record what appeared, disappeared or became unavailable.</p>
        <form id="time-form" class="stack">
          <label class="field"><span>Cadence</span>
            <select id="refresh-cadence">
              <option value="daily"${(status.refresh_cadence || "daily") === "daily" ? " selected" : ""}>Daily</option>
              <option value="weekly"${status.refresh_cadence === "weekly" ? " selected" : ""}>Weekly</option>
              <option value="monthly"${status.refresh_cadence === "monthly" ? " selected" : ""}>Monthly</option>
              <option value="manual"${status.refresh_cadence === "manual" ? " selected" : ""}>Manual only</option>
            </select>
          </label>
          <label class="field" id="weekday-field"><span>Day of week</span>
            <select id="refresh-weekday">
              ${["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((day, index) => `<option value="${index}"${String(status.refresh_weekday || "0") === String(index) ? " selected" : ""}>${day}</option>`).join("")}
            </select>
          </label>
          <label class="field" id="monthday-field"><span>Day of month</span>
            <select id="refresh-monthday">
              ${Array.from({ length: 28 }, (_, index) => `<option value="${index + 1}"${String(status.refresh_monthday || "1") === String(index + 1) ? " selected" : ""}>${index + 1}</option>`).join("")}
            </select>
          </label>
          <label class="field"><span>Time</span><input id="refresh-time" type="time" value="${esc(status.refresh_time || "03:00")}"></label>
          <p class="row-actions"><button type="submit" class="tool accent">Save</button></p>
        </form>
      </article>
      <article class="card">
        <h2>Snapshot retention</h2>
        <p>Older refreshes are trimmed after each refresh. The latest snapshot is always kept. Current database size: ${esc(formatBytes(status.database_bytes))}. ${esc(status.snapshot_count || 0)} snapshot${Number(status.snapshot_count) === 1 ? "" : "s"} stored.</p>
        <form id="retention-form" class="stack">
          <label class="field"><span>Keep snapshots</span>
            <select id="snapshot-retention">
              <option value="30"${String(status.snapshot_retention_days) === "30" ? " selected" : ""}>Last 30 days</option>
              <option value="90"${String(status.snapshot_retention_days || "90") === "90" ? " selected" : ""}>Last 90 days</option>
              <option value="365"${String(status.snapshot_retention_days) === "365" ? " selected" : ""}>Last 365 days</option>
              <option value="0"${String(status.snapshot_retention_days) === "0" ? " selected" : ""}>Keep all</option>
            </select>
          </label>
          <p class="row-actions">
            <button type="submit" class="tool accent">Save</button>
            <button type="button" class="tool" id="trim-now">Trim now</button>
          </p>
        </form>
      </article>
    </div>
    <article class="card section">
      <h2>What this app will not do</h2>
      <ul class="list">
        <li>It does not call services, save configuration, or restart Home Assistant.</li>
        <li>It does not log or store the Home Assistant token.</li>
        <li>It does not keep location, camera tokens, or configuration URLs.</li>
      </ul>
    </article>
  `, "settings");
  document.querySelector("#privacy-setting").addEventListener("click", () => togglePrivacy());
  document.querySelector("#offline-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const value = document.querySelector("#offline-labels").value;
    const labels = value.split(/[\s,]+/).map((item) => item.trim()).filter(Boolean);
    try {
      status = await api("api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expected_offline_labels: labels }),
      });
      await loadStatus();
      route();
    } catch (error) {
      showError(error.message);
    }
  });
  const cadence = document.querySelector("#refresh-cadence");
  const syncCadenceFields = () => {
    document.querySelector("#weekday-field").classList.toggle("hidden", cadence.value !== "weekly");
    document.querySelector("#monthday-field").classList.toggle("hidden", cadence.value !== "monthly");
    document.querySelector("#refresh-time").required = cadence.value !== "manual";
  };
  cadence.addEventListener("change", syncCadenceFields);
  syncCadenceFields();
  document.querySelector("#time-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    status = await api("api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        refresh_cadence: document.querySelector("#refresh-cadence").value,
        refresh_weekday: document.querySelector("#refresh-weekday").value,
        refresh_monthday: document.querySelector("#refresh-monthday").value,
        refresh_time: document.querySelector("#refresh-time").value || status.refresh_time || "03:00",
      }),
    });
    await loadStatus();
    route();
  });
  document.querySelector("#retention-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    status = await api("api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ snapshot_retention_days: document.querySelector("#snapshot-retention").value }),
    });
    await loadStatus();
    route();
  });
  document.querySelector("#trim-now").addEventListener("click", async () => {
    try {
      status = await api("api/snapshots/trim", { method: "POST" });
      await loadStatus();
      route();
    } catch (error) {
      showError(error.message);
    }
  });
}

async function togglePrivacy() {
  status = await api("api/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ privacy_mode: !status.privacy_mode }),
  });
  await loadStatus();
  route();
}

async function refreshNow() {
  const button = document.querySelector("#refresh");
  button.disabled = true;
  button.textContent = "Refreshing…";
  try {
    await api("api/refresh", { method: "POST" });
    await loadStatus();
    route();
  } catch (error) {
    showError(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "Refresh";
  }
}

function applyTheme(theme) {
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  try { localStorage.setItem("hsm-theme", theme || ""); } catch (error) { /* private mode */ }
}

async function route() {
  const { parts, params } = parseHash();
  const head = parts[0] || "overview";
  try {
    if (head === "overview") await renderOverview();
    else if (head === "health") await renderHealth();
    else if (head === "loops" && parts[1]) await renderLoop(decodeURIComponent(parts[1]));
    else if (head === "loops") await renderLoops();
    else if (head === "findings") await renderFindings();
    else if (head === "search") await renderSearch(params);
    else if (head === "physical") await renderPhysical();
    else if (head === "whatif") await renderWhatIf(params);
    else if (head === "item" && parts[1]) await renderItem(decodeURIComponent(parts[1]));
    else if (head === "impact" && parts[1]) await renderImpact(decodeURIComponent(parts[1]));
    else if (head === "involved" && parts[1]) await renderInvolved(decodeURIComponent(parts[1]));
    else if (head === "changes") await renderChanges(params);
    else if (head === "inventory") await renderInventory();
    else if (head === "settings") await renderSettings();
    else page("Not found", `<h1>Not found</h1><p class="empty">That page is not part of the map.</p>`);
  } catch (error) {
    page("Problem", `<h1>The map could not be read</h1><p class="empty">${esc(error.message)}</p>`);
  }
}

function bind() {
  document.querySelector("#search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const q = searchInput.value.trim();
    go(q ? `#/search?q=${encodeURIComponent(q)}` : "#/search");
  });
  document.querySelector("#privacy").addEventListener("click", () => togglePrivacy());
  document.querySelector("#refresh").addEventListener("click", () => refreshNow());
  document.querySelector("#theme").addEventListener("click", () => {
    const current = document.documentElement.dataset.theme;
    const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    const effective = current || (prefersDark ? "dark" : "light");
    applyTheme(effective === "dark" ? "light" : "dark");
  });
  window.addEventListener("hashchange", () => route());
}

async function boot() {
  let saved = "";
  try { saved = localStorage.getItem("hsm-theme") || ""; } catch (error) { saved = ""; }
  if (saved === "light" || saved === "dark") applyTheme(saved);
  bind();
  try {
    await loadStatus();
  } catch (error) {
    showError(error.message);
  }
  route();
}

boot();
