import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { SubtitleQueue } from "./subtitleQueue";
import type { ShownCaption } from "./useCaptions";

function size(length: number): string {
  if (length <= 160) return "text-[4.8vmin]";
  if (length <= 300) return "text-[4vmin]";
  return "text-[3.3vmin]";
}

/** The khutba's captions as film subtitles, at the bottom of the full picture: people watch the imam.
 *  A plain translucent box, no blur and no animation: weak TV boxes draw it over a video. */
export default function CaptionsSubtitles({ captions }: { captions: ShownCaption[] }) {
  const { t } = useTranslation();
  const [queue] = useState(() => new SubtitleQueue());
  const [lines, setLines] = useState<ShownCaption[]>([]);
  useEffect(() => {
    let timer: number | undefined;
    const look = () => {
      const { lines: now, nextMs } = queue.update(captions, Date.now());
      setLines(now);
      if (nextMs !== null) timer = window.setTimeout(look, nextMs);
    };
    look();
    return () => window.clearTimeout(timer);
  }, [queue, captions]);
  const newest = lines.at(-1);
  if (!newest) return null;
  // A verse comes from the published translation, not from a machine.
  const machine = lines.some((c) => !c.ref);
  const length = lines.reduce((n, c) => n + c.text.length, 0);
  return (
    <section
      lang="fr"
      aria-label={t("screen.captionsPanel")}
      className="absolute inset-x-0 bottom-[4vh] flex justify-center px-[5vw]"
    >
      <div className="max-w-[86vw] rounded-lg bg-black/80 px-[2.4vw] py-[1.4vh] text-center text-white">
        <div aria-live="polite">
          {lines.map((c) => (
            <p
              key={c.seq}
              data-newest={c === newest || undefined}
              className={`m-0 leading-[1.3] font-semibold text-balance ${size(length)}`}
            >
              {c.text}
            </p>
          ))}
        </div>
        <p className="m-0 mt-[0.6vh] text-[2.2vmin] text-white/65">
          {newest.ref && (
            <span className="text-leaf">{t("screen.captionsVerse", { ref: newest.ref })}</span>
          )}
          {newest.ref && machine && " · "}
          {machine && "Traduction automatique"}
        </p>
      </div>
    </section>
  );
}
