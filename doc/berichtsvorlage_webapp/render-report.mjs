import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import Handlebars from 'handlebars';
import { chromium } from 'playwright';

const root = path.dirname(fileURLToPath(import.meta.url));
Handlebars.registerHelper('formatDate', value => {
  if (!value) return '';
  return new Intl.DateTimeFormat('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${value}T00:00:00Z`));
});

export async function renderReport(data, template = 'annual') {
  if (!['annual', 'overview'].includes(template)) throw new Error('Unknown report template');
  const overview = template === 'overview';
  const [templateSource, css, logo] = await Promise.all([
    fs.readFile(path.join(root, overview ? 'uebersicht-template.hbs' : 'bericht-template.hbs'), 'utf8'),
    fs.readFile(path.join(root, overview ? 'uebersicht.css' : 'bericht.css'), 'utf8'),
    fs.readFile(path.resolve(root, '..', '..', 'logo_transparent.png')),
  ]);
  const html = Handlebars.compile(templateSource)(data).replace(
    '<link rel="stylesheet" href="bericht.css">',
    `<style>${css}\n@media print { .report-footer { display: none; } }</style>`,
  );
  const browser = await chromium.launch({ headless: true });
  const deadline = setTimeout(() => { void browser.close(); }, 90000);
  deadline.unref();
  try {
    const page = await browser.newPage({ javaScriptEnabled: false });
    await page.route('**/*', route => {
      if (route.request().url().startsWith('data:')) return route.continue();
      return route.abort();
    });
    await page.setContent(html, { waitUntil: 'load' });
    await page.evaluate(() => document.fonts.ready);
    const footer = Handlebars.escapeExpression(`${data.report.objectCode} · ${data.report.propertyName}`);
    return await page.pdf({
      format: 'A4', printBackground: true, preferCSSPageSize: true,
      displayHeaderFooter: true,
      headerTemplate: `<div style="width:100%;margin:0 18mm"><img src="data:image/png;base64,${logo.toString('base64')}" alt="Beiratio" style="width:27mm;height:18mm;object-fit:contain"></div>`,
      footerTemplate: `<div style="width:100%;margin:0 18mm;font:8pt Arial;color:#5c6875;display:flex;justify-content:space-between"><span>${footer}</span><span>Seite <span class="pageNumber"></span></span></div>`,
    });
  } finally {
    clearTimeout(deadline);
    await browser.close();
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    const dataFile = process.argv[2] || path.join(root, 'bericht-daten.beispiel.json');
    const outputFile = process.argv[3] || path.join(root, 'bericht.pdf');
    let dataText;
    if (dataFile === '-') {
      const chunks = [];
      for await (const chunk of process.stdin) chunks.push(chunk);
      dataText = Buffer.concat(chunks).toString('utf8');
    } else {
      dataText = await fs.readFile(dataFile, 'utf8');
    }
    const pdf = await renderReport(JSON.parse(dataText), process.argv[4] || 'annual');
    if (outputFile === '-') {
      process.stdout.write(pdf);
    } else {
      await fs.writeFile(outputFile, pdf);
      console.log(outputFile);
    }
  } catch (error) {
    console.error(error);
    process.exitCode = 1;
  }
}
