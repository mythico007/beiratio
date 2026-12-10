import { readFileSync } from "node:fs";
import Docxtemplater from "docxtemplater";
import PizZip from "pizzip";

const input = JSON.parse(readFileSync(0, "utf8"));
const template = Buffer.from(input.template, "base64");
if (!template.length || template.length > 10 * 1024 * 1024) {
  throw new Error("Invalid DOCX template size");
}

const document = new Docxtemplater(new PizZip(template), {
  paragraphLoop: true,
  linebreaks: true,
});
document.render(input.data);
process.stdout.write(document.getZip().generate({
  type: "nodebuffer",
  compression: "DEFLATE",
}));
