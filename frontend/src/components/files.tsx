"use client";

import { useMutation } from "@tanstack/react-query";
import { Upload } from "lucide-react";
import { useRef } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { api, errorText } from "@/lib/api";

export const PAPERS = ".pdf,.jpg,.jpeg,.png";

/** Opens a file in a new tab. `path` is the address that gives out its short-lived link. */
export function useOpenFile() {
  return useMutation({
    mutationFn: async ({ path, page }: { path: string; page?: number | null }) => {
      // Open the tab first: browsers block a new tab that appears after waiting for the server.
      const tab = window.open("", "_blank");
      try {
        const { url } = await api<{ url: string }>(path);
        const target = page ? `${url}#page=${page}` : url;
        if (tab) {
          tab.opener = null;
          tab.location.href = target;
        } else window.location.assign(target);
      } catch (e) {
        tab?.close();
        throw e;
      }
    },
    onError: (e) => toast.error(errorText(e)),
  });
}

type Props = {
  label: string;
  /** What screen readers and tests call the hidden file box. */
  name: string;
  accept?: string;
  multiple?: boolean;
  pending?: boolean;
  variant?: "default" | "outline" | "ghost";
  size?: "sm" | "default" | "lg";
  /** Only the picture is shown; the label is read out and appears on hover. */
  iconOnly?: boolean;
  onPick: (files: File[]) => void;
};

export function FileButton({ label, name, accept = PAPERS, multiple, pending, variant = "outline", size = "sm", iconOnly, onPick }: Props) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={input}
        type="file"
        aria-label={name}
        accept={accept}
        multiple={multiple}
        className="sr-only"
        tabIndex={-1}
        onChange={(e) => {
          const files = [...(e.target.files ?? [])];
          e.target.value = ""; // so the same file can be chosen again
          if (files.length) onPick(files);
        }}
      />
      <Button size={iconOnly ? "icon-sm" : size} variant={variant} disabled={pending} title={iconOnly ? label : undefined} aria-label={iconOnly ? label : undefined} onClick={() => input.current?.click()}><Upload aria-hidden />{!iconOnly && (pending ? "Uploading…" : label)}</Button>
    </>
  );
}
