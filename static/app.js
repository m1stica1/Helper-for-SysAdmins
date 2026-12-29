const state = {
  lastResult: null,
  inventory: [],
  history: [],
  profiles: [],
  scanning: false,
  selectedNeighborIps: new Set(),
  activeNeighborIp: null,
  scanSort: { key: "ip", dir: "asc" },
};

const viewMeta = {
  scanner: ["Сканирование сети", "Обзор устройств в локальной сети."],
  inventory: ["Инвентарь", "Устройства, их владельцы, размещение и история обнаружений."],
  history: ["Журнал", "История запусков сканирования и сохраненные снимки сети."],
  diagnostics: ["Диагностика", "Ping, трассировка, DNS и проверка TCP-портов."],
  subnet: ["Подсети", "Расчет адресного пространства и маски сети."],
  system: ["Система", "Локальные адреса и ARP-таблица."],
  handbook: ["Справочник", "Быстрые команды для работы администратора."],
};

const $ = (id) => document.getElementById(id);

function applyTheme(theme) {
  const nextTheme = theme === "light" ? "light" : "dark";
  document.documentElement.dataset.theme = nextTheme;
  try { localStorage.setItem("helper-theme", nextTheme); } catch { /* Storage is optional. */ }
  $("themeToggleText").textContent = nextTheme === "dark" ? "Темная" : "Светлая";
  $("themeToggle").setAttribute("aria-pressed", String(nextTheme === "dark"));
}

function initTheme() {
  try { applyTheme(localStorage.getItem("helper-theme") || "dark"); } catch { applyTheme("dark"); }
}

function toggleTheme() {
  const current = document.documentElement.dataset.theme || "dark";
  applyTheme(current === "dark" ? "light" : "dark");
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function updateClock() {
  $("clock").textContent = new Intl.DateTimeFormat("ru-RU", {
    dateStyle: "short",
    timeStyle: "medium",
  }).format(new Date());
}

function showView(view) {
  document.querySelectorAll(".view").forEach((node) => node.classList.remove("active"));
  document.querySelectorAll("nav a").forEach((node) => {
    node.classList.remove("active");
    if (node.dataset.view === view) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  });

  $(`${view}View`).classList.add("active");
  document.querySelector(`nav a[data-view="${view}"]`).classList.add("active");
  $("pageTitle").textContent = viewMeta[view][0];
  $("pageSubtitle").textContent = viewMeta[view][1];

  if (view === "system" && !$("systemOutput").textContent.trim()) {
    loadSystem();
  }
  if (view === "inventory") {
    loadInventory();
  }
  if (view === "history") {
    loadHistory();
  }
}

function prettyJson(data) {
  return JSON.stringify(data, null, 2);
}

function setOutput(id, value) {
  $(id).textContent = typeof value === "string" ? value : prettyJson(value);
}

async function requestJson(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("Сервер недоступен. Проверьте, запущено ли приложение.");
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Запрос не выполнен.");
  return data;
}

function getJson(url) {
  return requestJson(url);
}

function postJson(url, payload) {
  return requestJson(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

function postTool(tool, payload) {
  return postJson(`/api/tools/${tool}`, payload);
}

function setScanning(scanning) {
  state.scanning = scanning;
  $("scanBtn").disabled = scanning;
  $("refreshBtn").disabled = scanning;
  $("scanBtn").textContent = scanning ? "Сканирование..." : "▶ Сканировать";
}

function formatDate(value) {
  if (!value || !Number.isFinite(Date.parse(value))) return "—";
  return new Intl.DateTimeFormat("ru-RU", {
    dateStyle: "short",
    timeStyle: "medium",
  }).format(new Date(value));
}

function formatPorts(openPorts = []) {
  return openPorts.length ? openPorts.map((port) => `tcp/${port}`).join(", ") : "-";
}

function formatNeighborPort(device) {
  return formatPorts(device.open_ports || []);
}

function ipSortValue(value) {
  const parts = String(value || "").split(".").map((part) => Number(part));
  if (parts.length !== 4 || parts.some((part) => Number.isNaN(part))) return 0;
  return parts.reduce((sum, part) => (sum * 256) + part, 0);
}

function deviceIdentity(device) {
  return device.device_name || device.hostname || "";
}

function sortDevices(devices) {
  const { key, dir } = state.scanSort;
  const direction = dir === "desc" ? -1 : 1;
  return [...devices].sort((left, right) => {
    if (key === "ip") return (ipSortValue(left.ip) - ipSortValue(right.ip)) * direction;
    const values = {
      mac: [left.mac || "", right.mac || ""],
      identity: [deviceIdentity(left), deviceIdentity(right)],
      port: [formatNeighborPort(left), formatNeighborPort(right)],
    }[key] || [left.ip || "", right.ip || ""];
    return values[0].localeCompare(values[1], "ru", { numeric: true, sensitivity: "base" }) * direction;
  });
}

function getFilteredScanDevices() {
  const result = state.lastResult;
  if (!result) return [];

  const text = $("scanFilterText").value.trim().toLowerCase();
  const port = Number($("scanFilterPort").value);
  const mode = $("scanFilterMode").value;

  const filtered = (result.devices || []).filter((device) => {
    const haystack = [
      device.ip,
      device.device_name,
      device.hostname,
      device.mac,
      device.name_source,
      ...(device.open_ports || []),
    ].join(" ").toLowerCase();
    const textMatch = !text || haystack.includes(text);
    const portMatch = !port || (device.open_ports || []).includes(port);
    const modeMatch =
      mode === "all" ||
      (mode === "withPorts" && (device.open_ports || []).length > 0) ||
      (mode === "named" && device.device_name) ||
      (mode === "unnamed" && !device.device_name);
    return textMatch && portMatch && modeMatch;
  });
  return sortDevices(filtered);
}

function findDeviceByIp(ip) {
  return (state.lastResult?.devices || []).find((device) => device.ip === ip);
}

function selectedNeighborDevices() {
  return [...state.selectedNeighborIps]
    .map((ip) => findDeviceByIp(ip))
    .filter(Boolean);
}

function updateSortHeaders() {
  document.querySelectorAll(".sort-header").forEach((button) => {
    const active = button.dataset.sort === state.scanSort.key;
    button.classList.toggle("sorted", active);
    button.classList.toggle("desc", active && state.scanSort.dir === "desc");
  });
}

function updateNeighborSelectionUi() {
  const visibleDevices = getFilteredScanDevices();
  const visibleIps = new Set(visibleDevices.map((device) => device.ip));
  for (const ip of [...state.selectedNeighborIps]) {
    if (!visibleIps.has(ip)) state.selectedNeighborIps.delete(ip);
  }

  document.querySelectorAll("#devices tr[data-ip]").forEach((row) => {
    const selected = state.selectedNeighborIps.has(row.dataset.ip);
    row.classList.toggle("selected", selected);
    row.classList.toggle("active-neighbor", row.dataset.ip === state.activeNeighborIp);
    const checkbox = row.querySelector('input[type="checkbox"]');
    if (checkbox) checkbox.checked = selected;
  });

  const selectedVisibleCount = [...state.selectedNeighborIps].filter((ip) => visibleIps.has(ip)).length;
  const selectAll = $("neighborSelectAll");
  selectAll.disabled = visibleDevices.length === 0;
  selectAll.checked = visibleDevices.length > 0 && selectedVisibleCount === visibleDevices.length;
  selectAll.indeterminate = selectedVisibleCount > 0 && selectedVisibleCount < visibleDevices.length;

  const selectedCount = state.selectedNeighborIps.size;
  $("neighborSelectedCount").textContent = `Выбрано ${selectedCount}`;
  ["neighborInspectBtn", "neighborNameBtn", "neighborPingBtn", "neighborCopyBtn"].forEach((id) => {
    $(id).disabled = selectedCount === 0;
  });
}

function renderNeighborInspector(device) {
  if (!device) {
    $("neighborInspector").hidden = true;
    state.activeNeighborIp = null;
    updateNeighborSelectionUi();
    return;
  }

  state.activeNeighborIp = device.ip;
  $("neighborInspector").hidden = false;
  $("neighborInspectorTitle").textContent = deviceIdentity(device) || device.ip;
  $("neighborInspectorMeta").textContent = `${device.ip} · ${device.hostname || "hostname не найден"}`;
  $("neighborIdentityInput").value = device.device_name || "";
  $("neighborInspectorMac").textContent = device.mac || "-";
  $("neighborInspectorPorts").textContent = formatPorts(device.open_ports || []);
  $("neighborInspectorSeen").textContent = formatDate(device.last_seen);
  updateNeighborSelectionUi();
}

function renderResult(result) {
  if (state.lastResult !== result) {
    state.selectedNeighborIps.clear();
    state.activeNeighborIp = null;
    $("neighborInspector").hidden = true;
  }
  state.lastResult = result;
  const allDevices = result.devices || [];
  const devices = getFilteredScanDevices();
  if (state.activeNeighborIp && !devices.some((d) => d.ip === state.activeNeighborIp)) {
    renderNeighborInspector(null);
  }
  const openPortCount = allDevices.reduce((sum, item) => sum + (item.open_ports || []).length, 0);
  const completion = result.hostCount ? Math.round((allDevices.length / result.hostCount) * 100) : 0;

  $("activeCount").textContent = allDevices.length;
  $("hostCount").textContent = result.hostCount || 0;
  $("openPortCount").textContent = openPortCount;
  $("duration").textContent = `${result.durationSeconds || 0} c`;
  $("scanTitle").textContent = `Сканирование ${result.cidr}`;
  $("scanMeta").textContent = `Активных устройств: ${allDevices.length}. Проверено адресов: ${result.hostCount}.`;
  $("scanFilterCount").textContent = `${devices.length} из ${allDevices.length} устройств`;
  $("scanError").textContent = "";
  $("ring").style.background = `conic-gradient(var(--teal) ${Math.max(completion, 6) * 3.6}deg, var(--line) 0deg)`;
  updateSortHeaders();

  const body = $("devices");
  if (!devices.length) {
    body.innerHTML = '<tr><td colspan="5" class="empty">Активные устройства не найдены</td></tr>';
    updateNeighborSelectionUi();
    return;
  }

  body.innerHTML = devices
    .map((device) => {
      const identity = device.device_name || device.hostname || "-";
      const identitySource = {
        manual_ip: "закреплено за IP",
        manual_mac: "закреплено за MAC",
        netbios: "NetBIOS",
        dns: "DNS",
      }[device.name_source] || "нет имени";
      const selectedClass = state.selectedNeighborIps.has(device.ip) ? " selected" : "";
      const activeClass = device.ip === state.activeNeighborIp ? " active-neighbor" : "";
      return `
        <tr data-ip="${escapeHtml(device.ip)}" class="${selectedClass}${activeClass}">
          <td class="neighbor-check-cell"><input type="checkbox" aria-label="Выбрать ${escapeHtml(device.ip)}" ${state.selectedNeighborIps.has(device.ip) ? "checked" : ""} /></td>
          <td>${escapeHtml(device.mac || "-")}</td>
          <td><strong>${escapeHtml(device.ip)}</strong></td>
          <td>
            <div class="identity-cell">
              <strong>${escapeHtml(identity)}</strong>
              <small>${escapeHtml(identitySource)}</small>
            </div>
          </td>

          <td><span class="port-list">${escapeHtml(formatNeighborPort(device))}</span></td>
        </tr>
      `;
    })
    .join("");
  updateNeighborSelectionUi();
}

function renderProfiles(selectedId = state.profiles[0]?.id || "") {
  const select = $("profileSelect");
  select.replaceChildren(new Option("＋ Новый профиль", ""),
    ...state.profiles.map((profile) => new Option(profile.name, profile.id)));
  applyProfile(selectedId);
}

function selectedProfile() {
  return state.profiles.find((profile) => profile.id === $("profileSelect").value);
}

function applyProfile(profileId = $("profileSelect").value) {
  const profile = state.profiles.find((item) => item.id === profileId);
  $("deleteProfileBtn").disabled = !profile;
  $("profileSelect").value = profileId;
  if (!profile) {
    $("profileName").value = "";
    return;
  }
  $("profileName").value = profile.name || "";
  $("cidr").value = profile.cidr || "";
  $("ports").value = (profile.ports || []).join(", ");
  $("timeout").value = profile.timeoutMs || 700;
  $("concurrency").value = profile.concurrency || 96;
}

async function loadProfiles() {
  try {
    const data = await getJson("/api/profiles");
    state.profiles = data.profiles || [];
    renderProfiles();
  } catch (error) {
    $("scanError").textContent = error.message;
  }
}

async function saveCurrentProfile() {
  try {
    const current = selectedProfile();
    const data = await postJson("/api/profile", {
      id: current?.id || "",
      name: $("profileName").value.trim(),
      cidr: $("cidr").value.trim(),
      ports: $("ports").value.trim(),
      timeoutMs: Number($("timeout").value),
      concurrency: Number($("concurrency").value),
    });
    state.profiles = data.profiles || [];
    renderProfiles(data.profile.id);
    $("scanError").textContent = "";
  } catch (error) {
    $("scanError").textContent = error.message;
  }
}

async function deleteCurrentProfile() {
  const current = selectedProfile();
  if (!current) return;
  if (!confirm(`Удалить профиль "${current.name}"?`)) return;

  try {
    const data = await postJson("/api/profile-delete", { id: current.id });
    state.profiles = data.profiles || [];
    renderProfiles();
    $("scanError").textContent = "";
  } catch (error) {
    $("scanError").textContent = error.message;
  }
}

function firstSelectedNeighbor() {
  const devices = selectedNeighborDevices();
  return devices[0] || null;
}

function openSelectedNeighborInspector(focusIdentity = false) {
  const device = firstSelectedNeighbor();
  if (!device) return;
  renderNeighborInspector(device);
  if (focusIdentity) $("neighborIdentityInput").focus();
}

async function saveNeighborIdentity() {
  const device = state.activeNeighborIp ? findDeviceByIp(state.activeNeighborIp) : firstSelectedNeighbor();
  if (!device) return;

  const button = $("neighborSaveIdentityBtn");
  button.disabled = true;
  try {
    const name = $("neighborIdentityInput").value.trim();
    const response = await fetch("/api/device-name", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ip: device.ip, mac: device.mac || "", name }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Не удалось сохранить название.");

    device.device_name = name || null;
    device.name_source = data.device?.name_source || null;
    renderResult(state.lastResult);
    renderNeighborInspector(device);
  } catch (error) {
    $("scanError").textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

function pingSelectedNeighbor() {
  const device = firstSelectedNeighbor();
  if (!device) return;
  $("pingHost").value = device.ip;
  location.hash = "diagnostics";
  requestAnimationFrame(() => $("pingHost").focus());
}

async function copySelectedNeighbors() {
  const lines = selectedNeighborDevices().map((device) => [
    device.ip,
    device.mac || "-",
    deviceIdentity(device) || "-",
    formatNeighborPort(device),
  ].join("\t"));
  if (!lines.length) return;
  try {
    await navigator.clipboard.writeText(lines.join("\n"));
    $("neighborSelectedCount").textContent = `Скопировано ${lines.length}`;
  } catch (error) {
    $("scanError").textContent = "Не удалось скопировать в буфер обмена.";
  }
}

async function runScan() {
  if (state.scanning) return;

  setScanning(true);
  $("scanTitle").textContent = "Идет сканирование";
  $("scanMeta").textContent = "Проверка может занять до нескольких минут.";
  $("scanError").textContent = "";

  try {
    const response = await fetch("/api/scan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        cidr: $("cidr").value.trim(),
        ports: $("ports").value.trim(),
        timeoutMs: Number($("timeout").value),
        concurrency: Number($("concurrency").value),
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Не удалось выполнить сканирование.");
    renderResult(data);
    loadInventory();
    loadHistory();
  } catch (error) {
    $("scanTitle").textContent = "Ошибка";
    $("scanMeta").textContent = "Сканирование не выполнено.";
    $("scanError").textContent = error.message;
  } finally {
    setScanning(false);
  }
}

function download(filename, content, type) {
  const blob = new Blob([content], { type });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function exportJson() {
  if (!state.lastResult) return;
  download("network-scan.json", prettyJson({ ...state.lastResult, devices: getFilteredScanDevices() }), "application/json");
}

function exportCsv() {
  if (!state.lastResult) return;
  const rows = [["mac", "ip", "identity", "hostname", "open_ports", "latency_ms", "last_seen"]];
  for (const device of getFilteredScanDevices()) {
    rows.push([
      device.mac || "",
      device.ip || "",
      device.device_name || "",
      device.hostname || "",
      (device.open_ports || []).join(" "),
      device.latency_ms ?? "",
      device.last_seen || "",
    ]);
  }
  downloadCsv("network-neighbors.csv", rows);
}

function downloadCsv(filename, rows) {
  const quote = (value) => {
    const cell = String(value ?? "");
    const safe = /^[\s\uFEFF]*[=+@-]/.test(cell) ? "'" + cell : cell;
    return '"' + safe.replaceAll('"', '""') + '"';
  };
  const csv = rows.map((row) => row.map(quote).join(",")).join("\r\n");
  download(filename, "\uFEFF" + csv, "text/csv;charset=utf-8");
}

function resetScanFilters() {
  $("scanFilterText").value = "";
  $("scanFilterPort").value = "";
  $("scanFilterMode").value = "all";
  if (state.lastResult) renderResult(state.lastResult);
}

async function loadDefaults() {
  const data = await getJson("/api/defaults");
  state.demo = data.demo;
  $("localAddress").textContent = location.host;
  $("demoBanner").hidden = !data.demo;
  if (data.demo) {
    for (const id of ["scanBtn", "refreshBtn", "pingBtn", "traceBtn", "dnsBtn", "portBtn", "systemBtn", "arpBtn"]) {
      $(id).disabled = true;
    }
    $("scanTitle").textContent = "Деморежим";
    $("scanMeta").textContent = "Сетевые команды отключены.";
    $("systemOutput").textContent = "Сведения о системе недоступны в деморежиме.";
  }
  $("cidr").value = data.cidr;
  $("ports").value = data.ports.join(", ");
  $("pingHost").value = data.cidr.split("/")[0].replace(/\.0$/, ".1");
  $("traceHost").value = $("pingHost").value;
  $("portHost").value = $("pingHost").value;
  $("subnetCidr").value = data.cidr;
}

async function runTool(outputId, tool, payload) {
  setOutput(outputId, "Выполняется...");
  try {
    const data = await postTool(tool, payload);
    if (tool === "subnet") {
      const pairs = [
        ["Подсеть", data.cidr], ["Версия", "IPv" + data.ipVersion],
        ["Всего адресов", data.totalAddresses], ["Адресов узлов", data.usableHosts],
        ["Первый узел", data.firstHost], ["Последний узел", data.lastHost],
        ["Маска сети", data.netmask], ["Обратная маска", data.wildcard],
        ["Адрес сети", data.network],
        data.broadcast ? ["Broadcast", data.broadcast] : ["Последний адрес", data.lastAddress],
      ];
      $(outputId).innerHTML = pairs.map(([label, value]) =>
        `<div><span>${label}</span><strong>${escapeHtml(value)}</strong></div>`).join("");
    } else if ("output" in data) {
      setOutput(outputId, data.output || "(нет вывода)");
    } else {
      setOutput(outputId, data);
    }
  } catch (error) {
    setOutput(outputId, error.message);
  }
}

async function loadSystem() {
  setOutput("systemOutput", "Загрузка...");
  try {
    const response = await fetch("/api/tools/system");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Ошибка загрузки.");
    setOutput("systemOutput", data);
  } catch (error) {
    setOutput("systemOutput", error.message);
  }
}

async function loadArp() {
  await runTool("systemOutput", "arp", {});
}

$("scanBtn").addEventListener("click", runScan);
$("refreshBtn").addEventListener("click", runScan);
$("csvBtn").addEventListener("click", exportCsv);
$("jsonBtn").addEventListener("click", exportJson);
$("profileSelect").addEventListener("change", () => applyProfile());
$("applyProfileBtn").addEventListener("click", () => applyProfile());
$("saveProfileBtn").addEventListener("click", saveCurrentProfile);
$("deleteProfileBtn").addEventListener("click", deleteCurrentProfile);
$("scanFilterText").addEventListener("input", () => state.lastResult && renderResult(state.lastResult));
$("scanFilterPort").addEventListener("input", () => state.lastResult && renderResult(state.lastResult));
$("scanFilterMode").addEventListener("change", () => state.lastResult && renderResult(state.lastResult));
$("scanFilterResetBtn").addEventListener("click", resetScanFilters);
initInventory();
initHistory();
function navigate() {
  const view = location.hash.slice(1);
  showView(Object.hasOwn(viewMeta, view) ? view : (state.demo ? "inventory" : "scanner"));
}
window.addEventListener("hashchange", navigate);
$("devices").addEventListener("click", (event) => {
  const row = event.target.closest("tr[data-ip]");
  if (!row) return;

  if (event.target.matches('input[type="checkbox"]')) {
    if (event.target.checked) {
      state.selectedNeighborIps.add(row.dataset.ip);
    } else {
      state.selectedNeighborIps.delete(row.dataset.ip);
    }
    updateNeighborSelectionUi();
    return;
  }

  state.selectedNeighborIps.add(row.dataset.ip);
  renderNeighborInspector(findDeviceByIp(row.dataset.ip));
});
$("devices").addEventListener("keydown", (event) => {
  if (event.key !== "Enter") return;
  const row = event.target.closest("tr[data-ip]");
  if (row) renderNeighborInspector(findDeviceByIp(row.dataset.ip));
});
document.querySelectorAll(".sort-header").forEach((button) => {
  button.addEventListener("click", () => {
    const key = button.dataset.sort;
    state.scanSort = {
      key,
      dir: state.scanSort.key === key && state.scanSort.dir === "asc" ? "desc" : "asc",
    };
    if (state.lastResult) renderResult(state.lastResult);
  });
});
$("neighborSelectAll").addEventListener("change", (event) => {
  for (const device of getFilteredScanDevices()) {
    if (event.target.checked) {
      state.selectedNeighborIps.add(device.ip);
    } else {
      state.selectedNeighborIps.delete(device.ip);
    }
  }
  updateNeighborSelectionUi();
});
$("neighborInspectBtn").addEventListener("click", () => openSelectedNeighborInspector(false));
$("neighborNameBtn").addEventListener("click", () => openSelectedNeighborInspector(true));
$("neighborPingBtn").addEventListener("click", pingSelectedNeighbor);
$("neighborCopyBtn").addEventListener("click", copySelectedNeighbors);
$("neighborSaveIdentityBtn").addEventListener("click", saveNeighborIdentity);
$("neighborCloseInspectorBtn").addEventListener("click", () => renderNeighborInspector(null));
$("neighborIdentityInput").addEventListener("keydown", (event) => {
  if (event.key === "Enter") saveNeighborIdentity();
});
$("pingBtn").addEventListener("click", () => runTool("pingOutput", "ping", {
  host: $("pingHost").value,
  count: Number($("pingCount").value),
}));
$("traceBtn").addEventListener("click", () => runTool("traceOutput", "trace", {
  host: $("traceHost").value,
}));
$("dnsBtn").addEventListener("click", () => runTool("dnsOutput", "dns", {
  host: $("dnsHost").value,
}));
$("portBtn").addEventListener("click", () => runTool("portOutput", "ports", {
  host: $("portHost").value,
  ports: $("portList").value,
}));
$("subnetBtn").addEventListener("click", () => runTool("subnetOutput", "subnet", {
  cidr: $("subnetCidr").value,
}));
$("systemBtn").addEventListener("click", loadSystem);
$("arpBtn").addEventListener("click", loadArp);
$("themeToggle").addEventListener("click", toggleTheme);

initTheme();
updateClock();
setInterval(updateClock, 1000);
$("subnetCidr").addEventListener("keydown", (event) => {
  if (event.key === "Enter") $("subnetBtn").click();
});
loadDefaults().catch((error) => { $("scanError").textContent = error.message; })
  .finally(() => { navigate(); loadProfiles(); });
