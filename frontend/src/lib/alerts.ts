export type AlertKind = { kind: string; label: string; muted: string[] };
export type AlertPreferences = { channels: Record<string, string>; address: string; reachable: boolean; kinds: AlertKind[] };
export type AlertStatus = {
  email_ready: boolean;
  server: string | null;
  sender: string | null;
  app_url: string;
  sent: number;
  waiting: number;
  failed: number;
  failures: { person: string; error: string | null; at: string }[];
};

/** What to save after turning one kind of alert on or off for one channel. */
export function mutedAfter(kinds: AlertKind[], channel: string, kind: string, on: boolean): Record<string, string[]> {
  const muted: Record<string, string[]> = { [channel]: [] };
  for (const k of kinds) for (const c of k.muted) (muted[c] ??= []).push(k.kind);
  muted[channel] = muted[channel].filter((k) => k !== kind);
  if (!on) muted[channel].push(kind);
  return muted;
}
