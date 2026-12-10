// Build the frontend first, then run: node scripts\test_http_https.cjs
const assert = require("node:assert/strict");
const { spawn, execFileSync } = require("node:child_process");
const { once } = require("node:events");
const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const path = require("node:path");
const { randomBytes } = require("node:crypto");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

const root = path.resolve(__dirname, "..");
const python = process.env.PYTHON || "python";
const password = randomBytes(24).toString("hex");
const email = "transport-test@example.com";
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const listen = (server) => new Promise((resolve, reject) => {
  server.once("error", reject);
  server.listen(0, "127.0.0.1", () => resolve(server.address().port));
});
const close = (server) => new Promise((resolve) => server.close(resolve));

async function checkPages(browser, url, recoveryCodes) {
  const context = await browser.newContext({ ignoreHTTPSErrors: true });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("requestfailed", (request) => {
    if (request.failure()?.errorText !== "net::ERR_ABORTED") errors.push(`Failed: ${request.url()}`);
  });
  page.on("response", (response) => {
    if (response.status() >= 400) errors.push(`${response.status()}: ${response.url()}`);
    assert.equal(new URL(response.url()).origin, url, "Requests must keep the page's origin and protocol");
  });
  async function ready() {
    await page.waitForLoadState("networkidle");
    assert.deepEqual(errors, []);
    assert.equal(await page.locator(".form-error:visible").count(), 0);
    assert.ok(await page.locator(".page-content h1, .page-content h2").first().innerText());
  }
  try {
    await page.goto(`${url}/`);
    const secure = url.startsWith("https:");
    assert.equal(await page.evaluate(() => isSecureContext), secure);
    assert.equal(await page.evaluate(() => typeof crypto.randomUUID), secure ? "function" : "undefined");
    await page.getByLabel("E-Mail-Adresse", { exact: true }).fill(email);
    await page.locator("#login-password").fill(password);
    assert.equal(await page.locator("#login-password").getAttribute("type"), "password");
    await page.getByRole("button", { name: "Passwort anzeigen", exact: true }).click();
    assert.equal(await page.locator("#login-password").getAttribute("type"), "text");
    assert.equal(await page.locator("#login-password").inputValue(), password);
    await page.getByRole("button", { name: "Passwort verbergen", exact: true }).click();
    assert.equal(await page.locator("#login-password").getAttribute("type"), "password");
    assert.equal(await page.locator("#login-password").inputValue(), password);
    await page.getByRole("button", { name: /Sicher anmelden/ }).click();
    if (recoveryCodes.length) {
      await page.getByLabel("App-Code oder Wiederherstellungscode", { exact: true }).fill(recoveryCodes.shift());
    } else {
      const secret = await page.locator(".security-secret").innerText();
      assert.equal(await page.locator(".security-qr svg").count(), 1);
      const code = execFileSync(python, ["-c", "import os, pyotp; print(pyotp.TOTP(os.environ['TEST_TOTP_SECRET']).now())"], {
        env: { ...process.env, TEST_TOTP_SECRET: secret }, encoding: "utf8",
      }).trim();
      await page.getByLabel("Sechsstelliger App-Code", { exact: true }).fill(code);
    }
    await page.getByRole("button", { name: "Bestätigen", exact: true }).click();
    if (!recoveryCodes.length) {
      recoveryCodes.push(...(await page.locator(".security-codes").innerText()).trim().split(/\s+/));
      await page.getByRole("checkbox").check();
      await page.getByRole("button", { name: "Weiter zu Beiratio", exact: true }).click();
    }
    await page.locator(".app-shell").waitFor();
    await ready();
    await page.locator(".sidebar").getByRole("button", { name: /Support & Hilfe/ }).click();
    await page.getByRole("heading", { name: "Support & Hilfe", exact: true }).waitFor();
    assert.equal(await page.locator(".help-topics details").count() >= 20, true);
    await page.getByLabel("Hilfe durchsuchen", { exact: true }).fill("Zählerwechsel");
    await page.locator(".help-topics").getByText("Zählerstände", { exact: true }).waitFor();
    assert.equal(await page.locator(".help-topics details").count(), 1);
    await page.getByLabel("Hilfe durchsuchen", { exact: true }).fill("keinsolcheshilfethema");
    await page.getByText("Keine passenden Themen. Versuchen Sie einen anderen Suchbegriff.", { exact: true }).waitFor();
    assert.equal(await page.getByRole("link", { name: "support@beiratio.de" }).getAttribute("href"), "mailto:support@beiratio.de");
    if (process.env.SUPPORT_ONLY === "1") {
      await page.setViewportSize({ width: 390, height: 844 });
      await page.getByRole("button", { name: "Menü öffnen", exact: true }).click();
      await page.locator(".sidebar").getByRole("button", { name: /Support & Hilfe/ }).click();
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      await page.route("**/api/auth/me", async route => {
        const target = new URL(route.request().url());
        target.hostname = "127.0.0.1";
        const response = await route.fetch({ url: target.href });
        await route.fulfill({ json: { ...await response.json(), role: "viewer" } });
      });
      await page.reload();
      await page.locator(".app-shell").waitFor();
      await page.getByRole("button", { name: "Menü öffnen", exact: true }).click();
      await page.locator(".sidebar").getByRole("button", { name: /Support & Hilfe/ }).click();
      await page.getByRole("heading", { name: "Support & Hilfe", exact: true }).waitFor();
      await page.waitForLoadState("networkidle");
      assert.equal(await page.locator(".sidebar").getByText("Leser", { exact: true }).count(), 1);
      await page.route("**/api/communities", route => route.fulfill({ json: [] }));
      await page.reload();
      await page.getByText("Für Ihr Konto ist keine WEG freigegeben.", { exact: false }).waitFor();
      await page.getByRole("button", { name: "Support & Hilfe", exact: true }).click();
      await page.getByRole("heading", { name: "Support & Hilfe", exact: true }).waitFor();
      await page.getByRole("button", { name: "Zurück", exact: true }).click();
      await page.getByRole("button", { name: "Abmelden", exact: true }).waitFor();
      await page.waitForLoadState("networkidle");
      assert.deepEqual(errors, []);
      console.log(`${secure ? "HTTPS" : "HTTP"}: Support navigation, search, mobile, reader role and no-ownership access passed.`);
      return;
    }
    const menu = page.locator(".sidebar .nav-item");
    const count = await menu.count();
    assert.ok(count >= 16, "All administrator pages must be available");
    let settingsPages = 0;
    for (let index = 0; index < count; index++) {
      await menu.nth(index).click();
      await ready();
      const settings = page.getByRole("navigation", { name: "Einstellungsbereiche" });
      if (await settings.count()) {
        const nodes = settings.getByRole("button");
        for (let child = 0; child < await nodes.count(); child++) {
          await nodes.nth(child).click();
          await ready();
          assert.equal(await nodes.nth(child).getAttribute("aria-current"), "page");
          assert.ok(await page.locator(".settings-layout h2").first().innerText());
          settingsPages++;
        }
      }
      const add = page.locator(".page-heading .primary-button");
      if (await add.count() && await add.isEnabled()) {
        await add.click();
        await page.locator(".record-modal").waitFor();
        assert.ok(await page.locator(".record-modal input, .record-modal textarea").count());
        await page.getByRole("button", { name: "Abbrechen", exact: true }).click();
      }
      const history = page.getByRole("button", { name: "Historie einschließlich gelöschter Einträge", exact: true });
      if (await history.count()) {
        await history.click();
        await page.getByRole("dialog").waitFor();
        await ready();
        await page.getByRole("button", { name: "Historie schließen", exact: true }).click();
      }
    }
    // Exercise Family UI against mocked Microsoft login, never a real account.
    let connected = false;
    let linkedPath;
    const statusHandler = async (route) => {
      if (route.request().method() !== "GET") return route.continue();
      const target = new URL(route.request().url());
      target.hostname = "127.0.0.1";
      const response = await route.fetch({ url: target.href });
      await route.fulfill({ json: { ...await response.json(), connected } });
    };
    const connectionHandler = (route) => {
      const endpoint = new URL(route.request().url()).pathname;
      if (endpoint.endsWith("/complete")) {
        connected = true;
        return route.fulfill({ json: { status: "connected" } });
      }
      if (endpoint.endsWith("/disconnect")) {
        connected = false;
        return route.fulfill({ json: { status: "disconnected" } });
      }
      const callback = new URL("/onedrive-auth-callback.html?code=TEST-CODE&state=TEST-STATE", new URL(route.request().url()).origin);
      return route.fulfill({ json: { authorize_url: callback.href } });
    };
    const documentHandler = (route) => {
      linkedPath = route.request().postDataJSON();
      return route.fulfill({ status: 201, json: { id: 999, ...linkedPath } });
    };
    await page.route(/\/api\/settings\/onedrive$/, statusHandler);
    await page.route(/\/api\/settings\/onedrive\/(?:connect(?:\/complete)?|disconnect)$/, connectionHandler);
    await page.route(/\/api\/documents\/onedrive$/, documentHandler);
    async function openOneDrive() {
      await page.locator(".sidebar").getByRole("button", { name: "Admin-Einstellungen", exact: true }).click();
      await page.getByRole("navigation", { name: "Einstellungsbereiche" }).getByRole("button", { name: /OneDrive/ }).click();
      await ready();
    }
    await openOneDrive();
    await page.getByLabel(/^Kontotyp/).selectOption("personal");
    await page.getByLabel("Client-Secret", { exact: true }).waitFor({ state: "detached" });
    await page.getByLabel("Client-ID", { exact: true }).fill("family-browser-client");
    await page.getByLabel("OneDrive-Anbindung aktivieren", { exact: true }).check();
    const savedFamilySettings = page.waitForResponse((response) =>
      new URL(response.url()).pathname === "/api/settings/onedrive" && response.request().method() === "PUT");
    await page.getByRole("button", { name: "OneDrive-Einstellungen speichern", exact: true }).click();
    const familySettings = await (await savedFamilySettings).json();
    assert.equal(familySettings.auth_mode, "personal");
    assert.equal(familySettings.enabled, true);
    await page.getByText("OneDrive-Einstellungen gespeichert.", { exact: true }).waitFor();
    const popupPromise = page.waitForEvent("popup").then((popup) => ({
      popup,
      closed: popup.waitForEvent("close"),
    }));
    await page.getByRole("button", { name: "Mit Microsoft verbinden", exact: true }).click();
    const { closed } = await popupPromise;
    await closed;
    await page.getByText("OneDrive-Konto verbunden.", { exact: true }).waitFor();
    await page.locator(".sidebar").getByRole("button", { name: /^Dokumente/ }).click();
    await ready();
    await page.locator(".page-heading .primary-button").click();
    const documentForm = page.locator(".record-modal");
    await documentForm.getByLabel(/^OneDrive-Dateipfad/).fill("WEG/Protokoll.pdf");
    await documentForm.getByRole("button", { name: "Speichern", exact: true }).click();
    await documentForm.waitFor({ state: "detached" });
    assert.equal(linkedPath.file_path, "WEG/Protokoll.pdf");
    assert.equal(linkedPath.share_url, undefined);
    await openOneDrive();
    await page.getByRole("button", { name: "Anmeldung entfernen", exact: true }).click();
    await page.getByText(/Anmeldung entfernt. Bestehende Dokumente/).waitFor();
    await page.getByLabel("OneDrive-Anbindung aktivieren", { exact: true }).uncheck();
    await page.getByLabel(/^Kontotyp/).selectOption("application");
    await page.getByLabel("Client-ID", { exact: true }).fill("");
    await page.getByRole("button", { name: "OneDrive-Einstellungen speichern", exact: true }).click();
    await page.getByText("OneDrive-Einstellungen gespeichert.", { exact: true }).waitFor();
    await page.unroute(/\/api\/settings\/onedrive$/, statusHandler);
    await page.unroute(/\/api\/settings\/onedrive\/(?:connect(?:\/complete)?|disconnect)$/, connectionHandler);
    await page.unroute(/\/api\/documents\/onedrive$/, documentHandler);
    await page.locator(".sidebar").getByRole("button", { name: /^Projekte/ }).click();
    await ready();
    const documentName = `${secure ? "HTTPS" : "HTTP"} project plan`;
    const document = await page.evaluate(async (name) => {
      const body = new FormData();
      body.append("file", new Blob(["%PDF-project-document"], { type: "application/pdf" }), "project-plan.pdf");
      const response = await fetch(`/api/documents?name=${encodeURIComponent(name)}`, {
        method: "POST", headers: {
          Authorization: `Bearer ${localStorage.getItem("weg-board-token")}`,
          "X-Community-ID": sessionStorage.getItem("weg-board-community"),
        }, body,
      });
      if (!response.ok) throw new Error("Test document upload failed");
      return response.json();
    }, documentName);
    await page.reload();
    await page.locator(".sidebar").getByRole("button", { name: /^Projekte/ }).click();
    await ready();
    await page.getByRole("button", { name: "Projekt hinzufügen", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Projekttitel", { exact: true }).fill(`${secure ? "HTTPS" : "HTTP"} project`);
    await dialog.getByLabel("Vorgangszuordnung", { exact: true }).selectOption("new");
    await dialog.locator(".document-option").filter({ hasText: documentName }).getByRole("checkbox").check();
    for (const kind of ["Meilenstein", "Aufgabe"]) {
      await dialog.getByRole("button", { name: `${kind} hinzufügen`, exact: true }).click();
    }
    const entries = dialog.locator(".project-entry");
    assert.equal(await entries.count(), 2);
    for (let index = 0; index < 2; index++) await entries.nth(index).getByLabel("Titel", { exact: true }).fill(`Entry ${index}`);
    await dialog.getByRole("button", { name: "Speichern", exact: true }).click();
    await dialog.waitFor({ state: "detached" });
    await ready();
    const workItemButton = page.getByRole("button", { name: new RegExp(`^Vorgänge: #\\d+ – ${secure ? "HTTPS" : "HTTP"} project · Offen$`) });
    await workItemButton.click();
    await page.getByRole("dialog", { name: "Vorgang Details" }).waitFor();
    await page.getByRole("button", { name: `Projekte: ${secure ? "HTTPS" : "HTTP"} project · Geplant`, exact: true }).click();
    await page.getByRole("dialog").waitFor({ state: "detached" });
    await ready();
    assert.equal(await page.locator(".project-details h2").innerText(), `${secure ? "HTTPS" : "HTTP"} project`);
    const documentDownload = page.waitForEvent("download");
    await page.locator(".linked-documents").getByRole("button", { name: documentName, exact: true }).click();
    assert.equal((await documentDownload).suggestedFilename(), "project-plan.pdf");
    assert.equal(await page.locator(".linked-documents").getByRole("button", { name: `${documentName} ansehen`, exact: true }).count(), 1);
    await page.getByRole("button", { name: "Bearbeiten", exact: true }).click();
    assert.equal(await dialog.getByLabel(new RegExp(`^#\\d+ – ${secure ? "HTTPS" : "HTTP"} project$`)).isChecked(), true);
    assert.equal(await dialog.locator(".project-entry").count(), 2);
    assert.equal(await dialog.locator(".document-option").filter({ hasText: documentName }).getByRole("checkbox").isChecked(), true);
    await dialog.getByRole("button", { name: `${documentName} aus Auswahl entfernen`, exact: true }).click();
    await dialog.getByRole("button", { name: "Speichern", exact: true }).click();
    await dialog.waitFor({ state: "detached" });
    await ready();
    assert.equal(await page.locator(".linked-documents").getByRole("button", { name: documentName, exact: true }).count(), 0);
    assert.equal(await page.evaluate(async (id) => {
      const response = await fetch(`/api/documents/${id}/download`, { headers: {
        Authorization: `Bearer ${localStorage.getItem("weg-board-token")}`,
        "X-Community-ID": sessionStorage.getItem("weg-board-community"),
      } });
      return response.status;
    }, document.id), 200);
    const protocol = secure ? "HTTPS" : "HTTP";
    await page.locator(".sidebar").getByRole("button", { name: /^Gewährleistungen/ }).click();
    await ready();
    await page.getByRole("button", { name: "Gewährleistung hinzufügen", exact: true }).click();
    const recordForm = page.locator(".record-modal");
    await recordForm.getByLabel("Fall / Leistung", { exact: true }).fill(`${protocol} linked warranty`);
    await recordForm.getByLabel("Vorgangszuordnung", { exact: true }).selectOption("existing");
    await recordForm.getByRole("checkbox", { name: new RegExp(`#\\d+ – ${protocol} project$`) }).check();
    await recordForm.getByRole("checkbox", { name: /Heizungswartung terminieren/ }).check();
    await recordForm.getByRole("button", { name: "Speichern", exact: true }).click();
    await recordForm.waitFor({ state: "detached" });
    await ready();
    await page.getByRole("button", { name: `${protocol} linked warranty`, exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: new RegExp(`^Vorgänge: #\\d+ – ${protocol} project · Offen$`) }).click();
    await page.getByRole("button", { name: `Gewährleistungen: ${protocol} linked warranty · Offen`, exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Bearbeiten", exact: true }).click();
    assert.equal(await recordForm.getByRole("checkbox", { name: new RegExp(`^#\\d+ – ${protocol} project$`) }).isChecked(), true);
    const selectedLinks = recordForm.getByRole("group", { name: "Bereichsübergreifende Verknüpfungen", exact: true }).getByRole("checkbox", { checked: true });
    while (await selectedLinks.count()) await selectedLinks.first().uncheck();
    await recordForm.getByRole("button", { name: "Speichern", exact: true }).click();
    await recordForm.waitFor({ state: "detached" });
    await page.getByRole("button", { name: `${protocol} linked warranty`, exact: true }).click();
    await page.getByText("Keine sichtbaren Einträge verknüpft.", { exact: true }).waitFor();
    await page.getByRole("dialog").getByRole("button", { name: "Schließen", exact: true }).last().click();

    let createdAppointment, appointmentLinks;
    const appointmentEvent = {
      id: "test:uid", calendar_id: "test", calendar: "Testkalender", title: "Testtermin",
      start: new Date(Date.now() + 86400000).toISOString(), end: new Date(Date.now() + 90000000).toISOString(),
      all_day: false, description: "", location: "", reminders: [], work_item_ids: [],
    };
    const appointmentsHandler = route => {
      if (route.request().method() === "POST") {
        createdAppointment = route.request().postDataJSON();
        return route.fulfill({ status: 201, json: { uid: "created", calendar: "Testkalender" } });
      }
      return route.fulfill({ json: {
        events: [appointmentEvent], calendars: [{ id: "test", name: "Testkalender" }], errors: [],
        write_calendar: "Testkalender", writable_calendar_ids: ["test"], pending_count: 0, synced_at: new Date().toISOString(),
      } });
    };
    const linksHandler = route => {
      appointmentLinks = route.request().postDataJSON();
      appointmentEvent.work_item_ids = appointmentLinks.work_item_ids;
      return route.fulfill({ json: { work_item_ids: appointmentLinks.work_item_ids } });
    };
    await page.route(/\/api\/appointments$/, appointmentsHandler);
    await page.route(/\/api\/appointments\/links$/, linksHandler);
    await page.locator(".sidebar").getByRole("button", { name: /^Termine/ }).click();
    await ready();
    await page.getByRole("button", { name: "Termin hinzufügen", exact: true }).click();
    await recordForm.getByLabel("Titel", { exact: true }).fill("Termin mit Vorgang");
    await recordForm.getByLabel("Beginn", { exact: true }).fill("2027-01-01T09:00");
    await recordForm.getByLabel("Ende", { exact: true }).fill("2027-01-01T10:00");
    await recordForm.getByLabel("Vorgangszuordnung", { exact: true }).selectOption("new");
    await recordForm.getByRole("button", { name: "Im Kalender speichern", exact: true }).click();
    await recordForm.waitFor({ state: "detached" });
    assert.equal(createdAppointment.create_work_item, true);
    await page.getByRole("button", { name: "Vorgangszuordnung bearbeiten", exact: true }).click();
    await recordForm.getByLabel("Vorgangszuordnung", { exact: true }).selectOption("existing");
    await recordForm.getByRole("checkbox", { name: new RegExp(`#\\d+ – ${protocol} project$`) }).check();
    await recordForm.getByRole("button", { name: "Speichern", exact: true }).click();
    await recordForm.waitFor({ state: "detached" });
    assert.equal(appointmentLinks.event_id, appointmentEvent.id);
    assert.equal(appointmentLinks.work_item_ids.length, 1);
    assert.equal(appointmentLinks.create_work_item, false);
    await page.unroute(/\/api\/appointments$/, appointmentsHandler);
    await page.unroute(/\/api\/appointments\/links$/, linksHandler);
    await page.locator(".sidebar").getByRole("button", { name: /^Projekte/ }).click();
    await ready();
    await page.getByRole("button", { name: "Projekt hinzufügen", exact: true }).click();
    await dialog.getByLabel("Projekttitel", { exact: true }).fill(`${protocol} completed project`);
    await dialog.getByLabel(/^Status/).selectOption("Abgeschlossen");
    await dialog.getByRole("button", { name: "Speichern", exact: true }).click();
    await dialog.waitFor({ state: "detached" });
    await page.locator(".sidebar").getByRole("button", { name: /^Berichte/ }).click();
    await ready();
    for (const [title, mode, project] of [
      ["Projekt-Statusbericht", "status", `${protocol} project (Geplant)`],
      ["Projekt-Abschlussbericht", "completion", `${protocol} completed project (Abgeschlossen)`],
      ["Projekt-Status- und Abschlussbericht", "combined", null],
    ]) {
      await page.getByRole("button", { name: title, exact: true }).click();
      assert.equal(await page.getByLabel("Berichtstitel", { exact: true }).inputValue(), title);
      assert.equal(await page.getByLabel(/^Projektbericht/).inputValue(), mode);
      await page.getByLabel(/^ProjektAlle Projekte/).selectOption(project ? { label: project } : "");
      for (const name of ["PDF herunterladen", "Excel herunterladen"]) {
        const downloadPromise = page.waitForEvent("download");
        await page.getByRole("button", { name, exact: true }).click();
        const download = await downloadPromise;
        const chunks = [];
        for await (const chunk of await download.createReadStream()) chunks.push(chunk);
        const bytes = Buffer.concat(chunks);
        assert.ok(bytes.length > 100);
        assert.equal(bytes.subarray(0, 2).toString(), name.startsWith("PDF") ? "%P" : "PK");
      }
    }
    await page.getByRole("button", { name: "Vorlage speichern", exact: true }).click();
    await page.getByText("Berichtsvorlage gespeichert.", { exact: true }).waitFor();
    await ready();
    await page.evaluate(async () => {
      const response = await fetch("/api/agenda", {
        method: "POST", headers: {
          Authorization: `Bearer ${localStorage.getItem("weg-board-token")}`,
          "X-Community-ID": sessionStorage.getItem("weg-board-community"),
          "Content-Type": "application/json",
        }, body: JSON.stringify({
          title: "Besprechung mit Verwaltung", meeting_date: "2026-12-01",
          description: "Vollständiger Planungspunkt", notes: "Rückfragen klären", status: "Zurückgestellt",
        }),
      });
      if (!response.ok) throw new Error(await response.text());
    });
    await page.reload();
    await page.locator(".sidebar").getByRole("button", { name: /^Berichte/ }).click();
    await ready();
    await page.getByRole("button", { name: "Versammlungsplanung – Besprechung mit der Verwaltung", exact: true }).click();
    await page.getByLabel(/^VersammlungPunkte ohne/).selectOption("2026-12-01");
    assert.equal(await page.getByLabel("Vollständiger Bericht für eine Versammlung", { exact: true }).isChecked(), true);
    for (const name of ["PDF herunterladen", "Excel herunterladen"]) {
      const result = page.waitForEvent("download");
      await page.getByRole("button", { name, exact: true }).click();
      const download = await result;
      const chunks = [];
      for await (const chunk of await download.createReadStream()) chunks.push(chunk);
      assert.equal(Buffer.concat(chunks).subarray(0, 2).toString(), name.startsWith("PDF") ? "%P" : "PK");
    }
    await page.getByRole("button", { name: "Mein Profil", exact: true }).click();
    await page.getByRole("dialog", { name: "Mein Profil" }).waitFor();
    await ready();
    await page.getByRole("dialog").getByRole("button", { name: "Schließen", exact: true }).click();
    await page.reload();
    await page.locator(".app-shell").waitFor();
    await ready();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole("button", { name: "Menü öffnen", exact: true }).click();
    await page.locator(".sidebar").getByRole("button", { name: /Support & Hilfe/ }).click();
    await page.getByRole("heading", { name: "Support & Hilfe", exact: true }).waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.getByRole("button", { name: "Menü öffnen", exact: true }).click();
    await page.locator(".sidebar").getByRole("button", { name: /^Projekte/ }).click();
    await ready();
    await page.goto(`${url}/#reset=invalid-test-token`);
    await page.reload();
    await page.getByRole("heading", { name: "Neues Passwort setzen", exact: true }).waitFor();
    await page.getByRole("button", { name: "Zurück zur Anmeldung", exact: true }).click();
    await page.getByRole("button", { name: "Passwort vergessen?", exact: true }).waitFor({ timeout: 60000 }).catch(async (failure) => {
      console.error("Anmeldeseite nicht erreichbar. Seiteninhalt:", (await page.locator("body").innerText().catch(() => "")).slice(0, 800));
      throw failure;
    });
    await page.getByRole("button", { name: "Passwort vergessen?", exact: true }).click();
    await page.getByRole("heading", { name: "Passwort vergessen", exact: true }).waitFor();
    assert.deepEqual(errors, []);
    console.log(`${secure ? "HTTPS" : "HTTP (insecure context)"}: ${count} pages, ${settingsPages} settings views, Family OneDrive login/path UI (mocked Microsoft), MFA, dialogs, project save/reopen, all project reports in PDF/Excel, reload and mobile navigation passed.`);
  } finally {
    await context.close();
  }
}

(async () => {
  assert.ok(fs.existsSync(path.join(root, "frontend", "dist", "index.html")), "Run npm run build in frontend first");
  const temporary = fs.mkdtempSync(path.join(__dirname, ".http-https-test-"));
  const servers = [];
  let backend;
  let browser;
  try {
    execFileSync(python, ["-c", `
from pathlib import Path
from datetime import datetime, timedelta, timezone
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "beiratio.test")])
now = datetime.now(timezone.utc)
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
    .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
    .not_valid_after(now + timedelta(days=1))
    .add_extension(x509.SubjectAlternativeName([x509.DNSName("beiratio.test")]), critical=False)
    .sign(key, hashes.SHA256()))
Path("key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
Path("cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
`], { cwd: temporary });
    const reservation = http.createServer();
    const apiPort = await listen(reservation);
    await close(reservation);
    let backendLog = "";
    backend = spawn(python, ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(apiPort)], {
      cwd: path.join(root, "backend"),
      env: {
        ...process.env, APP_ENV: "test", DATABASE_URL: `sqlite:///${path.join(temporary, "test.db")}`,
        UPLOAD_DIR: path.join(temporary, "uploads"), AUDIT_CHECKPOINT_DIR: path.join(temporary, "proofs"),
        SECRET_KEY: randomBytes(32).toString("hex"), AUDIT_SIGNING_KEY: randomBytes(32).toString("hex"),
        BOOTSTRAP_ADMIN_EMAIL: email, BOOTSTRAP_ADMIN_PASSWORD: password, MFA_REQUIRE_ADMINS: "true",
      },
      stdio: ["ignore", "pipe", "pipe"],
    });
    backend.stdout.on("data", (chunk) => { backendLog += chunk; });
    backend.stderr.on("data", (chunk) => { backendLog += chunk; });
    backend.on("error", (error) => { backendLog += error.message; });
    let healthy = false;
    for (let attempt = 0; attempt < 100; attempt++) {
      healthy = await fetch(`http://127.0.0.1:${apiPort}/api/health`).then((response) => response.ok).catch(() => false);
      if (healthy || backend.exitCode !== null) break;
      await delay(200);
    }
    assert.ok(healthy, backendLog);
    const types = { ".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".png": "image/png", ".svg": "image/svg+xml" };
    const handler = (request, response) => {
      if (request.url.startsWith("/api/")) {
        const proxy = http.request({
          hostname: "127.0.0.1", port: apiPort, path: request.url, method: request.method,
          headers: { ...request.headers, "x-forwarded-proto": request.socket.encrypted ? "https" : "http" },
        }, (upstream) => { response.writeHead(upstream.statusCode, upstream.headers); upstream.pipe(response); });
        proxy.on("error", () => { if (!response.headersSent) response.writeHead(502); response.end(); });
        request.pipe(proxy);
      } else {
        const dist = path.join(root, "frontend", "dist");
        let file = path.resolve(dist, `.${new URL(request.url, "http://beiratio.test").pathname}`);
        if (!file.startsWith(`${dist}${path.sep}`) || !fs.existsSync(file) || !fs.statSync(file).isFile()) file = path.join(dist, "index.html");
        response.writeHead(200, { "Content-Type": types[path.extname(file)] || "application/octet-stream" });
        fs.createReadStream(file).pipe(response);
      }
    };
    servers.push(http.createServer(handler), https.createServer({
      key: fs.readFileSync(path.join(temporary, "key.pem")), cert: fs.readFileSync(path.join(temporary, "cert.pem")),
    }, handler));
    const ports = await Promise.all(servers.map(listen));
    browser = await chromium.launch({ args: ["--host-resolver-rules=MAP beiratio.test 127.0.0.1", "--no-proxy-server"] });
    const recoveryCodes = [];
    await checkPages(browser, `http://beiratio.test:${ports[0]}`, recoveryCodes);
    await checkPages(browser, `https://beiratio.test:${ports[1]}`, recoveryCodes);
  } finally {
    if (browser) await browser.close();
    await Promise.all(servers.filter((server) => server.listening).map(close));
    if (backend && backend.exitCode === null) {
      const exited = once(backend, "exit");
      backend.kill();
      await exited;
    }
    fs.rmSync(temporary, { recursive: true, force: true });
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
