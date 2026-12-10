// Run with the frontend Vite server running: node scripts\test_calendar_features.cjs [URL]
const assert = require("node:assert/strict");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

const areaNames = ["items", "documents", "resolutions", "offers", "inspections", "contractors", "projects", "warranties", "reports", "events", "agenda", "appointments", "units", "meters"];
const rights = Object.fromEntries(areaNames.map(area => [area, { view: true, create: true, edit: true, delete: true }]));
const settings = {
  categories: ["Allgemein"], item_categories: ["Wartung"], item_statuses: ["Offen"], meeting_statuses: ["Geplant"],
  trades: ["Heizung"], onedrive_enabled: false, community_selector_display: "long",
  permissions: Object.fromEntries(["admin", "board", "owner", "viewer"].map(role => [role, rights])),
  navigation_order: ["dashboard", ...areaNames],
  community: { id: 1, name: "Test-WEG", short_name: "Kurz", meeting_appointment_marker: "", meeting_appointment_category: "",
    waste_calendar: { title: "Abfall", description: "", occurrences: 2, display: "text", show_location: false } },
};
const at = (day, hour, minute = 0) => new Date(2027, 2, day, hour, minute).toISOString();
const events = [
  { id: `eins:a:${at(10, 9)}`, calendar_id: "eins", calendar: "Eins", title: "Bestehender Termin", start: at(10, 9), end: at(10, 10), description: "Beschreibung", location: "Büro",
    all_day: false, reminders: [], reminder_offsets: [15], attendees: [{ email: "anna@example.com", name: "Anna Beispiel", partstat: "NEEDS-ACTION" }],
    is_recurring: false, work_item_ids: [], activity_id: null, categories: [] },
];

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1280, height: 1300 } });
  const errors = [];
  const writes = [];
  const moves = [];
  const exports = [];
  await page.addInitScript(() => { window.__prints = 0; window.print = () => { window.__prints += 1; }; localStorage.setItem("weg-board-token", "browser-test-token"); });
  page.on("pageerror", error => errors.push(error.stack || error.message));
  await page.route("**/api/**", async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    let json = [];
    if (path === "/api/appointments" && method === "POST") {
      writes.push({ method, body: request.postDataJSON() });
      return route.fulfill({ status: 201, json: { uid: "neu", calendar: "Zwei", sync_pending: false } });
    }
    if (path === "/api/appointments/event" && method === "PATCH") {
      writes.push({ method, body: request.postDataJSON() });
      return route.fulfill({ json: { uid: "a", calendar: "Eins", sync_pending: false } });
    }
    if (path === "/api/appointments/move-calendar") {
      moves.push(request.postDataJSON());
      return route.fulfill({ json: { uid: "a", calendar: "Zwei", sync_pending: false } });
    }
    if (path === "/api/appointments/export.ics") {
      exports.push(Object.fromEntries(url.searchParams));
      return route.fulfill({ status: 200, contentType: "text/calendar", body: "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n", headers: { "Content-Disposition": 'attachment; filename="termine.ics"' } });
    }
    if (path === "/api/auth/me") json = { id: 1, name: "Test Admin", email: "test@example.com", role: "admin", active: true, community_ids: [1] };
    else if (path === "/api/communities") json = [{ id: 1, name: "Test-WEG", short_name: "Kurz", active: true }];
    else if (path === "/api/settings") json = settings;
    else if (path === "/api/dashboard") json = { recent_items: [], counts: {}, important_contractors: [] };
    else if (path.startsWith("/api/profile/column-order/")) json = { order: [] };
    else if (path === "/api/dashboard/layout") json = { stat_order: [], panel_order: [], hidden: [], initially_open: [], contact_order: [], appointments: { days: 30, limit: 5, calendar_ids: null }, tile_order: [], tile_sizes: {} };
    else if (path === "/api/appointments") {
      const start = url.searchParams.get("start"), end = url.searchParams.get("end");
      const from = start ? new Date(`${start}T00:00:00Z`).getTime() : 0;
      const to = end ? new Date(`${end}T00:00:00Z`).getTime() : Infinity;
      json = { write_calendar: "Eins", errors: [], synced_at: new Date().toISOString(), pending_count: 0,
        calendars: [{ id: "eins", name: "Eins", writable: true, color: "#ff8800" }, { id: "zwei", name: "Zwei", writable: true, color: "" }, { id: "drei", name: "Drei", writable: false, color: "" }],
        writable_calendar_ids: ["eins", "zwei"],
        events: events.filter(entry => new Date(entry.start).getTime() < to && new Date(entry.end).getTime() > from) };
    }
    await route.fulfill({ json });
  });
  const baseUrl = process.argv.find(value => /^https?:\/\//.test(value)) || "http://127.0.0.1:5173";
  const until = async (condition, message, timeout = 10000) => {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      if (await condition()) return;
      await new Promise(resolve => setTimeout(resolve, 25));
    }
    throw new Error(`Zeitüberschreitung: ${message}`);
  };
  try {
    await page.goto(baseUrl);
    await page.locator(".sidebar").getByRole("button", { name: "Termine", exact: true }).click();
    const form = page.locator(".record-modal");

    // Neuer Termin: Kalender wählen, mehrere und eigene Erinnerungen, Teilnehmer, Überschneidungswarnung
    await page.getByRole("button", { name: "Termin hinzufügen", exact: true }).click();
    assert.deepEqual(await form.locator('select[name="calendar_id"]').locator("option").allTextContents(), ["Eins", "Zwei"]);
    await form.locator('select[name="calendar_id"]').selectOption("zwei");
    await form.getByLabel("Titel", { exact: true }).fill("Planungsrunde");
    await form.getByLabel("Beginn", { exact: true }).fill("2027-03-10T09:30");
    await form.getByLabel("Ende", { exact: true }).fill("2027-03-10T10:30");
    await form.getByText(/Überschneidung mit: Bestehender Termin/).waitFor();
    await form.getByLabel("Beginn", { exact: true }).fill("2027-03-10T11:00");
    await form.getByLabel("Ende", { exact: true }).fill("2027-03-10T12:00");
    await until(async () => (await form.getByText(/Überschneidung mit/).count()) === 0, "Warnung verschwindet");
    await form.getByLabel("Erinnerung hinzufügen").selectOption("1440");
    await form.getByLabel("Erinnerung hinzufügen").selectOption("15");
    await form.getByLabel("Erinnerung hinzufügen").selectOption("custom");
    await form.getByLabel("Eigene Erinnerung: Anzahl").fill("2");
    await form.getByLabel("Eigene Erinnerung: Einheit").selectOption("Stunden");
    await form.getByRole("button", { name: "Übernehmen", exact: true }).click();
    await form.getByText("2 Stunden vorher").waitFor();
    await form.getByRole("button", { name: /Erinnerung „1 Tag vorher“ entfernen/ }).click();
    await form.getByLabel(/^Teilnehmer/).fill("kein-mail");
    await form.getByRole("button", { name: "Im Kalender speichern", exact: true }).click();
    await form.getByText(/Ungültige E-Mail-Adresse bei den Teilnehmern: kein-mail/).waitFor();
    assert.equal(writes.length, 0);
    await form.getByLabel(/^Teilnehmer/).fill("anna@example.com\nBernd Beispiel <bernd@example.com>");
    await form.getByRole("button", { name: "Im Kalender speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    const created = writes[0].body;
    assert.equal(created.calendar_id, "zwei");
    assert.deepEqual(created.reminders_minutes, [15, 120]);
    assert.deepEqual(created.attendees, [{ email: "anna@example.com", name: "" }, { email: "bernd@example.com", name: "Bernd Beispiel" }]);
    assert.equal(created.reminder_minutes, undefined);

    // Details: Teilnehmer und Erinnerungen sichtbar, Duplizieren, anderen Kalender wählen
    await page.getByText("Teilnehmer:", { exact: false }).first().waitFor();
    assert.ok(await page.getByText(/Anna Beispiel <anna@example.com>/).first().isVisible());
    assert.ok(await page.getByText("15 Minuten vorher").first().isVisible());
    await page.getByRole("button", { name: "Duplizieren", exact: true }).first().click();
    await form.getByRole("heading", { name: "Termin duplizieren", exact: true }).waitFor();
    assert.equal(await form.getByLabel("Titel", { exact: true }).inputValue(), "Bestehender Termin");
    assert.equal(await form.getByLabel("Ort", { exact: true }).inputValue(), "Büro");
    assert.match(await form.getByLabel(/^Teilnehmer/).inputValue(), /anna@example.com/);
    await form.getByText("15 Minuten vorher").waitFor();
    await form.getByRole("button", { name: "Abbrechen", exact: true }).click();
    await form.waitFor({ state: "detached" });

    await page.getByRole("button", { name: "In anderen Kalender verschieben", exact: true }).first().click();
    const relocate = page.getByRole("dialog", { name: "In anderen Kalender verschieben" });
    assert.deepEqual(await relocate.getByLabel("Zielkalender").locator("option").allTextContents(), ["Zwei"]);
    await relocate.getByRole("button", { name: "Verschieben", exact: true }).click();
    await until(() => moves.length === 1, "Kalenderwechsel");
    assert.deepEqual(moves[0], { event_id: events[0].id, target_calendar_id: "zwei" });
    await page.getByText(/Termin in „Zwei“ verschoben/).waitFor();

    // Bearbeiten: unveränderte Erinnerungen/Teilnehmer werden nicht gesendet, Änderung schon
    await page.getByRole("button", { name: "Termin bearbeiten", exact: true }).first().click();
    await form.getByLabel("Titel", { exact: true }).fill("Neu benannt");
    await form.getByRole("button", { name: "Änderungen speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    let patch = writes.filter(entry => entry.method === "PATCH").at(-1).body;
    assert.equal(patch.reminders_minutes, undefined);
    assert.equal(patch.attendees, undefined);
    await page.getByRole("button", { name: "Termin bearbeiten", exact: true }).first().click();
    await form.getByRole("button", { name: /Erinnerung „15 Minuten vorher“ entfernen/ }).click();
    await form.getByLabel(/^Teilnehmer/).fill("");
    await form.getByRole("button", { name: "Änderungen speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    patch = writes.filter(entry => entry.method === "PATCH").at(-1).body;
    assert.deepEqual(patch.reminders_minutes, []);
    assert.deepEqual(patch.attendees, []);

    // Kalenderansicht: Serverfarbe, Drucken, ICS-Export
    await page.getByRole("button", { name: "Kalender", exact: true }).click();
    await page.getByLabel("Zu Datum springen").fill("2027-03-10");
    const chip = page.getByRole("button", { name: /Bestehender Termin/ });
    await chip.waitFor();
    assert.match(await chip.getAttribute("style"), /#ff8800/);
    await page.getByRole("button", { name: /Drucken/ }).click();
    assert.equal(await page.evaluate(() => window.__prints), 1);
    await page.getByRole("button", { name: "Zwei", exact: true }).click();
    await page.getByRole("button", { name: /ICS-Export/ }).click();
    await until(() => exports.length === 1, "ICS-Export");
    assert.equal(exports[0].start, "2027-03-01");
    assert.equal(exports[0].end, "2027-04-05");
    assert.equal(exports[0].calendar_ids, "eins,drei");

    assert.equal(errors.length, 0, errors.join("\n"));
    console.log("Calendar features: calendar choice, reminders, attendees, overlap warning, duplicate, calendar move, colors, print and ICS export passed.");
  } catch (error) {
    await page.screenshot({ path: "scripts/calendar-features-failure.png", fullPage: true }).catch(() => {});
    throw error;
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
