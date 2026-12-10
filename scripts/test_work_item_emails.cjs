const assert = require("node:assert/strict");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

async function check(browser, url) {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.stack || error.message));
  const description = "Wartung abstimmen.\nDie Beschreibung bleibt unveraendert.";
  const firstBody = "Erste Nachricht\n" + "Lange Mailzeile mit Details.\n".repeat(100);
  const secondBody = "Weitergeleitet; ursprünglicher Absender: service@example.test\nZweite Nachricht\n"
    + "https://example.test/" + "a".repeat(1000);
  const text = description
    + `\n\n--- E-Mail 2026-11-27T18:00:00+00:00 ---\nBetreff: Erste Anfrage\nAbsender: first@example.test\n${firstBody}`
    + `\n\n--- E-Mail 2026-11-27T19:00:00+00:00 ---\nBetreff: Zweite Anfrage\nAbsender: second@example.test\n${secondBody}`;
  const item = { id: 42, title: "Wartung", category: "Allgemein", status: "Offen", number: "0116_260347",
    description: text, document_ids: [] };
  const target = { ...item, id: 43, title: "Anderer Vorgang", number: "0116_260348", description: "Zieltext." };
  const imported = [
    { id: 1, subject: "Erste Anfrage", sender: "first@example.test", received_at: "2026-11-27T18:00:00+00:00",
      body: firstBody, forwarded: false, original_sender: "", work_item_id: 42 },
    { id: 2, subject: "Zweite Anfrage", sender: "second@example.test", received_at: "2026-11-27T19:00:00+00:00",
      body: secondBody.slice(secondBody.indexOf("\n") + 1), forwarded: true,
      original_sender: "service@example.test", work_item_id: 42 },
    { id: 3, subject: "Ohne Vorgang", sender: "third@example.test", received_at: "2026-11-27T20:00:00+00:00",
      body: "Unzugeordnet", forwarded: false, original_sender: "", work_item_id: null, attachments: [] },
  ];
  const changes = [];
  const rights = { view: true, create: true, edit: true, delete: true };
  let mailView = true, mailEdit = true, itemSave = null;
  const areas = ["items", "documents", "resolutions", "offers", "inspections", "contractors", "projects",
    "warranties", "reports", "events", "agenda", "appointments", "units", "meters", "mail_imports"];
  const community = { id: 1, name: "Test-WEG", short_name: "",
    waste_calendar: { title: "Abfall", description: "", occurrences: 2, display: "text", show_location: false } };
  await page.addInitScript(() => localStorage.setItem("weg-board-token", "browser-test-token"));
  await page.route("**/api/**", async route => {
    const request = route.request();
    const endpoint = new URL(request.url()).pathname;
    let json = [];
    if (endpoint === "/api/auth/me") json = { id: 1, name: "Admin", email: "admin@example.test",
      role: "board", active: true, community_ids: [1] };
    else if (endpoint === "/api/communities") json = [community];
    else if (endpoint === "/api/settings") json = { community, categories: ["Allgemein"],
      item_categories: ["Allgemein"], item_statuses: ["Offen"], item_status_colors: {}, trades: [],
      permissions: { board: Object.fromEntries(areas.map(area => [area, area === "mail_imports"
        ? { view: mailView, create: false, edit: mailEdit, delete: false } : rights])) },
      navigation_order: ["dashboard", ...areas.filter(area => area !== "mail_imports")], onedrive_enabled: false };
    else if (endpoint === "/api/items") json = [item, target];
    else if (endpoint === "/api/items/42" && request.method() === "PATCH") {
      itemSave = request.postDataJSON();
      Object.assign(item, itemSave);
      json = item;
    } else if (endpoint === "/api/items/42") json = item;
    else if (endpoint === "/api/items/42/mail-imports") json = imported.filter(entry => entry.work_item_id === 42);
    else if (endpoint === "/api/mail-imports/unassigned") {
      const entries = imported.filter(entry => entry.work_item_id === null);
      json = { total: entries.length, entries };
    } else if (/^\/api\/mail-imports\/\d+$/.test(endpoint) && request.method() === "PATCH") {
      const entry = imported.find(entry => entry.id === Number(endpoint.split("/").pop()));
      const values = request.postDataJSON();
      if (values.expected_body !== entry.body) return route.fulfill({ status: 409, json: { detail: "Zwischenzeitlich geändert" } });
      if (entry.work_item_id === 42) item.description = item.description.replace(entry.body, values.body);
      entry.body = values.body;
      json = { id: entry.id, body: entry.body };
    }
    else if (/^\/api\/settings\/mail-imports\/\d+$/.test(endpoint)) {
      const entry = imported.find(entry => entry.id === Number(endpoint.split("/").pop()));
      const newId = request.method() === "DELETE" ? null : request.postDataJSON().work_item_id;
      changes.push({ id: entry.id, method: request.method(), newId });
      const note = `\n\n--- E-Mail ${entry.received_at} ---\nBetreff: ${entry.subject}\nAbsender: ${entry.sender}\n`
        + (entry.forwarded ? `Weitergeleitet; ursprünglicher Absender: ${entry.original_sender}\n` : "") + entry.body;
      if (entry.work_item_id === 42) item.description = item.description.replace(note, "");
      if (newId === 43) target.description += note;
      entry.work_item_id = newId;
      json = { id: entry.id, work_item_id: newId, status: newId ? "linked" : "review" };
    }
    else if (endpoint.startsWith("/api/profile/column-order/")) json = { order: [] };
    else if (endpoint === "/api/dashboard") json = { recent_items: [], counts: {} };
    else if (endpoint === "/api/dashboard/layout") json = { tile_order: [], stat_order: [], panel_order: [],
      hidden: [], initially_open: [], contact_order: [], appointments: { days: 30, limit: 5, calendar_ids: null } };
    else if (endpoint === "/api/appointments") json = { calendars: [], events: [], errors: [] };
    else if (endpoint === "/api/waste-calendar") json = { events: [], configured: false };
    await route.fulfill({ json });
  });
  try {
    await page.goto(url);
    await page.locator(".sidebar").getByRole("button", { name: /^Vorgänge/ }).click();
    const inbox = page.locator(".unassigned-mail");
    await inbox.locator("summary").first().click();
    await inbox.getByText("Ohne Vorgang", { exact: true }).waitFor();
    await inbox.getByText("Ohne Vorgang", { exact: true }).click();
    await inbox.getByRole("button", { name: "E-Mail-Text bearbeiten" }).click();
    await inbox.getByRole("textbox", { name: "E-Mail-Text" }).fill("Unzugeordnet korrigiert");
    await inbox.getByRole("button", { name: "E-Mail-Text speichern" }).click();
    await inbox.getByText("Ohne Vorgang", { exact: true }).click();
    await inbox.getByRole("region", { name: "Nachricht: Ohne Vorgang" }).getByText("Unzugeordnet korrigiert").waitFor();
    await inbox.getByLabel("Vorgang für Ohne Vorgang").selectOption("43");
    await inbox.getByRole("button", { name: "Zuordnen", exact: true }).click();
    await inbox.getByText("Keine unzugeordneten E-Mails vorhanden.").waitFor();
    assert.ok(target.description.includes("Unzugeordnet korrigiert"));
    changes.length = 0;
    const row = page.locator('tr[data-record-id="42"]');
    await row.locator(".event-note-text > summary").click();
    assert.equal(await row.locator(".work-item-email").count(), 2);
    assert.equal(await row.locator(".work-item-email[open]").count(), 0);
    assert.equal(await row.locator(".work-item-description-text").innerText(), description);
    assert.equal(await row.locator(".work-item-email-heading strong").first().innerText(), "Zweite Anfrage");
    await row.getByRole("button", { name: "Wartung Details ansehen", exact: true }).click();
    const modal = page.getByRole("dialog", { name: "Vorgang Details" });
    const emails = modal.locator(".work-item-email");
    await emails.first().waitFor();
    assert.equal(await emails.count(), 2);
    assert.equal(await modal.locator(".work-item-email[open]").count(), 0);
    assert.equal(await modal.locator(".work-item-description-text").innerText(), description);
    await emails.first().locator("summary").focus();
    await page.keyboard.press("Enter");
    assert.equal(await emails.first().getAttribute("open"), "");
    assert.equal(await emails.first().locator(".work-item-email-body").textContent(), secondBody);
    await emails.first().getByRole("button", { name: "E-Mail-Text bearbeiten", exact: true }).click();
    const editMail = emails.first().getByRole("textbox", { name: "E-Mail-Text" });
    await editMail.fill("Korrigierter Text");
    await emails.first().getByRole("button", { name: "E-Mail-Text speichern" }).click();
    await emails.first().getByText("Korrigierter Text", { exact: false }).waitFor();
    await emails.first().getByRole("button", { name: "E-Mail-Text bearbeiten" }).click();
    await emails.first().getByRole("textbox", { name: "E-Mail-Text" }).fill(secondBody.slice(secondBody.indexOf("\n") + 1));
    await emails.first().getByRole("button", { name: "E-Mail-Text speichern" }).click();
    await emails.first().getByText("Zweite Nachricht", { exact: false }).waitFor();
    assert.equal(await emails.nth(1).getAttribute("open"), null);
    await emails.nth(1).locator("summary").click();
    assert.equal(await emails.nth(1).locator(".work-item-email-body").textContent(), firstBody);
    assert.equal(await emails.nth(1).locator(".work-item-email-body").evaluate(node =>
      node.scrollHeight > node.clientHeight && getComputedStyle(node).overflowY === "auto"), true);
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await modal.evaluate(node => node.scrollWidth <= node.clientWidth + 1), true);
    const parsed = await page.evaluate(async ({ text, description }) => {
      const { splitWorkItemDescription } = await import("/src/WorkItemDescription.tsx");
      return {
        plain: splitWorkItemDescription(description),
        crlf: splitWorkItemDescription(text.replace(/\n/g, "\r\n")),
        emptyDate: splitWorkItemDescription("\n\n--- E-Mail  ---\nBetreff: Ohne Datum\nAbsender: \nInhalt"),
        ordinary: splitWorkItemDescription("Notiz\n\n--- E-Mail Entwurf ---\nNoch keine importierte Nachricht."),
      };
    }, { text, description });
    assert.deepEqual(parsed.plain, { description, emails: [] });
    assert.equal(parsed.crlf.emails.length, 2);
    assert.equal(parsed.crlf.emails[1].body.replace(/\r\n/g, "\n"), secondBody);
    assert.equal(parsed.emptyDate.emails[0].body, "Inhalt");
    assert.equal(parsed.ordinary.emails.length, 0);
    await emails.first().getByRole("button", { name: "Zuordnung ändern", exact: true }).click();
    await emails.first().getByLabel("Vorgang für Zweite Anfrage").selectOption("43");
    await emails.first().getByRole("button", { name: "Zuordnung ändern", exact: true }).click();
    await modal.locator(".work-item-email-heading strong").getByText("Erste Anfrage", { exact: true }).waitFor();
    await page.waitForFunction(() => document.querySelectorAll(".record-modal .work-item-email").length === 1);
    assert.deepEqual(changes, [{ id: 2, method: "PUT", newId: 43 }]);
    assert.ok(target.description.includes(secondBody));
    if (await emails.first().getAttribute("open") === null) await emails.first().locator("summary").click();
    await emails.first().getByRole("button", { name: "Zuordnung entfernen", exact: true }).click();
    await emails.first().getByRole("button", { name: "Abbrechen", exact: true }).click();
    assert.equal(changes.length, 1);
    await emails.first().getByRole("button", { name: "Zuordnung entfernen", exact: true }).click();
    await emails.first().getByRole("button", { name: "Entfernen bestätigen", exact: true }).click();
    await modal.locator(".work-item-emails").waitFor({ state: "detached" });
    assert.deepEqual(changes[1], { id: 1, method: "DELETE", newId: null });
    assert.equal(await modal.locator(".work-item-description-text").innerText(), description);
    mailEdit = false;
    imported[0].work_item_id = 42;
    item.description = description + `\n\n--- E-Mail ${imported[0].received_at} ---\nBetreff: ${imported[0].subject}\nAbsender: ${imported[0].sender}\n${imported[0].body}`;
    imported[2].work_item_id = null;
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.reload();
    await page.locator(".sidebar").getByRole("button", { name: /^Vorgänge/ }).click();
    await page.locator(".unassigned-mail > summary").click();
    await page.locator(".unassigned-mail").getByText("Ohne Vorgang", { exact: true }).click();
    assert.equal(await page.locator(".unassigned-mail").getByRole("button", { name: /Zuordnen|E-Mail-Text bearbeiten/ }).count(), 0);
    await page.getByRole("button", { name: "Wartung Details ansehen", exact: true }).click();
    const readOnly = page.getByRole("dialog", { name: "Vorgang Details" });
    await readOnly.getByText("Erste Anfrage", { exact: true }).click();
    assert.equal(await readOnly.getByRole("button", { name: /Zuordnung ändern|E-Mail-Text bearbeiten/ }).count(), 0);
    await readOnly.getByRole("button", { name: "Schließen", exact: true }).last().click();
    await page.getByRole("button", { name: "Wartung bearbeiten", exact: true }).click();
    const itemEditor = page.getByRole("dialog", { name: "Vorgang bearbeiten" });
    const descriptionField = itemEditor.getByRole("textbox", { name: "Beschreibung" });
    assert.equal(await descriptionField.inputValue(), description);
    await descriptionField.fill("Überarbeitete Beschreibung");
    await itemEditor.getByLabel("Erstellungsdatum").fill("2026-11-27");
    await itemEditor.getByRole("button", { name: "Speichern", exact: true }).click();
    await itemEditor.waitFor({ state: "detached" });
    assert.ok(itemSave.description.startsWith("Überarbeitete Beschreibung\n\n--- E-Mail"));
    assert.ok(itemSave.description.includes(firstBody));
    mailView = false;
    await page.reload();
    await page.locator(".sidebar").getByRole("button", { name: /^Vorgänge/ }).click();
    await page.getByRole("button", { name: "Wartung Details ansehen", exact: true }).waitFor();
    assert.equal(await page.locator(".unassigned-mail").count(), 0);
    assert.deepEqual(errors, []);
    console.log("Work-item email overview, reassignment, confirmed unlinking, keyboard, mobile and legacy formats passed.");
  } catch (error) {
    console.error("Browser errors:", errors, "Page:", await page.locator("body").innerText().catch(() => ""));
    throw error;
  } finally {
    await page.close();
  }
}

(async () => {
  const server = spawn(process.execPath, [path.resolve(__dirname, "..", "frontend", "node_modules", "vite", "bin", "vite.js"),
    "--host", "127.0.0.1", "--port", "5198", "--strictPort"],
  { cwd: path.resolve(__dirname, "..", "frontend"), stdio: "pipe" });
  let output = "", browser;
  server.stdout.on("data", data => { output += data; });
  server.stderr.on("data", data => { output += data; });
  try {
    const deadline = Date.now() + 30000;
    while (!output.replace(/\x1b\[[0-9;]*m/g, "").includes("http://127.0.0.1:5198")) {
      if (server.exitCode !== null || Date.now() > deadline) throw new Error(`Vite failed: ${output}`);
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    assert.equal((await fetch("http://127.0.0.1:5198")).status, 200);
    browser = await chromium.launch({ headless: true });
    await check(browser, "http://127.0.0.1:5198");
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
