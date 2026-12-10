const assert = require("node:assert/strict");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

async function check(browser, url) {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.stack || error.message));
  const areas = ["items", "documents", "resolutions", "offers", "inspections", "contractors", "projects",
    "warranties", "reports", "events", "agenda", "appointments", "units", "meters", "mail_imports"];
  const rights = Object.fromEntries(areas.map(area => [area, { view: true, create: true, edit: true, delete: true }]));
  const community = { id: 1, name: "Test-WEG", short_name: "", buildings: [], meter_types: [], installation_locations: [],
    waste_calendar: { title: "Abfall", description: "", occurrences: 2, display: "text", show_location: false } };
  const settings = { community, categories: ["Allgemein"], item_categories: ["Allgemein"],
    item_statuses: ["Offen", "Erledigt", "Altstatus"], item_filters: [], item_status_colors: {},
    meeting_statuses: ["Offen"], meeting_status_colors: {}, trades: [], onedrive_enabled: false,
    permissions: Object.fromEntries(["admin", "board", "owner", "viewer"].map(role => [role, rights])),
    navigation_order: ["dashboard", ...areas.filter(area => area !== "mail_imports")] };
  const rows = [
    { id: 1, title: "Offener Vorgang", status: "Offen", category: "Allgemein", number: "1", document_ids: [] },
    { id: 2, title: "Alter Vorgang", status: "Altstatus", category: "Allgemein", number: "2", document_ids: [] },
    { id: 3, title: "Erledigter Vorgang", status: "Erledigt", category: "Allgemein", number: "3", document_ids: [] },
  ];
  const requests = [];
  await page.addInitScript(() => localStorage.setItem("weg-board-token", "browser-test-token"));
  await page.route("**/api/**", async route => {
    const request = route.request();
    const parsed = new URL(request.url());
    const endpoint = parsed.pathname;
    let json = [];
    if (endpoint === "/api/auth/me") json = { id: 1, name: "Admin", email: "admin@example.test", role: "admin", active: true, community_ids: [1] };
    else if (endpoint === "/api/communities") json = [community];
    else if (endpoint === "/api/settings") json = settings;
    else if (endpoint === "/api/settings/item-statuses") {
      Object.assign(settings, request.postDataJSON());
      json = { item_statuses: settings.item_statuses, item_status_colors: settings.item_status_colors, item_filters: settings.item_filters };
    } else if (endpoint === "/api/items") {
      const filter = parsed.searchParams.get("filter");
      const name = parsed.searchParams.get("group");
      requests.push({ filter, name });
      if (filter === "custom") {
        const group = settings.item_filters.find(entry => entry.name === name);
        if (!group) return route.fulfill({ status: 400, json: { detail: "Vorgangsfilter nicht gefunden" } });
        json = rows.filter(row => group.statuses.includes(row.status));
      } else if (filter === "open" || filter === "overdue") json = rows.filter(row => row.status !== "Erledigt");
      else json = rows;
    } else if (endpoint.startsWith("/api/profile/column-order/")) json = { order: [] };
    else if (endpoint === "/api/dashboard") json = { recent_items: [], counts: {}, open_items: 2, overdue_items: 1 };
    else if (endpoint === "/api/dashboard/layout") json = { tile_order: ["open", "overdue", "recent"], tile_sizes: {}, stat_order: ["open", "overdue"], panel_order: ["recent"],
      hidden: [], initially_open: [], contact_order: [], appointments: { days: 30, limit: 5, calendar_ids: null } };
    else if (endpoint === "/api/appointments") json = { calendars: [], events: [], errors: [] };
    else if (endpoint === "/api/waste-calendar") json = { events: [], configured: false };
    await route.fulfill({ json });
  });
  try {
    await page.goto(url);
    const nav = page.locator(".sidebar");
    await nav.getByRole("button", { name: "Admin-Einstellungen", exact: true }).click();
    await page.locator(".settings-tree").getByRole("button", { name: "Vorgangsstatus" }).click();
    const panel = page.locator(".settings-panel");
    await panel.getByRole("button", { name: "Filter hinzufügen" }).click();
    await page.getByLabel("Filtername 1").fill("Prüfung & Rückfrage / A+B");
    await page.getByLabel("Filter 1: Offen", { exact: true }).check();
    await page.getByLabel("Filter 1: Altstatus", { exact: true }).check();
    await page.getByLabel("Vorgangsstatus (ein Status pro Zeile)").fill("Offen\nErledigt");
    await panel.getByText("Altstatus (nicht mehr in der Statusliste)", { exact: true }).waitFor();
    await page.setViewportSize({ width: 375, height: 800 });
    const bounds = await panel.locator(".item-filter-group").evaluate(element => {
      const rect = element.getBoundingClientRect();
      return { left: rect.left, right: rect.right, width: window.innerWidth };
    });
    assert.ok(bounds.left >= 0 && bounds.right <= bounds.width);
    await page.setViewportSize({ width: 1280, height: 720 });
    await panel.getByRole("button", { name: "Speichern", exact: true }).click();
    await page.getByText("Einstellungen gespeichert.", { exact: true }).waitFor();
    assert.deepEqual(settings.item_filters, [{ name: "Prüfung & Rückfrage / A+B", statuses: ["Offen", "Altstatus"] }]);

    await nav.getByRole("button", { name: /^Vorgänge/ }).click();
    const filter = page.getByLabel("Listenfilter");
    await filter.selectOption({ label: "Prüfung & Rückfrage / A+B" });
    await page.getByRole("button", { name: "Alter Vorgang Details ansehen" }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Erledigter Vorgang Details ansehen" }).count(), 0);
    assert.ok(requests.some(entry => entry.filter === "custom" && entry.name === "Prüfung & Rückfrage / A+B"));
    await filter.selectOption("open");
    await page.getByRole("button", { name: "Offener Vorgang Details ansehen" }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Erledigter Vorgang Details ansehen" }).count(), 0);
    await filter.selectOption("all");
    await page.getByRole("button", { name: "Erledigter Vorgang Details ansehen" }).waitFor();
    settings.item_filters = [];
    await filter.selectOption({ label: "Prüfung & Rückfrage / A+B" });
    await page.waitForFunction(() => document.querySelector('[aria-label="Listenfilter"]')?.value === "all");
    await page.getByRole("button", { name: "Erledigter Vorgang Details ansehen" }).waitFor();

    settings.item_filters = [{ name: "Erneut", statuses: ["Altstatus"] }];
    await nav.getByRole("button", { name: "Admin-Einstellungen", exact: true }).click();
    await page.locator(".settings-tree").getByRole("button", { name: "Vorgangsstatus" }).click();
    await page.getByLabel("Filtername 1").fill("Umbenannt");
    await page.getByLabel("Filter 1: Erledigt", { exact: true }).check();
    await page.getByLabel("Filter 1: Altstatus", { exact: true }).click();
    await panel.getByRole("button", { name: "Speichern", exact: true }).click();
    await page.getByText("Einstellungen gespeichert.", { exact: true }).waitFor();
    assert.deepEqual(settings.item_filters, [{ name: "Umbenannt", statuses: ["Erledigt"] }]);
    await panel.getByRole("button", { name: "Filter 1 entfernen" }).click();
    await panel.getByRole("button", { name: "Speichern", exact: true }).click();
    await page.getByText("Einstellungen gespeichert.", { exact: true }).waitFor();
    assert.deepEqual(settings.item_filters, []);
    await nav.getByRole("button", { name: "Übersicht", exact: true }).click();
    await page.getByRole("button", { name: "Offene Vorgänge: 2" }).click();
    await page.waitForFunction(() => document.querySelector('[aria-label="Listenfilter"]')?.value === "open");
    await nav.getByRole("button", { name: "Übersicht", exact: true }).click();
    await page.getByRole("button", { name: "Überfällig: 1" }).click();
    await page.waitForFunction(() => document.querySelector('[aria-label="Listenfilter"]')?.value === "overdue");
    await nav.getByRole("button", { name: /Support & Hilfe/ }).click();
    await page.getByLabel("Hilfe durchsuchen").fill("Vorgangsfilter");
    const help = page.locator(".help-topics details").filter({ has: page.getByText("Vorgänge", { exact: true }) });
    await help.getByText(/Administratoren und Beiräte können/).waitFor();
    await help.getByText(/Die Filterkonfiguration gilt für alle WEGs/).waitFor();
    assert.deepEqual(errors, []);
    console.log("Konfiguration, Auswahl, Sonderzeichen, Altstatus und Dashboardfilter geprüft.");
  } catch (error) {
    console.error("Browserfehler:", errors, "Seiteninhalt:", await page.locator("body").innerText().catch(() => ""));
    throw error;
  } finally {
    await page.close();
  }
}

(async () => {
  const server = spawn(process.execPath, [path.resolve(__dirname, "..", "frontend", "node_modules", "vite", "bin", "vite.js"),
    "--host", "127.0.0.1", "--port", "5197", "--strictPort"],
  { cwd: path.resolve(__dirname, "..", "frontend"), stdio: "pipe" });
  let output = "", browser;
  server.stdout.on("data", data => { output += data; });
  server.stderr.on("data", data => { output += data; });
  try {
    const deadline = Date.now() + 30000;
    while (!output.replace(/\x1b\[[0-9;]*m/g, "").includes("http://127.0.0.1:5197")) {
      if (server.exitCode !== null || Date.now() > deadline) throw new Error(`Vite failed: ${output}`);
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    assert.equal((await fetch("http://127.0.0.1:5197")).status, 200);
    browser = await chromium.launch({ headless: true });
    await check(browser, "http://127.0.0.1:5197");
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
