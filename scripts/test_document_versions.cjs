// Run: node scripts\test_document_versions.cjs [URL]
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const path = require("node:path");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

const areas = ["items", "documents", "resolutions", "offers", "inspections", "contractors", "projects", "warranties", "reports", "events", "agenda", "appointments", "units", "meetings", "meters"];
const rights = Object.fromEntries(areas.map(area => [area, { view: true, create: true, edit: true, delete: true }]));
const settings = {
  categories: ["Allgemein"], item_categories: ["Allgemein"], item_statuses: ["Offen"], meeting_statuses: ["Geplant"],
  item_status_colors: {}, meeting_status_colors: {}, trades: [], onedrive_enabled: false,
  permissions: Object.fromEntries(["admin", "board", "owner", "viewer"].map(role => [role, rights])),
  navigation_order: ["dashboard", ...areas],
  community: { id: 1, name: "Test-WEG", short_name: "", waste_calendar: { title: "Abfall", description: "", occurrences: 2, display: "text", show_location: false } },
};
const document = (id, version, current) => ({
  id, version, name: "Vertrag", category: "Allgemein", filename: `${id}.pdf`, original_filename: `${id}.pdf`,
  document_date: "2026-11-05", created_at: `2026-11-0${id}T12:00:00Z`, uploaded_by: "Test",
  storage_type: "local", notes: "", latest_document_id: current, latest_version: String(current),
  is_latest: id === current, version_count: current,
});

async function check(baseUrl) {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage();
  const errors = [];
  const otherFamily = [5, 4].map(id => ({ ...document(id, id === 5 ? "2" : "1", 5),
    name: "Hausordnung", latest_version: "2", version_count: 2 }));
  let docs = [document(2, "2", 2), document(1, "1", 2), ...otherFamily];
  docs[0].notes = "Aktueller Vertragsstand";
  docs[1].notes = "Frühere Vertragsnotiz";
  let linkedIds = [1];
  let uploaded = false;
  let createdVersion = "";
  const columnOrders = {};
  let failColumnSave = false;
  let failColumnLoad = false;
  let uploadLimit = 50;
  const downloadedIds = [];
  const previewedIds = [];
  const item = () => ({ id: 1, title: "Vertragsprüfung", number: "V-1", category: "Allgemein",
    creation_date: "2026-11-05", status: "Offen", priority: "Mittel", due_date: "", assignee: "",
    description: "", document_ids: linkedIds, contractor_id: null, contractor_contact_name: "", contractor_contact_phone: "" });
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(() => localStorage.setItem("weg-board-token", "document-version-test"));
  await page.route("**/api/**", async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    let json = [];
    if (path.startsWith("/api/profile/column-order/")) {
      if (request.method() === "GET" && path.endsWith("/collection-documents") && failColumnLoad) {
        return route.fulfill({ status: 503, json: { detail: "Ladefehler" } });
      }
      if (request.method() === "PUT") {
        if (failColumnSave) { failColumnSave = false; return route.fulfill({ status: 503, json: { detail: "Testfehler" } }); }
        columnOrders[path] = request.postDataJSON().order;
      }
      return route.fulfill({ json: { order: columnOrders[path] ?? [] } });
    }
    if (path === "/api/error-probe/large") return route.fulfill({ status: 413, contentType: "text/html", body: "<h1>413 Request Entity Too Large</h1>" });
    if (path === "/api/error-probe/unavailable") return route.fulfill({ status: 502, contentType: "text/html", body: "<h1>Bad Gateway</h1>" });
    if (path === "/api/error-probe/validation") return route.fulfill({ status: 422, json: { detail: [{ loc: ["body", "name"], msg: "Field required" }] } });
    if (path === "/api/error-probe/auth") return route.fulfill({ status: 401, json: { detail: "Bitte neu anmelden" } });
    if (path === "/api/error-probe/network") return route.abort("failed");
    if (path === "/api/error-probe/json") return route.fulfill({ contentType: "text/html", body: "<h1>Unexpected proxy page</h1>" });
    if (path === "/api/auth/me") json = { id: 1, name: "Test", email: "test@example.com", role: "admin", active: true };
    else if (path === "/api/communities") json = [{ id: 1, name: "Test-WEG", short_name: "" }];
    else if (path === "/api/settings") json = { ...settings, document_upload_limit_mib: uploadLimit };
    else if (path === "/api/settings/document-upload") {
      if (request.method() === "PUT") uploadLimit = request.postDataJSON().max_document_mib;
      json = { max_document_mib: uploadLimit };
    }
    else if (path === "/api/dashboard") json = { recent_items: [], counts: { documents: 1 }, important_contractors: [] };
    else if (path === "/api/dashboard/layout") json = {
      stat_order: [], panel_order: [], hidden: [], contact_order: [],
      appointments: { days: 30, limit: 5, calendar_ids: null }, tile_order: [], tile_sizes: {},
    };
    else if (/\/api\/documents\/\d+\/preview$/.test(path)) {
      previewedIds.push(Number(path.split("/")[3]));
      return route.fulfill({ contentType: "application/pdf", body: "%PDF-preview" });
    }
    else if (path === "/api/documents" && request.method() === "POST") {
      createdVersion = url.searchParams.get("version");
      json = document(6, createdVersion, 6);
    }
    else if (path === "/api/documents") json = url.searchParams.get("include_versions") === "true" ? docs : docs.filter(doc => doc.is_latest);
    else if (path === "/api/items") json = [item()];
    else if (path === "/api/items/1" && request.method() === "PATCH") {
      const changes = request.postDataJSON().link_changes || [];
      for (const change of changes.filter(entry => entry.area === "documents")) {
        linkedIds = change.linked ? [...linkedIds, change.id] : linkedIds.filter(id => id !== change.id);
      }
      json = item();
    } else if (path.startsWith("/api/record-links/")) {
      json = docs.map(doc => ({ area: "documents", id: doc.id, title: doc.name,
        status: "", linked: (path.includes("/projects/") ? [1] : linkedIds).includes(doc.id), can_change: true, can_edit: true }));
    } else if (path === "/api/projects") json = [{
      id: 1, title: "Projekt", description: "", status: "Geplant", assignee: "",
      implementing_contractor_id: null, contractor_contact_name: "", contractor_contact_phone: "",
      start_date: null, end_date: null, tasks: [], milestones: [], document_ids: [1],
    }];
    else if (path === "/api/history/verify") json = { chain_valid: true, signed: true, checkpoint_configured: false, checkpoint_valid: false, errors: [] };
    else if (path.startsWith("/api/history/documents/")) json = { revisions: [], notice: "Testhistorie", signed: true };
    else if (/\/api\/documents\/\d+\/versions$/.test(path) && request.method() === "POST") {
      assert.equal(url.searchParams.get("version"), "3");
      uploaded = true;
      docs = [document(3, "3", 3), document(2, "2", 3), document(1, "1", 3), ...otherFamily];
      json = { id: 3, version: "3" };
    } else if (/\/api\/documents\/\d+\/download$/.test(path)) {
      downloadedIds.push(Number(path.split("/")[3]));
      return route.fulfill({ contentType: "application/pdf", body: "%PDF-old",
        headers: { "Content-Disposition": 'attachment; filename="vertrag.pdf"' } });
    }
    await route.fulfill({ json });
  });
  try {
    await page.goto(baseUrl);
    for (const [endpoint, expected] of [
      ["large?secret=do-not-print", ["50 MiB", "251 MiB", "HTTP 413", "GET /api/error-probe/large"]],
      ["unavailable", ["Reverse Proxy", "HTTP 502"]],
      ["validation", ["name: Field required", "HTTP 422"]],
      ["auth", ["Bitte neu anmelden", "HTTP 401"]],
      ["network", ["Keine Verbindung", "NET-001"]],
      ["json", ["keine gültige JSON-Antwort", "RESPONSE-001", "HTTP 200"]],
    ]) {
      const message = await page.evaluate(async endpoint => {
        const { api } = await import("/src/api.ts");
        try { await api(`/api/error-probe/${endpoint}`); return "Unexpected success"; }
        catch (error) { return error.message; }
      }, endpoint);
      expected.forEach(text => assert.ok(message.includes(text), message));
      assert.ok(!message.includes("do-not-print"), "Query values must not leak into diagnostic messages.");
      assert.ok(!message.includes("<h1>"), "Proxy HTML must not be displayed as an error message.");
      if (endpoint === "auth") {
        assert.equal(await page.evaluate(() => localStorage.getItem("weg-board-token")), null);
        await page.evaluate(() => localStorage.setItem("weg-board-token", "document-version-test"));
      }
    }
    const nav = page.locator(".sidebar");
    await nav.getByRole("button", { name: "Admin-Einstellungen", exact: true }).click();
    await page.getByRole("navigation", { name: "Einstellungsbereiche" }).getByRole("button", { name: "Dokument-Upload", exact: true }).click();
    const sizeField = page.getByLabel("Maximale Dokumentgröße (MiB)", { exact: true });
    await sizeField.waitFor({ state: "visible" });
    await page.waitForFunction(() => !document.querySelector('input[type="number"][max="250"]')?.disabled);
    assert.equal(await sizeField.inputValue(), "50");
    await sizeField.fill("100");
    await page.locator(".settings-panel").getByRole("button", { name: "Speichern", exact: true }).click();
    await page.getByText("Globale Dokumentgröße gespeichert.", { exact: true }).waitFor();
    assert.equal(uploadLimit, 100);
    await page.getByRole("navigation", { name: "Einstellungsbereiche" }).getByRole("button", { name: "Übersicht", exact: true }).click();
    await page.getByRole("navigation", { name: "Einstellungsbereiche" }).getByRole("button", { name: "Dokument-Upload", exact: true }).click();
    await page.waitForFunction(() => document.querySelector('input[type="number"][max="250"]')?.value === "100");
    const validateLarge = () => page.evaluate(async () => {
      const { validateDocumentUpload } = await import("/src/api.ts");
      try { await validateDocumentUpload({ size: 60 * 1024 * 1024 }); return "accepted"; }
      catch (error) { return error.message; }
    });
    assert.equal(await validateLarge(), "accepted");
    uploadLimit = 50;
    assert.ok((await validateLarge()).includes("50 MiB"), "Preflight must see policy changes without reloading the page.");
    await nav.getByRole("button", { name: /^Dokumente/ }).click();
    await page.getByRole("heading", { name: "Dokumentenmanagement" }).waitFor();
    const rows = page.locator(".record-table > tbody > tr");
    await rows.first().waitFor();
    await page.getByRole("button", { name: "Dokument hinzufügen", exact: true }).click();
    const newDocument = page.locator(".record-modal");
    const versionInput = newDocument.getByLabel("Version", { exact: true });
    const today = await page.evaluate(() => {
      const date = new Date();
      return `${date.getFullYear()}.${String(date.getMonth() + 1).padStart(2, "0")}.${String(date.getDate()).padStart(2, "0")}`;
    });
    assert.equal(await versionInput.inputValue(), today);
    await versionInput.fill("Eigene Version");
    await newDocument.locator('input[type="file"]').setInputFiles({ name: "neu.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-test") });
    await newDocument.getByRole("button", { name: "Speichern", exact: true }).click();
    await newDocument.waitFor({ state: "detached" });
    assert.equal(createdVersion, "Eigene Version");
    await rows.first().waitFor();
    assert.equal(await rows.count(), 2);
    const contractRow = () => rows.filter({ has: page.getByRole("button", { name: "Vertrag Details ansehen", exact: true }) }).filter({ hasNot: page.getByRole("button", { name: "Vertrag Version 1 herunterladen", exact: true }) });
    assert.ok(await contractRow().locator('td[data-label="Version"]').getByText("2", { exact: true }).isVisible());
    assert.ok(!await contractRow().locator('td[data-label="Version"]').innerText().then(text => text.includes("Version")));
    const search = page.getByRole("searchbox", { name: "Einträge suchen", exact: true });
    await search.fill("Aktueller Vertragsstand");
    await contractRow().getByRole("button", { name: "Vertrag – ältere Versionen anzeigen", exact: true }).click();
    assert.equal(await rows.count(), 2, "A latest-version search match must retain its older versions.");
    const expandedRow = page.locator(".document-version-row");
    assert.equal(await expandedRow.count(), 1);
    await page.locator(".table-column-settings summary").click();
    await page.getByRole("button", { name: "Aktionen nach links verschieben" }).click();
    assert.equal(await contractRow().locator("td").nth(7).getAttribute("data-label"), "Aktionen");
    assert.equal(await expandedRow.locator("td").nth(7).getAttribute("data-label"), "Aktionen");
    await page.getByRole("button", { name: "Version", exact: true }).click();
    assert.equal(await rows.nth(1).getAttribute("data-sort-detail"), "true");
    await page.evaluate(() => {
      for (const key of Object.keys(localStorage)) if (key.startsWith("beiratio-column-order:")) localStorage.removeItem(key);
    });
    failColumnLoad = true;
    await page.reload();
    await nav.getByRole("button", { name: /^Dokumente/ }).click();
    await rows.first().waitFor();
    await page.getByRole("alert").filter({ hasText: "Ladefehler" }).waitFor();
    failColumnLoad = false;
    await page.getByRole("alert").filter({ hasText: "Ladefehler" }).getByRole("button", { name: "Erneut laden" }).click();
    await page.waitForFunction(() => document.querySelectorAll(".record-table tbody tr:first-child td")[7]?.getAttribute("data-label") === "Aktionen");
    assert.equal(await rows.first().locator("td").nth(7).getAttribute("data-label"), "Aktionen");
    await page.locator('.record-table thead th[aria-label="Aktionen"] .table-column-grip').dragTo(page.locator(".record-table thead th").first());
    await page.waitForFunction(() => document.querySelector(".record-table tbody tr:first-child td")?.getAttribute("data-label") === "Aktionen");
    await page.waitForFunction(() => !document.querySelector('.table-column-grip[title="Aktionen verschieben"]')?.getAttribute("draggable")?.includes("false"));
    assert.equal(columnOrders["/api/profile/column-order/collection-documents"][0], "Aktionen");
    await page.locator(".table-column-settings summary").click();
    await page.getByRole("button", { name: "Aktionen nach rechts verschieben" }).waitFor({ state: "visible" });
    failColumnSave = true;
    await page.getByRole("button", { name: "Aktionen nach rechts verschieben" }).click();
    await page.getByRole("alert").filter({ hasText: "Testfehler" }).waitFor();
    assert.equal(await rows.first().locator("td").first().getAttribute("data-label"), "Aktionen");
    await page.getByRole("button", { name: "Standardreihenfolge wiederherstellen" }).click();
    await page.locator(".table-column-settings summary").click();
    await search.fill("Aktueller Vertragsstand");
    await contractRow().getByRole("button", { name: "Vertrag – ältere Versionen anzeigen", exact: true }).click();
    assert.ok(await expandedRow.getByText("1 · Veraltet – aktuell: 2", { exact: true }).isVisible());
    assert.equal(await expandedRow.locator("td").count(), await contractRow().locator("td").count());
    assert.ok(await expandedRow.locator('td[data-label="Notiz"]').getByText("Frühere Vertragsnotiz", { exact: true }).isVisible());
    assert.ok(!(await expandedRow.locator('td[data-label="Version"]').innerText()).includes("Frühere Vertragsnotiz"));
    assert.equal(await expandedRow.evaluate(row => row.getBoundingClientRect().width === row.previousElementSibling.getBoundingClientRect().width), true);
    const expandedDownload = page.waitForEvent("download");
    await expandedRow.getByRole("button", { name: "Vertrag Version 1 herunterladen", exact: true }).click();
    assert.equal((await expandedDownload).suggestedFilename(), "vertrag.pdf");
    await search.fill("");
    await rows.filter({ has: page.getByRole("button", { name: "Hausordnung Details ansehen", exact: true }) }).waitFor();
    assert.equal(await rows.count(), 3, "Expanding one document must not expand all document families.");
    assert.equal(await expandedRow.count(), 1);
    const rowIds = () => rows.evaluateAll(rows => rows.map(row => row.getAttribute("data-record-id")));
    await page.getByRole("button", { name: "Dokument", exact: true }).click();
    assert.deepEqual(await rowIds(), ["5", "2", "1"], "Name sorting must keep old versions under their document.");
    await page.getByRole("button", { name: "Dokument", exact: true }).click();
    assert.deepEqual(await rowIds(), ["2", "1", "5"]);
    await page.getByRole("button", { name: "Version", exact: true }).click();
    assert.deepEqual(await rowIds(), ["2", "1", "5"], "Version sorting must not detach the older row.");
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator(".table-column-settings summary").click();
    await page.getByRole("button", { name: "Aktionen nach links verschieben" }).click();
    assert.equal(await expandedRow.locator("td").nth(7).getAttribute("data-label"), "Aktionen");
    await page.getByRole("button", { name: "Standardreihenfolge wiederherstellen" }).click();
    await page.locator(".table-column-settings summary").click();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.setViewportSize({ width: 1280, height: 900 });
    await contractRow().getByRole("button", { name: "Vertrag – ältere Versionen ausblenden", exact: true }).click();
    assert.equal(await expandedRow.count(), 0);
    await page.getByRole("button", { name: "Ältere Versionen anzeigen", exact: true }).click();
    assert.equal(await rows.count(), 4);
    const oldRow = contractRow().filter({ hasText: "Veraltet" });
    assert.ok(await oldRow.getByText("1 · Veraltet – aktuell: 2", { exact: true }).isVisible());
    const download = page.waitForEvent("download");
    await oldRow.getByRole("button", { name: "Vertrag herunterladen", exact: true }).click();
    assert.equal((await download).suggestedFilename(), "vertrag.pdf");
    await page.getByRole("button", { name: "Ältere Versionen ausblenden", exact: true }).click();
    await contractRow().getByRole("button", { name: "Vertrag – Versionen und Historie", exact: true }).click();
    const history = page.getByRole("dialog", { name: "Versionen & Historie" });
    await history.getByRole("heading", { name: "Neue Dateiversion hochladen" }).waitFor();
    await history.getByLabel("Versionsbezeichnung").fill("3");
    await history.locator('input[type="file"]').setInputFiles({ name: "neu.pdf", mimeType: "application/pdf", buffer: Buffer.alloc(24 * 1024 * 1024) });
    await history.getByRole("button", { name: "Neue Version speichern", exact: true }).click();
    await history.waitFor({ state: "detached" });
    assert.equal(uploaded, true);
    await contractRow().locator('td[data-label="Version"]').getByText("3", { exact: true }).waitFor();
    assert.equal(await rows.count(), 2);
    await nav.getByRole("button", { name: "Vorgänge", exact: true }).click();
    assert.equal(await page.locator(".record-table thead th").first().innerText(), "Vorgang");
    await page.locator(".table-column-settings summary").click();
    await page.getByRole("button", { name: "Aktionen nach links verschieben" }).click();
    assert.equal(await page.locator(".record-table tbody td").nth(8).getAttribute("data-label"), "Aktionen");
    await page.getByRole("button", { name: "Standardreihenfolge wiederherstellen" }).click();
    await page.locator(".table-column-settings summary").click();
    await page.getByText("Version 1 · Veraltete Version – aktuell: 3", { exact: true }).waitFor();
    const linkedDocument = page.locator('td[data-label="Dokumente"] .linked-documents > div').first();
    assert.equal(await linkedDocument.locator(":scope > button").first().getAttribute("aria-label"), "Vertrag ansehen");
    assert.ok(await linkedDocument.locator(":scope > button").first().evaluate(button =>
      button.getBoundingClientRect().left < button.nextElementSibling.getBoundingClientRect().left));
    await page.getByRole("button", { name: "Vertragsprüfung", exact: true }).click();
    const details = page.getByRole("dialog", { name: "Vorgang Details" });
    assert.ok(await details.getByText("Version 1 · Veraltete Version – aktuell: 3", { exact: true }).isVisible());
    const detailPreview = page.waitForEvent("popup");
    await details.getByRole("button", { name: "Vertrag Version 1 ansehen", exact: true }).click();
    const detailPreviewPage = await detailPreview;
    assert.deepEqual(previewedIds, [1]);
    assert.equal(await details.isVisible(), true, "Previewing the linked version must leave the originating record details open.");
    await detailPreviewPage.close();
    await details.getByRole("button", { name: "Bearbeiten", exact: true }).click();
    const form = page.locator(".record-modal");
    const picker = form.locator(".document-picker");
    await picker.locator(".document-option").first().waitFor();
    assert.equal(await picker.locator(".document-option").count(), 3); // Two latest documents and the selected old version.
    await picker.getByRole("button", { name: "Auf aktuelle Version wechseln", exact: true }).click();
    assert.deepEqual(await picker.locator('input[type="hidden"][name="document_ids"]').evaluateAll(inputs => inputs.map(input => input.value)), ["3"]);
    await picker.getByRole("button", { name: "Ältere Versionen anzeigen", exact: true }).click();
    assert.equal(await picker.locator(".document-option").count(), 5);
    await form.getByRole("button", { name: "Speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    assert.deepEqual(linkedIds, [3]);
    assert.equal(await page.getByText(/Veraltete Version/).count(), 0);
    await nav.getByRole("button", { name: "Projekte", exact: true }).click();
    await page.locator(".project-details").getByText("Version 1 · Veraltete Version – aktuell: 3", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Bearbeiten", exact: true }).click();
    await page.setViewportSize({ width: 390, height: 844 });
    await form.locator(".document-picker").getByRole("button", { name: "Auf aktuelle Version wechseln", exact: true }).waitFor();
    assert.ok(await form.locator(".document-picker").getByRole("button", { name: "Auf aktuelle Version wechseln", exact: true }).isVisible());
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    docs = [
      { ...document(20, "2026.10.28", 20), document_date: "2026-10-28", created_at: "2026-11-01T12:00:00Z" },
      { ...document(22, "2015.09.22", 20), document_date: "2015-09-22", created_at: "2026-11-03T12:00:00Z" },
      { ...document(21, "2001.08.17", 20), document_date: "2001-06-17", created_at: "2026-11-02T12:00:00Z" },
    ].map(doc => ({ ...doc, name: "Hausordnung WEG 0116.pdf", latest_version: "2026.10.28", version_count: 3 }));
    await form.getByRole("button", { name: "Abbrechen", exact: true }).click();
    await page.setViewportSize({ width: 1280, height: 900 });
    await nav.getByRole("button", { name: /^Dokumente/ }).click();
    await rows.locator('td[data-label="Version"]').getByText("2026.10.28", { exact: true }).waitFor();
    assert.equal(await rows.count(), 1);
    await rows.getByRole("button", { name: /ältere Versionen anzeigen/ }).click();
    assert.deepEqual(await rowIds(), ["20", "22", "21"]);
    for (const [id, version, date] of [
      [20, "2026.10.28", "28.10.2026"], [22, "2015.09.22", "22.09.2015"], [21, "2001.08.17", "17.06.2001"],
    ]) {
      const row = rows.filter({ has: page.locator(`td[data-label="Datum"]`, { hasText: date }) });
      assert.ok((await row.locator('td[data-label="Version"]').innerText()).startsWith(version));
      const download = page.waitForEvent("download");
      await row.getByRole("button", { name: /herunterladen$/ }).click();
      await download;
      assert.equal(downloadedIds.at(-1), id);
    }
    assert.deepEqual(errors, []);
    console.log("Actionable HTTP/network/JSON errors, per-document expansion, global versions, pinned download, 24-MiB version upload, stale links, explicit update and mobile layout passed.");
  } catch (error) {
    console.error({ pageErrors: errors, pageText: await page.locator("body").innerText() });
    throw error;
  } finally { await browser.close(); }
}

(async () => {
  const server = process.argv[2] ? null : spawn(process.execPath, [
    path.resolve(__dirname, "..", "frontend", "node_modules", "vite", "bin", "vite.js"),
    "--host", "127.0.0.1", "--port", "5186", "--strictPort",
  ], { cwd: path.resolve(__dirname, "..", "frontend"), stdio: "pipe" });
  let output = "";
  server?.stdout.on("data", chunk => { output += chunk; });
  server?.stderr.on("data", chunk => { output += chunk; });
  try {
    const baseUrl = process.argv[2] || "http://127.0.0.1:5186";
    if (server) {
      const deadline = Date.now() + 30000;
      while (!output.replace(/\x1b\[[0-9;]*m/g, "").includes(baseUrl)) {
        if (server.exitCode !== null || Date.now() > deadline) throw new Error(`Vite failed: ${output}`);
        await new Promise(resolve => setTimeout(resolve, 100));
      }
      assert.equal((await fetch(baseUrl)).status, 200);
    }
    await check(baseUrl);
  } finally { server?.kill(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
