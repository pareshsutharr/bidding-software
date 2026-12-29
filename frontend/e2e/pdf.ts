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

function build(stream: string): Buffer {
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let body = "%PDF-1.4\n";
  const offsets = objects.map((o, i) => {
    const at = body.length;
    body += `${i + 1} 0 obj\n${o}\nendobj\n`;
    return at;
  });
  const xref = body.length;
  body += `xref\n0 6\n0000000000 65535 f \n${offsets.map((o) => `${String(o).padStart(10, "0")} 00000 n \n`).join("")}`;
  return Buffer.from(`${body}trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`);
}
