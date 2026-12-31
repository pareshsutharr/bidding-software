import type { Shown } from "./pdf-run";

/** Where the browser opens GeM's address of a PDF. The answer is a download, so nothing is seen of it. */
export type Place = { look: () => Shown; open: (url: string) => void; end: () => void; page: string };

/** Out of sight, inside this page. It tells when GeM sent a page and no PDF, but cannot show that page. */
export function insidePage(): Place {
  const frame = document.createElement("iframe");
  let asked = false;
  let shown: Shown = "ours";
  frame.hidden = true;
  frame.title = "PDFs from GeM";
  frame.setAttribute("sandbox", "allow-downloads"); // a page in it can run nothing and cannot reach the app
  frame.addEventListener("load", () => {
    if (asked) shown = "other"; // a download is no page, so it never gets here
  });
  document.body.append(frame);
  return {
    look: () => shown,
    open: (url) => {
      asked = true;
      frame.src = url;
    },
    end: () => frame.remove(),
    page: "GeM did not send the PDF. Wait a little, then press “Go on”: a small window opens, so that you can see what GeM shows.",
  };
}

/** Where the person can see what GeM shows, for example a check for robots. Only a click may open it. */
export function smallWindow(): Place | null {
  const small = window.open("/pdf-window", `gem-pdfs-${Date.now()}`, "popup,width=520,height=420");
  if (!small) return null;
  small.opener = null; // a page of GeM in it must not reach the app. So the app cannot close such a page either
  const look = (): Shown => {
    if (small.closed) return "closed";
    try {
      return small.location.pathname === "/pdf-window" && small.document.readyState === "complete" ? "ours" : "other";
    } catch {
      return "other"; // a page of another site, which this page may not look into
    }
  };
  return {
    look,
    open: (url) => small.location.assign(url),
    end: () => {
      if (look() === "ours") small.close(); // a page of GeM stays, so that the person can read it
    },
    page: "GeM showed a page instead of a PDF. Read it in the small window, then close that window. Wait a while before you go on.",
  };
}
