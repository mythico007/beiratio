// Run: node scripts\test_link_paging.cjs  (starts its own Vite server)
const assert = require("node:assert/strict");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

const make = (count, build) => Array.from({ length: count }, (_, index) => build(index + 1));
const base = { work_item_ids: [], document_ids: [], contractor_id: null, contractor_contact_id: null };
const data = {
  items: make(3, i => ({ id: i, title: `Vorgang ${i}`, number: `V-${i}`, category: "Test", status: "Offen", priority: "Mittel", assignee: "",
    due_date: "", creation_date: "2026-11-08", description: "", document_ids: [], contractor_id: null, contractor_contact_id: null })),
  offers: make(130, i => ({ ...base, id: 100 + i, subject: `Angebot ${i}`, supplier: "Firma", amount: 1, status: "Prüfung", offer_date: "", binding_until: "", details: "" })),
  projects: make(5, i => ({ ...base, id: 300 + i, title: `Projekt ${i}`, status: "Geplant", description: "", assignee: "", implementing_contractor_id: null,
    implementing_contact_id: null, start_date: null, end_date: null, tasks: [], milestones: [] })),
};
const title = row => row.title ?? row.subject;
const edges = new Set(["offers-100|items-1".split("|").sort().join("|")]);
const pair = (a, b) => [a, b].sort().join("|");
edges.clear(); edges.add(pair("items-1", "offers-103"));

(async () => {
  const server = spawn(process.execPath, [path.resolve(__dirname, "..", "frontend", "node_modules", "vite", "bin", "vite.js"),
    "--host", "127.0.0.1", "--port", "5196", "--strictPort"], { cwd: path.resolve(__dirname, "..", "frontend"), stdio: "pipe" });
  let output = "", browser;
  server.stdout.on("data", chunk => { output += chunk; });
  server.stderr.on("data", chunk => { output += chunk; });
  try {
    const deadline = Date.now() + 30000;
    while (!output.replace(/\x1b\[[0-9;]*m/g, "").includes("5196")) {
      if (Date.now() > deadline) throw new Error(`Vite failed: ${output}`);
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage();
    const errors = [], requests = [];
    page.on("pageerror", error => errors.push(error.message));
    const community = { id: 1, name: "Test-WEG", short_name: "", active: true };
    const rights = { view: true, create: true, edit: true, delete: true };
    const permissions = Object.fromEntries(["admin", "board", "owner", "viewer"].map(role => [role, Object.fromEntries(
      [...Object.keys(data), "documents", "reports", "units", "meetings", "meters", "contractors", "warranties", "events", "agenda", "appointments", "inspections"].map(area => [area, rights]))]));
    await page.route("**/src/main.tsx", route => route.fulfill({ contentType: "application/javascript", body: "" }));
    await page.route("**/api/**", async route => {
      const endpoint = new URL(route.request().url()), parts = endpoint.pathname.split("/").filter(Boolean);
      let json = [];
      const headers = {};
      if (parts[1] === "record-links") {
        requests.push(endpoint.search);
        const query = (endpoint.searchParams.get("q") || "").toLowerCase(), filterArea = endpoint.searchParams.get("area_filter");
        const limit = Number(endpoint.searchParams.get("limit") || 1e9), offset = Number(endpoint.searchParams.get("offset") || 0);
        const all = Object.entries(data).filter(([a]) => a !== "items").flatMap(([a, rows]) => rows.map(row => ({
          area: a, id: row.id, title: title(row), status: row.status ?? "", linked: edges.has(pair("items-1", `${a}-${row.id}`)),
          can_change: true, can_edit: true, number: null })));
        const unlinked = all.filter(entry => !entry.linked && (!filterArea || entry.area === filterArea) && entry.title.toLowerCase().includes(query));
        json = [...all.filter(entry => entry.linked), ...unlinked.slice(offset, offset + limit)];
        headers["X-Total-Count"] = String(unlinked.length);
        headers["X-Link-Areas"] = "offers,projects";
      } else if (endpoint.pathname === "/api/auth/me") json = { id: 1, name: "Admin", email: "a@example.test", role: "admin", active: true, community_ids: [1] };
      else if (endpoint.pathname === "/api/communities") json = [community];
      else if (endpoint.pathname === "/api/settings") json = { community, permissions, categories: ["Test"], item_categories: ["Test"], item_statuses: ["Offen"], meeting_statuses: ["Geplant"], item_status_colors: {}, meeting_status_colors: {}, item_filters: [], community_selector_display: "name", navigation_order: ["dashboard", ...Object.keys(permissions.admin)], trades: ["Test"], onedrive_enabled: false };
      else if (endpoint.pathname === "/api/branding") json = { logo_url: null };
      else if (endpoint.pathname.startsWith("/api/profile/column-order/")) json = { order: [] };
      else if (/^\/api\/items\/\d+\/mail-imports$/.test(endpoint.pathname)) json = [];
      else if (endpoint.pathname === "/api/dashboard") json = { counts: {}, important_contractors: [], recent_items: [] };
      else if (endpoint.pathname === "/api/dashboard/layout") json = { stat_order: [], panel_order: [], hidden: [], initially_open: [], contact_order: [], appointments: { days: 30, limit: 5, calendar_ids: null }, tile_order: [], tile_sizes: {} };
      else if (endpoint.pathname === "/api/waste-calendar") json = { configured: false, events: [] };
      else if (data[parts[1]]) json = data[parts[1]];
      await route.fulfill({ json, headers });
    });
    await page.goto("http://127.0.0.1:5196");
    await page.evaluate(async () => {
      const { default: React } = await import("/node_modules/.vite/deps/react.js");
      const { default: ReactDOM } = await import("/node_modules/.vite/deps/react-dom_client.js");
      const { default: App } = await import("/src/App.tsx");
      await import("/src/styles.css");
      localStorage.setItem("weg-board-token", "t"); sessionStorage.setItem("weg-board-community", "1");
      const element = document.createElement("div"); document.body.replaceChildren(element);
      ReactDOM.createRoot(element).render(React.createElement(App));
    });
    await page.locator(".sidebar").getByRole("button", { name: /^Vorgänge/ }).click();
    await page.getByRole("button", { name: "Vorgang 1 bearbeiten", exact: true }).click();
    const form = page.locator("form.record-modal");
    const results = form.locator(".record-links-results .checkbox-label");
    await results.first().waitFor();
    assert.equal(await results.count(), 51, "Linked entry plus the first page of 50 candidates.");
    const first = requests.find(request => request.includes("limit=50"));
    assert.match(first, /offset=0/);
    assert.match(first, /skip_areas=documents/);
    await form.getByText(/1 zugeordnet · 51 von 135 Einträgen angezeigt/).waitFor();

    await form.getByRole("button", { name: "Weitere anzeigen", exact: true }).click();
    await page.waitForFunction(() => document.querySelectorAll(".record-links-results .checkbox-label").length === 101);
    assert.match(requests.at(-1), /offset=50/);
    await form.getByRole("button", { name: "Weitere anzeigen", exact: true }).click();
    await page.waitForFunction(() => document.querySelectorAll(".record-links-results .checkbox-label").length === 135);
    assert.equal(await form.getByRole("button", { name: "Weitere anzeigen", exact: true }).count(), 0);

    await form.getByLabel("Verknüpfbare Einträge suchen", { exact: true }).fill("Angebot 7");
    await page.waitForFunction(() => document.querySelectorAll(".record-links-results .checkbox-label").length === 11);
    while (!/q=Angebot\+7/.test(requests.at(-1) ?? "")) await page.waitForTimeout(50);

    // A selection must survive a new search and stay visible as a chip.
    await form.getByLabel("Angebot 70", { exact: true }).check();
    await form.getByLabel("Verknüpfbare Einträge suchen", { exact: true }).fill("Projekt");
    await page.waitForFunction(() => document.querySelectorAll(".record-links-results .checkbox-label").length === 5);
    assert.equal(await form.locator(".record-links-chip").filter({ hasText: "Angebot 70" }).count(), 1);
    await form.getByLabel("Verknüpfbare Einträge suchen", { exact: true }).fill("");
    await form.locator(".record-links-filters select").selectOption("projects");
    await page.waitForFunction(() => document.querySelectorAll(".record-links-results .checkbox-label").length === 5);
    while (!/area_filter=projects/.test(requests.at(-1) ?? "")) await page.waitForTimeout(50);
    await form.getByRole("button", { name: "Speichern", exact: true }).click();
    await form.waitFor({ state: "detached" });
    assert.deepEqual(errors, []);
    console.log("Server-side search, paging, chips across searches and area filter passed.");
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
