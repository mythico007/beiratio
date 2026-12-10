// Run with the frontend Vite server running: node scripts\test_item_status_colors.cjs [URL]
const assert = require("node:assert/strict");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

const areas = ["items", "documents", "resolutions", "offers", "inspections", "contractors", "projects", "warranties", "reports", "events", "agenda", "appointments", "units", "meters"];
const rights = Object.fromEntries(areas.map(area => [area, { view: true, create: true, edit: true, delete: true }]));
const settings = {
  categories: ["Allgemein"], item_categories: ["Wartung"], item_statuses: ["Offen", "Erledigt"],
  item_status_colors: {}, meeting_statuses: ["Offen", "Erledigt"], meeting_status_colors: {}, item_filters: [],
  community_selector_display: "name", trades: ["Heizung"], onedrive_enabled: false,
  permissions: Object.fromEntries(["admin", "board", "owner", "viewer"].map(role => [role, rights])),
  navigation_order: ["dashboard", ...areas],
  community: { id: 1, name: "Test-WEG", short_name: "", buildings: [], meter_types: [], installation_locations: [],
    waste_calendar: { title: "Abfall", description: "", occurrences: 2, display: "text", show_location: false } },
};
const item = { id: 42, title: "Heizung warten", category: "Wartung", status: "Offen", number: "V-42", description: "Details zum Vorgang", document_ids: [] };
const layout = {
  stat_order: ["open", "overdue", "inspections", "documents", "projects"],
  panel_order: ["recent", "shortcuts", "waste", "deadlines", "contacts", "appointments"],
  hidden: [], initially_open: ["recent"], contact_order: [],
  appointments: { days: 30, limit: 5, calendar_ids: null },
  tile_order: ["open", "overdue", "inspections", "documents", "projects", "recent", "shortcuts", "waste", "deadlines", "contacts", "appointments", "item_trend"],
  tile_sizes: {},
};

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(() => localStorage.setItem("weg-board-token", "browser-test-token"));
  await page.route("**/api/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    let json = [];
    if (path === "/api/auth/me") json = { id: 1, name: "Admin", email: "admin@example.com", role: "admin", active: true, community_ids: [1] };
    else if (path === "/api/communities") json = [{ id: 1, name: "Test-WEG", short_name: "", active: true }];
    else if (path === "/api/settings") json = settings;
    else if (path === "/api/settings/item-statuses") {
      Object.assign(settings, request.postDataJSON());
      json = { item_statuses: settings.item_statuses, item_status_colors: settings.item_status_colors };
    } else if (path === "/api/dashboard") json = { recent_items: [item], counts: {}, important_contractors: [] };
    else if (path === "/api/dashboard/layout") json = layout;
    else if (path.startsWith("/api/profile/column-order/")) json = { order: [] };
    else if (path === "/api/items") json = [item];
    else if (path === "/api/appointments") json = { calendars: [], events: [], errors: [] };
    else if (path === "/api/waste-calendar") json = { events: [], configured: false };
    await route.fulfill({ json });
  });
  try {
    await page.goto(process.argv[2] || "http://127.0.0.1:5173");
    const nav = page.locator(".sidebar");
    const recent = page.locator(".recent-panel");
    await recent.getByRole("button", { name: /Heizung warten/ }).waitFor();
    assert.equal(await recent.locator(".status-pill").evaluate(el => getComputedStyle(el).backgroundColor), "rgb(255, 246, 231)");
    await nav.getByRole("button", { name: "Admin-Einstellungen", exact: true }).click();
    await page.locator(".settings-tree").getByRole("button", { name: "Vorgangsstatus" }).click();
    await page.getByLabel("Hintergrundfarbe Offen").fill("#123456");
    await page.getByLabel("Schriftfarbe Offen").fill("#abcdef");
    await page.locator(".settings-panel").getByRole("button", { name: "Speichern", exact: true }).click();
    await page.getByText("Einstellungen gespeichert.", { exact: true }).waitFor();
    assert.deepEqual(settings.item_status_colors.Offen, { background: "#123456", text: "#abcdef" });
    await nav.getByRole("button", { name: "Übersicht", exact: true }).click();
    const recentItem = recent.getByRole("button", { name: /Heizung warten/ });
    await recentItem.waitFor();
    assert.equal(await recentItem.locator(".status-pill").evaluate(el => getComputedStyle(el).backgroundColor), "rgb(18, 52, 86)");
    assert.equal(await recentItem.locator(".status-pill").evaluate(el => getComputedStyle(el).color), "rgb(171, 205, 239)");
    await recentItem.focus();
    await page.keyboard.press("Enter");
    const detail = page.getByRole("dialog", { name: "Vorgang Details" });
    await detail.getByText("Details zum Vorgang").waitFor();
    await detail.getByRole("button", { name: "Schließen", exact: true }).first().click();
    await nav.getByRole("button", { name: "Vorgänge", exact: true }).click();
    const pill = page.locator('tr[data-record-id="42"] .status-pill');
    await pill.waitFor();
    assert.equal(await pill.evaluate(el => getComputedStyle(el).backgroundColor), "rgb(18, 52, 86)");
    assert.equal(await pill.evaluate(el => getComputedStyle(el).color), "rgb(171, 205, 239)");
    await nav.getByRole("button", { name: "Admin-Einstellungen", exact: true }).click();
    await page.locator(".settings-tree").getByRole("button", { name: "Vorgangsstatus" }).click();
    await page.getByRole("button", { name: "Standard wiederherstellen", exact: true }).click();
    await page.locator(".settings-panel").getByRole("button", { name: "Speichern", exact: true }).click();
    await page.getByText("Einstellungen gespeichert.", { exact: true }).waitFor();
    assert.deepEqual(settings.item_status_colors, {});
    assert.deepEqual(errors, []);
    console.log("Statusfarben und Dashboard-Navigation erfolgreich geprüft.");
  } catch (error) {
    console.error("Browserfehler:", errors, "Seiteninhalt:", await page.locator("body").innerText().catch(() => ""));
    throw error;
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
