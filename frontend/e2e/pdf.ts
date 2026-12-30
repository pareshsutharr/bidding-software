import type { Page } from "@playwright/test";

/** A small, valid one-page PDF. */
export const pdf = (...lines: string[]) => build(`BT /F1 12 Tf 40 720 Td ${lines.map((l) => `(${l}) Tj 0 -20 Td`).join(" ")} ET`);

/** One page in the layout of GeM's own bid PDFs: lines of text, and rows whose cells each have a border. */
export function gemPdf(parts: (string | string[])[]): Buffer {
  const text = (x: number, y: number, words: string) => `BT /F1 7 Tf ${x} ${y} Td (${words.replace(/[()\\]/g, "\\$&")}) Tj ET`;
  let top = 770;
  const drawn = parts.flatMap((part) => {
    const y = (top -= 20);
    if (typeof part === "string") return [text(44, y + 6, part)];
    const wide = 520 / part.length;
    return part.flatMap((words, n) => {
      const x = 40 + n * wide;
      const border = [[x, y, wide, 0.75], [x, y + 19.25, wide, 0.75], [x, y, 0.75, 20], [x + wide - 0.75, y, 0.75, 20]];
      return [...border.map((box) => `${box.join(" ")} re f`), text(x + 4, y + 6, words)];
    });
  });
  return build(drawn.join("\n"));
}

/** A scan: the PDF holds only a picture of the page, so its words can be read by OCR and in no other way. */
export async function scan(page: Page, rows: string[][]): Promise<Buffer> {
  const [width, height] = [1240, 1754]; // A4 at 150 dots per inch
  const paper = await page.context().newPage();
  await paper.setViewportSize({ width, height });
  const table = rows.map((cells) => `<tr>${cells.map((c) => `<td style="padding:14px 60px 14px 0">${c}</td>`).join("")}</tr>`).join("");
  await paper.setContent(`<body style="margin:110px;background:#fff;color:#111;font:27px Arial"><table>${table}</table></body>`);
  const picture = (await paper.screenshot({ type: "jpeg", quality: 90 })).toString("latin1");
  await paper.close();
  return build("612 0 0 792 0 0 cm /Im1 Do", `<< /Type /XObject /Subtype /Image /Width ${width} /Height ${height} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${picture.length} >>\nstream\n${picture}\nendstream`);
}

function build(stream: string, image?: string): Buffer {
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << ${image ? "/XObject << /Im1 5 0 R >>" : "/Font << /F1 5 0 R >>"} >> >>`,
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
    image ?? "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let body = "%PDF-1.4\n";
  const offsets = objects.map((o, i) => {
    const at = body.length;
    body += `${i + 1} 0 obj\n${o}\nendobj\n`;
    return at;
  });
  const xref = body.length;
  body += `xref\n0 6\n0000000000 65535 f \n${offsets.map((o) => `${String(o).padStart(10, "0")} 00000 n \n`).join("")}`;
  return Buffer.from(`${body}trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`, "latin1"); // one byte for each letter, so a picture stays whole
}
