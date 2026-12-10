// Run: node scripts\test_onedrive_device.cjs
const assert = require("node:assert/strict");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

(async () => {
  const server = spawn(process.execPath, [path.resolve(__dirname, "..", "frontend", "node_modules", "vite", "bin", "vite.js"),
    "--host", "127.0.0.1", "--port", "5197", "--strictPort"], { cwd: path.resolve(__dirname, "..", "frontend"), stdio: "pipe" });
  let output = "", browser;
  server.stdout.on("data", data => { output += data; });
  server.stderr.on("data", data => { output += data; });
  try {
    const deadline = Date.now() + 30000;
    while (!output.replace(/\x1b\[[0-9;]*m/g, "").includes("http://127.0.0.1:5197")) {
      if (server.exitCode !== null || Date.now() > deadline) throw new Error(`Vite failed: ${output}`);
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage();
    const errors = [], polls = [];
    let connected = false, cancelled = false;
    page.on("pageerror", error => errors.push(error.message));
    await page.route("**/src/main.tsx", route => route.fulfill({ contentType: "application/javascript", body: "" }));
    await page.route("**/api/**", async route => {
      const request = route.request(), endpoint = new URL(request.url()).pathname;
      let result;
      if (endpoint === "/api/units") result = [];
      else if (endpoint === "/api/settings/onedrive") result = {
        enabled: true, tenant_id: "", client_id: "family-client", auth_mode: "personal",
        connected, secret_configured: false, read_only: true, cache_days: 30,
        cache: { cached_files: 0, cached_bytes: 0, expired_files: 0, cache_days: 30 },
      };
      else if (endpoint === "/api/settings/onedrive/device/start") result = {
        flow_id: "flow", user_code: "ABCD1234", interval: 1, expires_in: 600,
      };
      else if (endpoint === "/api/settings/onedrive/device/poll") {
        polls.push(request.postDataJSON());
        connected = polls.length >= 2;
        result = connected ? { status: "connected" } : { status: "pending", interval: 1 };
      } else if (endpoint === "/api/settings/onedrive/device/cancel") {
        assert.deepEqual(request.postDataJSON(), { flow_id: "flow" });
        cancelled = true;
        result = { status: "cancelled" };
      } else throw new Error(`Unexpected API: ${request.method()} ${endpoint}`);
      await route.fulfill({ json: result });
    });
    await page.goto("http://127.0.0.1:5197");
    await page.evaluate(async () => {
      const { default: React } = await import("/node_modules/.vite/deps/react.js");
      const { default: ReactDOM } = await import("/node_modules/.vite/deps/react-dom_client.js");
      const { SettingsPage } = await import("/src/SettingsPage.tsx");
      const node = document.createElement("main");
      document.body.replaceChildren(node);
      ReactDOM.createRoot(node).render(React.createElement(SettingsPage, {
        settings: { categories: [], item_categories: [], item_statuses: [], item_status_colors: {}, item_filters: [], meeting_statuses: [], meeting_status_colors: {}, community_selector_display: "name", trades: [],
          permissions: { admin: { units: { view: true, edit: true }, contractors: { view: true } } }, community: { id: 1 } },
        communities: [], userRole: "admin", admin: true, personalOnly: false, brandingLogoUrl: null,
        onBrandingChanged: () => {}, onSaved: () => {}, onCommunityCreated: () => {}, onRestored: () => {},
      }));
    });
    try {
      await page.getByText("OneDrive & Dokumentcache", { exact: true }).first().click({ timeout: 5000 });
    } catch (error) {
      throw new Error(`${error.message}\nPage errors: ${errors.join("; ")}\nPage: ${await page.locator("body").innerText()}`);
    }
    await page.getByRole("button", { name: "Mit Gerätecode verbinden" }).click();
    await page.getByText("ABCD1234", { exact: true }).waitFor();
    assert.equal(await page.getByRole("link", { name: "microsoft.com/devicelogin" }).getAttribute("href"), "https://microsoft.com/devicelogin");
    await page.getByText("OneDrive-Konto verbunden.", { exact: true }).waitFor({ timeout: 10000 });
    assert.deepEqual(polls, [{ flow_id: "flow" }, { flow_id: "flow" }]);
    await page.getByRole("button", { name: "Mit Gerätecode verbinden" }).click();
    await page.getByRole("button", { name: "Geräteanmeldung abbrechen" }).click();
    await page.getByText("Geräteanmeldung abgebrochen.", { exact: true }).waitFor();
    assert.equal(cancelled, true);
    assert.deepEqual(errors, []);
    console.log("OneDrive device login: code, pending, success and cancellation passed.");
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
