export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

export async function api<T>(path: string, options: { method?: string; body?: unknown } = {}): Promise<T> {
  const isForm = options.body instanceof FormData;
  const headers: Record<string, string> = { "X-Requested-With": "gem-bids" };
  if (options.body !== undefined && !isForm) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method: options.method ?? "GET",
      headers,
      body: isForm ? (options.body as FormData) : options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch {
    throw new ApiError("Cannot reach the server. Check your connection and try again.", 0);
  }
  if (response.status === 401 && path !== "/auth/login" && window.location.pathname !== "/login") {
    const next = window.location.pathname + window.location.search;
    // A full page load clears everything cached for this user.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign(`/login?next=${encodeURIComponent(next)}`);
  }
  if (!response.ok) {
    const detail = await response.json().then((b) => b.detail).catch(() => null);
    throw new ApiError(
      typeof detail === "string"
        ? detail
        : response.status === 413
          ? "This is too large to send in one go. Send fewer files at a time, or a smaller file."
          : "Something went wrong on the server. Try again.",
      response.status,
    );
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

export function upload<T>(path: string, files: File[]): Promise<T> {
  const form = new FormData();
  for (const file of files) form.append("files", file);
  return api<T>(path, { method: "POST", body: form });
}

export const errorText = (error: unknown) => (error instanceof Error ? error.message : "Something went wrong.");
