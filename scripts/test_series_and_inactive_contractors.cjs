// Run with the frontend Vite server running: node scripts\test_series_and_inactive_contractors.cjs [URL]
const assert = require("node:assert/strict");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

const areaNames = ["items", "documents", "resolutions", "offers", "inspections", "contractors", "projects", "warranties", "reports", "events", "agenda", "appointments", "units", "meters"];
const rights = Object.fromEntries(areaNames.map(area => [area, { view: true, create: true, edit: true, delete: true }]));
const settings = {
  categories: ["Allgemein"], item_categories: ["Wartung"], item_statuses: ["Offen"], meeting_statuses: ["Geplant"],
  trades: ["Heizung"], onedrive_enabled: false, community_selector_display: "long",
  permissions: Object.fromEntries(["admin", "board", "owner", "viewer"].map(role => [role, rights])),
  navigation_order: ["dashboard", ...areaNames],
  community: { id: 1, name: "Test-WEG", short_name: "Kurz", meeting_appointment_marker: "", meeting_appointment_category: "Beirat",
    waste_calendar: { title: "Abfall", description: "", occurrences: 2, display: "text", show_location: false } },
};

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage();
  const errors = [];
  const calls = [];
  const start = new Date(Date.now() + 86400000);
  const end = new Date(start.getTime() + 3600000);
  const series = {
    id: `cal:series:${start.toISOString()}`, calendar_id: "cal", title: "Jour fixe", calendar: "Testkalender",
    start: start.toISOString(), end: end.toISOString(), description: "", location: "", all_day: false, reminders: [],
    is_recurring: true, series_end_date: null, series_count: 5, categories: [],
    recurrence_rule: { freq: "weekly", interval: 1, weekdays: ["MO"], position: null },
  };
  let companies = [
    { id: 1, name: "Aktive GmbH", trades: ["Heizung"], contacts: [], community_ids: [1], inactive: false, editable: true },
    { id: 2, name: "Alte GmbH", trades: ["Heizung"], contacts: [], community_ids: [1], inactive: true, editable: true },
    { id: 3, name: "Weitere GmbH", trades: ["Heizung"], contacts: [], community_ids: [1], inactive: false, editable: true },
  ];
  page.on("pageerror", error => errors.push(error.stack || error.message));
  page.on("dialog", dialog => dialog.accept());
  await page.addInitScript(() => localStorage.setItem("weg-board-token", "browser-test-token"));
  await page.route("**/api/**", async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    let json = [];
    if (path === "/api/auth/me") json = { id: 1, name: "Test Admin", email: "test@example.com", role: "admin", active: true, community_ids: [1] };
    else if (path === "/api/communities") json = [{ id: 1, name: "Test-WEG", short_name: "Kurz", active: true }];
    else if (path === "/api/settings") json = settings;
    else if (path === "/api/dashboard") json = { recent_items: [], counts: {}, important_contractors: [] };
    else if (path.startsWith("/api/profile/column-order/")) json = { order: [] };
    else if (path === "/api/dashboard/layout") json = { stat_order: [], panel_order: [], hidden: [], initially_open: [], contact_order: [], appointments: { days: 30, limit: 5, calendar_ids: null }, tile_order: [], tile_sizes: {} };
    else if (path === "/api/waste-calendar") json = { events: [], configured: false };
    else if (path === "/api/contractors" && method === "GET") json = companies;
    else if (path === "/api/contractors/bulk-inactive") {
      const body = request.postDataJSON();
      calls.push({ path, method, body });
      companies = companies.map(company => body.ids.includes(company.id) ? { ...company, inactive: body.inactive } : company);
      json = { updated: body.ids.length, carddav_sync_errors: [] };
    } else if (path === "/api/appointments" && method === "GET") {
      json = { write_calendar: "Testkalender", errors: [], synced_at: new Date().toISOString(),
        calendars: [{ id: "cal", name: "Testkalender" }], writable_calendar_ids: ["cal"], pending_count: 0, events: [series] };
    } else if (path.startsWith("/api/appointments")) {
      calls.push({ path, method, query: Object.fromEntries(url.searchParams), body: method === "GET" || method === "DELETE" ? null : request.postDataJSON() });
      json = method === "DELETE" ? null : { uid: "test", calendar: "Testkalender", sync_pending: false };
      if (method === "DELETE") return route.fulfill({ status: 204 });
    }
    await route.fulfill({ json });
  });
  const baseUrl = process.argv.find(value => /^https?:\/\//.test(value)) || "http://127.0.0.1:5173";
  const nav = page.locator(".sidebar");
  const lastCall = (method, path) => [...calls].reverse().find(call => call.method === method && call.path === path);
  const until = async (condition, message, timeout = 10000) => {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      if (await condition()) return;
      await new Promise(resolve => setTimeout(resolve, 25));
    }
    throw new Error(`Zeitüberschreitung: ${message}`);
  };
  const callAfter = async (action, method, path, message) => {
    const before = calls.length;
    await action();
    await until(() => calls.length > before && lastCall(method, path), message);
    return lastCall(method, path);
  };
  try {
    await page.goto(baseUrl);

    // Neue Serie: wöchentlich mit Wochentagen, Zeitzone wird mitgesendet
    await nav.getByRole("button", { name: "Termine", exact: true }).click();
    await page.getByText("Serie: Wöchentlich (Montag), 5 Termine", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Termin hinzufügen", exact: true }).click();
    const form = page.locator(".record-modal");
    await form.getByLabel("Titel", { exact: true }).fill("Beiratssitzung");
    await form.getByRole("checkbox", { name: /Kalenderkategorie „Beirat“ zuweisen/ }).check();
    await form.getByLabel("Beginn", { exact: true }).fill("2027-01-05T10:00");
    await form.getByLabel("Ende", { exact: true }).fill("2027-01-05T11:00");
    await form.getByLabel(/^Wiederholung(?!sregel)/).selectOption("weekly");
    await form.getByLabel("Alle (Intervall)").fill("2");
    await form.getByRole("checkbox", { name: "Mo", exact: true }).check();
    await form.getByRole("checkbox", { name: "Mi", exact: true }).check();
    await form.getByText(/Beginn \(Di\) liegt nicht auf den gewählten Wochentagen/).waitFor();
    await form.getByRole("checkbox", { name: "Di", exact: true }).check();
    assert.equal(await form.getByText(/liegt nicht auf den gewählten Wochentagen/).count(), 0);
    await form.getByRole("checkbox", { name: "Di", exact: true }).uncheck();
    await form.getByLabel("Serie endet am").fill("2027-01-05");
    await form.getByLabel(/oder nach/).fill("5");
    await form.getByRole("button", { name: "Im Kalender speichern", exact: true }).click();
    await form.getByText("entweder Datum oder Anzahl").waitFor();
    assert.equal(lastCall("POST", "/api/appointments"), undefined, "ungültige Serie darf nicht gesendet werden");
    await form.getByLabel("Serie endet am").fill("");
    await form.getByRole("button", { name: "Im Kalender speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    let saved = lastCall("POST", "/api/appointments").body;
    assert.equal(saved.recurrence, "weekly");
    assert.equal(saved.recurrence_interval, 2);
    assert.deepEqual(saved.recurrence_weekdays, ["MO", "WE"]);
    assert.equal(saved.recurrence_count, 5);
    assert.deepEqual(saved.categories, ["Beirat"]);
    assert.match(saved.tzid, /^[A-Za-z_]+(\/[A-Za-z_+\-0-9]+)*$/);

    // Neue Serie: monatlich am zweiten Wochentag (Start 2027-01-05 = Dienstag)
    await page.getByRole("button", { name: "Termin hinzufügen", exact: true }).click();
    await form.getByLabel("Titel", { exact: true }).fill("Monatstermin");
    await form.getByLabel("Beginn", { exact: true }).fill("2027-01-05T10:00");
    await form.getByLabel("Ende", { exact: true }).fill("2027-01-05T11:00");
    await form.getByLabel(/^Wiederholung(?!sregel)/).selectOption("monthly");
    await form.getByLabel("Monatlich am").selectOption("position");
    await form.getByLabel(/^Position/).selectOption("2");
    await form.getByRole("button", { name: "Im Kalender speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    saved = lastCall("POST", "/api/appointments").body;
    assert.equal(saved.recurrence, "monthly");
    assert.equal(saved.recurrence_position, 2);
    assert.deepEqual(saved.recurrence_weekdays, ["TU"]);

    // Bestehende Serie: Regel ändern
    await page.getByRole("button", { name: "Serie bearbeiten", exact: true }).first().click();
    await form.getByRole("checkbox", { name: /Wiederholungsregel ändern/ }).check();
    assert.equal(await form.getByLabel(/^Wiederholung(?!sregel)/).inputValue(), "weekly");
    await form.getByLabel(/^Wiederholung(?!sregel)/).selectOption("daily");
    await form.getByRole("button", { name: "Änderungen speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    saved = lastCall("PATCH", "/api/appointments/event").body;
    assert.equal(saved.recurrence, "daily");
    assert.equal(saved.event_id, series.id);

    // Einzeltermin der Serie bearbeiten
    await page.getByRole("button", { name: "Nur diesen Termin bearbeiten", exact: true }).first().click();
    await form.getByText("Änderungen gelten nur für diesen Termin").waitFor();
    assert.equal(await form.getByText(/Wiederholungsregel ändern/).count(), 0);
    await form.getByLabel("Titel", { exact: true }).fill("Nur heute anders");
    await form.getByRole("button", { name: "Änderungen speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    saved = lastCall("PATCH", "/api/appointments/event").body;
    assert.equal(saved.occurrence_only, true);
    assert.equal(saved.title, "Nur heute anders");
    assert.equal(saved.recurrence, undefined);

    // Einzeltermin und ganze Serie löschen
    let removal = await callAfter(() => page.getByRole("button", { name: "Nur diesen Termin löschen", exact: true }).first().click(),
      "DELETE", "/api/appointments/event", "Einzeltermin löschen");
    assert.equal(removal.query.occurrence_only, "true");
    removal = await callAfter(() => page.getByRole("button", { name: "Ganze Serie löschen", exact: true }).first().click(),
      "DELETE", "/api/appointments/event", "Serie löschen");
    assert.equal(removal.query.occurrence_only, undefined);

    // Firmen: inaktive standardmäßig ausgeblendet, Mehrfachauswahl
    await nav.getByRole("button", { name: /Handwerker/ }).click();
    await page.getByText("Aktive GmbH", { exact: true }).waitFor();
    assert.equal(await page.getByText("Alte GmbH", { exact: true }).count(), 0);
    await page.getByRole("button", { name: "Inaktive anzeigen", exact: true }).click();
    await page.getByText("Alte GmbH", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Inaktive ausblenden", exact: true }).click();
    await page.getByRole("checkbox", { name: "Aktive GmbH auswählen" }).check();
    await page.getByRole("checkbox", { name: "Weitere GmbH auswählen" }).check();
    await page.getByRole("button", { name: "2 Firma(en) inaktiv setzen", exact: true }).click();
    await page.getByText("Weitere GmbH", { exact: true }).waitFor({ state: "detached" });
    const bulk = lastCall("POST", "/api/contractors/bulk-inactive").body;
    assert.deepEqual(bulk, { ids: [1, 3], inactive: true });
    await page.getByRole("button", { name: "Inaktive anzeigen", exact: true }).click();
    await page.getByRole("checkbox", { name: "Alte GmbH auswählen" }).check();
    await page.getByRole("button", { name: "Reaktivieren", exact: true }).click();
    await page.getByRole("button", { name: "Inaktive ausblenden", exact: true }).waitFor();
    assert.deepEqual(lastCall("POST", "/api/contractors/bulk-inactive").body, { ids: [2], inactive: false });

    assert.equal(errors.length, 0, errors.join("\n"));
    console.log("Series, single-occurrence delete and inactive contractor checks passed.");
  } catch (error) {
    await page.screenshot({ path: "scripts/series-test-failure.png", fullPage: true }).catch(() => {});
    throw error;
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
