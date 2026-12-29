// The editor lives outside the results table so reloads never replace its inputs.
const inventoryUi = { request: 0, loading: false, saving: false, original: null, create: false, error: false };
const inventoryFields = ["device_name", "category", "owner", "location", "status", "notes"];
const statusLabels = new Map([
  ["", "Не задан"], ["active", "В работе"], ["reserved", "В резерве"],
  ["maintenance", "Обслуживание"], ["retired", "Списано"],
]);

function filteredInventory() {
  const query = $("inventorySearch").value.trim().toLowerCase();
  const status = $("inventoryStatusFilter").value;
  const filters = ["category", "owner", "location"].map((key) => {
    const field = "inventory" + key[0].toUpperCase() + key.slice(1) + "Filter";
    return [key, $(field).value.trim().toLowerCase()];
  });
  return state.inventory.filter((card) => {
    const text = ["ip", "mac", "hostname", ...inventoryFields].map((k) => card[k]).join(" ");
    return text.toLowerCase().includes(query)
      && (!status || (card.status || "empty") === status)
      && filters.every(([key, value]) => (card[key] || "").toLowerCase().includes(value));
  });
}

function renderInventory() {
  const all = state.inventory;
  const devices = filteredInventory();
  $("statTotal").textContent = all.length;
  $("statActive").textContent = all.filter((d) => d.status === "active").length;
  $("statService").textContent = all.filter((d) => d.status === "maintenance").length;
  $("statUnassigned").textContent = all.filter((d) => !d.owner).length;
  $("inventoryCount").textContent = `Показано ${devices.length} из ${all.length}`;
  $("inventoryRefreshBtn").disabled = inventoryUi.loading;
  for (const id of ["inventoryExportBtn", "inventoryCsvBtn"]) {
    $(id).disabled = inventoryUi.loading || !devices.length;
  }
  const chips = [...$("extraFilters").querySelectorAll("input")].filter((f) => f.value.trim()).length;
  $("inventoryFilterBtn").textContent = chips ? `Фильтры (${chips})` : "Фильтры";
  const body = $("inventoryRows");
  if (!devices.length) {
    const message = inventoryUi.loading ? "Загрузка…" : inventoryUi.error ?
      "Не удалось загрузить инвентарь." : all.length ?
      "Нет совпадений. Попробуйте сбросить фильтры." : "Инвентарь пуст. Нажмите «+ Устройство», чтобы добавить первую карточку.";
    body.innerHTML = `<tr><td class="empty" colspan="6">${message}</td></tr>`;
    return;
  }
  body.innerHTML = devices.map((device) => {
    const name = device.device_name || device.hostname || "Без названия";
    const status = statusLabels.has(device.status) ? device.status : "";
    return `<tr>
      <td><strong>${escapeHtml(name)}</strong><small>${escapeHtml(device.category || "Тип не указан")}</small></td>
      <td class="address">${escapeHtml(device.ip)}<small>${escapeHtml(device.mac || "—")}</small></td>
      <td>${escapeHtml(device.owner || "Не назначен")}<small>${escapeHtml(device.location || "—")}</small></td>
      <td><span class="status-tag ${status}">${escapeHtml(statusLabels.get(device.status || "") || device.status)}</span></td>
      <td>${device.last_seen ? escapeHtml(formatDate(device.last_seen)) : "Вручную"}
        <small>Обнаружений · ${escapeHtml(device.seen_count ?? 0)}</small></td>
      <td><button type="button" class="edit-card" data-key="${escapeHtml(device.key)}"
        aria-label="Изменить ${escapeHtml(name)} · ${escapeHtml(device.ip)}">Изменить</button></td>
    </tr>`;
  }).join("");
}

async function loadInventory(message = "") {
  const request = ++inventoryUi.request;
  inventoryUi.loading = true;
  $("inventoryMessage").textContent = "";
  renderInventory();
  try {
    const data = await getJson("/api/inventory");
    if (request !== inventoryUi.request) return;
    if (!Array.isArray(data.devices)) throw new Error("Проверьте формат инвентаря.");
    state.inventory = data.devices;
    inventoryUi.error = false;
    $("inventoryMessage").textContent = typeof message === "string" ? message : "";
  } catch (error) {
    if (request !== inventoryUi.request) return;
    state.inventory = [];
    inventoryUi.error = true;
    $("inventoryMessage").textContent = error.message;
  } finally {
    if (request === inventoryUi.request) {
      inventoryUi.loading = false;
      renderInventory();
    }
  }
}

function openInventoryCard(card = null) {
  const form = $("cardForm");
  inventoryUi.create = !card;
  inventoryUi.original = card || {};
  $("cardTitle").textContent = card ? "Карточка устройства" : "Новое устройство";
  const options = new Map(statusLabels);
  if (card?.status && !options.has(card.status)) options.set(card.status, card.status);
  form.elements.status.replaceChildren(...[...options].map(([key, label]) => new Option(label, key)));
  for (const key of ["ip", "mac", ...inventoryFields]) {
    const field = form.elements.namedItem(key);
    field.value = card?.[key] || "";
    if (key === "ip" || key === "mac") field.readOnly = !!card;
  }
  $("cardSeen").textContent = card?.first_seen ?
    `Первое обнаружение · ${formatDate(card.first_seen)}` : "";
  $("cardError").textContent = "";
  $("inventoryDialog").showModal();
  form.elements.namedItem(card ? "device_name" : "ip").focus();
}

function cardChanges() {
  const original = inventoryUi.original;
  const data = Object.fromEntries(new FormData($("cardForm")));
  if (inventoryUi.create) return { ...data, create: true };
  const payload = { key: original.key, base: {} };
  for (const key of inventoryFields) {
    if (data[key] === (original[key] || "")) continue;
    payload[key] = data[key];
    payload.base[key] = original[key] || "";
  }
  return payload;
}

function discardCard() {
  if (inventoryUi.saving) return;
  const changes = cardChanges();
  const dirty = inventoryUi.create ?
    Object.values(changes).some((value) => typeof value === "string" && value) :
    Object.keys(changes.base).length > 0;
  if (!dirty || confirm("Закрыть карточку без сохранения изменений?")) $("inventoryDialog").close();
}

async function saveInventoryCard(event) {
  event.preventDefault();
  if (inventoryUi.saving) return;
  const payload = cardChanges();
  if (!inventoryUi.create && !Object.keys(payload.base).length) {
    $("inventoryDialog").close();
    return;
  }
  inventoryUi.saving = true;
  $("cardError").textContent = "";
  for (const field of $("cardForm").elements) field.disabled = true;
  try {
    const { device } = await postJson("/api/inventory-item", payload);
    $("inventoryDialog").close();
    const neighbor = findDeviceByIp(device.ip);
    if (neighbor && (!device.mac || device.mac === neighbor.mac) && "device_name" in payload) {
      neighbor.device_name = device.device_name;
      neighbor.name_source = device.name_source;
      renderResult(state.lastResult);
      if (state.activeNeighborIp === device.ip) renderNeighborInspector(neighbor);
    }
    loadInventory(`Карточка сохранена · ${device.ip}`);
  } catch (error) {
    $("cardError").textContent = error.message;
  } finally {
    inventoryUi.saving = false;
    for (const field of $("cardForm").elements) field.disabled = false;
  }
}

function initInventory() {
  $("inventoryRefreshBtn").addEventListener("click", () => loadInventory());
  $("inventoryAddBtn").addEventListener("click", () => openInventoryCard());
  $("inventoryFilterBtn").addEventListener("click", () => {
    const extra = $("extraFilters");
    extra.hidden = !extra.hidden;
    $("inventoryFilterBtn").setAttribute("aria-expanded", String(!extra.hidden));
  });
  const filters = document.querySelectorAll(".inventory-toolbar input, .inventory-toolbar select");
  filters.forEach((element) => element.addEventListener("input", renderInventory));
  $("inventoryResetBtn").addEventListener("click", () => {
    filters.forEach((field) => { field.value = ""; });
    renderInventory();
  });
  $("inventoryRows").addEventListener("click", (event) => {
    const button = event.target.closest(".edit-card");
    if (!button) return;
    const card = state.inventory.find((d) => d.key === button.dataset.key);
    if (card) openInventoryCard(card);
  });
  $("cardForm").addEventListener("submit", saveInventoryCard);
  $("cardCancel").addEventListener("click", discardCard);
  $("inventoryDialog").addEventListener("cancel", (event) => {
    event.preventDefault();
    discardCard();
  });
  $("inventoryExportBtn").addEventListener("click", () =>
    download("inventory-export.json", prettyJson({ devices: filteredInventory() }), "application/json"));
  $("inventoryCsvBtn").addEventListener("click", () => {
    const columns = ["ip", "mac", "hostname", ...inventoryFields, "first_seen", "last_seen", "seen_count"];
    downloadCsv("inventory.csv", [columns, ...filteredInventory().map((d) => columns.map((key) => d[key]))]);
  });
}
