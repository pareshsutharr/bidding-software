/** Where to go after login. Only addresses within this site; anything else goes to the first page. */
export function safeNext(next: string | null, origin: string): string {
  if (!next) return "/";
  try {
    const url = new URL(next, origin);
    // The whole address, because a path such as //evil.example alone would lead to another site.
    return url.origin === origin ? url.href : "/";
  } catch {
    return "/";
  }
}
