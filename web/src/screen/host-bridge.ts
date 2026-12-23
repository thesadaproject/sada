/** Native shell bridge for `/ecran` (e.g. Android TV WebView running over Mawaqit).
 *  Every `window.SadaHost` method is optional and called inside try/catch so a plain
 *  browser or an older shell never throws. */

export type SadaHostBridge = {
  onCredential?: (credential: string) => void;
  onState?: (json: string) => void;
  idle?: () => void;
};

declare global {
  interface Window {
    SadaHost?: SadaHostBridge;
  }
}

export type HostOptions = {
  isAndroid: boolean;
  /** True only when `?host=android&overlay=1`: idle hands control back to the app underneath. */
  isOverlay: boolean;
  debug: boolean;
  /** `?lite=1`: while captions are on, text only (no video element, no stream). For TVs short of memory. */
  lite: boolean;
  /** Optional `?hint=<slug>` passed by native shells after mDNS discovery of Sada Studio. */
  mosqueHint: string | null;
};

export function parseHostOptions(search: string): HostOptions {
  const params = new URLSearchParams(search);
  const isAndroid = params.get("host") === "android";
  const isOverlay = isAndroid && params.get("overlay") === "1";
  const debug = params.get("debug") === "1";
  const hint = (params.get("hint") ?? "").trim();
  return {
    isAndroid,
    isOverlay,
    debug,
    lite: params.get("lite") === "1",
    mosqueHint: hint || null,
  };
}

/** Reads `#cred=<credential>` from the URL fragment (never sent to the server), stores it in
 *  localStorage under `storageKey`, and removes the `cred` parameter via `history.replaceState`.
 *  Returns the extracted credential (or null if absent). */
export function bootstrapCredentialFromHash(
  storageKey: string,
  loc: Pick<Location, "hash" | "pathname" | "search"> = window.location,
  hist: Pick<History, "replaceState"> = window.history,
  storage: Pick<Storage, "setItem"> | null = typeof localStorage !== "undefined" ? localStorage : null,
): string | null {
  const hash = loc.hash;
  if (!hash || hash === "#") return null;

  const rawParts = hash.slice(1).split("&");
  let credential: string | null = null;
  const remaining: string[] = [];

  for (const part of rawParts) {
    if (!part) continue;
    const eq = part.indexOf("=");
    const key = eq === -1 ? part : part.slice(0, eq);
    if (key === "cred" && credential === null) {
      const rawVal = eq === -1 ? "" : part.slice(eq + 1);
      let decoded = rawVal;
      try {
        decoded = decodeURIComponent(rawVal);
      } catch {
        decoded = rawVal;
      }
      const trimmed = decoded.trim();
      if (trimmed) credential = trimmed;
      continue;
    }
    remaining.push(part);
  }

  if (!credential) return null;

  try {
    storage?.setItem(storageKey, credential);
  } catch {
    // Restricted storage (private mode / locked WebView): still return the credential in memory.
  }

  try {
    const nextHash = remaining.length > 0 ? `#${remaining.join("&")}` : "";
    hist.replaceState(null, "", `${loc.pathname}${loc.search}${nextHash}`);
  } catch {
    // Ignore history API errors in constrained environments.
  }

  return credential;
}

export function notifyHostCredential(credential: string, target: { SadaHost?: SadaHostBridge } = window): void {
  try {
    target.SadaHost?.onCredential?.(credential);
  } catch {
    // Native bridge errors must never disrupt the receiver UI.
  }
}

export function notifyHostState(state: unknown, target: { SadaHost?: SadaHostBridge } = window): void {
  try {
    target.SadaHost?.onState?.(JSON.stringify(state));
  } catch {
    // Native bridge errors must never disrupt the receiver UI.
  }
}

export function notifyHostIdle(target: { SadaHost?: SadaHostBridge } = window): void {
  try {
    target.SadaHost?.idle?.();
  } catch {
    // Native bridge errors must never disrupt the receiver UI.
  }
}
