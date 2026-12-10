// Run: node scripts\test_contractor_contacts.cjs
const assert = require("node:assert/strict");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

async function check(browser, url) {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const rights = { view: true, create: true, edit: true, delete: true };
  const denied = { view: false, create: false, edit: false, delete: false };
  const areas = ["items", "documents", "resolutions", "offers", "inspections", "contractors",
    "projects", "warranties", "reports", "events", "agenda", "meetings", "appointments", "units", "meters"];
  const permissions = Object.fromEntries(["admin", "board", "owner", "viewer"].map(role =>
    [role, Object.fromEntries(areas.map(area => [area, area === "contractors" ? rights : denied]))]));
  const community = { id: 1, name: "Test-WEG", short_name: "", active: true, street: "", postal_code: "", city: "",
    waste_calendar: { title: "Abfall", description: "", occurrences: 2, display: "text", show_location: true } };
  const base = { community_ids: [1], trade: "Test", trades: ["Test"], services: "", phone: "+49 30 100",
    email: "firma@example.test", contact_person: "", mobile: "", contact_email: "", website: "",
    street: "Musterstraße 1", postal_code: "12345", city: "Berlin", important: true, notes: "", editable: true, work_item_ids: [] };
  const companies = [
    { ...base, id: 1, name: "Mehrfachbetrieb", contacts: [
      { id: 11, name: "Anna", phone: "+49 111", email: "anna@example.test" },
      { id: 12, name: "Bernd", phone: "+49 222", email: "" },
      { id: 13, name: "Nur Name", phone: "", email: "name@example.test" },
    ] },
    { ...base, id: 2, name: "Altbetrieb", contact_person: "Altperson", mobile: "+49 333",
      contact_email: "alt@example.test", contacts: [] },
    { ...base, id: 3, name: "Telefonaltbestand", mobile: "+49 444" },
    { ...base, id: 4, name: "Cachebetrieb", contact_person: "Veralteter Cache", mobile: "+49 999",
      contact_email: "veraltet@example.test", contacts: [
        { id: 41, name: "Richtig", phone: "+49 555", email: "richtig@example.test" },
      ] },
    { ...base, id: 5, name: "Mailaltbestand", phone: "", contact_email: "nurmail@example.test", contacts: [] },
    { ...base, id: 7, name: "Formattest", phone: "+493012345678", contacts: [
      { id: 71, name: "Mobil", phone: "01701234567", email: "" },
      { id: 72, name: "International", phone: "+12025550123", email: "" },
      { id: 73, name: "Sondernummer", phone: "*123#", email: "" },
    ] },
  ];
  let nextContactId = 100, saved = null;
  await page.route("**/src/main.tsx", route => route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/**", async route => {
    const request = route.request(), endpoint = new URL(request.url()), method = request.method();
    let result;
    if (endpoint.pathname === "/api/auth/me") result = { id: 1, name: "Beirat", email: "test@example.test", role: "board", active: true, community_ids: [1] };
    else if (endpoint.pathname === "/api/communities") result = [community];
    else if (endpoint.pathname === "/api/settings") result = { community, permissions, categories: ["Test"], item_categories: ["Test"],
      trades: ["Test"], navigation_order: ["dashboard", "contractors"], onedrive_enabled: false };
    else if (endpoint.pathname === "/api/branding") result = { logo_url: null };
    else if (endpoint.pathname === "/api/dashboard") result = { counts: { contractors: companies.length }, important_contractors: companies };
    else if (endpoint.pathname === "/api/dashboard/layout") result = { stat_order: [], panel_order: ["contacts"], hidden: [],
      initially_open: ["contacts"], contact_order: [], tile_order: ["contacts"], tile_sizes: {}, appointments: { days: 30, limit: 5, calendar_ids: null } };
    else if (endpoint.pathname === "/api/waste-calendar") result = { configured: false, events: [] };
    else if (endpoint.pathname === "/api/settings/carddav") result = { configured: false, server_url: "", username: "",
      password_configured: false, owner_addressbook: "", tenant_addressbook: "", contractor_addressbook: "" };
    else if (endpoint.pathname === "/api/contacts") result = [];
    else if (endpoint.pathname.startsWith("/api/profile/column-order/")) result = { order: [] };
    else if (endpoint.pathname.startsWith("/api/record-links/")) result = [];
    else if (endpoint.pathname === "/api/contractors" && method === "GET") result = companies;
    else if (endpoint.pathname === "/api/contractors" && method === "POST") {
      saved = request.postDataJSON();
      const company = { ...base, ...saved, id: 6, contacts: saved.contacts.map(contact => ({ ...contact, id: nextContactId++ })) };
      companies.push(company);
      result = company;
    }
    else if (/^\/api\/contractors\/\d+$/.test(endpoint.pathname) && method === "PATCH") {
      const company = companies.find(entry => entry.id === Number(endpoint.pathname.split("/").pop()));
      saved = request.postDataJSON();
      assert.ok(Array.isArray(saved.contacts));
      for (const field of ["mobile", "contact_person", "contact_email"]) assert.equal(field in saved, false);
      Object.assign(company, saved);
      company.contacts = saved.contacts.map(contact => ({ ...contact, id: contact.id ?? nextContactId++ }));
      company.contact_person = company.contacts[0]?.name ?? "";
      company.mobile = company.contacts[0]?.phone ?? "";
      company.contact_email = company.contacts[0]?.email ?? "";
      result = company;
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
    ReactDOM.createRoot(root).render(React.createElement(App));
  });
  const cards = page.locator(".contact-card");
  const card = name => cards.filter({ has: page.getByText(name, { exact: true }) });
  const phones = locator => locator.locator("a[href^='tel:']").evaluateAll(nodes => nodes.map(node => node.getAttribute("href")));
  await card("Mehrfachbetrieb").locator("summary").click();
  assert.deepEqual(await phones(card("Mehrfachbetrieb")), ["tel:+4930100", "tel:+49111", "tel:+49222"]);
  await card("Mehrfachbetrieb").getByText("Nur Name", { exact: true }).waitFor();
  await page.locator(".sidebar").getByRole("button", { name: /^Handwerker & Firmen/ }).click();
  const row = name => page.locator(".record-table tbody tr").filter({ has: page.getByRole("button", { name, exact: true }) });
  await row("Mehrfachbetrieb").waitFor();
  const formatRow = row("Formattest");
  await formatRow.locator("a[href='tel:+493012345678']").getByText("+49 30 12345678", { exact: true }).waitFor();
  await formatRow.locator("a[href='tel:01701234567']").getByText("+49 170 1234567", { exact: true }).waitFor();
  await formatRow.locator("a[href='tel:+12025550123']").getByText("+1 202 555 0123", { exact: true }).waitFor();
  await formatRow.locator("a[href='tel:*123#']").getByText("*123#", { exact: true }).waitFor();
  assert.deepEqual(await phones(row("Mehrfachbetrieb")), ["tel:+4930100", "tel:+49111", "tel:+49222"]);
  await row("Mehrfachbetrieb").getByText("Nur Name", { exact: true }).first().waitFor();
  assert.equal(await row("Mehrfachbetrieb").getByRole("img", { name: "Ansprechpartner – Telefonnummer", exact: true }).count(), 2);
  assert.deepEqual(await phones(row("Cachebetrieb")), ["tel:+4930100", "tel:+49555", "tel:+49999"]);
  await row("Cachebetrieb").getByText("Veralteter Cache", { exact: true }).first().waitFor();
  await row("Mailaltbestand").getByRole("link", { name: "nurmail@example.test", exact: true }).waitFor();
  await page.getByRole("searchbox", { name: "Einträge suchen" }).fill("Bernd");
  assert.equal(await page.locator(".record-table tbody tr").count(), 1);
  await page.getByRole("searchbox", { name: "Einträge suchen" }).fill("");

  async function details(name, expectedPhones, expectedNames) {
    await row(name).getByRole("button", { name: `${name} Details ansehen`, exact: true }).click();
    await page.locator(".contractor-details").waitFor();
    assert.deepEqual(await phones(page.locator(".contractor-details")), expectedPhones);
    for (const person of expectedNames) await page.locator(".contractor-details .contractor-contact-list").getByText(person, { exact: true }).waitFor();
  }
  await details("Mehrfachbetrieb", ["tel:+4930100", "tel:+49111", "tel:+49222"], ["Anna", "Bernd", "Nur Name"]);
  const profile = page.locator(".contractor-profile");
  for (const section of ["Firma", "Kontaktdaten", "Firmenanschrift", "Ansprechpartner", "Zuordnung", "Notizen"]) {
    await profile.getByRole("region", { name: section, exact: true }).waitFor();
  }
  await profile.getByRole("region", { name: "Firmenanschrift" }).getByText("Musterstraße 1", { exact: true }).waitFor();
  await profile.getByRole("region", { name: "Firmenanschrift" }).getByText("12345", { exact: true }).waitFor();
  await profile.getByRole("link", { name: "firma@example.test" }).waitFor();
  await page.locator(".record-modal").getByRole("button", { name: "Bearbeiten", exact: true }).click();
  const form = page.getByRole("dialog", { name: "Kontakt bearbeiten" });
  for (const section of ["Firma", "Kontaktdaten", "Firmenanschrift", "Ansprechpartner", "Zuordnung", "Notizen"]) {
    await form.getByRole("region", { name: section, exact: true }).waitFor();
  }
  await form.getByLabel("Straße und Hausnummer").fill("Neue Straße 2");
  await form.getByLabel("Postleitzahl").fill("54321");
  await form.getByLabel("Ort", { exact: true }).fill("Leipzig");
  await form.getByRole("textbox", { name: "Notizen", exact: true }).fill("Erste Zeile\nZweite Zeile");
  const editor = page.locator(".contractor-contact-editor");
  await editor.waitFor();
  const editorRows = editor.locator(".contact-editor-row");
  assert.equal(await editorRows.count(), 3);
  await editorRows.nth(0).getByLabel("Name", { exact: true }).fill("Anna Neu");
  await editorRows.nth(0).getByLabel("Telefon", { exact: true }).fill("+49 112");
  await editorRows.nth(0).getByLabel("E-Mail", { exact: true }).fill("neu@example.test");
  await editorRows.nth(1).getByLabel("Telefon", { exact: true }).fill("+49 223");
  await page.locator(".record-modal").getByRole("button", { name: "Speichern", exact: true }).click();
  await editor.waitFor({ state: "detached" });
  await row("Mehrfachbetrieb").getByText("Anna Neu", { exact: true }).first().waitFor();
  assert.deepEqual(saved.contacts.map(contact => contact.id), [11, 12, 13]);
  assert.equal(saved.street, "Neue Straße 2");
  assert.equal(saved.postal_code, "54321");
  assert.equal(saved.city, "Leipzig");
  assert.equal(saved.notes, "Erste Zeile\nZweite Zeile");
  assert.deepEqual(await phones(row("Mehrfachbetrieb")), ["tel:+4930100", "tel:+49112", "tel:+49223"]);
  await details("Mehrfachbetrieb", ["tel:+4930100", "tel:+49112", "tel:+49223"], ["Anna Neu", "Bernd", "Nur Name"]);
  await profile.getByRole("region", { name: "Firmenanschrift" }).getByText("Neue Straße 2", { exact: true }).waitFor();
  await profile.getByText("Erste Zeile Zweite Zeile").waitFor();
  await page.locator(".record-modal .modal-heading").getByRole("button", { name: "Schließen", exact: true }).click();

  await details("Cachebetrieb", ["tel:+4930100", "tel:+49555", "tel:+49999"], ["Richtig", "Veralteter Cache"]);
  await page.locator(".record-modal").getByRole("button", { name: "Bearbeiten", exact: true }).click();
  await editor.waitFor();
  assert.equal(await editorRows.count(), 2);
  await editorRows.nth(1).getByLabel("Telefon", { exact: true }).fill("+49 998");
  await page.locator(".record-modal").getByRole("button", { name: "Speichern", exact: true }).click();
  await editor.waitFor({ state: "detached" });
  await row("Cachebetrieb").locator("a[href='tel:+49998']").waitFor();
  assert.equal(saved.contacts[0].id, 41);
  assert.equal(saved.contacts[1].name, "Veralteter Cache");
  assert.equal(saved.contacts[1].email, "veraltet@example.test");
  await row("Cachebetrieb").getByRole("button", { name: "Cachebetrieb bearbeiten", exact: true }).click();
  await editor.waitFor();
  assert.equal(await editorRows.count(), 2, "Saved legacy contacts must not be duplicated.");
  await page.locator(".record-modal").getByRole("button", { name: "Abbrechen", exact: true }).click();

  await details("Altbetrieb", ["tel:+4930100", "tel:+49333"], ["Altperson"]);
  await page.locator(".record-modal").getByRole("button", { name: "Bearbeiten", exact: true }).click();
  await editor.waitFor();
  assert.equal(await editorRows.nth(0).getByLabel("Telefon", { exact: true }).inputValue(), "+49 333");
  assert.equal(await editorRows.nth(0).getByLabel("E-Mail", { exact: true }).inputValue(), "alt@example.test");
  await editorRows.nth(0).getByLabel("Telefon", { exact: true }).fill("+49 334");
  await page.locator(".record-modal").getByRole("button", { name: "Speichern", exact: true }).click();
  await editor.waitFor({ state: "detached" });
  await row("Altbetrieb").locator("a[href='tel:+49334']").waitFor();
  assert.equal(saved.contacts[0].name, "Altperson");
  assert.equal(saved.contacts[0].email, "alt@example.test");

  await details("Telefonaltbestand", ["tel:+4930100", "tel:+49444"], ["Ansprechpartner"]);
  await page.locator(".record-modal").getByRole("button", { name: "Bearbeiten", exact: true }).click();
  await editor.waitFor();
  assert.equal(await editorRows.nth(0).getByLabel("Telefon", { exact: true }).inputValue(), "+49 444");
  await page.setViewportSize({ width: 390, height: 844 });
  await editorRows.nth(0).getByLabel("Name", { exact: true }).fill("Neue Altperson");
  await editor.getByRole("button", { name: "Ansprechpartner hinzufügen", exact: true }).click();
  await editorRows.nth(1).getByLabel("Name", { exact: true }).fill("Zusatzkontakt");
  await editorRows.nth(1).getByLabel("Telefon", { exact: true }).fill("+49 666");
  const bounds = await editor.evaluate(node => {
    const parent = node.getBoundingClientRect();
    return Array.from(node.querySelectorAll("input:not([type=hidden]), button")).every(input => {
      const child = input.getBoundingClientRect();
      return child.width > 0 && child.left >= parent.left && child.right <= parent.right + 1;
    });
  });
  assert.equal(bounds, true, "Contact inputs must fit inside the mobile editor.");
  await page.locator(".record-modal").getByRole("button", { name: "Speichern", exact: true }).click();
  await editor.waitFor({ state: "detached" });
  await row("Telefonaltbestand").getByText("Zusatzkontakt", { exact: true }).waitFor();
  await row("Telefonaltbestand").getByRole("button", { name: "Telefonaltbestand bearbeiten", exact: true }).click();
  await editor.waitFor();
  await editor.getByRole("button", { name: "Zusatzkontakt entfernen", exact: true }).click();
  await page.locator(".record-modal").getByRole("button", { name: "Speichern", exact: true }).click();
  await editor.waitFor({ state: "detached" });
  await row("Telefonaltbestand").getByText("Neue Altperson", { exact: true }).waitFor();
  assert.equal(saved.contacts.length, 1);
  await page.getByRole("button", { name: "Kontakt hinzufügen", exact: true }).click();
  const create = page.getByRole("dialog", { name: "Kontakt hinzufügen" });
  await create.getByRole("textbox", { name: "Name / Firma" }).fill("Neuer Fachbetrieb");
  await create.getByRole("checkbox", { name: "Test", exact: true }).check();
  await create.getByRole("textbox", { name: "Straße und Hausnummer" }).fill("Bachweg 3");
  await create.getByRole("textbox", { name: "Postleitzahl" }).fill("12345");
  await create.getByRole("textbox", { name: "Ort", exact: true }).fill("Berlin");
  await create.getByRole("button", { name: "Ansprechpartner hinzufügen" }).click();
  await create.locator(".contact-editor-row").getByLabel("Name", { exact: true }).fill("Carla");
  await create.locator(".contact-editor-row").getByLabel("Telefon", { exact: true }).fill("+49 777");
  assert.equal(await create.evaluate(node => node.scrollWidth <= node.clientWidth + 1), true);
  await create.getByRole("button", { name: "Speichern", exact: true }).click();
  await create.waitFor({ state: "detached" });
  await row("Neuer Fachbetrieb").waitFor();
  assert.deepEqual(saved.community_ids, [1]);
  assert.deepEqual(saved.trades, ["Test"]);
  assert.equal(saved.street, "Bachweg 3");
  assert.equal(saved.contacts[0].name, "Carla");
  await details("Neuer Fachbetrieb", ["tel:+49777"], ["Carla"]);
  assert.equal(await page.locator(".record-modal").evaluate(node => node.scrollWidth <= node.clientWidth + 1), true);
  await page.locator(".record-modal .modal-heading").getByRole("button", { name: "Schließen", exact: true }).click();
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.locator(".sidebar").getByRole("button", { name: /^Übersicht/ }).click();
  await card("Mehrfachbetrieb").locator("summary").click();
  assert.deepEqual(await phones(card("Mehrfachbetrieb")), ["tel:+4930100", "tel:+49112", "tel:+49223"]);
  await card("Mehrfachbetrieb").getByRole("link", { name: "neu@example.test", exact: true }).waitFor();
  assert.deepEqual(errors, []);
  await page.close();
  console.log("Contractor table/cards/editor, all contacts, legacy fallback, saving/IDs, search and mobile layout passed.");
}

(async () => {
  const server = spawn(process.execPath, [path.resolve(__dirname, "..", "frontend", "node_modules", "vite", "bin", "vite.js"),
    "--host", "127.0.0.1", "--port", "5199", "--strictPort"], { cwd: path.resolve(__dirname, "..", "frontend"), stdio: "pipe" });
  let output = "", browser;
  server.stdout.on("data", data => { output += data; });
  server.stderr.on("data", data => { output += data; });
  try {
    const deadline = Date.now() + 30000;
    while (!output.replace(/\x1b\[[0-9;]*m/g, "").includes("http://127.0.0.1:5199")) {
      if (server.exitCode !== null || Date.now() > deadline) throw new Error(`Vite failed: ${output}`);
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    assert.equal((await fetch("http://127.0.0.1:5199")).status, 200);
    browser = await chromium.launch({ headless: true });
    await check(browser, "http://127.0.0.1:5199");
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
