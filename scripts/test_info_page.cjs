// Run: node scripts\test_info_page.cjs [screenshot-directory]
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({ offline: true });
    const page = await context.newPage();
    const errors = [], externalRequests = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("request", request => {
      if (/^https?:/i.test(request.url())) externalRequests.push(request.url());
    });
    await page.goto(pathToFileURL(path.resolve(__dirname, "..", "doc", "Beiratio.html")).href);
    assert.equal(await page.title(), "Beiratio · Gemeinschaft im Überblick");
    assert.equal(await page.locator("main article").count(), 9);
    assert.deepEqual(await page.evaluate(() => [
      ...Array.from(document.querySelectorAll("[aria-labelledby]")).flatMap(node =>
        node.getAttribute("aria-labelledby").split(/\s+/)),
      ...Array.from(document.querySelectorAll("a[href^='#'], use[href^='#']")).map(node =>
        node.getAttribute("href").slice(1)),
    ].filter(id => !document.getElementById(id))), []);
    for (const width of [1280, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 900 });
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true,
        `No horizontal overflow at ${width}px.`);
      assert.equal(await page.getByRole("heading", { name: "Ein klarer Blick auf Ihre WEG." }).isVisible(), true);
      if (process.argv[2] && [1280, 390].includes(width)) {
        fs.mkdirSync(process.argv[2], { recursive: true });
        await page.screenshot({ path: path.join(process.argv[2], `beiratio-info-${width}.png`), fullPage: true });
      }
    }
    await page.getByRole("link", { name: "Beiratio entdecken" }).click();
    assert.equal(new URL(page.url()).hash, "#funktionen");
    await page.evaluate(() => { window.print = () => { window.printCalled = true; }; });
    await page.getByRole("button", { name: "Übersicht drucken" }).click();
    assert.equal(await page.evaluate(() => window.printCalled), true);
    await page.emulateMedia({ media: "print" });
    assert.equal(await page.getByRole("button", { name: "Übersicht drucken" }).isVisible(), false);
    assert.equal(await page.getByRole("navigation").isVisible(), false);
    assert.deepEqual(externalRequests, []);
    assert.deepEqual(errors, []);
    console.log("Standalone info page: offline, mobile/tablet/desktop, SVG/anchor references and print controls passed.");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
