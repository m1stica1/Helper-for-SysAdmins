// Classic script. app.js supplies state, API helpers and the startup call.
const journal = { selected: null, request: 0, busy: "", refreshAfterClear: false };

function historyDate(value) {
  return value && Number.isFinite(Date.parse(value)) ? formatDate(value) : String(value || "—");
}

function getFilteredHistory() {
  const query = $("historySearch").value.trim().toLowerCase();
  if (!query) return state.history;
  return state.history.filter((scan) => {
    const fields = [
      scan.cidr, scan.scannedAt, historyDate(scan.scannedAt), scan.durationSeconds,
      scan.activeCount, scan.openPortTotal, scan.ports,
    ];
    if (fields.join(" ").toLowerCase().includes(query)) return true;
    return Array.isArray(scan.devices) && scan.devices.some((device) =>
      [device?.ip, device?.device_name, device?.hostname, device?.mac, device?.open_ports]
        .join(" ").toLowerCase().includes(query)
    );
  });
}

function showHistoryDetails(scan) {
  journal.selected = scan || null;
  $("historyDetails").textContent = scan ? prettyJson(scan) : "";
  for (const button of $("historyRows").querySelectorAll(".history-open-btn")) {
    const selected = state.history[Number(button.dataset.index)] === scan;
    button.setAttribute("aria-pressed", String(selected));
    button.closest("tr").classList.toggle("selected", selected);
  }
}

function renderHistory() {
  const scans = getFilteredHistory();
  const total = state.history.length;
  $("historyCount").textContent = `Показано ${scans.length} из ${total}`;
  $("historyRefreshBtn").disabled = !!journal.busy;
  $("historyExportBtn").disabled = !!journal.busy || !scans.length;
  $("historyClearBtn").disabled = !!journal.busy || !total;
  $("historyRows").setAttribute("aria-busy", String(!!journal.busy));

  if (!scans.length) {
    const message = journal.busy ? "Загрузка…" : total ? "Нет совпадений" : "Нет записей для показа";
    $("historyRows").innerHTML = `<tr><td colspan="6" class="empty">${message}</td></tr>`;
    showHistoryDetails(null);
    return;
  }

  // Legacy IDs were timestamps with one-second precision. Address the actual
  // record in this response, even if another row has the same ID.
  $("historyRows").innerHTML = scans.map((scan) => {
    const index = state.history.indexOf(scan);
    const date = historyDate(scan.scannedAt);
    const ports = Array.isArray(scan.ports) ? scan.ports.join(", ") : "";
    const label = `Открыть запись №${index + 1}, ${date}, ${scan.cidr || ""}`;
    return `<tr>
      <td>${escapeHtml(date)}</td>
      <td><strong>${escapeHtml(scan.cidr || "—")}</strong><small>${escapeHtml(ports)}</small></td>
      <td>${escapeHtml(scan.activeCount ?? 0)} / ${escapeHtml(scan.hostCount ?? 0)}</td>
      <td>${escapeHtml(scan.openPortTotal ?? 0)}</td>
      <td>${escapeHtml(scan.durationSeconds ?? 0)} с</td>
      <td><button class="history-open-btn" type="button" data-index="${index}"
        aria-label="${escapeHtml(label)}" aria-controls="historyDetails">Открыть</button></td>
    </tr>`;
  }).join("");
  showHistoryDetails(scans.includes(journal.selected) ? journal.selected : scans[0]);
}

async function loadHistory() {
  if (journal.busy === "clear") {
    journal.refreshAfterClear = true;
    return;
  }
  const request = ++journal.request;
  journal.busy = "load";
  $("historyMessage").textContent = "Загружаем журнал…";
  renderHistory();
  try {
    const data = await getJson("/api/history");
    if (request !== journal.request) return;
    if (!Array.isArray(data?.scans) || data.scans.some((s) => !s || typeof s !== "object" || Array.isArray(s))) {
      throw new Error("Сервер вернул некорректный журнал.");
    }
    const previous = journal.selected;
    state.history = data.scans;
    if (previous) {
      const matches = data.scans.filter((s) => s.id === previous.id);
      journal.selected = matches.length === 1 ? matches[0]
        : matches.find((s) => JSON.stringify(s) === JSON.stringify(previous));
    }
    $("historyMessage").textContent = "";
  } catch (error) {
    if (request !== journal.request) return;
    state.history = [];
    $("historyMessage").textContent = `Не удалось загрузить журнал. ${error.message}`;
  } finally {
    if (request === journal.request) {
      journal.busy = "";
      renderHistory();
    }
  }
}

function exportHistory() {
  const scans = getFilteredHistory();
  if (!journal.busy && scans.length) {
    download("scan-history.json", prettyJson({ scans }), "application/json");
  }
}

async function clearHistoryFromUi() {
  if (journal.busy || !state.history.length) return;
  if (!confirm("Очистить весь журнал, включая скрытые фильтром записи? Инвентарь останется без изменений.")) return;
  journal.busy = "clear";
  $("historyMessage").textContent = "Очищаем журнал…";
  renderHistory();
  try {
    await postJson("/api/history-clear", {});
    state.history = [];
    $("historyMessage").textContent = "Журнал очищен. Инвентарь сохранён.";
  } catch (error) {
    $("historyMessage").textContent = `Не удалось очистить журнал. ${error.message}`;
  } finally {
    journal.busy = "";
    renderHistory();
    if (journal.refreshAfterClear) {
      journal.refreshAfterClear = false;
      await loadHistory();
    }
  }
}

function initHistory() {
  $("historyCount").setAttribute("aria-live", "polite");
  $("historyDetails").setAttribute("aria-label", "Детали выбранного запуска в JSON");
  $("historyDetails").tabIndex = 0;
  $("historyRefreshBtn").addEventListener("click", loadHistory);
  $("historyExportBtn").addEventListener("click", exportHistory);
  $("historyClearBtn").addEventListener("click", clearHistoryFromUi);
  $("historySearch").addEventListener("input", renderHistory);
  $("historyRows").addEventListener("click", (event) => {
    const button = event.target.closest(".history-open-btn");
    if (button) showHistoryDetails(state.history[Number(button.dataset.index)]);
  });
  renderHistory();
}
