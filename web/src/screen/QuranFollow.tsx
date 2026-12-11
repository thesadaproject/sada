import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import "@fontsource/amiri-quran/arabic-400.css";
import type { RecitationPosition } from "./api";
import {
  BASMALA,
  SAJDA_SIGN,
  ayahMarker,
  createSurahLoader,
  displayWord,
  firstVisibleLine,
  fitFontSize,
  isSajda,
  resolveView,
  type LoadSurah,
  type RecitationView,
  type SurahData,
} from "./quran";

const defaultLoader = createSurahLoader();
const RETRY_MS = 3000;

// Sizes of the current ayah in px on a 1080 px high panel, scaled with its height. The floor stays readable
// from about 5 m on a 55" TV; a longer ayah scrolls instead of shrinking further.
const MAX_SIZE = 112;
const MIN_SIZE = 68;
// Amiri Quran's ink sits low in a CSS line box (measured on every word: about 0.7em above its centre and
// 1.3em below at the 99th percentile). Text is raised by NUDGE (-top-[0.3em]) so that clipping the window on
// whole lines cuts neither the kasra of the last line nor lets the marks of a hidden line show.
const LINE_RATIO = 2.1;

// A word is the same box in every state; only colours change, so the highlight never moves a line.
const WORD =
  "relative isolate inline-block transition-colors duration-200 before:absolute before:-inset-x-[0.1em] " +
  "before:top-[0.4em] before:-bottom-[0.15em] before:-z-10 before:rounded-[0.3em] before:transition-colors " +
  "before:duration-200 data-[state=active]:text-leaf data-[state=active]:before:bg-leaf/20 " +
  "data-[state=past]:text-night-ink/65";

const NEIGHBOR =
  "relative -top-[0.3em] m-0 text-center text-balance font-quran text-[4.6cqh] leading-[2.1] [word-spacing:0.1em]";

function Neighbor({ ayah, words, sajda, className }: { ayah: number; words: string[]; sajda: boolean; className: string }) {
  return (
    <p className={`${NEIGHBOR} ${className}`}>
      {words.map(displayWord).join(" ")}
      {" "}
      {ayahMarker(ayah)}
      {sajda && ` ${SAJDA_SIGN}`}
    </p>
  );
}

/** Follows `position` in the Qur'an: previous ayah, current ayah with the recited word, next ayah. `null`
 *  fades the panel out. It fills its parent, which must have a height. */
export default function QuranFollow({
  position,
  loadSurah = defaultLoader,
  className = "",
}: {
  position: RecitationPosition | null;
  loadSurah?: LoadSurah;
  className?: string;
}) {
  const { t } = useTranslation();
  const [data, setData] = useState<SurahData | null>(null);
  const wanted = position?.surah ?? null;

  useEffect(() => {
    if (wanted === null) return;
    let alive = true;
    let timer = 0;
    const load = () => {
      loadSurah(wanted).then(
        (loaded) => alive && setData(loaded),
        () => {
          if (alive) timer = window.setTimeout(load, RETRY_MS);
        },
      );
    };
    load();
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [wanted, loadSurah]);

  // The last frame stays on screen while the panel fades out, and while the next surah loads.
  const fresh = useMemo(() => resolveView(data, position), [data, position]);
  const [held, setHeld] = useState<RecitationView | null>(null);
  if (fresh && fresh !== held) setHeld(fresh);
  const view = fresh ?? held;
  const visible = position !== null && view !== null;

  const rootRef = useRef<HTMLElement>(null);
  const areaRef = useRef<HTMLDivElement>(null);
  const windowRef = useRef<HTMLDivElement>(null);
  const textRef = useRef<HTMLParagraphElement>(null);
  const lines = useRef({ height: 0, total: 1, visible: 1 });
  const shownAyah = useRef("");
  const [layout, setLayout] = useState(0); // bumped when the room or the font changes

  useEffect(() => {
    let alive = true;
    const bump = () => {
      if (alive) setLayout((n) => n + 1);
    };
    void document.fonts?.load('64px "Amiri Quran"', "ا").then(bump, () => {});
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(bump);
    if (areaRef.current) observer?.observe(areaRef.current);
    return () => {
      alive = false;
      observer?.disconnect();
    };
  }, []);

  const ayahKey = view ? `${view.surah}:${view.ayah}` : "";
  const activeIndex = view?.activeIndex ?? 0;
  // The congregation prostrates with the imam at the end of a sajda ayah: the screen says so ahead, and louder on
  // its last word, for those who cannot follow the Arabic or hear the takbir well.
  const sajda = view !== null && isSajda(view.surah, view.ayah);
  const sajdaNow = sajda && view !== null && activeIndex === view.words.length - 1;

  // Size the ayah to its room (once per ayah), then bring the line of the recited word into view.
  useLayoutEffect(() => {
    const text = textRef.current;
    const area = areaRef.current;
    const frame = windowRef.current;
    const root = rootRef.current;
    if (!ayahKey || !text || !area || !frame || !root) return;
    const unit = root.clientHeight / 1080;
    const available = area.clientHeight;
    const apply = (size: number) => {
      text.style.fontSize = `${size}px`;
      text.style.lineHeight = `${Math.round(size * LINE_RATIO)}px`;
      return text.offsetHeight;
    };
    const size = fitFontSize(apply, { min: MIN_SIZE * unit, max: MAX_SIZE * unit, step: 4, available });
    const total = apply(size);
    const height = Math.round(size * LINE_RATIO);
    const visibleLines = Math.max(1, Math.floor(available / height));
    lines.current = { height, total: Math.max(1, Math.round(total / height)), visible: visibleLines };
    frame.style.height = `${Math.min(lines.current.total, visibleLines) * height}px`;
  }, [ayahKey, layout]);

  useLayoutEffect(() => {
    const text = textRef.current;
    const word = text?.querySelector<HTMLElement>('[data-state="active"]');
    const { height, total, visible: count } = lines.current;
    if (!text || !word || !height) return;
    const first = firstVisibleLine(Math.round(word.offsetTop / height), total, count);
    // A new ayah appears in place; only the move within one ayah is animated.
    text.style.transition = shownAyah.current === ayahKey ? "" : "none";
    text.style.transform = `translateY(${-first * height}px)`;
    shownAyah.current = ayahKey;
  }, [ayahKey, activeIndex, layout]);

  const word = (token: string, index: number) => (
    <span
      className={WORD}
      data-word={index + 1}
      data-state={index === activeIndex ? "active" : index < activeIndex ? "past" : "next"}
    >
      {displayWord(token)}
    </span>
  );

  return (
    <section
      ref={rootRef}
      data-testid="quran-follow"
      data-visible={visible}
      aria-hidden={!visible}
      aria-label={view ? `${t("screen.quranPanel")} : ${view.nameTranslit} ${view.surah}:${view.ayah}` : undefined}
      className={`flex size-full flex-col overflow-hidden bg-night px-[3cqw] py-[2.5cqh] text-night-ink select-none [container-type:size] [&>*]:transition-opacity [&>*]:duration-700 ${
        visible ? "" : "[&>*]:opacity-0"
      } ${className}`}
    >
      <header dir="rtl" className="flex shrink-0 items-center justify-between gap-6 border-b border-white/10 pb-[1cqh]">
        <p lang="ar" data-testid="quran-surah-ar" className="relative -top-[0.25em] m-0 font-quran text-[5cqh] leading-[8cqh] text-leaf">
          {view && t("screen.quranSurahAr", { name: view.nameAr })}
        </p>
        <p dir="ltr" className="m-0 flex items-baseline gap-4 whitespace-nowrap">
          <span className="font-serif text-[4cqh] text-night-ink">{view?.nameTranslit}</span>
          <span data-testid="quran-ref" className="text-[3.6cqh] font-semibold tabular-nums text-leaf">
            {view && `${view.surah}:${view.ayah}`}
          </span>
        </p>
      </header>

      {/* Fixed-height slots: a change of ayah never moves the current one's room. */}
      <div dir="rtl" lang="ar" data-testid="quran-prev" className="my-[1.5cqh] flex h-[9.66cqh] shrink-0 flex-col justify-end overflow-hidden">
        {view?.prev && <Neighbor {...view.prev} sajda={isSajda(view.surah, view.prev.ayah)} className="text-night-ink/45" />}
        {view?.basmala && <p className={`${NEIGHBOR} text-leaf/70`}>{BASMALA.join(" ")}</p>}
      </div>

      <div ref={areaRef} className="relative min-h-0 flex-1">
        <div ref={windowRef} data-testid="quran-window" className="absolute inset-x-0 top-1/2 -translate-y-1/2 overflow-hidden">
          <p
            ref={textRef}
            dir="rtl"
            lang="ar"
            data-testid="quran-current"
            className="relative -top-[0.3em] m-0 px-[0.15em] text-center text-balance font-quran transition-transform duration-500 ease-out [word-spacing:0.12em]"
          >
            {view?.words.map((token, index) => {
              const last = index === view.words.length - 1;
              return last ? (
                // The ayah number never wraps alone onto a line of its own.
                <span key={index} className="whitespace-nowrap">
                  {word(token, index)} <span className="text-leaf">{ayahMarker(view.ayah)}</span>
                  {sajda && <span className="text-leaf"> {SAJDA_SIGN}</span>}
                </span>
              ) : (
                <span key={index}>{word(token, index)} </span>
              );
            })}
          </p>
        </div>
      </div>

      <div dir="rtl" lang="ar" data-testid="quran-next" className="my-[1.5cqh] h-[9.66cqh] shrink-0 overflow-hidden">
        {sajda ? (
          // What comes after this ayah is the prostration, not the next ayah: said in its place.
          <div className="flex h-full items-center justify-center">
            <p
              data-testid="quran-sajda"
              data-now={sajdaNow}
              className={`m-0 flex items-center gap-[1.6cqh] rounded-full border border-leaf/60 px-[3cqh] py-[0.8cqh] text-[3.2cqh] leading-[5cqh] font-semibold whitespace-nowrap transition-colors duration-300 ${
                sajdaNow ? "bg-leaf text-night" : "text-leaf"
              }`}
            >
              <span aria-hidden className="relative -top-[0.3em] font-quran text-[4cqh] leading-none">
                {SAJDA_SIGN}
              </span>
              <span lang="ar" className="relative -top-[0.3em] font-quran text-[3.6cqh] leading-none">
                {t("screen.quranSajdaAr")}
              </span>
              <span aria-hidden>·</span>
              <span dir="ltr">{t("screen.quranSajda")}</span>
            </p>
          </div>
        ) : (
          <>
            {view?.next && <Neighbor {...view.next} sajda={isSajda(view.surah, view.next.ayah)} className="text-night-ink/35" />}
            {view && !view.next && <p className="m-0 text-center text-[3cqh] leading-[9.66cqh] text-leaf/40">✦ ✦ ✦</p>}
          </>
        )}
      </div>
    </section>
  );
}
