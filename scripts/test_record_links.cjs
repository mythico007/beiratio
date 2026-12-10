// Run: node scripts\test_record_links.cjs
const assert = require("node:assert/strict");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

async function check(browser, url) {
  const page = await browser.newPage();
  const errors = [], saves = [], previewedIds = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("dialog", dialog => dialog.accept());
  const areaNames = { items: "Vorgänge", documents: "Dokumente", resolutions: "Beschlüsse", offers: "Angebote",
    inspections: "Prüfungen & Wartungen", contractors: "Handwerker & Firmen", projects: "Projekte",
    warranties: "Gewährleistungen", events: "Ereignisnotizen", agenda: "Versammlungsplanung", appointments: "Termine" };
  const base = { work_item_ids: [1], document_ids: [], contractor_id: null, contractor_contact_id: null };
  const data = {
    items: [{ id: 1, title: "Verknüpfter Vorgang", number: "V-1", category: "Test", status: "Erledigt", priority: "Mittel",
      assignee: "", due_date: "", creation_date: "2026-11-08", description: "Beschreibung", document_ids: [],
      contractor_id: 4, contractor_contact_id: null }],
    offers: [{ ...base, id: 2, subject: "Verknüpftes Angebot", supplier: "Testfirma", amount: 1200, status: "Prüfung",
      offer_date: "", binding_until: "", details: "Leistung", work_item_ids: [] }],
    documents: [{ ...base, id: 3, name: "Nachweis.pdf", category: "Test", version: "1", filename: "nachweis.pdf",
      content_type: "application/pdf", storage_type: "local", uploaded_by: "Admin", document_date: null, notes: "",
      is_latest: false, latest_document_id: 13, latest_version: "2", version_count: 2 },
      { ...base, id: 13, name: "Nachweis.pdf", category: "Test", version: "2", filename: "nachweis-v2.pdf",
        content_type: "application/pdf", storage_type: "local", uploaded_by: "Admin", document_date: null, notes: "",
        is_latest: true, work_item_ids: [], version_count: 2, latest_version: "2" }],
    contractors: [{ ...base, id: 4, name: "Testfirma", community_ids: [1], trades: ["Test"], services: "",
      phone: "+49 111", email: "", contacts: [], website: "", street: "", postal_code: "", city: "", important: false, notes: "" }],
    projects: [{ ...base, id: 5, title: "Verknüpftes Projekt", status: "Geplant", description: "", assignee: "",
      implementing_contractor_id: null, implementing_contact_id: null, start_date: null, end_date: null, tasks: [], milestones: [] }],
    warranties: [{ ...base, id: 6, title: "Verknüpfte Gewährleistung", object_name: "", supplier: "", status: "Offen",
      start_date: null, end_date: null, assignee: "", notes: "" }],
    events: [{ ...base, id: 7, title: "Verknüpfte Notiz", event_date: "2026-11-08", notes: "Notiz", report_detail: "kurz" }],
    resolutions: [{ ...base, id: 8, title: "Verknüpfter Beschluss", number: "B-1", meeting_date: "",
      status: "Beschlossen", text: "", work_item_numbers: [] }],
    inspections: [{ ...base, id: 9, object_name: "Verknüpfte Prüfung", inspection_type: "Wartung",
      due_date: "2027-01-01", provider: "", status: "Geplant", notes: "" }],
    agenda: [{ ...base, id: 10, title: "Verknüpfter TOP", status: "Geplant", description: "", meeting_date: null, notes: "", dated_notes: [] }],
    appointments: [{ ...base, id: 11, title: "Verknüpfter Termin", start: "2026-11-09T12:00:00Z", end: "2026-11-09T13:00:00Z", description: "" }],
  };
  const title = row => row.title ?? row.subject ?? row.name ?? row.object_name;
  const pair = (a, b) => [a, b].sort().join("|");
  const edges = new Set(Object.entries(data).filter(([area]) => area !== "items").map(([area, rows]) => pair("items-1", `${area}-${rows[0].id}`)));
  edges.add(pair("offers-2", "documents-3"));
  const supported = (a, b) => a !== b && (a === "items" || b === "items"
    || (a === "documents" && ["offers", "resolutions", "projects", "inspections", "warranties"].includes(b))
    || (b === "documents" && ["offers", "resolutions", "projects", "inspections", "warranties"].includes(a))
    || (a === "contractors" && ["offers", "projects", "inspections", "warranties", "events"].includes(b))
    || (b === "contractors" && ["offers", "projects", "inspections", "warranties", "events"].includes(a)));
  const links = (area, id, options) => Object.entries(data).flatMap(([targetArea, rows]) =>
    supported(area, targetArea) ? rows.map(row => ({ area: targetArea, id: row.id, title: title(row), status: row.status ?? "",
      linked: edges.has(pair(`${area}-${id}`, `${targetArea}-${row.id}`)), can_change: true, can_edit: true, number: targetArea === "items" ? row.number : null,
      version: targetArea === "documents" ? row.version : null, version_count: targetArea === "documents" ? row.version_count : null,
      filename: targetArea === "documents" ? row.filename : null,
      is_latest: targetArea === "documents" ? row.is_latest : null, latest_version: targetArea === "documents" ? row.latest_version : null }))
      .filter(entry => options || entry.linked) : []);
  const permissions = Object.fromEntries(["admin", "board", "owner", "viewer"].map(role => [role,
    Object.fromEntries([...Object.keys(data), "reports", "units", "meetings", "meters"].map(area => [area, { view: true, create: true, edit: true, delete: true }]))]));
  const community = { id: 1, name: "Test-WEG", short_name: "" };
  let delayOffers = false, rejectDelete = false, rejectSave = false;
  await page.route("**/src/main.tsx", route => route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/**", async route => {
    const request = route.request(), endpoint = new URL(request.url()), parts = endpoint.pathname.split("/").filter(Boolean);
    let result;
    if (parts[1] === "record-links") {
      const area = parts[2], id = Number(parts[3]);
      if (request.method() === "DELETE") edges.delete(pair(`${area}-${id}`, `${parts[4]}-${parts[5]}`));
      if (request.method() === "PUT") for (const change of request.postDataJSON().link_changes ?? []) {
        const edge = pair(`${area}-${id}`, `${change.area}-${change.id}`);
        change.linked ? edges.add(edge) : edges.delete(edge);
      }
      result = links(area, id, endpoint.searchParams.has("options"));
    } else if (parts[1] === "documents" && parts[3] === "preview") {
      previewedIds.push(Number(parts[2]));
      return route.fulfill({ contentType: "application/pdf", body: "%PDF-preview" });
    } else if (endpoint.pathname === "/api/auth/me") result = { id: 1, name: "Admin", email: "admin@example.test", role: "admin", active: true, community_ids: [1] };
    else if (endpoint.pathname === "/api/communities") result = [community];
    else if (endpoint.pathname === "/api/settings") result = { community, permissions, categories: ["Test"], item_categories: ["Test"], item_statuses: ["Offen"], meeting_statuses: ["Geplant"], item_status_colors: {}, meeting_status_colors: {}, navigation_order: ["dashboard", ...Object.keys(permissions.admin)], trades: ["Test"], onedrive_enabled: false };
    else if (endpoint.pathname === "/api/branding") result = { logo_url: null };
    else if (endpoint.pathname.startsWith("/api/profile/column-order/")) result = { order: [] };
    else if (/^\/api\/items\/\d+\/mail-imports$/.test(endpoint.pathname)) result = [];
    else if (endpoint.pathname === "/api/dashboard") result = { counts: {}, important_contractors: [], recent_items: data.items };
    else if (endpoint.pathname === "/api/dashboard/layout") result = { stat_order: [], panel_order: ["recent"], hidden: [], initially_open: [], contact_order: [], appointments: { days: 30, limit: 5, calendar_ids: null }, tile_order: ["recent"], tile_sizes: {} };
    else if (endpoint.pathname === "/api/waste-calendar") result = { configured: false, events: [] };
    else if (endpoint.pathname === "/api/assignees") result = [];
    else if (endpoint.pathname === "/api/settings/carddav") result = { configured: false };
    else if (endpoint.pathname === "/api/contacts") result = [];
    else if (endpoint.pathname === "/api/appointments/activities/11") result = data.appointments[0];
    else if (endpoint.pathname === "/api/appointments") result = { events: [], errors: [], synced_at: "2026-11-08T12:00:00Z", write_calendar: null, calendars: [] };
    else if (data[parts[1]]) {
      const area = parts[1];
      if (request.method() === "DELETE") {
        if (rejectDelete) return route.fulfill({ status: 409, json: { detail: "Der Eintrag ist noch verknüpft." } });
        const index = data[area].findIndex(row => row.id === Number(parts[2]));
        if (index >= 0) data[area].splice(index, 1);
        for (const edge of edges) if (edge.split("|").includes(`${area}-${parts[2]}`)) edges.delete(edge);
        return route.fulfill({ status: 204 });
      } else if (request.method() === "PATCH") {
        if (rejectSave) return route.fulfill({ status: 409, json: { detail: "Speichern fehlgeschlagen." } });
        const row = data[area].find(row => row.id === Number(parts[2])), body = request.postDataJSON();
        saves.push({ area, body });
        Object.assign(row, body);
        for (const change of body.link_changes ?? []) {
          const edge = pair(`${area}-${row.id}`, `${change.area}-${change.id}`);
          change.linked ? edges.add(edge) : edges.delete(edge);
        }
        result = row;
      } else result = data[area];
      if (area === "offers" && delayOffers) await new Promise(resolve => setTimeout(resolve, 500));
    } else throw new Error(`Unexpected API: ${request.method()} ${endpoint}`);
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
    const element = document.createElement("div");
    document.body.replaceChildren(element);
    ReactDOM.createRoot(element).render(React.createElement(App));
  });
  const menu = page.locator(".sidebar");
  async function go(area) {
    while (await page.locator(".record-modal:visible").count()) {
      const close = await page.locator(".record-modal:visible").last().locator(".modal-heading").getByRole("button", { name: /^(Schließen|Zurück)$/ }).elementHandle();
      await close.click();
      await page.waitForFunction(node => !node.isConnected, close);
      await close.dispose();
    }
    await menu.getByRole("button", { name: new RegExp(`^${area === "items" ? "Vorgänge" : area === "inspections" ? "Prüfungen & Wartung" : areaNames[area]}`) }).click();
  }
  const dialog = () => page.locator(".record-modal[role=dialog]");
  const panel = () => page.locator(".record-links").last();
  const linkedTitle = (area, row) => area === "documents" && row.version_count > 1
    ? `${title(row)} · Version ${row.version}${row.is_latest ? "" : ` · Veraltet – aktuell: ${row.latest_version}`}` : title(row);
  const link = (area, row = data[area][0]) => panel().getByRole("button", { name: `${areaNames[area]}: ${area === "items" ? `${row.number || `#${row.id}`} – ` : ""}${linkedTitle(area, row)}${row.status ? ` · ${row.status}` : ""}`, exact: true });
  async function checkFormLayout(form, area) {
    for (const width of [1280, 390, 320]) {
      await page.setViewportSize({ width, height: 900 });
      const failures = await form.evaluate(element => {
        const dialog = element.getBoundingClientRect();
        const issues = [];
        if (dialog.left < -1 || dialog.right > innerWidth + 1) issues.push("Dialog außerhalb des Fensters");
        for (const field of element.querySelectorAll("input, select, textarea, button")) {
          const rect = field.getBoundingClientRect(), style = getComputedStyle(field);
          if (!rect.width || !rect.height || style.visibility === "hidden") continue;
          let ancestor = field.parentElement, horizontallyScrollable = false;
          while (ancestor && ancestor !== element) {
            const overflow = getComputedStyle(ancestor).overflowX;
            if (["auto", "scroll"].includes(overflow) && ancestor.scrollWidth > ancestor.clientWidth + 1) horizontallyScrollable = true;
            ancestor = ancestor.parentElement;
          }
          if (!horizontallyScrollable && (rect.left < dialog.left - 1 || rect.right > dialog.right + 1)) {
            issues.push(`${field.tagName} ${field.getAttribute("name") || field.textContent.trim().slice(0, 30)}`);
          }
          if (parseFloat(style.fontSize) > 24) issues.push(`Zu große Schrift: ${field.tagName}`);
        }
        return issues;
      });
      assert.deepEqual(failures, [], `${area}: Formular bei ${width}px`);
    }
    await page.setViewportSize({ width: 1280, height: 720 });
  }
  async function origin() {
    await go("items");
    await page.getByRole("button", { name: "Verknüpfter Vorgang Details ansehen", exact: true }).click();
    await link("offers").waitFor();
  }
  for (const area of Object.keys(data).filter(area => area !== "items")) {
    await origin();
    await link(area).click();
    await link("items").waitFor();
    assert.equal(await menu.locator(".nav-item.active").innerText(), "Vorgänge", `${area}: Ausgangsbereich bleibt aktiv`);
    assert.equal(await page.getByRole("dialog", { name: "Vorgang Details" }).count(), 0, "Ausgangsdialog ist vorübergehend verborgen");
    await page.locator(".record-modal:visible").last().getByRole("button", { name: "Zurück", exact: true }).last().click();
    await page.getByRole("dialog", { name: "Vorgang Details" }).waitFor();
    await link(area).click();
    await link("items").waitFor();
    await link("items").click();
    await link(area).waitFor();
    assert.equal(await menu.locator(".nav-item.active").innerText(), "Vorgänge");
    await page.locator(".record-modal:visible").last().getByRole("button", { name: "Zurück", exact: true }).last().click();
    await link("items").waitFor();
    await page.locator(".record-modal:visible").last().getByRole("button", { name: "Zurück", exact: true }).last().click();
    await page.getByRole("dialog", { name: "Vorgang Details" }).waitFor();
  }
  await origin();
  await page.getByRole("dialog", { name: "Vorgang Details" }).getByRole("button", { name: "Testfirma", exact: true }).click();
  await page.getByRole("dialog", { name: "Kontakt Details" }).waitFor();
  assert.equal(await menu.locator(".nav-item.active").innerText(), "Vorgänge");
  await page.getByRole("dialog", { name: "Kontakt Details" }).getByRole("button", { name: "Zurück", exact: true }).last().click();
  await page.getByRole("dialog", { name: "Vorgang Details" }).waitFor();
  await link("contractors").click();
  await page.getByRole("dialog", { name: "Kontakt Details" }).getByRole("button", { name: "Bearbeiten", exact: true }).click();
  await page.getByRole("dialog", { name: "Kontakt bearbeiten" }).getByRole("button", { name: "Abbrechen" }).click();
  await page.getByRole("dialog", { name: "Kontakt Details" }).waitFor();
  assert.equal(await menu.locator(".nav-item.active").innerText(), "Vorgänge");
  await page.getByRole("dialog", { name: "Kontakt Details" }).getByRole("button", { name: "Bearbeiten", exact: true }).click();
  const contactEditor = page.getByRole("dialog", { name: "Kontakt bearbeiten" });
  await contactEditor.getByLabel("Name / Firma", { exact: true }).fill("Neue Testfirma");
  rejectSave = true;
  await contactEditor.getByRole("button", { name: "Speichern", exact: true }).click();
  await page.getByText("Speichern fehlgeschlagen.").waitFor();
  assert.equal(await contactEditor.isVisible(), true);
  rejectSave = false;
  await contactEditor.getByRole("button", { name: "Speichern", exact: true }).click();
  await page.getByRole("dialog", { name: "Kontakt Details" }).getByRole("heading", { name: "Neue Testfirma" }).waitFor();
  await page.getByRole("dialog", { name: "Kontakt Details" }).getByRole("button", { name: "Zurück", exact: true }).last().click();
  await page.getByRole("dialog", { name: "Vorgang Details" }).getByRole("button", { name: "Neue Testfirma", exact: true }).waitFor();
  await go("projects");
  await page.getByLabel("Projekte suchen").fill("Verknüpftes");
  await page.locator(".project-details .record-links").getByRole("button", { name: "Verknüpfter Vorgang bearbeiten", exact: true }).click();
  await page.getByRole("dialog", { name: "Vorgang bearbeiten" }).getByRole("button", { name: "Speichern", exact: true }).click();
  await page.locator(".project-details").getByRole("heading", { name: "Verknüpftes Projekt" }).waitFor();
  assert.equal(await page.getByLabel("Projekte suchen").inputValue(), "Verknüpftes");
  assert.equal(await menu.locator(".nav-item.active").innerText(), "Projekte");
  await page.locator(".project-details .record-links").getByRole("button", { name: /^Vorgänge:/ }).click();
  await page.getByRole("dialog", { name: "Vorgang Details" }).waitFor();
  assert.equal(await menu.locator(".nav-item.active").innerText(), "Projekte");
  await page.getByRole("dialog", { name: "Vorgang Details" }).getByRole("button", { name: "Schließen", exact: true }).last().click();
  await page.locator(".project-details").getByRole("heading", { name: "Verknüpftes Projekt" }).waitFor();
  await menu.getByRole("button", { name: "Übersicht", exact: true }).click();
  const recent = page.locator(".recent-panel");
  if (!(await recent.evaluate(element => element.open))) await recent.locator("summary").click();
  await recent.getByRole("button", { name: /Verknüpfter Vorgang/ }).click();
  await page.getByRole("dialog", { name: "Vorgang Details" }).waitFor();
  assert.equal(await menu.locator(".nav-item.active").innerText(), "Übersicht");
  await page.getByRole("dialog", { name: "Vorgang Details" }).getByRole("button", { name: "Schließen", exact: true }).last().click();
  assert.equal(await menu.locator(".nav-item.active").innerText(), "Übersicht");
  await origin();
  const documentEye = panel().getByRole("button", {
    name: "Nachweis.pdf · Version 1 · Veraltet – aktuell: 2 ansehen", exact: true,
  });
  const previewPopup = page.waitForEvent("popup");
  await documentEye.click();
  const previewPage = await previewPopup;
  assert.deepEqual(previewedIds, [3], "The linked document eye must preview its pinned version.");
  assert.equal(await page.locator(".sidebar .nav-item.active").innerText(), "Vorgänge", "Previewing a linked document must keep the original area active.");
  await previewPage.close();
  for (const area of Object.keys(data).filter(area => area !== "items" && area !== "appointments")) {
    await origin();
    await panel().getByRole("button", { name: `${title(data[area][0])} bearbeiten`, exact: true }).click();
    const editForm = page.locator("form.record-modal");
    assert.equal(await menu.locator(".nav-item.active").innerText(), "Vorgänge", `${area}: Bearbeitung bleibt im Ausgangsbereich`);
    assert.equal(await editForm.getByLabel("V-1 – Verknüpfter Vorgang", { exact: true }).isChecked(), true);
    await checkFormLayout(editForm, area);
    await editForm.getByRole("button", { name: "Speichern", exact: true }).click();
    await editForm.waitFor({ state: "detached" });
    await page.getByRole("dialog", { name: "Vorgang Details" }).waitFor();
  }
  await origin();
  await panel().getByRole("button", { name: "Verknüpftes Angebot bearbeiten", exact: true }).click();
  const form = page.locator("form.record-modal");
  await form.getByLabel("Leistung", { exact: true }).fill("Angebot geändert");
  assert.equal(await form.getByLabel("V-1 – Verknüpfter Vorgang", { exact: true }).isChecked(), true,
    "Reverse links must load even when an opened row has no work_item_ids.");
  await form.getByLabel("Verknüpfbare Einträge suchen", { exact: true }).fill("V-1");
  assert.equal(await form.getByLabel("V-1 – Verknüpfter Vorgang", { exact: true }).isVisible(), true);
  await form.getByLabel("Verknüpfbare Einträge suchen", { exact: true }).fill("");
  await form.getByRole("button", { name: "Speichern", exact: true }).click();
  await form.waitFor({ state: "detached" });
  assert.deepEqual(saves.at(-1).body.link_changes, []);
  assert.equal("work_item_ids" in saves.at(-1).body, false);
  await link("offers").click();
  await link("items").waitFor();
  await panel().getByRole("button", { name: "Verknüpfung zu Verknüpfter Vorgang entfernen", exact: true }).click();
  await panel().getByRole("button", { name: /^Vorgänge:/ }).waitFor({ state: "detached" });
  assert.equal(data.offers.length, 1, "Unlink must preserve the entry.");
  await go("items");
  await page.getByRole("button", { name: "Verknüpfter Vorgang bearbeiten", exact: true }).click();
  await form.getByLabel("Angebot geändert", { exact: true }).check();
  await form.getByRole("button", { name: "Speichern", exact: true }).click();
  await form.waitFor({ state: "detached" });
  assert.deepEqual(saves.at(-1).body.link_changes, [{ area: "offers", id: 2, linked: true }]);
  await page.getByRole("button", { name: "Verknüpfter Vorgang bearbeiten", exact: true }).click();
  await form.getByRole("button", { name: "Auf aktuelle Version wechseln", exact: true }).click();
  await form.getByRole("button", { name: "Speichern", exact: true }).click();
  await form.waitFor({ state: "detached" });
  assert.deepEqual(saves.at(-1).body.link_changes, [
    { area: "documents", id: 3, linked: false }, { area: "documents", id: 13, linked: true },
  ]);
  assert.equal(edges.has(pair("items-1", "documents-3")), false);
  assert.equal(edges.has(pair("items-1", "documents-13")), true);
  await go("resolutions");
  await page.getByRole("cell", { name: "V-1", exact: true }).waitFor();
  await origin();
  await panel().getByRole("button", { name: "Verknüpftes Projekt bearbeiten", exact: true }).click();
  await page.getByRole("dialog", { name: "Projekt bearbeiten", exact: true }).waitFor();
  await form.getByLabel("V-1 – Verknüpfter Vorgang", { exact: true }).uncheck();
  await form.getByRole("button", { name: "Speichern", exact: true }).click();
  await form.waitFor({ state: "detached" });
  assert.deepEqual(saves.at(-1).body.link_changes, [{ area: "items", id: 1, linked: false }]);
  await page.getByRole("dialog", { name: "Vorgang Details" }).waitFor();
  assert.equal(await menu.locator(".nav-item.active").innerText(), "Vorgänge");
  await origin();
  await panel().getByRole("button", { name: "Verknüpfter Termin Zuordnung bearbeiten", exact: true }).click();
  await page.getByRole("dialog", { name: "Verknüpfungen bearbeiten", exact: true }).waitFor();
  await form.getByLabel("V-1 – Verknüpfter Vorgang", { exact: true }).uncheck();
  await form.getByRole("button", { name: "Speichern", exact: true }).click();
  await form.waitFor({ state: "detached" });
  assert.equal(edges.has(pair("items-1", "appointments-11")), false);
  await origin();
  delayOffers = true;
  await link("offers").click();
  await page.getByRole("dialog", { name: "Vorgang Details" }).getByRole("button", { name: "Schließen", exact: true }).last().click();
  await page.waitForTimeout(800);
  assert.equal(await dialog().count(), 0, "A late response must not reopen a closed detail.");
  delayOffers = false;
  await origin();
  delayOffers = true;
  await link("offers").click();
  await go("resolutions");
  await page.getByRole("heading", { name: "Beschlussverwaltung", exact: true }).waitFor();
  await page.waitForTimeout(800);
  assert.equal(await dialog().count(), 0, "A late linked-record response must not open in another area.");
  delayOffers = false;
  await origin();
  await link("events").click();
  await page.getByRole("dialog", { name: "Ereignisnotiz Details" }).getByRole("button", { name: "Löschen", exact: true }).click();
  rejectDelete = true;
  await page.getByRole("dialog", { name: "Löschen bestätigen" }).getByRole("button", { name: "Aus Bestand löschen" }).click();
  await page.getByRole("dialog", { name: "Löschen bestätigen" }).getByText("Der Eintrag ist noch verknüpft.").waitFor();
  assert.equal(data.events.length, 1, "Ein fehlgeschlagenes Löschen erhält den Eintrag.");
  rejectDelete = false;
  await page.getByRole("dialog", { name: "Löschen bestätigen" }).getByRole("button", { name: "Aus Bestand löschen" }).click();
  await page.getByRole("dialog", { name: "Vorgang Details" }).waitFor();
  assert.equal(await menu.locator(".nav-item.active").innerText(), "Vorgänge");
  assert.equal(data.events.length, 0);
  await origin();
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await panel().locator(".record-link-row").evaluateAll(rows => rows.every(row => {
    const bounds = row.getBoundingClientRect();
    return bounds.left >= 0 && bounds.right <= innerWidth + 1;
  })), true);
  assert.deepEqual(errors, []);
  await page.close();
  console.log("All linked areas/backlinks, version labels, pinned-document preview, direct editing, unlink preservation and navigation races passed.");
}

(async () => {
  const server = spawn(process.execPath, [path.resolve(__dirname, "..", "frontend", "node_modules", "vite", "bin", "vite.js"),
    "--host", "127.0.0.1", "--port", "5197", "--strictPort"], { cwd: path.resolve(__dirname, "..", "frontend"), stdio: "pipe" });
  let output = "", browser;
  server.stdout.on("data", chunk => { output += chunk; });
  server.stderr.on("data", chunk => { output += chunk; });
  try {
    const deadline = Date.now() + 30000;
    while (!output.replace(/\x1b\[[0-9;]*m/g, "").includes("http://127.0.0.1:5197")) {
      if (server.exitCode !== null || Date.now() > deadline) throw new Error(`Vite failed: ${output}`);
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    assert.equal((await fetch("http://127.0.0.1:5197")).status, 200);
    browser = await chromium.launch({ headless: true });
    await check(browser, "http://127.0.0.1:5197");
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
