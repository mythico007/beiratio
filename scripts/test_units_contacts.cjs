// Run: node scripts\test_units_contacts.cjs
const assert = require("node:assert/strict");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

const rights = { view: true, create: true, edit: true, delete: true };
const community = {
  id: 1, name: "Test-WEG", short_name: "", street: "", postal_code: "", city: "", country: "Deutschland",
  total_ownership_share: 10000, total_usable_area: 1234.5, total_land_area: 6789,
  management_name: "", management_contact: "", management_street: "", management_postal_code: "",
  management_city: "", management_phone: "", management_mobile: "", management_email: "",
  management_website: "", management_notes: "", waste_calendar_url: "",
  waste_calendar: { title: "Abfall", description: "", occurrences: 2, display: "text", show_location: true },
  reminders: { enabled: false, lead_days: 7, user_ids: [], group_ids: [] },
};
const columns = [
  ["number", "Einheit"], ["ownership_share", "MEAT"], ["square_meters", "QM"],
  ["owner_name", "Eigentümer"], ["tenant_name", "Mieter"], ["cellar", "Kellerkennzeichnung"],
  ["notes", "Bemerkungen"], ["owner_address", "Anschrift Eigentümer"],
].map(([key, label]) => ({ key, label, type: "text" }));
const draft = { title: "Einheitenübersicht", sections: [{ area: "units", columns: columns.slice(0, 5).map(column => column.key) }] };
const catalog = {
  areas: [{ area: "units", label: "Eigentümer und Mieter", columns }], max_rows: 5000, rights,
  default: draft, unit_reports: [draft], project_reports: [], agenda_reports: [],
  variables: [{ key: "title", label: "Berichtstitel", scope: "" }, { key: "total_ownership_share", label: "MEAT gesamt", scope: "weg" }],
};
const appPermissions = Object.fromEntries(["admin", "board", "owner", "viewer"].map(role => [role,
  Object.fromEntries(["items", "documents", "resolutions", "offers", "inspections", "contractors", "projects", "warranties", "reports", "events", "agenda", "appointments", "units"]
    .map(area => [area, ["units", "reports"].includes(area) ? rights : { view: false, create: false, edit: false, delete: false }]))]));
function contact(id, kind, name, structuredName = "", company = "", phones = ["+49 (30) 123", "tel:+49 170 456"]) {
  const properties = [
    { group: "", name: "VERSION", parameters: "", value: "3.0" },
    { group: "", name: "UID", parameters: "", value: `uid-${id}` },
    { group: "", name: "FN", parameters: "", value: name },
    ...(structuredName ? [{ group: "", name: "N", parameters: "", value: structuredName }] : []),
    ...(company ? [{ group: "", name: "ORG", parameters: "", value: company }] : []),
    { group: "", name: "ADR", parameters: ";TYPE=HOME", value: ";;Teststraße 1;Berlin;;10115;Deutschland" },
    { group: "", name: "EMAIL", parameters: "", value: `${id}@example.test` },
    ...phones.map(value => ({ group: "", name: "TEL", parameters: value.startsWith("tel:") ? ";TYPE=CELL;VALUE=uri" : ";TYPE=WORK", value })),
    { group: "", name: "NOTE", parameters: "", value: "Bestehende Notiz" },
    { group: "item1", name: "X-SYNO-TEST", parameters: ";X-EXTRA=kept", value: "Unverändert\\;erhalten" },
  ];
  return { id, kind, uid: `uid-${id}`, name, properties, unit_id: null, contractor_id: null, updated_at: "2026-11-08T12:00:00Z",
    pending: false, deleted: false, conflict_vcard: "", remote_deleted: false,
    vcard: "BEGIN:VCARD\r\n" + properties.map(entry => `${entry.group ? entry.group + "." : ""}${entry.name}${entry.parameters}:${entry.value}`).join("\r\n") + "\r\nEND:VCARD\r\n" };
}
function parseProperties(text) {
  return text.split(/\r?\n/).filter(line => !/^(BEGIN|END):/.test(line) && line.includes(":")).map(line => {
    const colon = line.indexOf(":"), field = line.slice(0, colon), semicolon = field.indexOf(";");
    const head = semicolon < 0 ? field : field.slice(0, semicolon), dot = head.indexOf(".");
    return { group: dot < 0 ? "" : head.slice(0, dot), name: dot < 0 ? head : head.slice(dot + 1),
      parameters: semicolon < 0 ? "" : field.slice(semicolon), value: line.slice(colon + 1) };
  });
}
async function check(browser, url) {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => { errors.push(error.message); console.error(error.message); });
  const contacts = [
    contact(100, "owners", "Erika Beispiel", " Beispiel ;Erika;;;", "Beispiel GmbH", ["+49 (30) 123", "tel:+49 170 456", "+4930123"]),
    contact(101, "tenants", "Max Mieter", "Mieter;Max;;;"),
    contact(102, "owners", "Anna Zorn", "Zorn;Anna;;;"),
    contact(103, "owners", "Anzeigename nicht verwenden", " ;Ada;;;", "Beispiel GmbH;Abteilung"),
    contact(104, "owners", "Marie Muster", "Muster\\;Name;Marie;;;"),
    contact(105, "owners", "Firmenkontakt", "", "Acme GmbH"),
    contact(106, "owners", "Fallback"),
    contact(107, "tenants", "Zoe Albers", "Albers;Zoe;;;"),
    contact(108, "tenants", "Anderer Anzeigename", ";Tim;;;", "Firma Z"),
    { ...contact(109, "owners", "Gelöscht", "Aaron;Alt;;;"), deleted: true },
    { ...contact(110, "owners", "Nur vollständiger Name", " ; ;;;", "Namensfallback GmbH"), name: "Veralteter Anzeigename" },
  ];
  let revision = 0, uploaded = false, imported = false, failNextUnitUpdate = false;
  const columnOrders = {};
  let nextContactTransfer = { status: "synced", errors: [] };
  const units = [{ id: 1, number: "A-01", ownership_share: "16.3000", ownership_share_denominator: "1000.0000", square_meters: "78.25", rented: true,
    location: "Haus A", cellar: "K-01", notes: "Vorhandene Bemerkung", owner_contact_id: 100, tenant_contact_id: null,
    owner_contact_ids: [100], tenant_contact_ids: [],
    owner_name: "Erika Beispiel", owner_email: "100@example.test", owner_phone: "", owner_address: "Teststraße 1",
    tenant_name: "", tenant_email: "", tenant_phone: "", tenant_address: "", updated_at: "2026-11-08T12:00:00Z" }];
  units.push({ ...units[0], id: 2, number: "A-02", ownership_share: "8", ownership_share_denominator: "100",
    owner_contact_id: null, owner_contact_ids: [], owner_name: "", owner_address: "", owner_email: "", rented: false });
  const phoneUnits = [];
  await page.route("**/src/main.tsx", route => route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/**", async route => {
    const request = route.request(), endpoint = new URL(request.url()), method = request.method();
    let result;
    if (endpoint.pathname.startsWith("/api/profile/column-order/")) {
      if (method === "PUT") columnOrders[endpoint.pathname] = request.postDataJSON().order;
      return route.fulfill({ json: { order: columnOrders[endpoint.pathname] ?? [] } });
    }
    if (endpoint.pathname === "/api/auth/me") result = { id: 1, name: "Beirat", email: "test@example.test", role: "board", active: true, community_ids: [1] };
    else if (endpoint.pathname === "/api/communities") result = [community];
    else if (endpoint.pathname === "/api/settings") result = { community, permissions: appPermissions, categories: ["Allgemein"], item_categories: ["Test"], trades: ["Test"], navigation_order: ["dashboard", "units", "reports"], onedrive_enabled: false };
    else if (endpoint.pathname === "/api/branding") result = { logo_url: null };
    else if (endpoint.pathname === "/api/dashboard") result = { counts: { units: units.length + phoneUnits.length } };
    else if (endpoint.pathname === "/api/dashboard/layout") result = { stat_order: [], panel_order: [], hidden: [], initially_open: [], contact_order: [], tile_order: [], tile_sizes: {}, appointments: { days: 30, limit: 5, calendar_ids: null } };
    else if (endpoint.pathname === "/api/waste-calendar") result = { configured: false, events: [] };
    else if (endpoint.pathname === "/api/units" && method === "GET") result = [...units, ...phoneUnits];
    else if (endpoint.pathname === "/api/units/1" && method === "PATCH") {
      if (failNextUnitUpdate) {
        failNextUnitUpdate = false;
        return route.fulfill({ status: 422, json: { detail: "Speichern vorübergehend fehlgeschlagen." } });
      }
      Object.assign(units[0], request.postDataJSON(), { updated_at: String(++revision) });
      const share = String(units[0].ownership_share).split("/");
      units[0].ownership_share = share[0].replace(",", ".");
      if (share.length === 2) units[0].ownership_share_denominator = share[1].replace(",", ".");
      for (const [prefix, kind] of [["owner", "owners"], ["tenant", "tenants"]]) {
        units[0][`${prefix}_contact_id`] = units[0][`${prefix}_contact_ids`][0] ?? null;
        const linked = contacts.find(entry => entry.id === units[0][`${prefix}_contact_id`] && entry.kind === kind);
        units[0][`${prefix}_name`] = linked?.name ?? "";
        units[0][`${prefix}_address`] = linked?.properties.find(entry => entry.name === "ADR")?.value ?? "";
      }
      result = units[0];
    } else if (endpoint.pathname === "/api/contacts" && method === "POST") {
      const body = request.postDataJSON();
      const value = name => new RegExp(`^${name}:(.*)$`, "m").exec(body.vcard)?.[1].trim() ?? "";
      result = contact(contacts.length + 200, body.kind, value("FN"), value("N"), value("ORG"));
      result.properties = parseProperties(body.vcard);
      result.vcard = body.vcard;
      result.transfer = { status: "synced", errors: [] };
      contacts.push(result);
    } else if (endpoint.pathname === "/api/contacts") result = contacts.filter(entry => entry.kind === endpoint.searchParams.get("kind"));
    else if (endpoint.pathname === "/api/contacts/parse") result = { properties: parseProperties(request.postDataJSON().vcard) };
    else if (/^\/api\/contacts\/\d+$/.test(endpoint.pathname) && method === "DELETE") {
      const current = contacts.find(entry => entry.id === Number(endpoint.pathname.split("/").pop()));
      const body = request.postDataJSON();
      assert.equal(body.confirm, true);
      assert.equal(body.expected_updated_at, current.updated_at);
      current.deleted = true;
      current.transfer = { status: "synced", errors: [] };
      for (const unit of units) {
        for (const prefix of ["owner", "tenant"]) {
          unit[`${prefix}_contact_ids`] = unit[`${prefix}_contact_ids`].filter(id => id !== current.id);
          unit[`${prefix}_contact_id`] = unit[`${prefix}_contact_ids`][0] ?? null;
          unit[`${prefix}_name`] = contacts.find(entry => entry.id === unit[`${prefix}_contact_id`])?.name ?? "";
        }
        unit.updated_at = String(++revision);
      }
      result = current;
    }
    else if (endpoint.pathname === "/api/contacts/100" && method === "PUT") {
      const body = request.postDataJSON();
      const current = contacts[0];
      current.vcard = body.vcard;
      current.properties = parseProperties(body.vcard);
      current.name = current.properties.find(entry => entry.name === "FN").value;
      current.updated_at = String(++revision);
      current.transfer = nextContactTransfer;
      current.pending = nextContactTransfer.status !== "synced";
      nextContactTransfer = { status: "synced", errors: [] };
      units[0].owner_address = current.properties.find(entry => entry.name === "ADR").value;
      units[0].updated_at = String(++revision);
      result = current;
    } else if (endpoint.pathname === "/api/reports/catalog") result = catalog;
    else if (endpoint.pathname === "/api/reports/templates") result = [];
    else if (endpoint.pathname === "/api/reports/docx-templates" && method === "GET") result = [];
    else if (endpoint.pathname === "/api/reports/docx-templates" && method === "POST") {
      uploaded = true; result = { id: 5, title: "Druckvorlage", original_filename: "druck.docx" };
    } else if (endpoint.pathname === "/api/reports/export") {
      assert.equal(endpoint.searchParams.get("docx_template_id"), "5");
      assert.deepEqual(request.postDataJSON().sections[0].columns, draft.sections[0].columns);
      return route.fulfill({ contentType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document", body: "PK-test-report" });
    } else if (endpoint.pathname === "/api/settings/carddav") {
      result = { configured: true, server_url: "https://example.test/", username: "test", password_configured: true,
        owner_addressbook: "https://example.test/owners/", tenant_addressbook: "https://example.test/tenants/", contractor_addressbook: "https://example.test/contractors/" };
    } else if (endpoint.pathname === "/api/settings/units/import") {
      assert.ok(request.postDataBuffer().includes(Buffer.from("Name/ID")));
      imported = true; result = { created: 1, updated: 1 };
    } else throw new Error(`Unexpected API: ${method} ${endpoint}`);
    await route.fulfill({ json: result });
  });
  await page.goto(url);
  await page.evaluate(async () => {
    const { default: React } = await import("/node_modules/.vite/deps/react.js");
    const { default: ReactDOM } = await import("/node_modules/.vite/deps/react-dom_client.js");
    const { default: App } = await import("/src/App.tsx");
    await import("/src/styles.css");
    localStorage.setItem("weg-board-token", "test-token");
    sessionStorage.setItem("weg-board-community", "1");
    const root = document.createElement("div");
    document.body.replaceChildren(root);
    window.testRoot = ReactDOM.createRoot(root);
    window.testRoot.render(React.createElement(App));
  });
  await page.locator(".sidebar").getByRole("button", { name: /^Eigentümer & Mieter/ }).click();
  await page.getByRole("button", { name: "A-01", exact: true }).waitFor();
  const row = id => page.locator(".table-scroll tbody tr").filter({ has: page.getByRole("button", { name: id, exact: true }) });
  async function saveAssignment() {
    await page.getByRole("button", { name: "Zuordnung speichern", exact: true }).click();
    await page.getByLabel("Eigentümer zuordnen", { exact: true }).waitFor({ state: "detached" });
    assert.equal(await page.getByRole("button", { name: "A-01", exact: true }).getAttribute("aria-expanded"), "false");
    await page.getByRole("button", { name: "A-01", exact: true }).click();
  }
  async function checkPhones(number, column, hrefs, names) {
    const cell = row(number).locator("td").nth(column);
    const links = cell.locator(".unit-contact-phones > span > a");
    await links.first().waitFor();
    assert.deepEqual(await links.evaluateAll(nodes => nodes.map(link => link.getAttribute("href"))), hrefs);
    assert.deepEqual(await links.evaluateAll(nodes => nodes.map(link => link.nextSibling?.textContent ?? "")), names);
    for (const name of names.filter(Boolean)) {
      assert.equal(await cell.getByRole("link", { name: new RegExp(name.slice(2, -1)) }).count(), 0, "Names must not belong to telephone links.");
    }
  }
  assert.equal(await row("A-01").locator("td").nth(4).innerText(), "unbekannt");
  assert.deepEqual(await row("A-01").locator("td").nth(3).locator("a").evaluateAll(links => links.map(link => link.getAttribute("href"))),
    ["tel:+4930123", "tel:+49170456"]);
  assert.equal(await row("A-01").getByRole("img", { name: "Telefonnummer", exact: true }).count(), 1);
  assert.equal(await row("A-01").getByRole("img", { name: "Mobiltelefon", exact: true }).count(), 1);
  await checkPhones("A-01", 3, ["tel:+4930123", "tel:+49170456"], ["", ""]);
  assert.equal(await row("A-02").locator("td").nth(4).innerText(), "-");
  await page.getByRole("button", { name: "A-02", exact: true }).click();
  assert.equal(await page.getByLabel("Mieter zuordnen", { exact: true }).count(), 0);
  await page.getByRole("button", { name: "A-02", exact: true }).click();
  assert.deepEqual(await page.locator("thead th").allTextContents(), ["Einheit", "MEAT", "QM", "Eigentümer", "Mieter", ""]);
  await page.locator(".table-column-settings summary").click();
  await page.getByRole("button", { name: "Aktionen nach links verschieben" }).click();
  assert.equal(await row("A-01").locator("td").nth(4).getAttribute("data-label"), "Aktionen");
  await page.getByRole("button", { name: "A-01", exact: true }).click();
  assert.equal(await page.locator("tbody tr").nth(1).locator("td").getAttribute("colspan"), "6");
  await page.getByRole("button", { name: "A-01", exact: true }).click();
  await page.getByRole("button", { name: "Standardreihenfolge wiederherstellen" }).click();
  await page.locator(".table-column-settings summary").click();
  if (process.argv.includes("--column-order-only")) {
    assert.deepEqual(errors, []);
    await page.close();
    console.log("Unit column order, actions and expanded row passed.");
    return;
  }
  await page.getByRole("cell", { name: "16,3/1000", exact: true }).waitFor();
  await page.getByLabel("Sortieren nach", { exact: true }).selectOption("ownership_share");
  assert.deepEqual(await page.locator(".table-scroll tbody > tr > td:first-child > button").allTextContents(), ["A-01", "A-02"]);
  await page.getByLabel("Absteigend", { exact: true }).check();
  assert.deepEqual(await page.locator(".table-scroll tbody > tr > td:first-child > button").allTextContents(), ["A-02", "A-01"]);
  await page.getByLabel("Absteigend", { exact: true }).uncheck();
  await page.getByLabel("Einheiten durchsuchen").fill("16,3/1000");
  assert.deepEqual(await page.locator(".table-scroll tbody > tr > td:first-child > button").allTextContents(), ["A-01"]);
  await page.getByLabel("Einheiten durchsuchen").fill("");
  assert.equal(await page.getByText("Teststraße 1", { exact: true }).count(), 0);
  await page.getByRole("button", { name: "Einheit A-01 bearbeiten", exact: true }).click();
  const unitDialog = page.getByRole("dialog", { name: "Einheit A-01 bearbeiten" });
  await unitDialog.waitFor();
  assert.equal(await unitDialog.getByLabel("Name/ID der Einheit").inputValue(), "A-01");
  assert.equal(await unitDialog.getByLabel("Kellerkennzeichnung").inputValue(), "K-01");
  assert.equal(await unitDialog.getByLabel("Miteigentumsanteile (MEAT)", { exact: true }).inputValue(), "16,3/1000");
  await unitDialog.getByLabel("Miteigentumsanteile (MEAT)", { exact: true }).fill("20,5/1000");
  await unitDialog.getByLabel("Kellerkennzeichnung").fill("K-NEU");
  failNextUnitUpdate = true;
  await unitDialog.getByRole("button", { name: "Speichern", exact: true }).click();
  await unitDialog.getByRole("alert").waitFor();
  assert.ok((await unitDialog.getByRole("alert").innerText()).includes("Speichern vorübergehend fehlgeschlagen."));
  assert.equal(units[0].cellar, "K-01");
  await unitDialog.getByRole("button", { name: "Speichern", exact: true }).click();
  await unitDialog.waitFor({ state: "detached" });
  assert.equal(units[0].cellar, "K-NEU");
  assert.equal(units[0].owner_contact_id, 100);
  assert.equal(units[0].ownership_share, "20.5");
  assert.equal(units[0].ownership_share_denominator, "1000");
  await page.getByRole("cell", { name: "20,5/1000", exact: true }).waitFor();
  await page.getByRole("button", { name: "A-01", exact: true }).click();
  await page.getByRole("button", { name: "Einheit A-01 bearbeiten", exact: true }).click();
  await unitDialog.getByLabel("Vermietet", { exact: true }).uncheck();
  await unitDialog.getByRole("button", { name: "Speichern", exact: true }).click();
  await unitDialog.waitFor({ state: "detached" });
  await row("A-01").getByText("-", { exact: true }).waitFor();
  await page.getByLabel("Eigentümer zuordnen", { exact: true }).selectOption("102");
  await page.getByRole("button", { name: "Einheit A-01 bearbeiten", exact: true }).click();
  await unitDialog.getByLabel("Vermietet", { exact: true }).check();
  page.once("dialog", dialog => { assert.match(dialog.message(), /Ungespeicherte Kontaktzuordnungen/); void dialog.dismiss(); });
  await unitDialog.getByRole("button", { name: "Speichern", exact: true }).click();
  assert.equal(await unitDialog.isVisible(), true);
  assert.equal(units[0].rented, false);
  assert.deepEqual(units[0].owner_contact_ids, [100]);
  page.once("dialog", dialog => void dialog.accept());
  await unitDialog.getByRole("button", { name: "Speichern", exact: true }).click();
  await unitDialog.waitFor({ state: "detached" });
  await row("A-01").getByText("unbekannt", { exact: true }).waitFor();
  assert.deepEqual(units[0].owner_contact_ids, [100], "Discarded assignments must not be saved implicitly.");
  assert.equal(await page.getByLabel("Eigentümer zuordnen", { exact: true }).inputValue(), "100");
  assert.deepEqual(units[0].tenant_contact_ids, []);
  await page.getByLabel("Eigentümer zuordnen", { exact: true }).selectOption("102");
  assert.equal(await page.evaluate(() => {
    const event = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(event); return event.defaultPrevented;
  }), true);
  page.once("dialog", dialog => void dialog.dismiss());
  await page.getByLabel("Einheiten durchsuchen").fill("A-02");
  assert.equal(await page.getByLabel("Einheiten durchsuchen").inputValue(), "");
  page.once("dialog", dialog => void dialog.dismiss());
  await page.locator(".sidebar").getByRole("button", { name: "Einstellungen", exact: true }).click();
  assert.equal(await page.getByRole("heading", { name: "Eigentümer & Mieter", exact: true }).isVisible(), true);
  assert.equal(await page.getByLabel("Eigentümer zuordnen", { exact: true }).inputValue(), "102");
  page.once("dialog", dialog => void dialog.accept());
  await page.getByLabel("Einheiten durchsuchen").fill("A-02");
  await page.getByLabel("Einheiten durchsuchen").fill("");
  assert.equal(await page.getByLabel("Eigentümer zuordnen", { exact: true }).inputValue(), "100");
  assert.deepEqual(await page.getByLabel("Eigentümer zuordnen").locator("option").allTextContents(),
    ["Keine Zuordnung", "Ada, Beispiel GmbH", "Beispiel, Erika, Beispiel GmbH", "Fallback", "Firmenkontakt, Acme GmbH", "Muster;Name, Marie", "Nur vollständiger Name, Namensfallback GmbH", "Zorn, Anna"]);
  assert.deepEqual(await page.getByLabel("Mieter zuordnen").locator("option").allTextContents(),
    ["Keine Zuordnung", "Albers, Zoe", "Mieter, Max", "Tim, Firma Z"]);
  await page.getByRole("button", { name: "Weiteren Eigentümer zuordnen" }).click();
  assert.equal(await page.getByLabel("Eigentümer 2 zuordnen").locator("option[value='100']").count(), 0);
  await page.getByLabel("Eigentümer 2 zuordnen").selectOption("102");
  await page.getByLabel("Mieter zuordnen").selectOption("101");
  await page.getByRole("button", { name: "Weiteren Mieter zuordnen" }).click();
  await page.getByLabel("Mieter 2 zuordnen").selectOption("107");
  failNextUnitUpdate = true;
  await page.getByRole("button", { name: "Zuordnung speichern" }).click();
  await page.getByRole("alert").waitFor();
  assert.equal(await page.getByLabel("Eigentümer 2 zuordnen").inputValue(), "102");
  assert.equal(await page.getByRole("button", { name: "A-01", exact: true }).getAttribute("aria-expanded"), "true");
  await saveAssignment();
  await row("A-01").getByText("Max Mieter, Zoe Albers", { exact: true }).waitFor();
  await row("A-01").getByText("Erika Beispiel, Anna Zorn", { exact: true }).waitFor();
  await checkPhones("A-01", 3, ["tel:+4930123", "tel:+49170456"], ["", ""]);
  await checkPhones("A-01", 4, ["tel:+4930123", "tel:+49170456"], ["", ""]);
  assert.deepEqual(units[0].owner_contact_ids, [100, 102]);
  assert.deepEqual(units[0].tenant_contact_ids, [101, 107]);
  await page.getByLabel("Einheiten durchsuchen").fill("Anna Zorn");
  assert.deepEqual(await page.locator(".table-scroll tbody > tr > td:first-child > button").allTextContents(), ["A-01"]);
  await page.getByLabel("Einheiten durchsuchen").fill("");
  assert.equal(units[0].tenant_contact_id, 101);
  await page.getByRole("button", { name: "Adresse öffnen / bearbeiten" }).first().click();
  const contactDialog = page.getByRole("dialog", { name: "Kontakt bearbeiten", exact: true });
  await contactDialog.waitFor();
  assert.deepEqual(await contactDialog.getByRole("tab").allTextContents(), ["Allgemein", "Anschriften", "Details & Notizen", "vCard & Erweiterungen"]);
  assert.equal(await contactDialog.getByLabel("Vollständiger Name", { exact: true }).inputValue(), "Erika Beispiel");
  assert.equal(await contactDialog.getByLabel("Straße und Hausnummer").count(), 0);
  await contactDialog.getByRole("button", { name: "Schließen", exact: true }).focus();
  await page.keyboard.press("Shift+Tab");
  assert.equal(await contactDialog.getByRole("button", { name: "Kontakt speichern", exact: true }).evaluate(button => document.activeElement === button), true);
  await page.keyboard.press("Tab");
  assert.equal(await contactDialog.getByRole("button", { name: "Schließen", exact: true }).evaluate(button => document.activeElement === button), true);
  await contactDialog.getByRole("tab", { name: "Allgemein", exact: true }).focus();
  await page.keyboard.press("ArrowRight");
  assert.equal(await contactDialog.getByRole("tab", { name: "Anschriften", exact: true }).getAttribute("aria-selected"), "true");
  await contactDialog.getByLabel("Straße und Hausnummer").fill("Neue Straße 2");
  page.once("dialog", dialog => void dialog.dismiss());
  await contactDialog.getByRole("button", { name: "Abbrechen", exact: true }).click();
  assert.equal(await contactDialog.getByLabel("Straße und Hausnummer").inputValue(), "Neue Straße 2");
  await contactDialog.getByRole("tab", { name: "Details & Notizen", exact: true }).click();
  await contactDialog.getByLabel("Notizen", { exact: true }).fill("Notiz über mehrere Tabs");
  await contactDialog.getByRole("tab", { name: "vCard & Erweiterungen", exact: true }).click();
  await contactDialog.getByRole("button", { name: "Vollständige vCard bearbeiten" }).click();
  assert.ok((await contactDialog.getByLabel("Vollständige vCard", { exact: true }).inputValue()).includes("item1.X-SYNO-TEST;X-EXTRA=kept:Unverändert\\;erhalten"));
  await contactDialog.getByRole("tab", { name: "Allgemein", exact: true }).click();
  assert.equal(await contactDialog.getByLabel("Vollständiger Name", { exact: true }).inputValue(), "Erika Beispiel");
  await page.setViewportSize({ width: 390, height: 844 });
  const contactBounds = await contactDialog.boundingBox();
  assert.ok(contactBounds.x >= 0 && contactBounds.x + contactBounds.width <= 390 && contactBounds.y >= 0 && contactBounds.y + contactBounds.height <= 844);
  assert.equal(await contactDialog.getByRole("button", { name: "Kontakt speichern", exact: true }).isVisible(), true);
  await page.setViewportSize({ width: 1280, height: 720 });
  contacts.push(
    contact(111, "owners", "Anzeigename Meyer", " Meyer\\;Senior ; ;;;", "", ["+49 1000", "tel:+491000"]),
    { ...contact(112, "owners", "Voll Name", " ; ;;;", "", ["+49 2000"]), name: "Falscher Cache-Name" },
    contact(113, "owners", "Gina Gemeinsam", "Gemeinsam;Gina;;;", "", ["+49 3000", "+49 5000"]),
    contact(114, "owners", "Hugo Auch", "Auch;Hugo;;;", "", ["tel:+493000", "+49 4000"]),
    contact(117, "owners", "Gemeinsame Nummer", "", "", ["tel:+491000"]),
    contact(118, "tenants", "Mia Mieter", "Mieter;Mia;;;", "", ["+49 7000"]),
    contact(119, "tenants", "Mieter ohne Vorname", "NurNachname; ;;;", "", ["+49 8000"]),
  );
  for (const [index, [number, owners, tenants]] of [
    ["Phone-Single", [111], []], ["Phone-OneName", [113], []], ["Phone-OnlyShared", [111, 117], []], ["Phone-Names", [111, 112], []],
    ["Phone-Shared", [113, 114], []], ["Phone-Tenants", [], [118, 119]],
  ].entries()) {
    phoneUnits.push({ ...units[0], id: 201 + index, number, owner_contact_id: owners[0] ?? null, owner_contact_ids: owners,
      owner_name: "", owner_phone: "", tenant_contact_id: tenants[0] ?? null, tenant_contact_ids: tenants, tenant_name: "",
      tenant_phone: "", rented: tenants.length > 0 });
  }
  await contactDialog.getByRole("button", { name: "Kontakt speichern", exact: true }).click();
  await contactDialog.waitFor({ state: "detached" });
  await page.getByText("Kontakt gespeichert und direkt an das CardDAV-Adressbuch übertragen.", { exact: true }).waitFor();
  await page.getByText(/Neue Straße 2.*Berlin/).first().waitFor();
  assert.ok(units[0].owner_address.includes("Neue Straße 2"));
  assert.ok(contacts[0].vcard.includes("NOTE:Notiz über mehrere Tabs"));
  assert.ok(contacts[0].vcard.includes("TEL;TYPE=CELL;VALUE=uri:tel:+49 170 456"));
  assert.ok(contacts[0].vcard.includes("item1.X-SYNO-TEST;X-EXTRA=kept:Unverändert\\;erhalten"));
  await checkPhones("Phone-Single", 3, ["tel:+491000"], [""]);
  await checkPhones("Phone-OneName", 3, ["tel:+493000", "tel:+495000"], ["", ""]);
  await checkPhones("Phone-OnlyShared", 3, ["tel:+491000"], [""]);
  await checkPhones("Phone-Names", 3, ["tel:+491000", "tel:+492000"], [" (Meyer;Senior)", " (Voll Name)"]);
  await checkPhones("Phone-Shared", 3, ["tel:+493000", "tel:+495000", "tel:+494000"], ["", " (Gina)", " (Hugo)"]);
  await checkPhones("Phone-Tenants", 4, ["tel:+497000", "tel:+498000"], [" (Mia)", " (NurNachname)"]);
  await page.getByRole("button", { name: "Adresse öffnen / bearbeiten" }).first().click();
  await contactDialog.getByRole("tab", { name: "Details & Notizen", exact: true }).click();
  await contactDialog.getByLabel("Notizen", { exact: true }).fill("Lokal erhalten trotz Serverfehler");
  nextContactTransfer = { status: "pending", errors: ["CardDAV-Anbieter antwortet mit HTTP 503."] };
  await contactDialog.getByRole("button", { name: "Kontakt speichern", exact: true }).click();
  await contactDialog.waitFor({ state: "detached" });
  await page.getByText("Lokal gespeichert. Die Übertragung an das CardDAV-Adressbuch steht noch aus.", { exact: true }).waitFor();
  await page.getByText("CardDAV-Anbieter antwortet mit HTTP 503.", { exact: true }).waitFor();
  assert.ok(contacts[0].vcard.includes("NOTE:Lokal erhalten trotz Serverfehler"));
  await page.getByRole("button", { name: "Adresse öffnen / bearbeiten" }).first().click();
  await contactDialog.getByLabel("Vollständiger Name", { exact: true }).fill("Nicht speichern");
  page.once("dialog", dialog => void dialog.dismiss());
  await page.keyboard.press("Escape");
  assert.equal(await contactDialog.getByLabel("Vollständiger Name", { exact: true }).inputValue(), "Nicht speichern");
  page.once("dialog", dialog => void dialog.accept());
  await contactDialog.getByRole("button", { name: "Abbrechen", exact: true }).click();
  await contactDialog.waitFor({ state: "detached" });
  assert.equal(contacts[0].name, "Erika Beispiel");
  await page.getByRole("button", { name: "Einheit bearbeiten" }).click();
  const unitForm = page.getByRole("dialog", { name: "Einheit A-01 bearbeiten" });
  await unitForm.waitFor();
  const bounds = await unitForm.boundingBox();
  assert.ok(bounds.y >= 0 && bounds.y + bounds.height <= page.viewportSize().height, "Editor must open in the visible viewport.");
  await unitForm.getByLabel("Bemerkungen", { exact: true }).fill("Geänderte Bemerkung");
  await unitForm.getByRole("button", { name: "Speichern", exact: true }).click();
  await page.getByText("Geänderte Bemerkung", { exact: true }).waitFor();
  assert.equal(units[0].owner_contact_id, 100);
  assert.equal(units[0].ownership_share_denominator, "1000");
  await page.getByRole("button", { name: "Einheit A-01 bearbeiten", exact: true }).click();
  await unitDialog.getByLabel("Lage", { exact: true }).fill("Nicht speichern");
  page.once("dialog", dialog => void dialog.accept());
  await unitDialog.getByRole("button", { name: "Abbrechen", exact: true }).click();
  await unitDialog.waitFor({ state: "detached" });
  assert.equal(units[0].location, "Haus A");
  await page.getByRole("button", { name: "Einheit A-01 bearbeiten", exact: true }).click();
  await unitDialog.getByLabel("Vermietet", { exact: true }).uncheck();
  await unitDialog.getByRole("button", { name: "Speichern", exact: true }).click();
  await unitDialog.waitFor({ state: "detached" });
  await row("A-01").getByRole("cell", { name: "-", exact: true }).waitFor();
  assert.equal(await row("A-01").locator("td").nth(4).innerText(), "-");
  assert.equal(await page.getByRole("combobox", { name: /^Mieter.*zuordnen$/ }).count(), 0);
  assert.deepEqual(units[0].tenant_contact_ids, [101, 107]);
  await page.getByRole("button", { name: "Einheit A-01 bearbeiten", exact: true }).click();
  await unitDialog.getByLabel("Vermietet", { exact: true }).check();
  await unitDialog.getByRole("button", { name: "Speichern", exact: true }).click();
  await unitDialog.waitFor({ state: "detached" });
  await page.getByLabel("Mieter 2 zuordnen").waitFor();
  assert.equal(await page.getByLabel("Mieter 2 zuordnen").inputValue(), "107");
  await page.getByRole("button", { name: "Mieterzuordnung 2 entfernen" }).click();
  await saveAssignment();
  await row("A-01").getByText("Max Mieter", { exact: true }).waitFor();
  assert.deepEqual(units[0].tenant_contact_ids, [101]);
  await page.getByRole("button", { name: "Mieterzuordnung 1 entfernen" }).click();
  await saveAssignment();
  await row("A-01").getByText("unbekannt", { exact: true }).waitFor();
  await page.getByLabel("Mieter zuordnen").selectOption("101");
  await saveAssignment();
  await row("A-01").getByText("Max Mieter", { exact: true }).waitFor();
  for (const kind of ["Eigentümer", "Mieter"]) {
    await page.getByRole("button", { name: `${kind} anlegen`, exact: true }).click();
    const createDialog = page.getByRole("dialog", { name: `${kind} anlegen`, exact: true });
    if (kind === "Eigentümer") {
      await createDialog.getByRole("tab", { name: "Anschriften", exact: true }).click();
      await createDialog.getByRole("button", { name: "Kontakt speichern", exact: true }).click();
      await createDialog.getByRole("alert").waitFor();
      assert.equal(await createDialog.getByRole("tab", { name: "Allgemein", exact: true }).getAttribute("aria-selected"), "true");
    }
    await createDialog.getByLabel("Vollständiger Name", { exact: true }).fill(`Neuer ${kind}`);
    await page.getByLabel("Nachname", { exact: true }).fill("Neu");
    await page.getByLabel("Vorname", { exact: true }).fill(kind);
    await page.getByRole("button", { name: "Kontakt speichern", exact: true }).click();
    await page.getByText(`Neuer ${kind}`, { exact: true }).waitFor();
    assert.ok(contacts.some(entry => entry.name === `Neuer ${kind}` && entry.kind === (kind === "Eigentümer" ? "owners" : "tenants")));
  }
  for (const id of [102, 101]) {
    await page.getByRole("button", { name: "Adresse öffnen / bearbeiten" }).nth(1).click();
    await page.getByRole("button", { name: "Kontakt löschen", exact: true }).click();
    const confirmation = page.getByRole("dialog", { name: "Kontaktlöschung bestätigen" });
    await confirmation.waitFor();
    await confirmation.getByRole("button", { name: "Abbrechen", exact: true }).click();
    assert.equal(contacts.find(entry => entry.id === id).deleted, false);
    await page.getByRole("button", { name: "Kontakt löschen", exact: true }).click();
    await confirmation.getByRole("button", { name: "Löschung bestätigen", exact: true }).click();
    await confirmation.waitFor({ state: "detached" });
    await page.getByText("Kontakt lokal und im CardDAV-Adressbuch gelöscht. Verknüpfte Einheiten und Firmen bleiben bestehen.", { exact: true }).waitFor();
    await row("A-01").getByText(id === 102 ? "Erika Beispiel" : "unbekannt", { exact: true }).waitFor();
    assert.equal(contacts.find(entry => entry.id === id).deleted, true);
    assert.equal(units.length, 2);
  }
  assert.deepEqual(units[0].owner_contact_ids, [100]);
  assert.deepEqual(units[0].tenant_contact_ids, []);
  await page.getByText("Einheiten mit Berichtsvorlage ausdrucken", { exact: true }).click();
  await page.getByText("Verfügbare Template-Variablen für diesen Bericht", { exact: true }).click();
  await page.getByText("{#weg}{total_ownership_share}{/weg}", { exact: true }).waitFor();
  await page.getByText("{ownership_share}", { exact: true }).waitFor();
  await page.getByLabel("Vorlagenname").fill("Druckvorlage");
  await page.getByLabel("DOCX-Datei").setInputFiles({ name: "druck.docx", mimeType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document", buffer: Buffer.from("PK-template") });
  await page.getByRole("button", { name: "DOCX-Vorlage hochladen" }).click();
  await page.getByText("DOCX-Berichtsvorlage hochgeladen.", { exact: true }).waitFor();
  assert.equal(uploaded, true);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Ausdruck mit Vorlage (DOCX)" }).click();
  assert.equal((await download).suggestedFilename(), "beiratio-bericht.docx");
  await page.evaluate(async ({ rights, community }) => {
    const { default: React } = await import("/node_modules/.vite/deps/react.js");
    const { SettingsPage } = await import("/src/SettingsPage.tsx");
    const permissions = Object.fromEntries(["admin", "board", "owner", "viewer"].map(role => [role, { units: rights, contractors: rights }]));
    window.testRoot.render(React.createElement(SettingsPage, { settings: { community, permissions, categories: ["Allgemein"], item_categories: ["Test"], item_statuses: ["Offen"], item_status_colors: {}, item_filters: [], meeting_statuses: ["Offen"], meeting_status_colors: {}, community_selector_display: "name", trades: ["Test"], navigation_order: [], onedrive_enabled: false },
      communities: [community], userRole: "board", admin: false, personalOnly: false, brandingLogoUrl: null,
      onBrandingChanged: () => {}, onSaved: () => {}, onCommunityCreated: () => {}, onRestored: () => {} }));
  }, { rights, community });
  await page.getByRole("button", { name: "Kontakte", exact: true }).click();
  await page.getByLabel("CardDAV-Serveradresse").waitFor();
  assert.equal(await page.getByRole("heading", { name: "Kontakte verwalten" }).count(), 0);
  assert.equal(await page.getByText("Erika Beispiel", { exact: true }).count(), 0);
  await page.getByRole("button", { name: "Eigentümerstruktur (CSV)", exact: true }).click();
  await page.getByLabel("CSV-Datei").setInputFiles({ name: "einheiten.csv", mimeType: "text/csv", buffer: Buffer.from("Name/ID;Fläche;MEAT;Kellerkennzeichnung;Bemerkungen;Lage;Vermietet\r\nA-01;78;16,3/1000;K-01;Test;Haus A;ja\r\n") });
  await page.getByRole("button", { name: "Stammdaten importieren" }).click();
  await page.getByText("1 Einheiten angelegt, 1 aktualisiert.", { exact: true }).waitFor();
  assert.equal(imported, true);
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.getByRole("button", { name: "Stammdaten importieren" }).isVisible(), true);
  assert.deepEqual(errors, []);
  await page.close();
  console.log("Phone links/icons, unsaved-change guards, assignment collapse, contact tabs/keyboard/mobile, vCard preservation, templates and CSV UI passed.");
}

async function checkConflicts(browser, url) {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const rows = [contact(1, "owners", "Lokal Eins", "", "", ["+493012345678", "tel:+491701234567", "00493012345678", "*123#"]), contact(2, "owners", "Lokal Zwei"),
    { ...contact(3, "owners", "Entfernt"), remote_deleted: true },
    { ...contact(4, "owners", "Lokal gelöscht"), deleted: true }];
  for (const row of rows.filter(row => !row.remote_deleted)) row.conflict_vcard = row.vcard.replace(row.name, `Server ${row.id}`);
  const resolutions = [];
  const columnOrders = {};
  let failNext = false;
  await page.route("**/src/main.tsx", route => route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/**", async route => {
    const request = route.request(), endpoint = new URL(request.url());
    if (endpoint.pathname.startsWith("/api/profile/column-order/")) {
      if (request.method() === "PUT") columnOrders[endpoint.pathname] = request.postDataJSON().order;
      return route.fulfill({ json: { order: columnOrders[endpoint.pathname] ?? [] } });
    }
    if (endpoint.pathname === "/api/settings/carddav") return route.fulfill({ json: {
      configured: true, server_url: "https://example.test/", username: "test", password_configured: true,
      owner_addressbook: "owners", tenant_addressbook: "tenants", contractor_addressbook: "contractors",
    } });
    if (endpoint.pathname === "/api/contacts") return route.fulfill({ json: rows.filter(row => row.kind === endpoint.searchParams.get("kind")) });
    if (endpoint.pathname === "/api/units" || endpoint.pathname === "/api/contractors") return route.fulfill({ json: [] });
    if (endpoint.pathname === "/api/carddav/sync/owners") return route.fulfill({ json: {
      imported: 0, exported: 0, deleted: 0, unchanged: 0, conflicts: rows.length, errors: [],
    } });
    const match = /^\/api\/contacts\/(\d+)\/resolve$/.exec(endpoint.pathname);
    if (!match) throw new Error(`Unexpected conflict API: ${request.method()} ${endpoint}`);
    const row = rows.find(row => row.id === Number(match[1])), body = request.postDataJSON();
    assert.equal(body.expected_updated_at, row.updated_at);
    if (failNext) {
      failNext = false;
      return route.fulfill({ status: 409, json: { detail: "Der Kontakt wurde inzwischen geändert. Bitte neu laden." } });
    }
    resolutions.push({ id: row.id, ...body });
    if (body.choice === "merge") assert.ok(body.vcard.includes("Zusammengeführt"));
    row.conflict_vcard = ""; row.remote_deleted = false;
    return route.fulfill({ json: { ...row, transfer: { status: "synced", errors: [] } } });
  });
  await page.goto(url);
  await page.evaluate(async rights => {
    const { default: React } = await import("/node_modules/.vite/deps/react.js");
    const { default: ReactDOM } = await import("/node_modules/.vite/deps/react-dom_client.js");
    const { CarddavSettings } = await import("/src/UnitCarddavSettings.tsx");
    await import("/src/styles.css");
    const root = document.createElement("div");
    document.body.replaceChildren(root);
    window.testRoot = ReactDOM.createRoot(root);
    window.testRoot.render(React.createElement(CarddavSettings, { unitRights: rights, contractorRights: rights }));
  }, rights);
  await page.getByRole("button", { name: "Eigentümer synchronisieren", exact: true }).click();
  await page.getByRole("heading", { name: "Offene Konflikte: 4", exact: true }).waitFor();
  const row = name => page.getByRole("row").filter({ has: page.getByRole("rowheader", { name, exact: true }) });
  await page.locator(".table-column-settings summary").click();
  await page.getByRole("button", { name: "Lösung nach links verschieben" }).click();
  assert.equal(await row("Lokal Eins").locator("td").nth(1).getByRole("button", { name: "Lokalen Stand behalten" }).count(), 1);
  await page.getByRole("button", { name: "Standardreihenfolge wiederherstellen" }).click();
  await page.locator(".table-column-settings summary").click();
  await row("Lokal Eins").getByText("Server-vCard anzeigen", { exact: true }).click();
  assert.ok(await row("Lokal Eins").textContent().then(text => text.includes("Server 1")));
  failNext = true;
  await row("Lokal Eins").getByRole("button", { name: "Lokalen Stand behalten" }).click();
  await page.getByRole("alert").filter({ hasText: "inzwischen geändert" }).waitFor();
  assert.equal(await page.getByRole("rowheader").count(), 4);
  await page.getByRole("button", { name: "Konflikte neu laden" }).click();
  await row("Lokal Eins").getByRole("button", { name: "Lokalen Stand behalten" }).click();
  await page.getByRole("heading", { name: "Offene Konflikte: 3", exact: true }).waitFor();
  await row("Lokal Zwei").getByRole("button", { name: "Prüfen & bearbeiten" }).click();
  await page.getByRole("tab", { name: "Allgemein", exact: true }).click();
  await page.getByRole("dialog").locator("fieldset").filter({ has: page.locator("legend").filter({ hasText: /^Vollständiger Name$/ }) }).getByRole("textbox").first().fill("Zusammengeführt");
  await page.getByRole("tab", { name: "vCard & Erweiterungen" }).click();
  await page.getByRole("button", { name: "Bearbeiteten Stand übernehmen" }).click();
  await page.getByRole("heading", { name: "Offene Konflikte: 2", exact: true }).waitFor();
  page.once("dialog", dialog => dialog.dismiss());
  await row("Entfernt").getByRole("button", { name: "Server-Löschung bestätigen" }).click();
  assert.equal(resolutions.length, 2);
  page.once("dialog", dialog => dialog.accept());
  await row("Entfernt").getByRole("button", { name: "Server-Löschung bestätigen" }).click();
  await page.getByRole("heading", { name: "Offene Konflikte: 1", exact: true }).waitFor();
  await row("Lokal gelöscht").getByRole("button", { name: "Serverstand übernehmen" }).click();
  await page.getByText("Keine offenen Konflikte in diesem Adressbuch.", { exact: true }).waitFor();
  assert.deepEqual(resolutions.map(({ id, choice, confirm_deletion }) => [id, choice, confirm_deletion]),
    [[1, "local", false], [2, "merge", false], [3, "remote", true], [4, "remote", false]]);
  // Read-only users may inspect a conflict, but cannot resolve or delete it.
  rows[0].conflict_vcard = rows[0].vcard;
  await page.evaluate(async () => {
    const { default: React } = await import("/node_modules/.vite/deps/react.js");
    const { CarddavContacts } = await import("/src/CarddavContacts.tsx");
    const readOnly = { view: true, create: false, edit: false, delete: false };
    window.testRoot.render(React.createElement(CarddavContacts, { unitRights: readOnly, contractorRights: readOnly, conflictsOnly: true }));
  });
  await page.getByRole("heading", { name: "Offene Konflikte: 1", exact: true }).waitFor();
  assert.equal(await row("Lokal Eins").getByRole("button", { name: "Lokalen Stand behalten" }).isDisabled(), true);
  assert.equal(await row("Lokal Eins").getByRole("button", { name: "Serverstand übernehmen" }).isDisabled(), true);
  rows[0].conflict_vcard = "";
  await page.evaluate(async () => {
    const { default: React } = await import("/node_modules/.vite/deps/react.js");
    const { CarddavContacts } = await import("/src/CarddavContacts.tsx");
    const readOnly = { view: true, create: false, edit: false, delete: false };
    window.testRoot.render(React.createElement(CarddavContacts, { key: "address-book", unitRights: readOnly, contractorRights: readOnly }));
  });
  const contactCard = page.locator(".recent-list .panel").filter({ hasText: "Lokal Eins" });
  await contactCard.locator("a[href='tel:+493012345678']").getByText("+49 30 12345678", { exact: true }).waitFor();
  await contactCard.locator("a[href='tel:+491701234567']").getByText("+49 170 1234567", { exact: true }).waitFor();
  await contactCard.locator("a[href='tel:00493012345678']").getByText("+49 30 12345678", { exact: true }).waitFor();
  await contactCard.locator("a[href='tel:*123#']").getByText("*123#", { exact: true }).waitFor();
  assert.ok(rows[0].vcard.includes("TEL;TYPE=WORK:+493012345678"));
  assert.deepEqual(errors, []);
  await page.close();
  console.log("Conflict table, settings sync, local/remote/merge resolution, deletion confirmation, stale updates and read-only rights passed.");
}

(async () => {
  const server = spawn(process.execPath, [path.resolve(__dirname, "..", "frontend", "node_modules", "vite", "bin", "vite.js"),
    "--host", "127.0.0.1", "--port", "5198", "--strictPort"], { cwd: path.resolve(__dirname, "..", "frontend"), stdio: "pipe" });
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
    if (!process.argv.includes("--conflicts-only")) await check(browser, "http://127.0.0.1:5198");
    if (!process.argv.includes("--column-order-only")) await checkConflicts(browser, "http://127.0.0.1:5198");
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
