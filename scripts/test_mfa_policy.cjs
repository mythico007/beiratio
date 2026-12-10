// Run: node scripts\test_mfa_policy.cjs
const assert = require("node:assert/strict");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

async function check(browser, url) {
  const page = await browser.newPage();
  const errors = [], saved = [];
  page.on("pageerror", error => errors.push(error.message));
  let policy = { required_for_all: false, user_ids: [3], group_ids: [20], allow_local_network: false,
    local_networks: [], trusted_proxies: [] };
  await page.route("**/src/main.tsx", route => route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route("**/api/**", async route => {
    const request = route.request(), endpoint = new URL(request.url()).pathname;
    let result;
    if (endpoint === "/api/users") result = [
      { id: 1, name: "Admin", email: "admin@example.test", role: "admin", active: true, community_ids: [1] },
      { id: 2, name: "Beirat", email: "beirat@example.test", role: "board", active: true, community_ids: [1] },
      { id: 3, name: "Andere WEG", email: "andere@example.test", role: "owner", active: true, community_ids: [2] },
      { id: 4, name: "Inaktiv", email: "inaktiv@example.test", role: "viewer", active: false, community_ids: [2] },
    ];
    else if (endpoint === "/api/groups") result = [{ id: 10, name: "Beirat", user_ids: [2] }];
    else if (endpoint === "/api/settings/mfa-groups") result = [
      { id: 10, name: "Beirat", community_name: "WEG Eins" },
      { id: 20, name: "Beirat", community_name: "WEG Zwei" },
    ];
    else if (endpoint === "/api/settings/password-policy") result = {
      min_length: 12, uppercase: false, lowercase: false, digit: false, special: false,
    };
    else if (endpoint === "/api/settings/messaging") result = {};
    else if (endpoint === "/api/settings/login-events") result = [
      { id: 1, email: "beirat@example.test", address: "172.18.0.2", outcome: "success_local", timestamp: "2026-11-08T12:00:00Z" },
    ];
    else if (endpoint === "/api/settings/mfa-policy") {
      if (request.method() === "PUT") {
        const body = request.postDataJSON();
        saved.push(body);
        if (body.local_networks.includes("ungueltig")) {
          await route.fulfill({ status: 422, json: { detail: "Ungültiges CIDR-Netz" } });
          return;
        }
        policy = body;
      }
      result = policy;
    } else if (endpoint === "/api/auth/security") result = {
      enabled: false, required: true, local_exempt: true, recovery_codes_remaining: 0,
    };
    else if (endpoint.startsWith("/api/profile/column-order/")) result = { order: [] };
    else throw new Error(`Unexpected API: ${request.method()} ${endpoint}`);
    await route.fulfill({ json: result });
  });
  await page.goto(url);
  await page.evaluate(async () => {
    const { default: React } = await import("/node_modules/.vite/deps/react.js");
    const { default: ReactDOM } = await import("/node_modules/.vite/deps/react-dom_client.js");
    const { SecurityAdmin } = await import("/src/SecurityAdmin.tsx");
    const { AccountMfa } = await import("/src/AccountControls.tsx");
    await import("/src/styles.css");
    localStorage.setItem("weg-board-token", "test-token");
    sessionStorage.setItem("weg-board-community", "1");
    const element = document.createElement("main");
    document.body.replaceChildren(element);
    ReactDOM.createRoot(element).render(React.createElement(React.Fragment, null,
      React.createElement(SecurityAdmin, { section: "account-security" }),
      React.createElement(AccountMfa, { onAuthenticated: () => {} })));
  });
  const all = page.getByLabel("OTP für alle Benutzer verpflichtend", { exact: true });
  const other = page.getByLabel("Andere WEG (andere@example.test)", { exact: true });
  const board = page.getByLabel("Beirat (beirat@example.test)", { exact: true });
  const group = page.getByLabel("Beirat (WEG Zwei)", { exact: true });
  const local = page.getByLabel("Ohne OTP aus den konfigurierten lokalen Netzen anmelden (nicht für Administratoren)", { exact: true });
  const networks = page.getByLabel("Lokale Client-Netze (CIDR, ein Netz pro Zeile)", { exact: true });
  const proxies = page.getByLabel("Vertrauenswürdige Reverse-Proxys (CIDR, ein Netz pro Zeile)", { exact: true });
  const save = page.getByRole("button", { name: "OTP-Richtlinie speichern", exact: true });
  await all.waitFor();
  assert.equal(await all.isChecked(), false);
  assert.equal(await local.isChecked(), false);
  assert.equal(await other.isChecked(), true);
  assert.equal(await group.isChecked(), true);
  await page.getByLabel("Inaktiv (inaktiv@example.test) – deaktiviert", { exact: true }).waitFor();
  await page.getByText(/Für dieses Konto verpflichtend.*Aktuell gilt die lokale OTP-Ausnahme/).waitFor();
  await page.getByRole("cell", { name: "Erfolgreich mit lokaler OTP-Ausnahme", exact: true }).waitFor();
  await board.check();
  await all.check();
  await local.check();
  await save.click();
  assert.equal(saved.length, 0, "A local exception without networks must fail browser validation.");
  await networks.fill("192.168.50.0/24\nfd00:1234::/64");
  await proxies.fill("172.18.0.2/32; 172.18.0.3/32");
  await save.click();
  await page.getByRole("status").getByText("OTP-Richtlinie gespeichert.", { exact: true }).waitFor();
  assert.equal(saved[0].required_for_all, true);
  assert.deepEqual([...saved[0].user_ids].sort(), [2, 3]);
  assert.deepEqual(saved[0].group_ids, [20]);
  assert.deepEqual(saved[0].local_networks, ["192.168.50.0/24", "fd00:1234::/64"]);
  assert.deepEqual(saved[0].trusted_proxies, ["172.18.0.2/32", "172.18.0.3/32"]);
  assert.equal(await other.isChecked(), true);
  await networks.fill("ungueltig");
  await save.click();
  await page.getByRole("alert").getByText("Ungültiges CIDR-Netz", { exact: false }).waitFor();
  assert.equal(await networks.inputValue(), "ungueltig");
  await networks.fill("192.168.50.0/24");
  await all.uncheck();
  await local.uncheck();
  await save.click();
  await page.getByRole("status").getByText("OTP-Richtlinie gespeichert.", { exact: true }).waitFor();
  assert.equal(saved.at(-1).required_for_all, false);
  assert.equal(saved.at(-1).allow_local_network, false);
  assert.deepEqual([...saved.at(-1).user_ids].sort(), [2, 3]);
  assert.deepEqual(saved.at(-1).group_ids, [20]);
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await networks.evaluate(node => node.getBoundingClientRect().right <= innerWidth), true);
  assert.deepEqual(errors, []);
  await page.close();
  console.log("OTP policy: global users/groups, selection persistence, networks, validation, account status and mobile UI passed.");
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
    await check(browser, "http://127.0.0.1:5198");
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
