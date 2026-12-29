"use strict";

const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { readFile } = require("node:fs/promises");
const { createInterface } = require("node:readline");
const { chromium } = require("playwright");

async function exercise(browser, url) {
  const page = await browser.newPage({ acceptDownloads: true });
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => {
    const target = new URL(route.request().url());
    if (target.origin === url.origin) return route.continue();
    errors.push("Unexpected external request");
    return route.abort();
  });
  const el = selector => page.locator(selector);
  const click = selector => el(selector).click();
  const fill = (selector, value) => el(selector).fill(value);
  async function download(selector) {
    const pending = page.waitForEvent("download");
    await click(selector);
    const file = await pending;
    return readFile(await file.path(), "utf8");
  }

  await page.goto(url.href);
  await el("#demoBanner").waitFor();
  await el("#inventoryRows .edit-card").first().waitFor();
  for (const id of ["scanBtn", "refreshBtn", "pingBtn", "traceBtn", "dnsBtn", "portBtn", "systemBtn", "arpBtn"]) {
    assert.ok(await el("#" + id).isDisabled(), id + " must be disabled in demo mode");
  }

  await click("#inventoryAddBtn");
  await fill('#cardForm [name="ip"]', "192.168.10.211");
  await fill('#cardForm [name="device_name"]', "Тестовый ПК");
  await click("#cardSave");
  const row = el("#inventoryRows tr").filter({ hasText: "Тестовый ПК" });
  await row.locator(".edit-card").click();
  await fill('#cardForm [name="owner"]', "Тестовая группа");
  await fill('#cardForm [name="notes"]', "=1+1");
  await click("#cardSave");
  await row.getByText("Тестовая группа").waitFor();
  await page.reload();
  await click("#inventoryFilterBtn");
  await fill("#inventoryOwnerFilter", "тестовая группа");
  await row.waitFor();
  assert.equal(await el("#inventoryRows .edit-card").count(), 1);
  const { devices } = JSON.parse(await download("#inventoryExportBtn"));
  assert.equal(devices.length, 1);
  assert.equal(devices[0].owner, "Тестовая группа");
  assert.equal(devices[0].notes, "=1+1");
  const csv = await download("#inventoryCsvBtn");
  assert.equal(csv.trim().split(/\r?\n/).length, 2);
  assert.ok(csv.includes("Тестовая группа") && csv.includes(`"'=1+1"`));

  await page.setViewportSize({ width: 390, height: 844 });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  await click('nav [data-view="history"]');
  const details = async () => JSON.parse(await el("#historyDetails").textContent());
  await el("#historyRows .history-open-btn").nth(1).waitFor();
  const first = await details();
  await el("#historyRows .history-open-btn").nth(1).click();
  assert.notEqual((await details()).id, first.id);
  await fill("#historySearch", first.scannedAt);
  assert.equal((await details()).id, first.id);
  assert.deepEqual(JSON.parse(await download("#historyExportBtn")).scans, [first]);
  await fill("#historySearch", "no-such-record");
  assert.equal(await el("#historyDetails").textContent(), "");

  await click('nav [data-view="subnet"]');
  await fill("#subnetCidr", "2001:db8::1/64");
  await click("#subnetBtn");
  await el("#subnetOutput").getByText("18446744073709551616", { exact: true }).waitFor();
  assert.ok((await el("#subnetOutput").textContent()).includes("2001:db8::/64"));
  assert.deepEqual(errors, []);
}

async function main() {
  const server = spawn("python", ["-u", "app.py", "--demo", "--port", "0"], {
    cwd: require("node:path").resolve(__dirname, ".."), stdio: ["ignore", "pipe", "inherit"],
    timeout: 60000, killSignal: "SIGINT",
  });
  const exited = once(server, "exit");
  const deadline = setTimeout(() => {
    server.kill("SIGKILL");
    console.error("Browser checks exceeded 75 seconds");
    process.exit(1);
  }, 75000);
  let browser;
  try {
    const lines = createInterface({ input: server.stdout });
    const [line] = await Promise.race([once(lines, "line"), exited.then(() => [])]);
    const address = line?.match(/http:\/\/127\.0\.0\.1:\d+\/\S*/)?.[0];
    assert.ok(address, "Demo did not print its loopback URL");
    const url = new URL(address);
    browser = await chromium.launch({ channel: "chrome", timeout: 15000 });
    await exercise(browser, url);
    console.log("Demo browser checks passed.");
  } finally {
    if (server.exitCode === null) server.kill("SIGINT");
    await Promise.all([exited, browser?.close()]).finally(() => clearTimeout(deadline));
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
