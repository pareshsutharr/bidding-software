"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowRight, type LucideIcon, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { StatusBadge } from "@/components/common";
import { api } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import type { BidPage } from "@/lib/types";
import { cn } from "@/lib/utils";

type Option = { key: string; href: string; body: React.ReactNode };

/** The box at the top of every page. Enter lists all tenders that fit; the arrow keys choose one, or a page of the app. */
export function Finder({ pages }: { pages: { href: string; label: string; icon: LucideIcon }[] }) {
  const router = useRouter();
  const box = useRef<HTMLInputElement>(null);
  const typing = useRef<ReturnType<typeof setTimeout>>(undefined);
  const [text, setText] = useState("");
  const [term, setTerm] = useState(""); // what was typed when the typing stopped
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(-1);
  const mac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        box.current?.focus();
        box.current?.select();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const found = useQuery({
    queryKey: ["bids", "finder", term],
    queryFn: () => api<BidPage>(`/bids?closing=all&page_size=6&q=${encodeURIComponent(term)}`),
    enabled: open && term.length > 1,
    placeholderData: keepPreviousData,
  });
  const words = text.trim();
  const all = `/bids?closing=all&q=${encodeURIComponent(words)}`;
  const ready = words.length > 1 && term.length > 1;
  const total = found.data?.total ?? 0;
  const options: Option[] = !words ? [] : [
    ...pages.filter((p) => p.label.toLowerCase().includes(words.toLowerCase())).slice(0, 4).map(({ href, label, icon: Icon }) => ({
      key: href,
      href,
      body: <><Icon aria-hidden className="size-4 shrink-0 text-muted-foreground" /><span className="flex-1 truncate">{label}</span><span className="text-xs text-muted-foreground">Page</span></>,
    })),
    ...(ready ? (found.data?.items ?? []) : []).map((b) => ({
      key: `bid-${b.id}`,
      href: `/bids/${b.id}`,
      body: (
        <>
          <span className="min-w-0 flex-1"><span className="block truncate font-medium">{b.title ?? "Item not known"}</span><span className="block truncate text-xs text-muted-foreground">{b.bid_number} · {b.organisation ?? b.ministry ?? "Buyer not known"}</span></span>
          <StatusBadge status={b.status} />
        </>
      ),
    })),
    ...(ready && total > 0 ? [{ key: "all", href: all, body: <><span className="flex-1 text-primary">See all {formatNumber(total)} {total === 1 ? "tender" : "tenders"} for “{words}”</span><ArrowRight aria-hidden className="size-4 text-primary" /></> }] : []),
  ];
  const shown = open && !!words;
  const go = (href: string) => {
    setOpen(false);
    setText("");
    setTerm("");
    box.current?.blur();
    router.push(href);
  };

  return (
    <div className="relative min-w-0 flex-1 sm:max-w-md">
      <Search aria-hidden className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
      <input
        ref={box}
        role="combobox"
        aria-label="Find a tender or page"
        aria-expanded={shown}
        aria-controls="finder-list"
        aria-autocomplete="list"
        aria-activedescendant={shown && options[at] ? `finder-${at}` : undefined}
        autoComplete="off"
        placeholder="Find a tender or page"
        maxLength={200}
        className="h-10 w-full rounded-lg border border-input bg-background pr-3 pl-9 text-base outline-none transition-colors placeholder:text-muted-foreground focus-visible:border-ring focus-visible:bg-card focus-visible:ring-3 focus-visible:ring-ring/50 sm:pr-16 md:text-sm"
        value={text}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onChange={(e) => {
          const next = e.target.value;
          setText(next);
          setAt(-1);
          setOpen(true);
          clearTimeout(typing.current);
          typing.current = setTimeout(() => setTerm(next.trim()), 200);
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault();
            if (options.length) setAt((at + (e.key === "ArrowDown" ? 1 : -1) + options.length + (at < 0 && e.key === "ArrowUp" ? 1 : 0)) % options.length);
          } else if (e.key === "Enter" && !e.nativeEvent.isComposing && words) {
            e.preventDefault();
            go(options[at]?.href ?? all);
          } else if (e.key === "Escape") {
            if (text) setText("");
            else box.current?.blur();
          }
        }}
      />
      <kbd aria-hidden className="pointer-events-none absolute top-1/2 right-2.5 hidden -translate-y-1/2 rounded border bg-card px-1.5 font-sans text-[11px] leading-5 text-muted-foreground sm:block">{mac ? "⌘ K" : "Ctrl K"}</kbd>
      {shown && (
        // Keeps the box focused while an option is pressed.
        <div onMouseDown={(e) => e.preventDefault()} className="panel absolute inset-x-0 top-full z-30 mt-2 max-h-[70dvh] overflow-y-auto p-1.5 shadow-lg max-sm:fixed max-sm:inset-x-3 max-sm:top-16 max-sm:mt-0">
          <ul id="finder-list" role="listbox" aria-label="Tenders and pages found">
            {options.map((o, i) => (
              <li key={o.key} id={`finder-${i}`} role="option" aria-selected={i === at} onMouseEnter={() => setAt(i)} onClick={() => go(o.href)} className={cn("flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2", i === at && "bg-accent")}>{o.body}</li>
            ))}
          </ul>
          {options.length === 0 && <p role="status" className="px-3 py-3 text-muted-foreground">{found.isError ? "The search did not work. Press Enter to try the full list." : !ready ? "Keep typing…" : found.isFetching ? "Searching…" : "No tender or page fits."}</p>}
        </div>
      )}
    </div>
  );
}
