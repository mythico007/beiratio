// Wärmt den Vite-Entwicklungsserver auf (Abhängigkeits-Optimierung, erste Transformationen), damit die
// nachfolgenden Browsertests nicht durch ein automatisches Neuladen beim ersten Aufruf gestört werden.
// Aufruf: node scripts\warm_vite.cjs [URL]
const { chromium } = require("../doc/berichtsvorlage_webapp/node_modules/playwright");

(async () => {
  const baseUrl = process.argv.find(value => /^https?:\/\//.test(value)) || "http://127.0.0.1:5173";
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    await page.route("**/api/**", route => route.fulfill({ status: 401, json: { detail: "Warm-up" } }));
    for (let round = 0; round < 2; round += 1) {
      await page.goto(baseUrl, { waitUntil: "networkidle", timeout: 120000 });
    }
    console.log("Vite warm-up finished.");
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
