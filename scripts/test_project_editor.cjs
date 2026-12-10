// Run with the frontend Vite server running: node scripts\test_project_editor.cjs [URL]
const assert = require("node:assert/strict");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

async function checkEditor(browser, url, withoutRandomUUID) {
  const page = await browser.newPage();
  const errors = [];
  let saved;
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**/src/main.tsx", (route) => route.fulfill({ contentType: "application/javascript", body: "" }));
  await page.route(/\/api\/projects(?:\/\d+)?$/, (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: [] });
    saved = { ...route.request().postDataJSON(), id: 1 };
    return route.fulfill({ json: saved });
  });
  await page.route("**/api/record-links/**", (route) => route.fulfill({ json: [] }));
  try {
    await page.goto(url);
    await page.evaluate(async (disableRandomUUID) => {
      const { default: React } = await import("/node_modules/.vite/deps/react.js");
      const { default: ReactDOM } = await import("/node_modules/.vite/deps/react-dom_client.js");
      const { ProjectsPage } = await import("/src/ProjectsPage.tsx");
      if (disableRandomUUID) Object.defineProperty(crypto, "randomUUID", { value: undefined, configurable: true });
      const root = document.createElement("div");
      document.body.replaceChildren(root);
      ReactDOM.createRoot(root).render(React.createElement(ProjectsPage, {
        rights: { view: true, create: true, edit: true, delete: true },
        users: [], contractors: [], onChanged: () => {},
      }));
    }, withoutRandomUUID);
    await page.getByRole("button", { name: /Projekt hinzuf/ }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Projekttitel", { exact: true }).fill("Regression project");
    await dialog.getByRole("button", { name: /Meilenstein hinzuf/ }).click();
    await dialog.getByRole("button", { name: /Meilenstein hinzuf/ }).click();
    await dialog.getByRole("button", { name: /Aufgabe hinzuf/ }).click();
    const entries = dialog.locator(".project-entry");
    assert.equal(await entries.count(), 3);
    for (let index = 0; index < 3; index++) {
      await entries.nth(index).getByLabel("Titel", { exact: true }).fill(`Entry ${index}`);
    }
    await dialog.getByRole("button", { name: "Speichern", exact: true }).click();
    await dialog.waitFor({ state: "detached" });
    assert.equal(saved.milestones.length, 2);
    assert.equal(saved.tasks.length, 1);
    const ids = [...saved.milestones, ...saved.tasks].map((entry) => entry.id);
    assert.equal(new Set(ids).size, 3);
    for (const id of ids) assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    await page.getByRole("button", { name: "Bearbeiten", exact: true }).click();
    assert.equal(await dialog.locator(".project-entry").count(), 3);
    await dialog.getByRole("button", { name: /Meilenstein hinzuf/ }).click();
    await dialog.locator(".project-entry").nth(2).getByLabel("Titel", { exact: true }).fill("Added after reopening");
    await dialog.getByRole("button", { name: "Speichern", exact: true }).click();
    await dialog.waitFor({ state: "detached" });
    assert.equal(saved.milestones.length, 3);
    assert.equal(saved.tasks.length, 1);
    assert.deepEqual(errors, []);
    console.log(`Project editor passed (${withoutRandomUUID ? "without" : "with"} crypto.randomUUID).`);
  } finally {
    await page.close();
  }
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    for (const withoutRandomUUID of [false, true]) {
      await checkEditor(browser, process.argv[2] || "http://127.0.0.1:5173", withoutRandomUUID);
    }
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
