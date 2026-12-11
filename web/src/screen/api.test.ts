// @vitest-environment happy-dom

import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchRecitationPosition } from "./api";

describe("fetchRecitationPosition", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reads only the typed screen recitation endpoint with its bearer credential", async () => {
    const fetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({
        enabled: true,
        live: true,
        position: { surah: 53, ayah: 1, word: 4 },
        age_ms: 240,
      }), { status: 200, headers: { "Content-Type": "application/json" } }),
    );
    vi.stubGlobal("fetch", fetch);

    await expect(fetchRecitationPosition("sscr_1.secret")).resolves.toEqual({
      kind: "ok",
      data: {
        enabled: true,
        live: true,
        position: { surah: 53, ayah: 1, word: 4 },
        age_ms: 240,
      },
    });
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/screen/recitation",
      expect.objectContaining({
        method: "GET",
        credentials: "omit",
        cache: "no-store",
        headers: { Authorization: "Bearer sscr_1.secret", Accept: "application/json" },
      }),
    );
  });
});
