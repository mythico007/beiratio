// Run: node scripts\test_agenda_dossier.cjs
const assert = require("node:assert/strict");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

async function check(browser, url) {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const rights = { view: true, create: true, edit: true, delete: true };
  const areaNames = ["items", "documents", "resolutions", "offers", "inspections", "contractors", "projects",
    "warranties", "reports", "events", "agenda", "meetings", "appointments", "units", "meters"];
  const community = { id: 1, name: "Test-WEG", short_name: "" };
  const agenda = { id: 10, title: "Dach", status: "Geplant", description: "", notes: "", dated_notes: [], work_item_ids: [1, 2] };
  const items = [
    { id: 1, title: "Dacharbeiten", number: "V-1", category: "Test", status: "Offen", description: "Beschreibung", document_ids: [] },
    { id: 2, title: "Dachprüfung", number: null, category: "Test", status: "Erledigt", description: "", document_ids: [] },
  ];
  const offer = { id: 3, subject: "Angebot Dach", supplier: "Firma", status: "Prüfung", amount: 1000, details: "Leistung" };
  const project = { id: 4, title: "Projekt Dach", status: "Geplant", description: "Projektbeschreibung", tasks: [{ title: "Termin klären", status: "Offen" }], milestones: [] };
  const doc = { id: 5, name: "Gutachten.pdf", category: "Test", version: "1", version_count: 2,
    is_latest: false, latest_version: "2", filename: "gutachten.pdf", document_ids: [] };
  const appointment = { id: 6, title: "Ortstermin", start: "2026-11-09T12:00:00Z", end: "2026-11-09T13:00:00Z", description: "Terminbeschreibung" };
  const link = (area, id, title, extra = {}) => ({ area, id, title, status: "", linked: true, can_edit: true, can_change: true, ...extra });
  const itemLinks = items.map(item => link("items", item.id, item.title, { number: item.number, status: item.status }));
  const offerLink = link("offers", 3, offer.subject, { status: offer.status });
  const projectLink = link("projects", 4, project.title);
  const documentLink = link("documents", 5, doc.name, doc);
  const appointmentLink = link("appointments", 6, appointment.title);
  const meetingLink = link("meetings", 7, "Besprechung Dach");
  const links = {
    "agenda/10": [...itemLinks, meetingLink],
    "items/1": [offerLink, projectLink, documentLink, appointmentLink, meetingLink, link("agenda", 10, "Dach")],
    "items/2": [offerLink],
    "offers/3": itemLinks,
    "documents/5": itemLinks.slice(0, 1),
    "projects/4": itemLinks.slice(0, 1),
    "appointments/6": itemLinks.slice(0, 1),
  };
  let mailError = false, hideItems = false, mailRequests = 0, mailBody = "Nachrichtentext";
  await page.addInitScript(() => localStorage.setItem("weg-board-token", "test-token"));
  await page.route("**/api/**", async route => {
    const url = new URL(route.request().url()), endpoint = url.pathname;
    let json = [];
    if (endpoint === "/api/auth/me") json = { id: 1, name: "Admin", email: "admin@example.test", role: "admin", active: true };
    else if (endpoint === "/api/communities") json = [community];
    else if (endpoint === "/api/settings") json = { community, categories: ["Test"], item_categories: ["Test"],
      item_statuses: ["Offen"], meeting_statuses: ["Geplant"], item_status_colors: {}, meeting_status_colors: {}, trades: [],
      permissions: { admin: Object.fromEntries(areaNames.map(area => [area, rights])) },
      navigation_order: ["dashboard", ...areaNames], onedrive_enabled: false };
    else if (endpoint === "/api/branding") json = { logo_url: null };
    else if (endpoint === "/api/dashboard") json = { counts: {}, recent_items: [], important_contractors: [] };
    else if (endpoint === "/api/dashboard/layout") json = { tile_order: [], stat_order: [], panel_order: [], hidden: [], initially_open: [], contact_order: [], appointments: { days: 30, limit: 5, calendar_ids: null } };
    else if (endpoint === "/api/waste-calendar") json = { configured: false, events: [] };
    else if (endpoint.startsWith("/api/profile/column-order/")) json = { order: [] };
    else if (endpoint === "/api/agenda") json = [agenda];
    else if (endpoint === "/api/items") json = items;
    else if (endpoint === "/api/offers") json = [offer];
    else if (endpoint === "/api/projects") json = [project];
    else if (endpoint === "/api/documents") json = [doc];
    else if (endpoint === "/api/appointments/activities/6") json = appointment;
    else if (endpoint === "/api/items/1/mail-imports") { mailRequests++; json = [{ id: 11, subject: "Dach-Mail", sender: "firma@example.test",
      received_at: "2026-11-27T18:00:00Z", body: mailBody, forwarded: true, original_sender: "kontakt@example.test", work_item_id: 1 }];
    } else if (endpoint === "/api/mail-imports/11" && route.request().method() === "PATCH") {
      const body = route.request().postDataJSON();
      assert.equal(body.expected_body, mailBody);
      mailBody = body.body;
      json = { id: 11, body: mailBody };
    } else if (endpoint === "/api/items/2/mail-imports") {
      mailRequests++;
      if (mailError) return route.fulfill({ status: 503, json: { detail: "Mailabruf fehlgeschlagen" } });
    } else if (endpoint.startsWith("/api/record-links/")) {
      json = links[endpoint.slice("/api/record-links/".length)] ?? [];
      if (hideItems && endpoint === "/api/record-links/agenda/10") json = [];
    }
    await route.fulfill({ json });
  });
  try {
    await page.goto(url);
    await page.locator(".sidebar").getByRole("button", { name: /^Versammlungsplanung/ }).click();
    await page.getByRole("searchbox").first().fill("Dach");
    await page.getByRole("button", { name: "Dach Details ansehen" }).click();
    const root = page.getByRole("dialog", { name: "Tagesordnungspunkt Details" });
    const dossier = root.locator(".agenda-dossier");
    await dossier.getByRole("heading", { name: "Importierte E-Mails (1)" }).waitFor();
    assert.equal(await root.locator(".record-link-row .text-button").filter({ hasText: "Besprechung Dach" }).count(), 1);
    assert.equal(await dossier.getByRole("button", { name: /Besprechung Dach/ }).count(), 0);
    assert.match(await root.locator(".record-link-row").filter({ hasText: "Besprechung Dach" }).innerText(), /Auch über: V-1 – Dacharbeiten/);
    assert.equal(await dossier.getByRole("button", { name: /Angebot Dach/ }).count(), 1);
    assert.match(await dossier.locator(".agenda-dossier-entry").filter({ hasText: "Angebot Dach" }).innerText(), /V-1 – Dacharbeiten, #2 – Dachprüfung/);
    assert.match(await dossier.innerText(), /Version 1 · Veraltet – aktuell: 2/);
    await dossier.locator("summary").filter({ hasText: "Dach-Mail" }).click();
    assert.equal(await dossier.getByRole("region", { name: "Nachricht: Dach-Mail" }).innerText(), "Nachrichtentext");
    await dossier.getByRole("button", { name: "E-Mail-Text bearbeiten" }).click();
    await dossier.getByRole("textbox", { name: "E-Mail-Text" }).fill("Korrigierter Dachtext");
    await dossier.getByRole("button", { name: "E-Mail-Text speichern" }).click();
    await dossier.getByRole("heading", { name: "Importierte E-Mails (1)" }).waitFor();
    await dossier.locator("summary").filter({ hasText: "Dach-Mail" }).evaluate(summary => { summary.parentElement.open = true; });
    await dossier.getByRole("region", { name: "Nachricht: Dach-Mail" }).getByText("Korrigierter Dachtext").waitFor();
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await root.evaluate(node => node.scrollWidth <= node.clientWidth + 1), true);
    await dossier.getByRole("button", { name: /V-1 – Dacharbeiten/ }).click();
    const itemDialog = page.getByRole("dialog", { name: "Vorgang Details" });
    await itemDialog.getByText("Beschreibung", { exact: true }).first().waitFor();
    assert.match(await page.locator(".sidebar .nav-item.active").innerText(), /Versammlungsplanung/);
    await itemDialog.locator(".record-links").getByRole("button", { name: /Angebot Dach/ }).click();
    const offerDialog = page.getByRole("dialog", { name: "Angebot Details" });
    await offerDialog.getByText("Leistung", { exact: true }).first().waitFor();
    await offerDialog.getByRole("button", { name: "Zurück", exact: true }).last().click();
    await itemDialog.waitFor();
    await itemDialog.getByRole("navigation", { name: "Navigationspfad" }).getByRole("button", { name: "Dach", exact: true }).click();
    assert.equal(await dossier.locator("details[open]").count(), 1);
    assert.equal(await page.getByRole("searchbox").first().inputValue(), "Dach");
    await dossier.getByRole("button", { name: "Projekt Dach" }).click();
    const projectDialog = page.getByRole("dialog", { name: "Projekt Details" });
    await projectDialog.getByText("Termin klären", { exact: false }).waitFor();
    await projectDialog.getByRole("button", { name: "Zurück", exact: true }).last().click();
    await dossier.getByRole("button", { name: "Ortstermin" }).click();
    const appointmentDialog = page.getByRole("dialog", { name: "Termin Details" });
    await appointmentDialog.getByText("Terminbeschreibung").waitFor();
    await appointmentDialog.getByRole("button", { name: "Zurück", exact: true }).last().click();
    await dossier.getByRole("button", { name: /Gutachten.pdf/ }).click();
    const documentDialog = page.getByRole("dialog", { name: "Dokument Details" });
    await documentDialog.getByRole("button", { name: "Herunterladen" }).waitFor();
    await documentDialog.getByRole("button", { name: "Zurück", exact: true }).last().click();
    await root.getByRole("button", { name: "Schließen", exact: true }).last().click();
    mailError = true;
    await page.getByRole("button", { name: "Dach Details ansehen" }).click();
    await page.getByRole("alert").filter({ hasText: "Mailabruf fehlgeschlagen" }).waitFor();
    await page.getByRole("heading", { name: "Importierte E-Mails (1)" }).waitFor();
    await page.getByRole("dialog", { name: "Tagesordnungspunkt Details" }).getByRole("button", { name: "Schließen", exact: true }).last().click();
    hideItems = true;
    const previousRequests = mailRequests;
    await page.getByRole("button", { name: "Dach Details ansehen" }).click();
    await page.getByText("Keine sichtbaren Vorgänge verknüpft.").waitFor();
    assert.equal(mailRequests, previousRequests, "Invisible work items must not trigger email requests.");
    assert.deepEqual(errors, []);
    console.log("Agenda dossier, deduplication, emails, errors and in-place navigation passed.");
  } finally { await page.close(); }
}

(async () => {
  const server = spawn(process.execPath, [path.resolve(__dirname, "..", "frontend", "node_modules", "vite", "bin", "vite.js"),
    "--host", "127.0.0.1", "--port", "5207", "--strictPort"],
  { cwd: path.resolve(__dirname, "..", "frontend"), stdio: "pipe" });
  let output = "", browser;
  server.stdout.on("data", data => { output += data; });
  server.stderr.on("data", data => { output += data; });
  try {
    const deadline = Date.now() + 30000;
    while (!output.replace(/\x1b\[[0-9;]*m/g, "").includes("http://127.0.0.1:5207")) {
      if (server.exitCode !== null || Date.now() > deadline) throw new Error(`Vite failed: ${output}`);
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    assert.equal((await fetch("http://127.0.0.1:5207")).status, 200);
    browser = await chromium.launch({ headless: true });
    await check(browser, "http://127.0.0.1:5207");
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
