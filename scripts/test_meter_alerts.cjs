// Run with the frontend Vite server running: node scripts\test_meter_alerts.cjs [URL]
const assert = require("node:assert/strict");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

function photoWithDate(date) {
  const tiff = Buffer.alloc(64);
  tiff.write("II"); tiff.writeUInt16LE(42, 2); tiff.writeUInt32LE(8, 4);
  tiff.writeUInt16LE(1, 8); tiff.writeUInt16LE(0x8769, 10); tiff.writeUInt16LE(4, 12);
  tiff.writeUInt32LE(1, 14); tiff.writeUInt32LE(26, 18);
  tiff.writeUInt16LE(1, 26); tiff.writeUInt16LE(0x9003, 28); tiff.writeUInt16LE(2, 30);
  tiff.writeUInt32LE(20, 32); tiff.writeUInt32LE(44, 36); tiff.write(`${date}\0`, 44, "ascii");
  const exif = Buffer.concat([Buffer.from("Exif\0\0"), tiff]);
  const header = Buffer.alloc(4);
  header.writeUInt16BE(0xffe1, 0); header.writeUInt16BE(exif.length + 2, 2);
  return { name: "zaehler.jpg", mimeType: "image/jpeg", buffer: Buffer.concat([Buffer.from([0xff, 0xd8]), header, exif, Buffer.from([0xff, 0xd9])]) };
}

function pngWithDate(date) {
  const tiff = photoWithDate(date).buffer.subarray(12, 76);
  const chunk = Buffer.alloc(8);
  chunk.writeUInt32BE(tiff.length); chunk.write("eXIf", 4);
  return { name: "zaehler.png", mimeType: "image/png", buffer: Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk, tiff, Buffer.alloc(4),
    Buffer.from([0, 0, 0, 0, 73, 69, 78, 68, 0, 0, 0, 0]),
  ]) };
}

const areaNames = ["items", "documents", "resolutions", "offers", "inspections", "contractors", "projects", "warranties", "reports", "events", "agenda", "appointments", "units", "meters"];
const rights = Object.fromEntries(areaNames.map(area => [area, { view: true, create: true, edit: true, delete: true }]));
const settings = {
  categories: ["Allgemein"], item_categories: ["Wartung"], item_statuses: ["Offen"], meeting_statuses: ["Geplant"],
  trades: ["Heizung"], onedrive_enabled: false, community_selector_display: "long",
  permissions: Object.fromEntries(["admin", "board", "owner", "viewer"].map(role => [role, rights])),
  navigation_order: ["dashboard", ...areaNames],
  community: { id: 1, name: "Test-WEG", short_name: "Kurz", meeting_appointment_marker: "", meeting_appointment_category: "",
    waste_calendar: { title: "Abfall", description: "", occurrences: 2, display: "text", show_location: false },
    buildings: [], installation_locations: ["Keller"], meter_types: [{ name: "Strom", units: ["kWh"] }, { name: "Temperatur", units: ["°C"] }] },
};
const meter = { id: 1, name: "Allgemeinstrom", meter_number: "S1", meter_type: "Strom", building: "", installation_location: "Keller", unit: "kWh",
  is_active: true, replaces_meter_id: null, replacement_date: null, replaced_at: null, latest_reading: 500, latest_reading_date: "2027-03-10" };
const replacedMeter = { ...meter, id: 2, name: "Alte Stromuhr", meter_number: "S0", is_active: false, replaces_meter_id: null,
  replacement_date: null, replaced_at: "2027-03-01", latest_reading: 450, latest_reading_date: "2027-03-01" };
const message = "Allgemeinstrom (S1): Verbrauch im Zeitraum 500 kWh in 30 Tagen liegt über dem kritischen Wert 400 kWh.";
const alert = { rule_id: 1, level: "critical", check_type: "consumption", check_label: "Verbrauch im Zeitraum", meter_id: 1, meter_name: "Allgemeinstrom",
  meter_number: "S1", meter_type: "Strom", building: "", unit: "kWh", value: 500, message: `${message} · Zeitraum unvollständig · zeitanteilige Schätzung`,
  period_days: 30, notify_email: false, partial: true, estimated: true, covered_days: 10, previous_covered_days: null, measured_at: null };
const missing = { ...alert, rule_id: 20, meter_id: 20, meter_name: "Fehlende Daten", level: "no_data",
  value: null, message: "", partial: false, estimated: false, covered_days: 0 };

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1280, height: 1300 } });
  const errors = [];
  const writes = [];
  const readingWrites = [];
  const replacementWrites = [];
  let staleCount = 1;
  const readings = [{ id: 1, meter_id: 1, reading_date: "2027-03-10", reading_time: "08:00:00",
    reading_fold: 0, reading_offset: "+0100", value: 500, previous_value: 450, difference: 50, created_by: "Test", photos: [], is_replacement_reading: false },
    { id: 2, meter_id: 1, reading_date: "2027-03-09", reading_time: "08:00:00", reading_fold: 0, reading_offset: "+0100",
      value: 450, previous_value: null, difference: null, created_by: "Test", photos: [], is_replacement_reading: false }];
  const replacementSnapshot = { new_meter_id: 1, new_meter_number: "S1",
    end: { id: 30, reading_date: "2027-03-01", reading_time: "10:00:00", reading_fold: 0, value: 450 },
    start: { id: 31, reading_date: "2027-03-01", reading_time: "10:00:00", reading_fold: 0, value: 0 } };
  const correctionWrites = [];
  let rules = [{ id: 1, name: "", scope: "meter", meter_id: 1, meter_label: "Allgemeinstrom (S1)", meter_type: "", check_type: "consumption",
    check_label: "Verbrauch im Zeitraum", period_days: 30, warn_threshold: 100, critical_threshold: 400, enabled: true, notify_email: false }];
  await page.addInitScript(() => localStorage.setItem("weg-board-token", "browser-test-token"));
  page.on("pageerror", error => errors.push(error.stack || error.message));
  await page.route("**/api/**", async route => {
    const request = route.request();
    const requestUrl = new URL(request.url());
    const path = requestUrl.pathname;
    const method = request.method();
    let json = [];
    if (path === "/api/meter-alert-rules" && method === "POST") {
      writes.push(request.postDataJSON());
      const body = request.postDataJSON();
      const saved = { ...body, id: rules.length + 1, meter_label: "", check_label: body.check_type === "annual_increase" ? "Anstieg gegenüber Vorjahr" : "Ablesung überfällig" };
      rules = [...rules, saved];
      return route.fulfill({ status: 201, json: saved });
    }
    if (path === "/api/meter-alert-rules") json = rules;
    else if (path === "/api/meters/alerts") json = { results: [alert, missing], alerts: [alert] };
    else if (path === "/api/meters/temperature-status") json = { stale_count: staleCount };
    else if (path === "/api/meters/time-options") json = { timezone: "Europe/Berlin",
      options: requestUrl.searchParams.get("reading_date") === "2026-10-25" && requestUrl.searchParams.get("reading_time") === "02:30"
        ? [{ fold: 0, offset: "+0200" }, { fold: 1, offset: "+0100" }] : [{ fold: 0, offset: "+0100" }] };
    else if (path === "/api/meters/2/replacement" && method === "GET") json = replacementSnapshot;
    else if (path === "/api/meters/2/replacement" && method === "PATCH") {
      correctionWrites.push(request.postDataJSON());
      json = replacementSnapshot;
    }
    else if (path === "/api/meters/readings/1" && method === "PATCH") {
      const body = request.postDataJSON();
      if (Number(body.value) === 999) return route.fulfill({ status: 409, json: { detail: "Messwert wurde zwischenzeitlich geändert." } });
      Object.assign(readings[0], { reading_date: body.reading_date, reading_time: body.reading_time, value: Number(body.value) });
      json = readings[0];
    }
    else if (path.startsWith("/api/meters/") && method === "PATCH") {
      Object.assign(meter, request.postDataJSON());
      json = meter;
    }
    else if (path === "/api/meters/1/replace" && method === "POST") {
      replacementWrites.push(request.postDataJSON());
      json = { ...meter, id: 3, meter_number: "NEU" };
      return route.fulfill({ status: 201, json });
    }
    else if (/^\/api\/meters\/\d+\/readings$/.test(path) && method === "POST") {
      const postData = request.postData() || "";
      const readField = name => new RegExp(`name="${name}"\\r\\n\\r\\n([^\\r\\n]*)`).exec(postData)?.[1] ?? "";
      const body = { reading_date: readField("reading_date"), reading_time: readField("reading_time"), value: readField("value"),
        rollover_modulus: readField("rollover_modulus") };
      readingWrites.push(body);
      if (body.reading_time === "08:00") return route.fulfill({ status: 409, json: { detail: "Für diesen Zähler ist zu diesem Zeitpunkt bereits ein Messwert erfasst." } });
      json = { id: 1, meter_id: 1, reading_date: body.reading_date, reading_time: `${body.reading_time}:00`,
        value: Number(body.value), previous_value: 500, difference: Number(body.value) - 500, photos: [], is_replacement_reading: false };
      return route.fulfill({ status: 201, json });
    }
    else if (path === "/api/meters") json = [meter, replacedMeter];
    else if (path === "/api/meters/overview") json = { date_from: "2027-01-01", date_to: "2027-03-10", meters: [] };
    else if (path === "/api/auth/me") json = { id: 1, name: "Test Admin", email: "test@example.com", role: "admin", active: true, community_ids: [1] };
    else if (path === "/api/communities") json = [{ id: 1, name: "Test-WEG", short_name: "Kurz", active: true }];
    else if (path === "/api/settings") json = settings;
    else if (path === "/api/dashboard") json = { recent_items: [], counts: {}, important_contractors: [], meter_alerts: [alert], meter_data_gaps: 2, meter_temperature_stale: 1 };
    else if (path.startsWith("/api/profile/column-order/")) json = { order: [] };
    else if (path === "/api/dashboard/layout") json = { stat_order: [], panel_order: [], hidden: [], initially_open: [], contact_order: [], appointments: { days: 30, limit: 5, calendar_ids: null }, tile_order: [], tile_sizes: {} };
    else if (path.startsWith("/api/meters/") && path.endsWith("/readings")) json = readings;
    await route.fulfill({ json });
  });
  const baseUrl = process.argv.find(value => /^https?:\/\//.test(value)) || "http://127.0.0.1:5173";
  try {
    await page.goto(baseUrl);
    const banner = page.locator(".meter-alert-banner[role=alert]");
    await banner.waitFor();
    assert.match(await banner.innerText(), /1 Überschreitung/);
    assert.match(await banner.innerText(), /Kritisch: Allgemeinstrom/);
    await page.getByRole("region", { name: "Zählerüberwachung: Datenlücken" }).getByText("2 Regelauswertungen haben fehlende oder unvollständige Messdaten.").waitFor();
    await page.getByRole("region", { name: "Veraltete Temperaturen" }).getByText("1 Fühler hat keine aktuelle Messung.").waitFor();
    staleCount = 0;
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await page.getByRole("region", { name: "Veraltete Temperaturen" }).waitFor({ state: "detached" });
    staleCount = 1;
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await page.getByRole("region", { name: "Veraltete Temperaturen" }).waitFor();
    await banner.getByRole("button", { name: /Zu den Zählerständen/ }).click();

    const panel = page.locator(".meter-monitoring");
    await panel.waitFor();
    await panel.locator(".meter-rule").first().waitFor();
    assert.match(await panel.innerText(), /Allgemeinstrom \(S1\)/);
    assert.match(await panel.locator(".alert-badge").innerText(), /Kritisch/);
    await panel.getByText(/Fehlende Daten · Verbrauch im Zeitraum: Keine Daten/).waitFor();
    assert.match(await panel.innerText(), /Zeitraum unvollständig/);
    assert.match(await panel.innerText(), /zeitanteilige Schätzung/);
    assert.match(await panel.innerText(), /Abgedeckt: 10 von 30 Tagen/);
    await panel.getByRole("button", { name: "Regel hinzufügen" }).click();
    for (const width of [1280, 390, 320]) {
      await page.setViewportSize({ width, height: 900 });
      const layout = await panel.evaluate(element => {
        const panelRect = element.getBoundingClientRect();
        const formRect = element.querySelector(".meter-form").getBoundingClientRect();
        const checkbox = element.querySelector('input[name="rule_mail"]').getBoundingClientRect();
        const warn = element.querySelector('input[name="rule_warn"]').getBoundingClientRect();
        const critical = element.querySelector('input[name="rule_critical"]').getBoundingClientRect();
        return {
          viewport: document.documentElement.scrollWidth <= innerWidth,
          inset: formRect.left > panelRect.left && formRect.right < panelRect.right,
          checkboxWidth: checkbox.width,
          checkboxHeight: checkbox.height,
          thresholdsAligned: Math.abs(warn.top - critical.top) < 1,
        };
      });
      assert.equal(layout.viewport, true, `Kein horizontaler Überlauf bei ${width}px`);
      assert.equal(layout.inset, true, `Formular innerhalb des Panels bei ${width}px`);
      assert.ok(layout.checkboxWidth <= 24 && layout.checkboxHeight <= 24, `Angemessene Checkboxgröße bei ${width}px`);
      if (width > 760) assert.equal(layout.thresholdsAligned, true, "Schwellwerte auf einer Zeile");
    }
    await panel.locator('select[name="rule_scope"]').selectOption("type");
    await panel.locator('select[name="rule_check"]').selectOption("overdue");
    assert.equal(await panel.locator('input[name="rule_period"]').count(), 0);
    await panel.locator('input[name="rule_warn"]').fill("30");
    await panel.locator('input[name="rule_critical"]').fill("60");
    await panel.locator('input[name="rule_mail"]').check();
    await panel.getByRole("button", { name: "Speichern" }).click();
    await panel.getByText("Alle Zähler „Strom“").waitFor();
    assert.deepEqual(writes, [{ name: "", scope: "type", meter_id: null, meter_type: "Strom", check_type: "overdue", period_days: 30,
      warn_threshold: 30, critical_threshold: 60, enabled: true, notify_email: true }]);
    await panel.getByRole("button", { name: "Regel hinzufügen" }).click();
    await panel.locator('select[name="rule_check"]').selectOption("annual_increase");
    assert.equal(await panel.locator('input[name="rule_period"]').count(), 0);
    await panel.locator('input[name="rule_warn"]').fill("20");
    await panel.getByRole("button", { name: "Speichern" }).click();
    assert.equal(writes[1].check_type, "annual_increase");
    assert.equal(writes[1].period_days, 365);
    await panel.getByRole("button", { name: "Regel hinzufügen" }).click();
    await panel.locator('select[name="rule_scope"]').selectOption("type");
    await panel.locator('select[name="rule_type"]').selectOption("Temperatur");
    await panel.locator('select[name="rule_check"]').selectOption("temperature_low");
    assert.equal(await panel.locator('input[name="rule_period"]').count(), 0);
    await panel.locator('input[name="rule_warn"]').fill("-1");
    await panel.locator('input[name="rule_critical"]').fill("-3");
    await panel.getByRole("button", { name: "Speichern" }).click();
    assert.equal(writes[2].check_type, "temperature_low");
    assert.equal(writes[2].warn_threshold, -1);
    const meterList = page.locator(".meter-master");
    assert.match(await meterList.innerText(), /Letzter Stand: 500 kWh\s+Ablesedatum: 10\.3\.2027/);
    await page.getByLabel("Zähler nach Status filtern").selectOption("replaced");
    assert.equal(await meterList.locator(".meter-card").count(), 1);
    assert.match(await meterList.innerText(), /Alte Stromuhr/);
    await page.getByLabel("Zähler nach Status filtern").selectOption("active");
    assert.equal(await meterList.locator(".meter-card").count(), 1);
    assert.match(await meterList.innerText(), /Allgemeinstrom/);
    await page.getByLabel("Zähler nach Status filtern").selectOption("all");
    assert.equal(await meterList.locator(".meter-card").count(), 2);
    await meterList.getByRole("button", { name: "Bearbeiten", exact: true }).click();
    await page.waitForFunction(() => document.activeElement === document.querySelector(".meter-edit-form input"));
    await page.waitForFunction(() => {
      const rect = document.querySelector(".meter-edit-form").getBoundingClientRect();
      return rect.top >= 0 && rect.top < innerHeight;
    });
    const meterNumber = meterList.getByLabel("Zählernummer (optional bei Fühlern)", { exact: true });
    assert.equal(await meterNumber.isEditable(), true);
    await meterNumber.fill("S1-korrigiert");
    await meterList.getByRole("button", { name: "Speichern", exact: true }).click();
    await meterList.getByText("Nr. S1-korrigiert").waitFor();
    const readingForm = page.locator(".meter-entry form");
    const chart = page.getByRole("region", { name: "Messwertverlauf" });
    await chart.getByRole("img", { name: /Messwert: 2 Werte/ }).waitFor();
    await chart.getByRole("button", { name: "Verbrauch" }).click();
    await chart.getByRole("img", { name: /Verbrauch: 1 Werte/ }).waitFor();
    await chart.getByRole("button", { name: "Messwerte" }).click();
    await chart.getByLabel("Verlauf von").fill("2027-03-10");
    await chart.getByRole("img", { name: /Messwert: 1 Werte/ }).waitFor();
    await chart.getByRole("button", { name: "Gesamter Zeitraum" }).click();
    await chart.getByRole("button", { name: "Hineinzoomen" }).click();
    assert.notEqual(await chart.getByLabel("Verlauf von").inputValue(), "");
    await chart.getByRole("button", { name: "Herauszoomen" }).click();
    await chart.getByRole("button", { name: "Gesamter Zeitraum" }).click();
    const dateField = readingForm.locator('[name="reading_date"]');
    const timeField = readingForm.locator('[name="reading_time"]');
    const images = readingForm.locator('[name="images"]');
    await images.setInputFiles(photoWithDate("2025:11:12 08:42:00"));
    await readingForm.getByRole("status").filter({ hasText: "Aufnahmedatum des ersten Bildes wurde" }).waitFor();
    assert.equal(await dateField.inputValue(), "2025-11-12");
    assert.equal(await timeField.inputValue(), "08:42");
    await images.setInputFiles(pngWithDate("2025:12:13 14:25:00"));
    await page.waitForFunction(() => document.querySelector('input[name="reading_date"]')?.value === "2025-12-13");
    assert.equal(await timeField.inputValue(), "14:25");
    await dateField.fill("2026-10-25");
    await timeField.fill("02:30");
    const timeVariant = readingForm.getByLabel("Zeitvariante (Europe/Berlin)");
    await timeVariant.waitFor();
    assert.equal(await timeVariant.getAttribute("required"), "");
    await timeVariant.selectOption("1");
    assert.equal(await timeVariant.inputValue(), "1");
    await dateField.fill("2024-01-02");
    await timeField.fill("");
    await images.setInputFiles(photoWithDate("2026:03:04 12:34:00"));
    await page.waitForFunction(() => document.querySelector('input[name="reading_time"]')?.value === "12:34");
    assert.equal(await dateField.inputValue(), "2024-01-02");
    await timeField.fill("09:15");
    await images.setInputFiles(photoWithDate("2023:10:05 13:20:00"));
    await readingForm.getByRole("status").filter({ hasText: "Selbst eingegebenes Datum" }).waitFor();
    assert.equal(await dateField.inputValue(), "2024-01-02");
    assert.equal(await timeField.inputValue(), "09:15");
    await images.setInputFiles({ name: "ohne-metadaten.png", mimeType: "image/png", buffer: Buffer.from("kein EXIF") });
    await readingForm.getByRole("status").filter({ hasText: /kein Aufnahmedatum|konnte nicht gelesen/ }).waitFor();
    assert.equal(await dateField.inputValue(), "2024-01-02");
    assert.equal(await timeField.inputValue(), "09:15");
    await images.setInputFiles([]);
    await readingForm.locator('[name="reading_date"]').fill("2027-03-10");
    await readingForm.locator('[name="reading_time"]').fill("08:00");
    await readingForm.locator('[name="value"]').fill("510");
    await readingForm.getByRole("button", { name: "Zählerstand speichern" }).click();
    await page.getByRole("alert").filter({ hasText: "zu diesem Zeitpunkt bereits ein Messwert" }).waitFor();
    await readingForm.locator('[name="reading_time"]').fill("08:01");
    await readingForm.getByRole("button", { name: "Zählerstand speichern" }).click();
    await page.getByRole("alert").filter({ hasText: "zu diesem Zeitpunkt bereits ein Messwert" }).waitFor({ state: "detached" });
    for (let waited = 0; readingWrites.length < 2 && waited < 10000; waited += 50) await page.waitForTimeout(50);
    assert.deepEqual(readingWrites.map(({ reading_date, reading_time, value }) => [reading_date, reading_time, value]),
      [["2027-03-10", "08:00", "510"], ["2027-03-10", "08:01", "510"]]);
    await dateField.fill("2027-03-10");
    await timeField.fill("09:00");
    await readingForm.locator('[name="value"]').fill("400");
    const declineDecrease = new Promise(resolve => page.once("dialog", async dialog => { await dialog.dismiss(); resolve(); }));
    await readingForm.getByRole("button", { name: "Zählerstand speichern" }).click();
    await declineDecrease;
    assert.equal(readingWrites.length, 2);
    const acceptDecrease = new Promise(resolve => page.once("dialog", async dialog => { await dialog.accept(); resolve(); }));
    await readingForm.getByRole("button", { name: "Zählerstand speichern" }).click();
    await acceptDecrease;
    await page.waitForFunction(() => document.querySelector('input[name="value"]')?.value === "");
    assert.equal(readingWrites.length, 3);
    await dateField.fill("2027-03-10");
    await timeField.fill("10:00");
    await readingForm.locator('[name="value"]').fill("5");
    await readingForm.getByLabel("Zählerüberlauf seit vorheriger Ablesung").check();
    await readingForm.getByLabel("Zählumfang (kWh)").fill("1000");
    await readingForm.getByRole("button", { name: "Zählerstand speichern" }).click();
    await page.waitForFunction(() => document.querySelector('input[name="value"]')?.value === "");
    assert.equal(readingWrites.at(-1).rollover_modulus, "1000");
    const history = page.locator(".meter-history");
    await history.locator(".meter-reading").first().getByRole("button", { name: "Bearbeiten", exact: true }).click();
    const edit = history.getByRole("form", { name: "Messwert bearbeiten" });
    await edit.getByLabel("Messwert (kWh)").fill("999");
    await edit.getByRole("button", { name: "Änderung speichern" }).click();
    await edit.getByRole("alert").getByText(/zwischenzeitlich geändert/).waitFor();
    await edit.getByLabel("Uhrzeit").fill("07:30:00");
    await edit.getByLabel("Messwert (kWh)").fill("505");
    await edit.getByRole("button", { name: "Änderung speichern" }).click();
    await edit.waitFor({ state: "detached" });
    await history.getByText("505 kWh").waitFor();
    await meterList.getByRole("button", { name: "Zähler ersetzen" }).click();
    const replace = page.locator(".meter-replacement");
    await replace.getByLabel("Neue Zählernummer").fill("NEU");
    await replace.getByLabel("Wechseldatum").fill("2027-03-10");
    await replace.getByLabel("Wechseluhrzeit").fill("07:30");
    await replace.getByLabel("End-Wert des alten Zählers (kWh)").fill("510");
    await replace.getByLabel("Start-Wert des neuen Zählers (kWh)").fill("0");
    page.once("dialog", dialog => dialog.dismiss());
    await replace.getByRole("button", { name: "Zählerwechsel speichern" }).click();
    assert.equal(replacementWrites.length, 0);
    page.once("dialog", dialog => dialog.accept());
    await replace.getByRole("button", { name: "Zählerwechsel speichern" }).click();
    assert.equal(replacementWrites.length, 1);
    assert.equal(replacementWrites[0].confirm_existing_reading, true);
    assert.equal(replacementWrites[0].expected_reading_id, 1);
    assert.equal(replacementWrites[0].expected_reading_value, 505);
    await meterList.getByRole("button", { name: /Alte Stromuhr/ }).click();
    await meterList.getByRole("button", { name: "Zählerwechsel korrigieren" }).click();
    const correction = page.getByRole("heading", { name: "Zählerwechsel korrigieren" }).locator("..");
    await correction.getByLabel("Wechseldatum").fill("2027-03-02");
    await correction.getByLabel("End-Wert des alten Zählers (kWh)").fill("460");
    await correction.getByRole("button", { name: "Korrektur speichern" }).click();
    assert.equal(correctionWrites.length, 1);
    assert.equal(correctionWrites[0].replacement_date, "2027-03-02");
    assert.equal(correctionWrites[0].expected_end.id, 30);
    meter.meter_type = "Temperatur";
    meter.unit = "°C";
    meter.latest_reading_date = "2020-01-01";
    meter.latest_reading_time = "08:00:00";
    meter.latest_reading_offset = "+0100";
    meter.temperature_status = "stale";
    meter.temperature_stale_hours = 24;
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.locator(".sidebar").getByRole("button", { name: "Übersicht", exact: true }).click();
    await banner.getByRole("button", { name: /Zu den Zählerständen/ }).click();
    await page.locator(".meter-master").getByText(/Messung vor \d+ Tagen/).waitFor();
    await page.locator(".meter-master").getByText("Veraltet (ab 24 Stunden)").waitFor();
    assert.deepEqual(errors, []);
    const importPage = await browser.newPage();
    const imports = [];
    await importPage.route("**/api/settings/data-import", async route => {
      const data = route.request().postData() || "";
      imports.push(data);
      if (!data.includes('name="legacy_meter_timezone"')) return route.fulfill({
        status: 409, json: { detail: "Bitte die ursprüngliche Messzeit-Zeitzone ausdrücklich bestätigen." },
      });
      return route.fulfill({ json: { id: 2, name: "Importiert", active: true } });
    });
    await importPage.goto(baseUrl);
    await importPage.evaluate(async () => {
      const { default: React } = await import("/node_modules/.vite/deps/react.js");
      const { default: ReactDOM } = await import("/node_modules/.vite/deps/react-dom_client.js");
      const { DataTransfer } = await import("/src/DataTransfer.tsx");
      const root = document.createElement("div");
      document.body.replaceChildren(root);
      ReactDOM.createRoot(root).render(React.createElement(DataTransfer, {
        community: { id: 1, name: "Test" }, onImported: () => { window.importComplete = true; },
      }));
    });
    await importPage.getByLabel("Beiratio-WEG-Archiv").setInputFiles({ name: "alt.zip", mimeType: "application/zip", buffer: Buffer.from("test") });
    await importPage.getByLabel(/Ich vertraue der Herkunft/).check();
    await importPage.getByRole("button", { name: /Importieren und neue WEG/ }).click();
    await importPage.getByRole("alert").getByText(/ursprüngliche Messzeit-Zeitzone/).waitFor();
    await importPage.getByLabel(/Bei älterem Archiv ohne Zeitzonenangabe/).check();
    await importPage.getByLabel(/Ursprüngliche Messzeit-Zeitzone/).fill("Europe/Berlin");
    await importPage.getByRole("button", { name: /Importieren und neue WEG/ }).click();
    await importPage.waitForFunction(() => window.importComplete === true);
    assert.match(imports[1], /name="legacy_meter_timezone"[\s\S]*Europe\/Berlin/);
    await importPage.close();
    console.log("Zählerüberwachung: Dashboard-Hinweis und Regelverwaltung OK");
  } catch (error) {
    await page.screenshot({ path: "scripts/meter_alerts_failure.png" });
    throw error;
  } finally {
    await browser.close();
  }
})();
