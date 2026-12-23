import { useTranslation } from "react-i18next";
import type { ShownCaption } from "./useCaptions";

const SHOWN = 3;

/** Text sizes for the length of a sentence, on the panel's own scale: read from the back of the hall. */
function size(text: string): string {
  if (text.length <= 90) return "text-[7cqmin]";
  if (text.length <= 180) return "text-[5.6cqmin]";
  if (text.length <= 300) return "text-[4.6cqmin]";
  return "text-[3.8cqmin]";
}

/** The last sentences said, newest at the bottom and largest. No animation: the panel runs on weak TV boxes. */
export default function CaptionsPanel({ captions: all }: { captions: ShownCaption[] }) {
  const captions = all.slice(-SHOWN);
  const { t } = useTranslation();
  const newest = captions.length - 1;
  return (
    <section
      lang="fr"
      aria-label={t("screen.captionsPanel")}
      className="@container-[size] flex size-full flex-col bg-night px-[4%] py-[3%] text-night-ink"
    >
      <div
        aria-live="polite"
        className={`flex min-h-0 flex-1 flex-col gap-[3cqh] overflow-hidden ${
          captions.length === 0 ? "items-center justify-center text-center" : "justify-end"
        }`}
      >
        {captions.length === 0 && (
          <p className="m-0 text-[4cqmin] text-night-muted">{t("screen.captionsWaiting")}</p>
        )}
        {captions.map((c, i) => {
          const isNewest = i === newest;
          return (
            <p
              key={c.seq}
              data-newest={isNewest || undefined}
              className={`m-0 leading-[1.3] text-balance ${
                isNewest ? `font-semibold ${size(c.text)}` : "text-[3.4cqmin] text-night-muted"
              } ${c.kind === "verse" ? "border-l-4 border-leaf pl-[2%]" : ""}`}
            >
              {c.text}
              {c.ref && (
                <span className="mt-[1cqh] block text-[3cqmin] font-normal text-leaf">
                  {t("screen.captionsVerse", { ref: c.ref })}
                </span>
              )}
            </p>
          );
        })}
      </div>
      <p className="m-0 mt-[3cqh] shrink-0 border-t border-white/15 pt-[1.5cqh] text-[2.8cqmin] text-night-muted">
        Traduction automatique
      </p>
    </section>
  );
}
