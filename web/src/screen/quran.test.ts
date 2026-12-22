import { describe, expect, it, vi } from "vitest";
import fatiha from "../../public/quran/1.json";
import baqara from "../../public/quran/2.json";
import contract from "../../../contract/studio.json";
import najm from "../../public/quran/53.json";
import {
  BASMALA,
  SAJDA_AYAHS,
  type SurahData,
  ayahMarker,
  createSurahLoader,
  displayWord,
  firstVisibleLine,
  fitFontSize,
  isSajda,
  isValidPosition,
  resolveView,
} from "./quran";
import { QURAN_ASSET_VERSION } from "./quranVersion";

describe("asset", () => {
  it("keeps Tilawa's word indexing", () => {
    expect(fatiha.ayahs.map((a) => a.length)).toEqual([4, 4, 2, 3, 4, 3, 9]);
    expect(baqara.ayahs[281]).toHaveLength(128);
    expect(baqara.ayahs[254]).toHaveLength(50);
    expect(najm.ayahs.slice(0, 5).map((a) => a.length)).toEqual([3, 5, 4, 5, 3]);
    expect(BASMALA).toEqual(fatiha.ayahs[0]);
  });
});

describe("displayWord", () => {
  it("turns Tanzil's open tanween into the matching character", () => {
    expect(displayWord("دًۭى")).toBe("دࣰى");
    expect(displayWord("ةٌۭ")).toBe("ةࣱ");
    expect(displayWord("ءٍۢ")).toBe("ءࣲ");
  });

  it("leaves iqlab and every other word alone", () => {
    for (const word of ["مٌۢ", "عًۢا", "جٍۭ", "نۢ"]) {
      expect(displayWord(word)).toBe(word);
    }
  });

  it("agrees with Sada Studio (shared contract)", () => {
    for (const { word, shown } of contract.display_word) expect(displayWord(word)).toBe(shown);
  });

  it("never changes the number of words", () => {
    for (const word of baqara.ayahs.flat()) expect(displayWord(word)).not.toMatch(/\s/);
  });
});

it("writes the ayah marker with Arabic-Indic digits", () => {
  expect(ayahMarker(7)).toBe("۝٧");
  expect(ayahMarker(282)).toBe("۝٢٨٢");
});

it("validates positions", () => {
  expect(isValidPosition({ surah: 1, ayah: 1, word: 1 })).toBe(true);
  for (const bad of [
    null,
    { surah: 0, ayah: 1, word: 1 },
    { surah: 115, ayah: 1, word: 1 },
    { surah: 1, ayah: 0, word: 1 },
    { surah: 1, ayah: 1, word: 0 },
    { surah: 1, ayah: 1.5, word: 1 },
  ]) {
    expect(isValidPosition(bad)).toBe(false);
  }
});

describe("resolveView", () => {
  it("gives the neighbours and a 0-based word", () => {
    const view = resolveView(najm, { surah: 53, ayah: 2, word: 3 });
    expect(view?.activeIndex).toBe(2);
    expect(view?.prev?.ayah).toBe(1);
    expect(view?.next?.ayah).toBe(3);
    expect(view?.basmala).toBe(false);
  });

  it("handles the first and last ayah", () => {
    const first = resolveView(najm, { surah: 53, ayah: 1, word: 1 });
    expect([first?.prev, first?.basmala]).toEqual([null, true]);
    expect(resolveView(najm, { surah: 53, ayah: 62, word: 1 })?.next).toBeNull();
  });

  it("has no extra basmala on surahs 1 and 9", () => {
    expect(resolveView(fatiha, { surah: 1, ayah: 1, word: 1 })?.basmala).toBe(false);
    expect(resolveView({ ...fatiha, surah: 9 }, { surah: 9, ayah: 1, word: 1 })?.basmala).toBe(false);
  });

  it("clamps a word past the end, refuses an unknown ayah or the wrong surah", () => {
    expect(resolveView(fatiha, { surah: 1, ayah: 3, word: 40 })?.activeIndex).toBe(1);
    expect(resolveView(fatiha, { surah: 1, ayah: 8, word: 1 })).toBeNull();
    expect(resolveView(fatiha, { surah: 53, ayah: 1, word: 1 })).toBeNull();
    expect(resolveView(null, { surah: 1, ayah: 1, word: 1 })).toBeNull();
  });
});

describe("fitFontSize", () => {
  const options = { min: 68, max: 112, step: 4, available: 500 };

  it("takes the largest size that fits", () => {
    expect(fitFontSize((size) => size * 2, options)).toBe(112);
    expect(fitFontSize((size) => size * 5, options)).toBe(100);
  });

  it("never goes under the readable floor", () => {
    expect(fitFontSize(() => 5000, options)).toBe(68);
  });
});

describe("firstVisibleLine", () => {
  it("does not scroll what fits", () => {
    expect(firstVisibleLine(2, 3, 4)).toBe(0);
  });

  it("keeps one line before the recited one, without passing the end", () => {
    expect([0, 1, 2, 6, 15].map((line) => firstVisibleLine(line, 16, 4))).toEqual([0, 0, 1, 5, 12]);
  });

  it("shows the recited line when there is room for one only", () => {
    expect(firstVisibleLine(3, 8, 1)).toBe(3);
  });
});

describe("createSurahLoader", () => {
  const answer = (body: unknown, ok = true) => ({ ok, status: ok ? 200 : 500, json: async () => body }) as Response;

  it("fetches a surah once", async () => {
    const fetcher = vi.fn(async () => answer(fatiha));
    const load = createSurahLoader("/quran", fetcher);
    await Promise.all([load(1), load(1)]);
    await load(1);
    expect(fetcher).toHaveBeenCalledExactlyOnceWith(`/quran/1.json?v=${QURAN_ASSET_VERSION}`);
  });

  it("tries again after a failure or a wrong file", async () => {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(answer(null, false))
      .mockResolvedValueOnce(answer(najm))
      .mockResolvedValue(answer(fatiha));
    const load = createSurahLoader("/quran", fetcher);
    await expect(load(1)).rejects.toThrow("HTTP 500");
    await expect(load(1)).rejects.toThrow("bad surah file");
    await expect(load(1)).resolves.toBe(fatiha);
  });
});

describe("sajda ayahs", () => {
  it("lists the 15 prostrations of the Madinah mushaf, each the last word of a real ayah", async () => {
    expect(SAJDA_AYAHS.size).toBe(15);
    expect(isSajda(53, 62) && isSajda(96, 19) && isSajda(22, 77)).toBe(true);
    expect(isSajda(53, 61) || isSajda(1, 7)).toBe(false);
    for (const ref of SAJDA_AYAHS) {
      const [surah, ayah] = ref.split(":").map(Number);
      const data = (await import(`../../public/quran/${surah}.json`)).default as SurahData;
      expect(data.ayahs[ayah - 1]?.length, ref).toBeGreaterThan(0);
    }
  });
});
