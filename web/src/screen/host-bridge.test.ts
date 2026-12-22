import { describe, expect, it, vi } from "vitest";
import {
  bootstrapCredentialFromHash,
  notifyHostCredential,
  notifyHostIdle,
  notifyHostState,
  parseHostOptions,
} from "./host-bridge";

describe("parseHostOptions", () => {
  it("parses android, overlay, debug, and hint parameters", () => {
    expect(parseHostOptions("")).toEqual({
      isAndroid: false,
      isOverlay: false,
      debug: false,
      lite: false,
      mosqueHint: null,
    });
    expect(parseHostOptions("?host=android&overlay=1&debug=1&hint=al-nour")).toEqual({
      isAndroid: true,
      isOverlay: true,
      debug: true,
      lite: false,
      mosqueHint: "al-nour",
    });
  });

  it("reads the lite mode", () => {
    expect(parseHostOptions("?lite=1").lite).toBe(true);
    expect(parseHostOptions("?lite=0").lite).toBe(false);
  });

  it("requires host=android for overlay mode and trims empty hints", () => {
    expect(parseHostOptions("?overlay=1&hint=%20%20")).toEqual({
      isAndroid: false,
      isOverlay: false,
      debug: false,
      lite: false,
      mosqueHint: null,
    });
    expect(parseHostOptions("?host=android&overlay=0")).toEqual({
      isAndroid: true,
      isOverlay: false,
      debug: false,
      lite: false,
      mosqueHint: null,
    });
  });
});

describe("bootstrapCredentialFromHash", () => {
  it("moves #cred= into localStorage and strips the hash with history.replaceState", () => {
    const saved = new Map<string, string>();
    const storage = { setItem: vi.fn((k: string, v: string) => void saved.set(k, v)) };
    const hist = { replaceState: vi.fn() };
    const loc = {
      pathname: "/ecran",
      search: "?host=android&overlay=1",
      hash: "#cred=sscr_12.abc+def_99",
    };

    const cred = bootstrapCredentialFromHash("sada.screen.credential", loc, hist, storage);

    expect(cred).toBe("sscr_12.abc+def_99");
    expect(saved.get("sada.screen.credential")).toBe("sscr_12.abc+def_99");
    expect(hist.replaceState).toHaveBeenCalledWith(null, "", "/ecran?host=android&overlay=1");
  });

  it("preserves unrelated hash parameters and decodes percent-encoded credentials", () => {
    const storage = { setItem: vi.fn() };
    const hist = { replaceState: vi.fn() };
    const loc = {
      pathname: "/ecran",
      search: "",
      hash: "#foo=1&cred=sscr_7.a%2Bb%3D&bar=2",
    };

    const cred = bootstrapCredentialFromHash("sada.screen.credential", loc, hist, storage);

    expect(cred).toBe("sscr_7.a+b=");
    expect(storage.setItem).toHaveBeenCalledWith("sada.screen.credential", "sscr_7.a+b=");
    expect(hist.replaceState).toHaveBeenCalledWith(null, "", "/ecran#foo=1&bar=2");
  });

  it("does nothing when #cred is absent or empty", () => {
    const storage = { setItem: vi.fn() };
    const hist = { replaceState: vi.fn() };

    expect(
      bootstrapCredentialFromHash("sada.screen.credential", { pathname: "/ecran", search: "", hash: "" }, hist, storage),
    ).toBeNull();
    expect(
      bootstrapCredentialFromHash("sada.screen.credential", { pathname: "/ecran", search: "", hash: "#cred=" }, hist, storage),
    ).toBeNull();
    expect(storage.setItem).not.toHaveBeenCalled();
    expect(hist.replaceState).not.toHaveBeenCalled();
  });

  it("still returns the credential if storage or history throws", () => {
    const storage = { setItem: vi.fn(() => { throw new Error("blocked"); }) };
    const hist = { replaceState: vi.fn(() => { throw new Error("security"); }) };
    const loc = { pathname: "/ecran", search: "", hash: "#cred=sscr_9.secret" };

    expect(bootstrapCredentialFromHash("sada.screen.credential", loc, hist, storage)).toBe("sscr_9.secret");
  });
});

describe("SadaHost bridge notifications", () => {
  it("invokes present SadaHost methods with expected payloads", () => {
    const host = {
      onCredential: vi.fn(),
      onState: vi.fn(),
      idle: vi.fn(),
    };
    notifyHostCredential("sscr_1.abc", { SadaHost: host });
    notifyHostCredential("", { SadaHost: host });
    notifyHostState({ live: true, rev: 3 }, { SadaHost: host });
    notifyHostIdle({ SadaHost: host });

    expect(host.onCredential).toHaveBeenNthCalledWith(1, "sscr_1.abc");
    expect(host.onCredential).toHaveBeenNthCalledWith(2, "");
    expect(host.onState).toHaveBeenCalledWith(JSON.stringify({ live: true, rev: 3 }));
    expect(host.idle).toHaveBeenCalledTimes(1);
  });

  it("silently ignores missing, partial, or throwing SadaHost implementations", () => {
    expect(() => notifyHostCredential("sscr_1.abc", {})).not.toThrow();
    expect(() => notifyHostState({ live: false }, { SadaHost: {} })).not.toThrow();
    expect(() => notifyHostIdle({ SadaHost: {} })).not.toThrow();

    const throwing = {
      onCredential: () => { throw new Error("native fail"); },
      onState: () => { throw new Error("native fail"); },
      idle: () => { throw new Error("native fail"); },
    };
    expect(() => notifyHostCredential("sscr_1.abc", { SadaHost: throwing })).not.toThrow();
    expect(() => notifyHostState({}, { SadaHost: throwing })).not.toThrow();
    expect(() => notifyHostIdle({ SadaHost: throwing })).not.toThrow();
  });
});
