import { useTranslation } from "react-i18next";
import type { ShownCaption } from "./useCaptions";

/** Two sentences share the subtitle only when they stay short together: the picture comes first. */
const TOGETHER_MAX = 150;

function size(length: number): string {
  if (length <= 160) return "text-[4.8vmin]";
  if (length <= 300) return "text-[4vmin]";
  return "text-[3.3vmin]";
}

/** The khutba's captions as film subtitles, at the bottom of the full picture: people watch the imam.
 *  A plain translucent box, no blur and no animation: weak TV boxes draw it over a video. */
export default function CaptionsSubtitles({ captions }: { captions: ShownCaption[] }) {
  const { t } = useTranslation();
  const [previous, newest] = [captions.at(-2), captions.at(-1)];
  if (!newest) return null;
  const both =
    previous?.kind === "speech" &&
    newest.kind === "speech" &&
    previous.text.length + newest.text.length <= TOGETHER_MAX;
  const lines = both ? [previous, newest] : [newest];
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
              className={`m-0 leading-[1.3] font-semibold text-balance ${size(newest.text.length)}`}
            >
              {c.text}
            </p>
          ))}
        </div>
        <p className="m-0 mt-[0.6vh] text-[2.2vmin] text-white/65">
          {newest.ref && (
            <span className="text-leaf">{t("screen.captionsVerse", { ref: newest.ref })} · </span>
          )}
          Traduction automatique
        </p>
      </div>
    </section>
  );
}
