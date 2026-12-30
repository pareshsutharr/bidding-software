import { redirect } from "next/navigation";

/** This page was joined with another one. Old links still work. */
export default function Page() {
  redirect("/missing-documents");
}
