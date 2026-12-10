// Run with the frontend Vite server running: node scripts\test_calendar_mobile.cjs [URL]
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
  { id: `cal:a:${at(10, 9)}`, calendar_id: "cal", calendar: "Testkalender", title: "Besprechung", start: at(10, 9), end: at(10, 10), description: "", location: "",
    all_day: false, reminders: [], is_recurring: false, work_item_ids: [], activity_id: null },
  { id: `cal:apr:${new Date(2027, 3, 5, 10).toISOString()}`, calendar_id: "cal", calendar: "Testkalender", title: "Aprilereignis", start: new Date(2027, 3, 5, 10).toISOString(),
    end: new Date(2027, 3, 5, 11).toISOString(), description: "", location: "", all_day: false, reminders: [], is_recurring: false, work_item_ids: [], activity_id: null },
];

(async () => {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  const page = await context.newPage();
  const errors = [];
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
      const from = start ? new Date(`${start}T00:00:00Z`).getTime() : 0;
      const to = end ? new Date(`${end}T00:00:00Z`).getTime() : Infinity;
      json = { write_calendar: "Testkalender", errors: [], synced_at: new Date().toISOString(), pending_count: 0,
        calendars: [{ id: "cal", name: "Testkalender" }], writable_calendar_ids: ["cal"],
        events: start ? events.filter(entry => new Date(entry.start).getTime() < to && new Date(entry.end).getTime() > from) : [] };
    }
    await route.fulfill({ json });
  });
  const baseUrl = process.argv.find(value => /^https?:\/\//.test(value)) || "http://127.0.0.1:5173";
  const noPageOverflow = async label => assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), `${label}: Seite läuft seitlich über`);
  try {
    await page.goto(baseUrl);
    await page.getByRole("button", { name: "Menü öffnen" }).tap();
    await page.locator(".sidebar").getByRole("button", { name: "Termine", exact: true }).tap();
    await page.getByRole("button", { name: "Kalender", exact: true }).tap();
    const title = page.locator(".calendar-title");
    await title.waitFor();
    await page.getByLabel("Zu Datum springen").fill("2027-03-10");
    await title.getByText(/März 2027/).waitFor();
    await noPageOverflow("Monat");
    if (process.argv.includes("--screenshots")) await page.screenshot({ path: "scripts/calendar-mobile-month.png", fullPage: true });

    // Wischen wechselt den Monat
    const swipe = (from, to) => page.evaluate(([x1, x2]) => {
      const element = document.querySelector(".calendar-view");
      const touch = (type, x) => {
        const point = new Touch({ identifier: 1, target: element, clientX: x, clientY: 400 });
        element.dispatchEvent(new TouchEvent(type, { bubbles: true, cancelable: true, touches: type === "touchend" ? [] : [point], changedTouches: [point] }));
      };
      touch("touchstart", x1); touch("touchend", x2);
    }, [from, to]);
    await swipe(300, 100);
    await title.getByText(/April 2027/).waitFor();
    await page.getByRole("button", { name: /Aprilereignis/ }).waitFor();
    await swipe(100, 300);
    await title.getByText(/März 2027/).waitFor();

    // Tippen: Termin wählen, „Im Kalender verschieben“, Zieltag antippen (Uhrzeit bleibt)
    await page.getByRole("button", { name: /Besprechung/ }).tap();
    const dialog = page.getByRole("dialog", { name: "Termin Details" });
    await dialog.getByRole("button", { name: "Im Kalender verschieben", exact: true }).tap();
    await page.getByText(/„Besprechung“ verschieben: Tippen Sie auf/).waitFor();
    const monthMove = await patchAfter(() => page.locator(".calendar-cell").filter({ has: page.getByRole("button", { name: /Freitag, 12\. März/ }) }).tap({ position: { x: 20, y: 40 } }), "Verschieben per Antippen im Monat");
    assert.equal(monthMove.start, new Date(2027, 2, 12, 9, 0).toISOString());
    assert.equal(await page.getByText(/verschieben: Tippen Sie auf/).count(), 0);

    // Wochenraster: seitlich scrollbar, Zeitpunkt antippen
    await page.getByRole("button", { name: "Woche", exact: true }).tap();
    await title.getByText(/^KW 10/).waitFor();
    await noPageOverflow("Woche");
    if (process.argv.includes("--screenshots")) await page.screenshot({ path: "scripts/calendar-mobile-week.png" });
    assert.ok(await page.locator(".calendar-time").evaluate(node => node.scrollWidth > node.clientWidth), "Zeitraster scrollt nicht seitlich");
    await page.locator('.calendar-event').first().tap();
    await dialog.getByRole("button", { name: "Im Kalender verschieben", exact: true }).tap();
    const column = page.locator('.calendar-day-column[data-day="2027-03-11"]');
    await column.scrollIntoViewIfNeeded();
    const moved = await patchAfter(() => column.tap({ position: { x: 20, y: 14 * 48 + 5 } }), "Verschieben per Antippen im Raster");
    assert.equal(moved.start, new Date(2027, 2, 11, 14, 0).toISOString());
    assert.equal(moved.end, new Date(2027, 2, 11, 15, 0).toISOString());

    // Abbrechen des Verschiebemodus
    await page.locator('.calendar-event').first().tap();
    await dialog.getByRole("button", { name: "Im Kalender verschieben", exact: true }).tap();
    const before = patches.length;
    await page.getByRole("button", { name: "Abbrechen", exact: true }).tap();
    assert.equal(await page.getByText(/verschieben: Tippen Sie auf/).count(), 0);
    assert.equal(patches.length, before);

    assert.equal(errors.length, 0, errors.join("\n"));
    console.log("Mobile calendar: swipe navigation, tap-to-move, horizontal scrolling and overflow checks passed.");
  } catch (error) {
    await page.screenshot({ path: "scripts/calendar-mobile-failure.png", fullPage: true }).catch(() => {});
    throw error;
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
