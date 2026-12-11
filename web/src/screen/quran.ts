/** Types and pure helpers of `QuranFollow`, the recitation panel of Sada Screen (`/ecran`). */
import type { RecitationPosition } from "./api";
import { QURAN_ASSET_VERSION } from "./quranVersion";

export type SurahData = {
  surah: number;
  name_ar: string;
  name_translit: string;
  ayahs: string[][];
};

export type LoadSurah = (surah: number) => Promise<SurahData>;

export type RecitationView = {
  surah: number;
  nameAr: string;
  nameTranslit: string;
  ayah: number;
  words: string[];
  /** 0-based, clamped to the ayah. */
  activeIndex: number;
  prev: { ayah: number; words: string[] } | null;
  next: { ayah: number; words: string[] } | null;
  /** The unnumbered basmala shown above ayah 1 (surah 1 has it as ayah 1, surah 9 has none). */
  basmala: boolean;
};

/** Ayah 1:1 of the asset, as escapes: editors reorder combining marks in a typed Arabic literal. */
export const BASMALA = [
  "\u0628\u0650\u0633\u0652\u0645\u0650",
  "\u0671\u0644\u0644\u0651\u064E\u0647\u0650",
  "\u0671\u0644\u0631\u0651\u064E\u062D\u0652\u0645\u064E\u0640\u0670\u0646\u0650",
  "\u0671\u0644\u0631\u0651\u064E\u062D\u0650\u064A\u0645\u0650",
];

/** Display only; the asset keeps the reference's code points. Tanzil writes the "open" tanween (idgham,
 *  ikhfa) as the tanween followed by a small meem; Amiri Quran draws that literally, which reads as an
 *  iqlab. Unicode has a character for each of the three, which the font draws as the mushaf does. */
export function displayWord(word: string): string {
  return word
    .replaceAll("ًۭ", "ࣰ")
    .replaceAll("ٌۭ", "ࣱ")
    .replaceAll("ٍۢ", "ࣲ");
}

/** Ayahs of prostration (sajdat at-tilawa), marked ۩ in the Madinah mushaf. The schools count 14 or 15 of them
 *  (22:77 and 38:24 differ): the 15 of the mushaf are marked, the imam's school decides whether he prostrates. */
export const SAJDA_AYAHS: ReadonlySet<string> = new Set([
  "7:206", "13:15", "16:50", "17:109", "19:58", "22:18", "22:77", "25:60",
  "27:26", "32:15", "38:24", "41:38", "53:62", "84:21", "96:19",
]);

export const SAJDA_SIGN = "۩";

export function isSajda(surah: number, ayah: number): boolean {
  return SAJDA_AYAHS.has(`${surah}:${ayah}`);
}

/** U+06DD followed by Arabic-Indic digits: Amiri Quran encloses the number in the ayah ornament. */
export function ayahMarker(ayah: number): string {
  return "۝" + String(ayah).replace(/\d/g, (d) => String.fromCharCode(0x660 + Number(d)));
}

export function isValidPosition(position: RecitationPosition | null | undefined): position is RecitationPosition {
  if (!position) return false;
  const { surah, ayah, word } = position;
  return [surah, ayah, word].every((n) => Number.isInteger(n) && n >= 1) && surah <= 114;
}

/** `null` when the position is unusable or `data` is not (yet) its surah. An ayah past the end of the surah
 *  is refused rather than clamped: showing another verse than the one recited is worse than showing none. */
export function resolveView(data: SurahData | null, position: RecitationPosition | null): RecitationView | null {
  if (!data || !isValidPosition(position) || data.surah !== position.surah) return null;
  const { ayah, word } = position;
  const words = data.ayahs[ayah - 1];
  if (!words?.length) return null;
  return {
    surah: data.surah,
    nameAr: data.name_ar,
    nameTranslit: data.name_translit,
    ayah,
    words,
    activeIndex: Math.min(word, words.length) - 1,
    prev: ayah > 1 ? { ayah: ayah - 1, words: data.ayahs[ayah - 2] } : null,
    next: ayah < data.ayahs.length ? { ayah: ayah + 1, words: data.ayahs[ayah] } : null,
    basmala: ayah === 1 && data.surah !== 1 && data.surah !== 9,
  };
}

/** Largest size, from `max` down by `step`, at which the text is no taller than `available`; `min` when none
 *  is: the text then keeps a size readable from the back of the room and scrolls. */
export function fitFontSize(
  measure: (size: number) => number,
  { min, max, step, available }: { min: number; max: number; step: number; available: number },
): number {
  for (let size = max; size > min; size -= step) {
    if (measure(size) <= available) return size;
  }
  return min;
}

/** First line to show so that `activeLine` stays visible with one line of what precedes it. */
export function firstVisibleLine(activeLine: number, totalLines: number, visibleLines: number): number {
  const lead = Math.min(1, visibleLines - 1);
  return Math.max(0, Math.min(activeLine - lead, totalLines - visibleLines));
}

/** Loads `<base>/<n>.json?v=<content hash>` once per surah. A failure is forgotten so that the next call tries
 *  again. */
export function createSurahLoader(base = "/quran", fetcher: typeof fetch = (...args) => fetch(...args)): LoadSurah {
  const cache = new Map<number, Promise<SurahData>>();
  return (surah) => {
    let pending = cache.get(surah);
    if (!pending) {
      pending = fetcher(`${base}/${surah}.json?v=${QURAN_ASSET_VERSION}`).then(async (response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        // The back office answers index.html for an unknown path: `json()` then throws, as wanted.
        const data = (await response.json()) as SurahData;
        if (data.surah !== surah || !Array.isArray(data.ayahs)) throw new Error(`bad surah file ${surah}`);
        return data;
      });
      pending.catch(() => cache.delete(surah));
      cache.set(surah, pending);
    }
    return pending;
  };
}
