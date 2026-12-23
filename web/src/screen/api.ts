import type { MosqueInfo, ScreenServerState } from "./state";

export type PairStartResponse = {
  device_code: string;
  user_code: string;
  expires_in: number;
  interval: number;
};

export type PairPollResult =
  | { kind: "pending"; interval: number; expiresIn: number }
  | { kind: "approved"; deviceId: string; credential: string; name: string; mosque: MosqueInfo }
  | { kind: "expired" }
  | { kind: "rate_limited"; retryAfterMs: number }
  | { kind: "error" };

export type ScreenStateResult =
  | { kind: "ok"; data: ScreenServerState }
  | { kind: "unauthorized" }
  | { kind: "error" };

export type RecitationPosition = { surah: number; ayah: number; word: number };
export type RecitationPositionResponse = {
  enabled: boolean;
  live: boolean;
  position: RecitationPosition | null;
  age_ms: number | null;
};
export type RecitationPositionResult =
  | { kind: "ok"; data: RecitationPositionResponse }
  | { kind: "unauthorized" }
  | { kind: "error" };

export type CaptionSegment = {
  seq: number;
  text: string;
  kind: "speech" | "verse";
  ref: string | null;
  age_ms: number;
};
export type CaptionsResponse = {
  enabled: boolean;
  live: boolean;
  /** False while another scene than the khutba is on air; absent on an older server. */
  khutba?: boolean;
  lang: string;
  seq: number;
  segments: CaptionSegment[];
};
export type CaptionsResult =
  | { kind: "ok"; data: CaptionsResponse }
  | { kind: "unauthorized" }
  | { kind: "error" };

const FETCH_TIMEOUT_MS = 10_000;

async function fetchWithTimeout(input: string, init: RequestInit, parentSignal?: AbortSignal): Promise<Response> {
  const controller = new AbortController();
  const onAbort = () => controller.abort();
  parentSignal?.addEventListener("abort", onAbort, { once: true });
  const timer = window.setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    return await fetch(input, { ...init, signal: controller.signal });
  } finally {
    window.clearTimeout(timer);
    parentSignal?.removeEventListener("abort", onAbort);
  }
}

export async function startPairing(
  mosqueHint?: string | null,
  signal?: AbortSignal,
): Promise<PairStartResponse> {
  const body: Record<string, string> = {};
  if (mosqueHint) body.mosque_hint = mosqueHint;
  const r = await fetchWithTimeout(
    "/api/v1/screen/pair/start",
    {
      method: "POST",
      credentials: "omit",
      cache: "no-store",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(body),
    },
    signal,
  );
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return (await r.json()) as PairStartResponse;
}

export async function pollPairing(deviceCode: string, signal?: AbortSignal): Promise<PairPollResult> {
  try {
    const r = await fetchWithTimeout(
      "/api/v1/screen/pair/poll",
      {
        method: "POST",
        credentials: "omit",
        cache: "no-store",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ device_code: deviceCode }),
      },
      signal,
    );
    if (r.status === 410 || r.status === 404) return { kind: "expired" };
    if (r.status === 429) {
      const retryAfter = Number(r.headers.get("Retry-After"));
      const retryAfterMs = Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter * 1000 : 10_000;
      return { kind: "rate_limited", retryAfterMs };
    }
    if (!r.ok) return { kind: "error" };
    const body = (await r.json()) as
      | { status: "pending"; interval?: number; expires_in?: number }
      | { status: "approved"; device_id: string; device_secret: string; name: string; mosque: MosqueInfo };
    if (body.status === "approved" && body.device_secret) {
      return {
        kind: "approved",
        deviceId: body.device_id,
        credential: body.device_secret,
        name: body.name,
        mosque: body.mosque,
      };
    }
    if (body.status === "pending") {
      return {
        kind: "pending",
        interval: typeof body.interval === "number" && body.interval > 0 ? body.interval : 5,
        expiresIn: typeof body.expires_in === "number" ? body.expires_in : 600,
      };
    }
    return { kind: "error" };
  } catch {
    return { kind: "error" };
  }
}

export async function fetchScreenState(credential: string, signal?: AbortSignal): Promise<ScreenStateResult> {
  try {
    const r = await fetchWithTimeout(
      "/api/v1/screen/state",
      {
        method: "GET",
        credentials: "omit",
        cache: "no-store",
        headers: {
          Authorization: `Bearer ${credential}`,
          Accept: "application/json",
        },
      },
      signal,
    );
    if (r.status === 401) return { kind: "unauthorized" };
    if (!r.ok) return { kind: "error" };
    const data = (await r.json()) as ScreenServerState;
    return { kind: "ok", data };
  } catch {
    return { kind: "error" };
  }
}

export async function fetchRecitationPosition(
  credential: string,
  signal?: AbortSignal,
): Promise<RecitationPositionResult> {
  try {
    const r = await fetchWithTimeout(
      "/api/v1/screen/recitation",
      {
        method: "GET",
        credentials: "omit",
        cache: "no-store",
        headers: {
          Authorization: `Bearer ${credential}`,
          Accept: "application/json",
        },
      },
      signal,
    );
    if (r.status === 401) return { kind: "unauthorized" };
    if (!r.ok) return { kind: "error" };
    const data = (await r.json()) as RecitationPositionResponse;
    return { kind: "ok", data };
  } catch {
    return { kind: "error" };
  }
}

export async function fetchCaptions(credential: string, after: number, signal?: AbortSignal): Promise<CaptionsResult> {
  try {
    const r = await fetchWithTimeout(
      `/api/v1/screen/captions?after=${after}`,
      {
        method: "GET",
        credentials: "omit",
        cache: "no-store",
        headers: { Authorization: `Bearer ${credential}`, Accept: "application/json" },
      },
      signal,
    );
    if (r.status === 401) return { kind: "unauthorized" };
    if (!r.ok) return { kind: "error" };
    return { kind: "ok", data: (await r.json()) as CaptionsResponse };
  } catch {
    return { kind: "error" };
  }
}

export function prayerTimesPageUrl(slug: string): string {
  return `/api/v1/public/mosques/${encodeURIComponent(slug)}/prayer-times/page`;
}

/** Verifies the public prayer-times page responds with 2xx before embedding it in an iframe,
 *  so an unpublished mosque never renders an error page on a TV. */
export async function probePrayerPage(slug: string, signal?: AbortSignal): Promise<boolean> {
  if (!slug) return false;
  try {
    const r = await fetchWithTimeout(
      prayerTimesPageUrl(slug),
      {
        method: "GET",
        credentials: "omit",
        cache: "no-store",
      },
      signal,
    );
    return r.ok;
  } catch {
    return false;
  }
}
