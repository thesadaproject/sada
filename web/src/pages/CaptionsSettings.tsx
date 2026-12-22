import { useTranslation } from "react-i18next";
import { Field, inputClass } from "@sada/ui";

export type CaptionsView = {
  enabled: boolean;
  engine: string;
  automatic: boolean;
  remote_translation: boolean;
  remote_available: boolean;
  state: string;
};

const STATES = ["off", "starting", "downloading", "local", "studio", "remote", "fallback", "untranslated", "unavailable"];

/** French captions of the khutba: on or off, and whether the sound may leave the machine. */
export default function CaptionsSettings({
  captions,
  values,
  onChange,
}: {
  captions?: CaptionsView;
  values: Record<string, string>;
  onChange: (key: string, value: string) => void;
}) {
  const { t } = useTranslation();
  const on = values.captions_screens === "1";
  const remote = values.captions_engine === "gladia";
  const automatic = values.captions_automatic === "1";
  const available = Boolean(captions?.remote_available);
  const state = captions && STATES.includes(captions.state) ? captions.state : "off";
  return (
    <div className="grid gap-2">
      <label className="flex items-start gap-2 text-[0.9rem]">
        <input
          type="checkbox"
          className="mt-1"
          checked={on}
          onChange={(e) => onChange("captions_screens", e.target.checked ? "1" : "0")}
        />
        <span>
          <strong>{t("settings.captionsScreens")}</strong>
          <span className="block text-[0.82rem] text-muted">{t("settings.captionsScreensHelp")}</span>
          {captions?.enabled && (
            <span role="status" className="block text-[0.82rem]">{t(`settings.captionsState.${state}`)}</span>
          )}
        </span>
      </label>
      {on && (
        <div className="grid gap-2 pl-6">
          <Field label={t("settings.captionsShown")} aide={t("settings.captionsShownHelp")}>
            <select
              className={`${inputClass} max-w-[22rem]`}
              aria-label={t("settings.captionsShown")}
              value={automatic ? "1" : "0"}
              onChange={(e) => onChange("captions_automatic", e.target.value)}
            >
              <option value="0">{t("settings.captionsShownSure")}</option>
              <option value="1">{t("settings.captionsShownAutomatic")}</option>
            </select>
          </Field>
          <Field label={t("settings.captionsEngine")} aide={available || remote ? undefined : t("settings.captionsNoKey")}>
            <select
              className={`${inputClass} max-w-[22rem]`}
              aria-label={t("settings.captionsEngine")}
              value={values.captions_engine}
              onChange={(e) => onChange("captions_engine", e.target.value)}
            >
              <option value="local">{t("settings.captionsEngineLocal")}</option>
              <option value="gladia" disabled={!available}>{t("settings.captionsEngineGladia")}</option>
            </select>
          </Field>
          {remote && (
            <>
              <div role="alert" className="rounded-md border border-line p-3 text-[0.85rem]">
                <p className="m-0">{t("settings.captionsRemoteNotice")}</p>
                <p lang="ar" dir="rtl" className="sada-arabe m-0 mt-1">{t("settings.captionsRemoteNoticeAr")}</p>
              </div>
              {automatic && <label className="flex items-start gap-2 text-[0.85rem]">
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={values.captions_remote_translation === "1"}
                  onChange={(e) => onChange("captions_remote_translation", e.target.checked ? "1" : "0")}
                />
                <span>{t("settings.captionsRemoteTranslation")}</span>
              </label>}
            </>
          )}
        </div>
      )}
    </div>
  );
}
