// PDF.js(getTextContent + viewport.transform)로 텍스트 항목의 시작점/끝점을 화면 좌표(scale=1, pt)로 출력한다.
// 사용법: node dump.mjs <pdf 경로>  → JSON(stdout)
import fs from "node:fs";
import * as pdfjs from "pdfjs-dist/legacy/build/pdf.mjs";

const data = new Uint8Array(fs.readFileSync(process.argv[2]));
const doc = await pdfjs.getDocument({ data, verbosity: 0, useSystemFonts: true }).promise;
const pages = [];
for (let n = 1; n <= doc.numPages; n++) {
  const page = await doc.getPage(n);
  const viewport = page.getViewport({ scale: 1 });
  const [va, vb, vc, vd, ve, vf] = viewport.transform;
  const apply = (x, y) => [va * x + vc * y + ve, vb * x + vd * y + vf];
  const content = await page.getTextContent();
  const items = [];
  for (const it of content.items) {
    if (!it.str || !it.str.trim()) continue;
    const [a, b, , , e, f] = it.transform;
    const norm = Math.hypot(a, b) || 1;
    const start = apply(e, f);
    const end = apply(e + (it.width * a) / norm, f + (it.width * b) / norm);
    items.push({ str: it.str, start, end });
  }
  pages.push({ page: n, width: viewport.width, height: viewport.height, items });
}
console.log(JSON.stringify(pages));
