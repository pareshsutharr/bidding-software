import type { Metadata } from "next";

export const metadata: Metadata = { title: "PDFs from GeM" };

/** The small window in which the browser downloads the bid PDFs, one after the other. A download leaves this text in place. */
export default function PdfWindow() {
  return (
    <main className="grid min-h-dvh content-center gap-3 p-6 text-center">
      <h1 className="text-lg font-semibold">Downloading the bid PDFs from GeM</h1>
      <p><strong className="font-semibold">Keep this window open.</strong> You can go on working in the app.</p>
      <p className="text-muted-foreground">If Chrome asks to download several files, press <strong className="font-semibold text-foreground">Allow</strong>.</p>
    </main>
  );
}
