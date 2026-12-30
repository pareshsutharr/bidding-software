import { FileCheck2, IndianRupee, Inbox, ShieldCheck } from "lucide-react";
import type { Metadata } from "next";
import { Suspense } from "react";
import { ThemeToggle } from "@/components/theme-toggle";
import { LoginForm } from "./login-form";

export const metadata: Metadata = { title: "Log in" };

const POINTS = [
  [Inbox, "Every tender in one inbox", "Matched to your keywords and scored against your company profile."],
  [FileCheck2, "Documents ready before the deadline", "See what is missing, and make the submission package from papers you confirmed."],
  [IndianRupee, "Rates approved by the right person", "Costs and limits stay with managers. Every decision is recorded."],
] as const;

export default function LoginPage() {
  return (
    <div className="grid min-h-dvh lg:grid-cols-2">
      <aside className="relative hidden flex-col justify-between overflow-hidden bg-indigo-900 p-12 text-white lg:flex">
        <svg aria-hidden viewBox="0 0 400 400" fill="none" stroke="currentColor" className="absolute -right-40 -bottom-40 size-[36rem] text-white/10"><circle cx="200" cy="200" r="60" /><circle cx="200" cy="200" r="110" /><circle cx="200" cy="200" r="160" /><circle cx="200" cy="200" r="199" /><path d="m200 200 141-141" strokeWidth="2" /></svg>
        <p className="relative text-lg font-semibold">GeM Bids</p>
        <div className="relative max-w-md space-y-8">
          <p className="text-3xl leading-tight font-semibold tracking-tight text-balance">Find, prepare and track your GeM bids</p>
          <ul className="space-y-5">
            {POINTS.map(([Icon, title, text]) => (
              <li key={title} className="flex gap-4">
                <span aria-hidden className="grid size-10 shrink-0 place-items-center rounded-lg bg-white/10"><Icon className="size-5" /></span>
                <span><span className="block font-medium">{title}</span><span className="text-indigo-200 dark:text-indigo-300">{text}</span></span>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative text-indigo-200 dark:text-indigo-300">A person always submits the bid on GeM.</p>
      </aside>
      <main className="relative flex flex-col items-center justify-center p-4 sm:p-8">
        <ThemeToggle className="absolute top-3 right-3" />
        <div className="panel w-full max-w-sm space-y-6 p-6 sm:p-8">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">Log in to GeM Bids</h1>
            <p className="mt-1 text-muted-foreground">Use your account for this app.</p>
          </div>
          <Suspense>
            <LoginForm />
          </Suspense>
          <p className="flex gap-2 border-t pt-4 text-xs text-muted-foreground"><ShieldCheck aria-hidden className="size-4 shrink-0" />Never enter your GeM password or the OTP from GeM here.</p>
        </div>
      </main>
    </div>
  );
}
