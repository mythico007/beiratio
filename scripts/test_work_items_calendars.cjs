// Run with the frontend Vite server running: node scripts\test_work_items_calendars.cjs [URL]
const assert = require("node:assert/strict");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

const areaNames = ["items", "documents", "resolutions", "offers", "inspections", "contractors", "projects", "warranties", "reports", "events", "agenda", "appointments", "units", "meters"];
const rights = Object.fromEntries(areaNames.map(area => [area, { view: true, create: true, edit: true, delete: true }]));
const settings = {
  categories: ["Allgemein"], item_categories: ["Wartung"], item_statuses: ["Offen"], meeting_statuses: ["Geplant"],
  trades: ["Heizung"], onedrive_enabled: false, community_selector_display: "long",
  permissions: Object.fromEntries(["admin", "board", "owner", "viewer"].map(role => [role, rights])),
  navigation_order: ["dashboard", ...areaNames],
  community: { id: 1, name: "Test-WEG", short_name: "Kurz", meeting_appointment_marker: "Beirat", waste_calendar: { title: "Abfall", description: "", occurrences: 2, display: "text", show_location: false } },
};

(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage();
  const errors = [];
  let savedItem, savedNote, savedAppointment, savedCalendar, savedResolution, role = "admin";
  const company = { id: 2, name: "Fachbetrieb", trades: ["Heizung"], email: "firma@example.com",
    contact_email: "kontakt@example.com", contacts: [{ id: 3, name: "Kontakt", phone: "0123", email: "kontakt@example.com" }],
    notes: "Details zur Firma", community_ids: [1] };
  const item = { id: 1, title: "Wartung planen", number: "V-2026-1", category: "Wartung", creation_date: "2026-11-04",
    status: "Offen", priority: "Mittel", assignee: "", due_date: "", description: "Ausfuehrliche Beschreibung", contractor_id: null,
    contractor_contact_name: "", contractor_contact_phone: "", document_ids: [] };
  let calendarConfig = { inherit: false, calendars: [] };
  const future = new Date(Date.now() + 86400000).toISOString();
  const futureEnd = new Date(Date.now() + 90000000).toISOString();
  let layout = { stat_order: ["open", "overdue", "inspections", "documents", "projects"],
    panel_order: ["recent", "shortcuts", "waste", "deadlines", "contacts", "appointments"],
    hidden: [], initially_open: ["shortcuts", "waste", "appointments"], contact_order: [],
    appointments: { days: 30, limit: 5, calendar_ids: null },
    tile_order: ["open", "overdue", "inspections", "documents", "projects", "recent", "shortcuts", "waste", "deadlines", "contacts", "appointments", "item_trend"],
    tile_sizes: {} };
  let appointmentQuery;
  let syncFailure = false;
  let allDay = false;
  let noCalendars = false;
  let communities = [
    { id: 1, name: "Test-WEG", short_name: "Kurz", active: true },
    { id: 2, name: "Archiv-WEG", short_name: "Archiv", active: false },
  ];
  page.on("pageerror", error => errors.push(error.stack || error.message));
  await page.addInitScript(() => localStorage.setItem("weg-board-token", "browser-test-token"));
  await page.route("**/api/**", async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();
    let json = [];
    if (path === "/api/auth/me") json = { id: 1, name: "Test Admin", email: "test@example.com", role, active: true, community_ids: [1] };
    else if (path === "/api/communities") json = communities;
    else if (/^\/api\/communities\/\d+\/status$/.test(path) && method === "PUT") {
      const id = Number(path.split("/")[3]);
      communities = communities.map(community => community.id === id
        ? { ...community, active: request.postDataJSON().active } : community);
      json = communities.find(community => community.id === id);
    } else if (path === "/api/settings/data-export" && request.url().includes("for_deletion=true")) {
      return route.fulfill({ status: 200, body: "mock-weg-export", headers: {
        "Content-Type": "application/zip", "X-Community-Delete-Export": "mock-export-token-012345678901234567890123",
      } });
    } else if (/^\/api\/communities\/\d+$/.test(path) && method === "DELETE") {
      const id = Number(path.split("/").pop());
      communities = communities.filter(community => community.id !== id);
      return route.fulfill({ json: { deleted: true, cleanup_warnings: [] } });
    }
    else if (path === "/api/settings") json = settings;
    else if (path === "/api/settings/community-selector-display") {
      if (method === "PUT") settings.community_selector_display = request.postDataJSON().community_selector_display;
      json = { community_selector_display: settings.community_selector_display };
    }
    else if (path === "/api/dashboard") json = { recent_items: [], counts: {}, important_contractors: [] };
    else if (path.startsWith("/api/profile/column-order/")) json = { order: [] };
    else if (path === "/api/dashboard/layout") {
      if (method === "PUT") layout = request.postDataJSON();
      json = layout;
    }
    else if (path === "/api/waste-calendar") json = { events: [], configured: false };
    else if (path === "/api/contractors") json = [company];
    else if (path === "/api/items" && method === "GET") json = [item];
    else if (path.startsWith("/api/items") && method !== "GET") {
      savedItem = request.postDataJSON(); json = { ...savedItem, id: 2 };
    } else if (path === "/api/events" && method === "POST") {
      savedNote = request.postDataJSON(); json = { ...savedNote, id: 5 };
    } else if (path === "/api/resolutions" && method === "POST") {
      savedResolution = request.postDataJSON(); json = { ...savedResolution, id: 6 };
    } else if (path === "/api/reports/catalog") {
      json = { areas: [{ area: "items", label: "Vorgänge", columns: [{ key: "title", label: "Titel", type: "text" }] }],
        rights: rights.reports, max_rows: 5000, project_reports: [], agenda_reports: [], variables: [],
        default: { title: "Bericht", sections: [{ area: "items", columns: ["title"] }] } };
    } else if (path === "/api/reports/items/1/pdf") {
      return route.fulfill({ contentType: "application/pdf", body: "%PDF-mocked", headers: { "Content-Disposition": 'attachment; filename="vorgang-1.pdf"' } });
    } else if (path === "/api/settings/calendars/discover") {
      json = { calendars: [{ url: "https://calendar.example.com:8443/private/", name: "Privat", writable_available: true },
        { url: "https://calendar.example.com:8443/weg/", name: "WEG", writable_available: true }] };
    } else if (path === "/api/settings/calendars") {
      if (method === "PUT") { savedCalendar = request.postDataJSON(); calendarConfig = savedCalendar; }
      json = calendarConfig;
    } else if (path === "/api/appointments") {
      if (method === "POST") {
        savedAppointment = request.postDataJSON(); json = { uid: "test", calendar: "Testkalender" };
      } else {
        appointmentQuery = new URL(request.url()).searchParams;
        json = { write_calendar: "Testkalender", errors: syncFailure ? ["Zweitkalender: Synchronisation fehlgeschlagen."] : [], synced_at: new Date().toISOString(),
        calendars: [{ id: "cal", name: "Testkalender" }, { id: "second", name: "Zweitkalender" }],
        writable_calendar_ids: ["cal"],
        events: [{ id: "cal:1", title: "Besichtigung", calendar: "Testkalender", start: future, end: futureEnd,
          description: "Treffpunkt Eingang", location: "Haus", all_day: allDay, reminders: [future] }] };
        if (appointmentQuery.has("calendar_ids") && !appointmentQuery.get("calendar_ids").split(",").includes("cal")) json.events = [];
        if (noCalendars) { json.calendars = []; json.events = []; }
      }
    }
    await route.fulfill({ json });
  });
  try {
    const baseUrl = process.argv.find(value => /^https?:\/\//.test(value)) || "http://127.0.0.1:5173";
    await page.goto(baseUrl);
    const nav = page.locator(".sidebar");
    const calendarPanel = page.locator(".dashboard-appointments");
    if (process.argv.includes("--appointment-focus")) {
      await page.getByRole("button", { name: "Dashboard anpassen", exact: true }).waitFor();
      await nav.getByRole("button", { name: "Termine", exact: true }).click();
      await page.getByRole("heading", { name: "Anstehende Termine", exact: true }).waitFor();
      await page.getByRole("button", { name: "Termin hinzufügen", exact: true }).click();
      const form = page.locator(".record-modal");
      await form.getByLabel("Titel", { exact: true }).fill("Neuer Termin");
      await form.getByRole("checkbox", { name: /Beirat.*vor den Titel setzen/ }).check();
      const appointmentStart = form.getByLabel("Beginn", { exact: true });
      const appointmentEnd = form.getByLabel("Ende", { exact: true });
      assert.equal(await appointmentEnd.isDisabled(), true);
      await appointmentStart.fill("2027-01-02T10:00");
      assert.equal(await appointmentEnd.isDisabled(), false);
      assert.equal(await appointmentEnd.inputValue(), "2027-01-02T10:00");
      await appointmentEnd.fill("2027-01-02T11:00");
      await appointmentStart.fill("2027-01-02T10:30");
      assert.equal(await appointmentEnd.inputValue(), "2027-01-02T11:30");
      await appointmentEnd.fill("2027-01-02T12:00");
      await form.getByRole("button", { name: "Im Kalender speichern", exact: true }).click();
      await form.waitFor({ state: "detached" });
      assert.equal(savedAppointment.title, "Beirat: Neuer Termin");
      assert.equal(savedAppointment.start.endsWith("Z"), true);
      assert.equal(errors.length, 0, errors.join("\n"));
      console.log("Appointment title prefix and time-coupling checks passed.");
      await browser.close();
      return;
    }
    if (process.argv.includes("--community-selector-focus")) {
      await nav.getByRole("button", { name: "Admin-Einstellungen", exact: true }).click();
      const settingsNav = page.getByRole("navigation", { name: "Einstellungsbereiche" });
      await settingsNav.getByRole("button", { name: "WEGs verwalten", exact: true }).click();
      const displaySelect = page.getByLabel("Anzeige der WEG-Auswahl", { exact: true });
      await displaySelect.selectOption("both");
      await page.getByRole("button", { name: "Anzeige speichern", exact: true }).click();
      await page.getByText("Anzeige der WEG-Auswahl gespeichert.", { exact: true }).waitFor();
      assert.equal(await page.getByLabel("WEG auswählen").locator("option:checked").textContent(), "Kurz (Test-WEG)");
      await displaySelect.selectOption("short");
      await page.getByRole("button", { name: "Anzeige speichern", exact: true }).click();
      await page.getByText("Anzeige der WEG-Auswahl gespeichert.", { exact: true }).waitFor();
      assert.equal(await page.getByLabel("WEG auswählen").locator("option:checked").textContent(), "Kurz");
      await displaySelect.selectOption("long");
      await page.getByRole("button", { name: "Anzeige speichern", exact: true }).click();
      await page.getByText("Anzeige der WEG-Auswahl gespeichert.", { exact: true }).waitFor();
      assert.equal(await page.getByLabel("WEG auswählen").locator("option:checked").textContent(), "Test-WEG");
      assert.equal(errors.length, 0, errors.join("\n"));
      console.log("Community selector display checks passed.");
      await browser.close();
      return;
    }
    if (process.argv.includes("--weg-lifecycle-focus")) {
      await nav.getByRole("button", { name: "Admin-Einstellungen", exact: true }).click();
      const settingsNav = page.getByRole("navigation", { name: "Einstellungsbereiche" });
      await settingsNav.getByRole("button", { name: "WEGs verwalten", exact: true }).click();
      let row = page.locator(".community-order-list li").filter({ hasText: "Archiv-WEG" });
      await row.getByRole("button", { name: "Aktivieren", exact: true }).click();
      await row.getByRole("button", { name: "Deaktivieren", exact: true }).waitFor();
      await row.getByRole("button", { name: "Deaktivieren", exact: true }).click();
      await row.getByRole("button", { name: "Löschen", exact: true }).click();
      await page.getByRole("button", { name: "WEG-Export herunterladen", exact: true }).click();
      await page.getByText(/Export vollständig heruntergeladen/).waitFor();
      await page.getByLabel("WEG-Namen zur Löschung bestätigen").fill("Archiv-WEG");
      await page.getByRole("button", { name: "WEG endgültig löschen", exact: true }).click();
      await row.waitFor({ state: "detached" });
      assert.equal(communities.some(community => community.id === 2), false);
      assert.equal(errors.length, 0, errors.join("\n"));
      console.log("WEG activation, export-proof, and deletion checks passed.");
      await browser.close();
      return;
    }
    await calendarPanel.getByText("Besichtigung", { exact: true }).waitFor();
    assert.equal(appointmentQuery.get("days"), "30");
    assert.equal(appointmentQuery.get("limit"), "5");
    assert.equal(await calendarPanel.getByText("Treffpunkt Eingang", { exact: true }).isVisible(), false);
    await calendarPanel.locator(".appointment-entry summary").click();
    assert.ok(await calendarPanel.getByText("Treffpunkt Eingang", { exact: true }).isVisible());
    assert.ok(await calendarPanel.getByText("Ort: Haus", { exact: true }).isVisible());
    assert.ok(await calendarPanel.getByText("Erinnerungen:", { exact: true }).isVisible());
    await page.getByRole("button", { name: "Dashboard anpassen", exact: true }).click();
    await calendarPanel.getByLabel("Zeitraum in Tagen", { exact: true }).selectOption("14");
    await calendarPanel.getByLabel("Maximale Terminanzahl", { exact: true }).selectOption("2");
    await calendarPanel.getByRole("checkbox", { name: /Alle angebundenen Kalender/ }).uncheck();
    await calendarPanel.getByRole("checkbox", { name: "Zweitkalender", exact: true }).uncheck();
    await page.getByRole("button", { name: "Anordnung speichern", exact: true }).click();
    assert.deepEqual(layout.appointments, { days: 14, limit: 2, calendar_ids: ["cal"] });
    await page.reload();
    await calendarPanel.getByText("Besichtigung", { exact: true }).waitFor();
    assert.equal(appointmentQuery.get("days"), "14");
    assert.equal(appointmentQuery.get("limit"), "2");
    assert.equal(appointmentQuery.get("calendar_ids"), "cal");
    await page.getByRole("button", { name: "Dashboard anpassen", exact: true }).click();
    await calendarPanel.getByRole("checkbox", { name: "Testkalender", exact: true }).uncheck();
    await calendarPanel.getByText("Keine Termine im gewählten Zeitraum und den ausgewählten Kalendern gefunden.", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Abbrechen", exact: true }).click();
    await calendarPanel.getByText("Besichtigung", { exact: true }).waitFor();
    syncFailure = true;
    await calendarPanel.getByRole("button", { name: "Kalendertermine aktualisieren", exact: true }).click();
    await calendarPanel.getByRole("alert").waitFor();
    assert.ok(await calendarPanel.getByText("Besichtigung", { exact: true }).isVisible());
    syncFailure = false;
    allDay = true;
    await calendarPanel.getByRole("button", { name: "Kalendertermine aktualisieren", exact: true }).click();
    await calendarPanel.locator("summary").filter({ hasText: "Ganztägig" }).waitFor();
    assert.ok(await calendarPanel.locator("summary").filter({ hasText: new Date(future).toLocaleDateString("de-DE", { timeZone: "UTC" }) }).isVisible());
    noCalendars = true;
    await calendarPanel.getByRole("button", { name: "Kalendertermine aktualisieren", exact: true }).click();
    await calendarPanel.getByText("Keine Kalender angebunden. Kalender unter Einstellungen → Kalender einrichten.", { exact: true }).waitFor();
    noCalendars = false;
    allDay = false;
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok(await calendarPanel.getByRole("heading", { name: "Kalendertermine", exact: true }).isVisible());
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.setViewportSize({ width: 1280, height: 900 });
    await nav.getByRole("button", { name: "Vorgänge", exact: true }).click();
    await page.getByLabel("Schriftgröße", { exact: true }).selectOption("24");
    assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).fontSize), "24px");
    await page.waitForFunction(() => getComputedStyle(document.querySelector(".nav-item")).fontSize === "18px");
    await page.getByLabel("Schriftgröße", { exact: true }).selectOption("16");
    assert.ok(await page.getByRole("cell", { name: "04.11.2026", exact: true }).isVisible());
    await page.getByRole("button", { name: item.title, exact: true }).click();
    const details = page.getByRole("dialog");
    assert.ok(await details.getByText(item.description, { exact: true }).isVisible());
    assert.ok(await details.getByRole("button", { name: "Bearbeiten", exact: true }).isVisible());
    assert.ok(await details.getByRole("button", { name: "Löschen", exact: true }).isVisible());
    await details.getByRole("button", { name: "Schließen", exact: true }).last().click();
    await page.getByText("Beschreibung", { exact: true }).click();
    assert.ok(await page.getByText(item.description, { exact: true }).isVisible());
    await page.getByRole("button", { name: /Vorgang hinzuf/ }).click();
    const form = page.locator(".record-modal");
    assert.match(await form.getByLabel("Erstellungsdatum", { exact: true }).inputValue(), /^\d{4}-\d{2}-\d{2}$/);
    await form.getByLabel("Titel", { exact: true }).fill("Neuer Vorgang");
    await form.getByLabel(/Vorgangsnummer/).fill("V-2");
    await form.getByLabel(/^Ausführende Firma/).selectOption("2");
    await form.locator('select[name="contractor_contact_id"]').selectOption("3");
    await form.getByRole("button", { name: "Speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    assert.equal(savedItem.number, "V-2");
    assert.equal(savedItem.contractor_id, 2);
    assert.equal(savedItem.contractor_contact_id, 3);
    await page.getByRole("button", { name: /Wartung planen.*Ereignisnotiz erstellen/ }).click();
    await form.getByLabel("Titel / Ereignis", { exact: true }).waitFor();
    assert.equal(await form.getByLabel(`${item.number} – ${item.title}`, { exact: true }).isChecked(), true);
    assert.equal(await form.locator('textarea[name="notes"]').inputValue(), item.description);
    await form.getByRole("button", { name: "Speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    assert.deepEqual(savedNote.work_item_ids, [item.id]);
    assert.equal(savedNote.title, item.title);
    await nav.getByRole("button", { name: "Handwerker & Firmen", exact: true }).click();
    await page.getByRole("button", { name: company.name, exact: true }).click();
    assert.ok(await details.getByText(company.notes, { exact: true }).isVisible());
    assert.ok(await details.getByRole("link", { name: company.contact_email, exact: true }).isVisible());
    await details.getByRole("button", { name: "Bearbeiten", exact: true }).click();
    assert.equal(await form.getByLabel("E-Mail Firma", { exact: true }).inputValue(), company.email);
    assert.equal(await form.locator(".contact-editor-row").getByLabel("E-Mail", { exact: true }).inputValue(), company.contact_email);
    await form.getByRole("button", { name: "Abbrechen", exact: true }).click();
    await nav.getByRole("button", { name: "Beschlüsse", exact: true }).click();
    await page.getByRole("button", { name: "Beschluss hinzufügen", exact: true }).click();
    await form.getByLabel("Beschlussnummer", { exact: true }).fill("B-1");
    await form.getByLabel("Titel", { exact: true }).fill("Beschluss zur Wartung");
    await form.getByLabel("Vorgangszuordnung", { exact: true }).selectOption("existing");
    await form.getByRole("checkbox", { name: /V-2026-1/ }).check();
    await form.getByRole("button", { name: "Speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    assert.deepEqual(savedResolution.work_item_ids, [item.id]);
    await nav.getByRole("button", { name: "Berichte", exact: true }).click();
    await page.getByLabel("Vorgang auswählen", { exact: true }).selectOption("1");
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Vorgangsbericht als PDF herunterladen", exact: true }).click();
    assert.equal((await downloadPromise).suggestedFilename(), "vorgang-1.pdf");
    await nav.getByRole("button", { name: "Termine", exact: true }).click();
    await page.getByRole("heading", { name: "Anstehende Termine", exact: true }).waitFor();
    assert.ok(await page.getByRole("heading", { name: "Erinnerungen", exact: true }).isVisible());
    await page.getByRole("button", { name: "Termin hinzufügen", exact: true }).click();
    await form.getByLabel("Titel", { exact: true }).fill("Neuer Termin");
    await form.getByRole("checkbox", { name: /Beirat.*vor den Titel setzen/ }).check();
    const appointmentStart = form.getByLabel("Beginn", { exact: true });
    const appointmentEnd = form.getByLabel("Ende", { exact: true });
    assert.equal(await appointmentEnd.isDisabled(), true);
    await appointmentStart.fill("2027-01-02T10:00");
    assert.equal(await appointmentEnd.inputValue(), "2027-01-02T10:00");
    await appointmentEnd.fill("2027-01-02T11:00");
    await appointmentStart.fill("2027-01-02T10:30");
    assert.equal(await appointmentEnd.inputValue(), "2027-01-02T11:30");
    await appointmentEnd.fill("2027-01-02T12:00");
    await form.getByLabel("Erinnerung hinzufügen").selectOption("15");
    await form.getByRole("button", { name: "Im Kalender speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    assert.deepEqual(savedAppointment.reminders_minutes, [15]);
    assert.ok(savedAppointment.start.endsWith("Z"));
    assert.equal(savedAppointment.title, "Beirat: Neuer Termin");
    await nav.getByRole("button", { name: "Einstellungen", exact: true }).click();
    await page.getByRole("navigation", { name: "Einstellungsbereiche" }).getByRole("button", { name: "Kalender", exact: true }).click();
    await page.getByRole("button", { name: "Kalender hinzufügen", exact: true }).click();
    await page.getByLabel("Bezeichnung", { exact: true }).fill("Privat");
    await page.getByLabel("CalDAV-Server- oder Kalenderadresse", { exact: true }).fill("https://calendar.example.com:8443/");
    await page.getByRole("button", { name: "Kalender suchen / Verbindung prüfen", exact: true }).click();
    await page.getByLabel("Kalenderauswahl 1", { exact: true }).selectOption("https://calendar.example.com:8443/weg/");
    assert.equal(await page.locator('input[type="radio"]').count(), 0);
    const writableBox = page.getByLabel("Beschreibbar (neue Termine, Bearbeiten und Verschieben)", { exact: true });
    await writableBox.check();
    await writableBox.uncheck();
    assert.equal(await writableBox.isChecked(), false);
    await writableBox.check();
    await page.getByRole("button", { name: "Speichern", exact: true }).click();
    await page.getByText("Kalender-Einstellungen gespeichert.", { exact: true }).waitFor();
    assert.equal(savedCalendar.calendars[0].writable, true);
    assert.equal(savedCalendar.calendars[0].url, "https://calendar.example.com:8443/weg/");
    settings.permissions.viewer = Object.fromEntries(areaNames.map(area => [area, { view: true, create: false, edit: false, delete: false }]));
    settings.permissions.viewer.appointments.view = false;
    role = "viewer";
    await page.reload();
    await page.getByRole("button", { name: "Dashboard anpassen", exact: true }).waitFor();
    assert.equal(await calendarPanel.count(), 0);
    await page.getByRole("button", { name: "Dashboard anpassen", exact: true }).click();
    assert.equal(await page.getByRole("checkbox", { name: "Kalendertermine", exact: true }).count(), 0);
    await page.getByRole("button", { name: "Abbrechen", exact: true }).click();
    await nav.getByRole("button", { name: "Handwerker & Firmen", exact: true }).click();
    await page.getByRole("button", { name: company.name, exact: true }).click();
    assert.equal(await details.getByRole("button", { name: "Bearbeiten", exact: true }).count(), 0);
    assert.equal(await details.getByRole("button", { name: "Löschen", exact: true }).count(), 0);
    assert.deepEqual(errors, []);
    console.log("Dashboard calendar configuration, details, persistence, mobile layout and rights; font scaling, record details, resolution links, PDF download, appointments and CalDAV selection passed.");
  } catch (error) {
    console.error({ pageErrors: errors, pageText: await page.locator("body").innerText() });
    throw error;
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
