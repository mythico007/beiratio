// Run with the frontend Vite server running: node scripts\test_calendar_view.cjs [URL]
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
const event = (id, title, start, end, extra = {}) => ({
  id: `cal:${id}:${start}`, calendar_id: "cal", calendar: "Testkalender", title, start, end, description: "", location: "",
  all_day: false, reminders: [], is_recurring: false, work_item_ids: [], activity_id: null, ...extra,
});
const events = [
  event("a", "Besprechung A", at(10, 9), at(10, 10)),
  event("b", "Besprechung B", at(10, 9, 30), at(10, 10, 30)),
  event("c", "Mittag", at(10, 12), at(10, 13)),
  event("d", "Nachmittag", at(10, 15), at(10, 16)),
  event("allday", "Hausbegehung", "2027-03-10T00:00:00+00:00", "2027-03-11T00:00:00+00:00", { all_day: true }),
  event("w", "Wochenende", at(13, 11), at(13, 12)),
  event("s", "Serie", at(9, 16), at(9, 17), { is_recurring: true }),
  event("z", "Zweiter Kalender", at(11, 8), at(11, 9), { calendar_id: "second", calendar: "Zweitkalender" }),
  event("apr", "Aprilereignis", new Date(2027, 3, 5, 10).toISOString(), new Date(2027, 3, 5, 11).toISOString()),
];

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1280, height: 1300 } });
  const errors = [];
  const requests = [];
  const patches = [];
  const lastPatch = () => patches[patches.length - 1];
  const until = async (condition, message, timeout = 10000) => {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      if (await condition()) return;
      await new Promise(resolve => setTimeout(resolve, 25));
    }
    throw new Error(`Zeitüberschreitung: ${message}`);
  };
  const patchAfter = async (action, message) => {
    const before = patches.length;
    await action();
    await until(() => patches.length > before, message);
    return lastPatch();
  };
  page.on("pageerror", error => errors.push(error.stack || error.message));
  await page.addInitScript(() => localStorage.setItem("weg-board-token", "browser-test-token"));
  await page.route("**/api/**", async route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    let json = [];
    if (path === "/api/appointments/event" && route.request().method() === "PATCH") {
      patches.push(route.request().postDataJSON());
      return route.fulfill({ json: { uid: "x", calendar: "Testkalender", sync_pending: false } });
    }
    if (path === "/api/auth/me") json = { id: 1, name: "Test Admin", email: "test@example.com", role: "admin", active: true, community_ids: [1] };
    else if (path === "/api/communities") json = [{ id: 1, name: "Test-WEG", short_name: "Kurz", active: true }];
    else if (path === "/api/settings") json = settings;
    else if (path === "/api/dashboard") json = { recent_items: [], counts: {}, important_contractors: [] };
    else if (path.startsWith("/api/profile/column-order/")) json = { order: [] };
    else if (path === "/api/dashboard/layout") json = { stat_order: [], panel_order: [], hidden: [], initially_open: [], contact_order: [], appointments: { days: 30, limit: 5, calendar_ids: null }, tile_order: [], tile_sizes: {} };
    else if (path === "/api/appointments") {
      const start = url.searchParams.get("start"), end = url.searchParams.get("end");
      requests.push({ start, end });
      const from = start ? new Date(`${start}T00:00:00Z`).getTime() : 0;
      const to = end ? new Date(`${end}T00:00:00Z`).getTime() : Infinity;
      json = { write_calendar: "Testkalender", errors: [], synced_at: new Date().toISOString(), pending_count: 0,
        calendars: [{ id: "cal", name: "Testkalender" }, { id: "second", name: "Zweitkalender" }], writable_calendar_ids: ["cal"],
        events: start ? events.filter(entry => new Date(entry.start).getTime() < to && new Date(entry.end).getTime() > from) : [] };
    }
    await route.fulfill({ json });
  });
  const baseUrl = process.argv.find(value => /^https?:\/\//.test(value)) || "http://127.0.0.1:5173";
  try {
    await page.goto(baseUrl);
    await page.locator(".sidebar").getByRole("button", { name: "Termine", exact: true }).click();
    await page.getByRole("button", { name: "Kalender", exact: true }).click();
    const title = page.locator(".calendar-title");
    await title.waitFor();
    await page.getByLabel("Zu Datum springen").fill("2027-03-10");

    // Monat: 5 Wochen, höchstens drei Chips je Tag, Rest als „weitere“
    await title.getByText(/März 2027/).waitFor();
    assert.equal(await page.locator(".calendar-cell").count(), 35);
    const cell = page.locator(".calendar-cell").filter({ has: page.getByRole("button", { name: /Mittwoch, 10\. März/ }) });
    await cell.getByRole("button", { name: /Hausbegehung/ }).waitFor();
    assert.equal(await cell.locator(".calendar-chip").count(), 3);
    await cell.getByRole("button", { name: "+2 weitere" }).waitFor();

    // Kalender ausblenden
    await page.getByRole("button", { name: "Zweitkalender", exact: true }).click();
    assert.equal(await page.getByRole("button", { name: /Zweiter Kalender/ }).count(), 0);
    await page.getByRole("button", { name: "Zweitkalender", exact: true }).click();
    await page.getByRole("button", { name: /Zweiter Kalender/ }).waitFor();

    // Navigation: nächster Monat lädt den passenden Zeitraum
    await page.getByRole("button", { name: "Weiter", exact: true }).click();
    await title.getByText(/April 2027/).waitFor();
    await page.getByRole("button", { name: /Aprilereignis/ }).waitFor();
    assert.ok(requests.some(request => request.start <= "2027-04-01" && request.end >= "2027-05-01"));
    await page.getByRole("button", { name: "Zurück", exact: true }).click();
    await title.getByText(/März 2027/).waitFor();

    // Termin per Klick anlegen: Monat (+) und Zeitraster (freier Bereich)
    const modal = page.locator(".record-modal");
    await cell.hover();
    await cell.getByRole("button", { name: /Termin am 10\. März hinzufügen/ }).click();
    assert.equal(await modal.getByLabel("Beginn", { exact: true }).inputValue(), "2027-03-10T09:00");
    assert.equal(await modal.getByLabel("Ende", { exact: true }).inputValue(), "2027-03-10T10:00");
    await modal.getByRole("button", { name: "Abbrechen", exact: true }).click();
    await modal.waitFor({ state: "detached" });
    await page.getByRole("button", { name: "Woche", exact: true }).click();
    await page.locator('.calendar-day-column[data-day="2027-03-12"]').click({ position: { x: 10, y: 14 * 48 + 10 } });
    assert.equal(await modal.getByLabel("Beginn", { exact: true }).inputValue(), "2027-03-12T14:00");
    assert.equal(await modal.getByLabel("Ende", { exact: true }).inputValue(), "2027-03-12T15:00");
    await modal.getByRole("button", { name: "Abbrechen", exact: true }).click();
    await modal.waitFor({ state: "detached" });
    await page.getByRole("button", { name: "Monat", exact: true }).click();

    // Woche / Arbeitswoche mit überlappenden Terminen nebeneinander
    if (process.argv.includes("--screenshots")) await page.screenshot({ path: "scripts/calendar-month.png" });
    await page.getByRole("button", { name: "Woche", exact: true }).click();
    await title.getByText(/^KW 10/).waitFor();
    assert.equal(await page.locator(".calendar-day-column").count(), 7);
    const day = page.locator('.calendar-day-column[data-day="2027-03-10"]');
    const lefts = await day.locator(".calendar-event").evaluateAll(nodes => nodes.map(node => node.style.left));
    assert.equal(lefts.length, 4);
    assert.deepEqual([...new Set(lefts)].sort(), ["0%", "50%"]);
    await page.getByRole("button", { name: "Arbeitswoche", exact: true }).click();
    assert.equal(await page.locator(".calendar-day-column").count(), 5);
    assert.equal(await page.getByRole("button", { name: /Wochenende/ }).count(), 0);
    await page.getByRole("button", { name: "Woche", exact: true }).click();
    await page.getByRole("button", { name: /Wochenende/ }).waitFor();
    if (process.argv.includes("--screenshots")) await page.screenshot({ path: "scripts/calendar-week.png" });

    // Drag & Drop: Termin im Zeitraster verschieben
    const lunch = page.locator(".calendar-event").filter({ has: page.getByText("Mittag", { exact: true }) });
    let moved = await patchAfter(() => lunch.dragTo(page.locator('.calendar-day-column[data-day="2027-03-12"]'),
      { sourcePosition: { x: 10, y: 5 }, targetPosition: { x: 10, y: 15 * 48 + 5 } }), "Verschieben im Zeitraster");
    assert.ok(moved.event_id.includes(":c:"));
    assert.equal(moved.start, new Date(2027, 2, 12, 15, 0).toISOString());
    assert.equal(moved.end, new Date(2027, 2, 12, 16, 0).toISOString());
    assert.equal(moved.occurrence_only, undefined);
    assert.equal(moved.series_shift_minutes, undefined);
    assert.match(moved.tzid, /\//);

    // Dauer per Ziehen am unteren Rand ändern
    const mealBox = await page.locator(".calendar-event").filter({ has: page.getByText("Nachmittag", { exact: true }) }).locator(".calendar-resize").boundingBox();
    moved = await patchAfter(async () => {
      await page.mouse.move(mealBox.x + 20, mealBox.y + 3);
      await page.mouse.down();
      await page.mouse.move(mealBox.x + 20, mealBox.y + 3 + 48, { steps: 6 });
      await page.mouse.up();
    }, "Dauer ändern");
    assert.equal(moved.start, new Date(2027, 2, 10, 15, 0).toISOString());
    assert.equal(moved.end, new Date(2027, 2, 10, 17, 0).toISOString());
    assert.equal(await page.getByRole("dialog", { name: "Termin Details" }).count(), 0);

    // Tastatur: Alt+Pfeil verschiebt den fokussierten Termin
    await page.locator(".calendar-event").filter({ has: page.getByText("Mittag", { exact: true }) }).focus();
    moved = await patchAfter(() => page.keyboard.press("Alt+ArrowDown"), "Alt+Pfeil runter");
    assert.equal(moved.start, new Date(2027, 2, 10, 12, 30).toISOString());
    await page.locator(".calendar-event").filter({ has: page.getByText("Mittag", { exact: true }) }).focus();
    moved = await patchAfter(() => page.keyboard.press("Alt+ArrowLeft"), "Alt+Pfeil links");
    assert.equal(moved.start, new Date(2027, 2, 9, 12, 0).toISOString());

    // Serientermin: Rückfrage, dann nur dieser Termin bzw. ganze Serie
    const series = page.locator(".calendar-event").filter({ has: page.getByText("Serie", { exact: true }) });
    await series.dragTo(page.locator('.calendar-day-column[data-day="2027-03-10"]'), { sourcePosition: { x: 10, y: 5 }, targetPosition: { x: 10, y: 16 * 48 + 5 } });
    const ask = page.getByRole("dialog", { name: "Serientermin verschieben" });
    await ask.waitFor();
    moved = await patchAfter(() => ask.getByRole("button", { name: "Nur diesen Termin", exact: true }).click(), "Einzeltermin verschieben");
    await ask.waitFor({ state: "detached" });
    assert.equal(moved.occurrence_only, true);
    assert.equal(moved.start, new Date(2027, 2, 10, 16, 0).toISOString());
    await series.dragTo(page.locator('.calendar-day-column[data-day="2027-03-10"]'), { sourcePosition: { x: 10, y: 5 }, targetPosition: { x: 10, y: 16 * 48 + 5 } });
    await ask.waitFor();
    moved = await patchAfter(() => ask.getByRole("button", { name: "Ganze Serie", exact: true }).click(), "Serie verschieben");
    await ask.waitFor({ state: "detached" });
    assert.equal(moved.series_shift_minutes, 1440);
    assert.equal(moved.occurrence_only, undefined);

    // Drag & Drop im Monat behält die Uhrzeit
    await page.getByRole("button", { name: "Monat", exact: true }).click();
    await page.getByRole("button", { name: /Wochenende/ }).waitFor();
    moved = await patchAfter(() => page.getByRole("button", { name: /Wochenende/ }).dragTo(
      page.locator(".calendar-cell").filter({ has: page.getByRole("button", { name: /Montag, 15\. März/ }) })), "Verschieben im Monat");
    assert.equal(moved.start, new Date(2027, 2, 15, 11, 0).toISOString());
    assert.equal(moved.end, new Date(2027, 2, 15, 12, 0).toISOString());

    // Jahresansicht
    await page.getByRole("button", { name: "Jahr", exact: true }).click();
    await title.getByText(/2027/).waitFor();
    assert.equal(await page.locator(".calendar-minimonth").count(), 12);
    const busy = page.getByRole("button", { name: /Mittwoch, 10\. März: \d+ Termine/ });
    await busy.waitFor();
    await busy.click();
    await title.getByText(/Mittwoch, 10\. März 2027/).waitFor();
    assert.equal(await page.locator(".calendar-day-column").count(), 1);

    // Tag
    await page.getByRole("button", { name: "Tag", exact: true }).click();
    assert.equal(await page.locator(".calendar-day-column").count(), 1);
    await title.getByText(/Mittwoch, 10\. März 2027/).waitFor();

    // Termin öffnen: Details mit Bearbeiten
    await page.locator(".calendar-event").filter({ has: page.getByText("Mittag", { exact: true }) }).click();
    const dialog = page.getByRole("dialog", { name: "Termin Details" });
    await dialog.getByText("Mittag", { exact: true }).waitFor();
    await dialog.getByRole("button", { name: "Termin bearbeiten", exact: true }).waitFor();
    await dialog.getByRole("button", { name: "Schließen", exact: true }).last().click();
    await dialog.waitFor({ state: "detached" });

    // Auswahl bleibt nach Neuladen erhalten
    await page.reload();
    await page.locator(".sidebar").getByRole("button", { name: "Termine", exact: true }).click();
    await page.locator(".calendar-title").waitFor();
    assert.equal(await page.getByRole("button", { name: "Tag", exact: true }).getAttribute("aria-pressed"), "true");
    await page.getByRole("button", { name: "Liste", exact: true }).click();
    await page.getByRole("heading", { name: "Anstehende Termine", exact: true }).waitFor();

    assert.equal(errors.length, 0, errors.join("\n"));
    console.log("Calendar views (month, week, work week, day), navigation, overlap layout, filters and details passed.");
  } catch (error) {
    await page.screenshot({ path: "scripts/calendar-test-failure.png", fullPage: true }).catch(() => {});
    throw error;
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
