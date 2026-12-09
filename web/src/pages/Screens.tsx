import { useCallback, useState } from "react";
import type { FormEvent } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { api } from "../api";
import type { ApiError, ScreenReceiver } from "../api";
import { BusyBtn } from "../BusyBtn";
import { useConfirm } from "../confirmContext";
import { useFenced } from "../fenced";
import { Btn, Card, Field, Kicker, inputClass } from "@sada/ui";
import { currentSession } from "../session";
import { usePolling } from "../usePolling";

type ScreenList = { screens: ScreenReceiver[] };
type Message = { ok: boolean; text: string } | null;
type Rename = { id: string | number; name: string } | null;

function depuis(value: string | null, t: TFunction): string {
  if (!value) return t("screens.never");
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return t("screens.never");
  const seconds = Math.max(0, (Date.now() - timestamp) / 1000);
  if (seconds < 90) return t("screens.justNow");
  if (seconds < 5400) return t("screens.minutesAgo", { n: Math.round(seconds / 60) });
  if (seconds < 172800) return t("screens.hoursAgo", { n: Math.round(seconds / 3600) });
  return t("screens.daysAgo", { n: Math.round(seconds / 86400) });
}

function codeNormalise(value: string): string {
  const code = value.replace(/[\s-]/g, "").toUpperCase();
  return code.length === 8 ? `${code.slice(0, 4)}-${code.slice(4)}` : "";
}

function erreurEcran(error: unknown, t: TFunction): string {
  const apiError = error as Partial<ApiError> | null;
  const code = apiError?.code;
  if (code === "unknown_code" || code === "already_used" || code === "name_taken" ||
      code === "expired" || code === "name_required") {
    return t(`screens.errors.${code}`);
  }
  if (code === "rate_limited" || apiError?.status === 429) return t("screens.errors.rate_limited");
  if (error instanceof Error && error.message) return error.message;
  return t("screens.errors.requestFailed");
}

function agentCourt(userAgent: string | null): string {
  if (!userAgent) return "";
  const compact = userAgent.replace(/\s+/g, " ").trim();
  return compact.length > 64 ? `${compact.slice(0, 61)}…` : compact;
}

export default function Screens() {
  const { t } = useTranslation();
  const confirm = useConfirm();
  const [loadError, setLoadError] = useState(false);
  const [message, setMessage] = useState<Message>(null);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [rename, setRename] = useState<Rename>(null);
  const { data, enCours, reload, run } = useFenced<ScreenList>(api.screenDevices);
  const mosqueName = currentSession()?.mosque?.name ?? "";

  const charger = useCallback(async () => {
    try {
      const loaded = await reload();
      if (loaded) setLoadError(false);
    } catch {
      setLoadError(true);
    }
  }, [reload]);
  usePolling(charger, 5_000);

  async function modifier(id: string | number, key: string, changes: { name?: string; audio?: boolean; idle?: ScreenReceiver["idle"] }) {
    setMessage(null);
    const res = await run(`screen:${id}:${key}`, () => api.screenUpdate(id, changes), {
      apply: (list) => ({
        ...list,
        screens: list.screens.map((screen) => screen.id === id ? { ...screen, ...changes } : screen),
      }),
    });
    if (res.ok) setMessage({ ok: true, text: t("screens.saved") });
    else if (!res.skipped) setMessage({ ok: false, text: erreurEcran(res.error, t) });
    await charger();
    return res.ok;
  }

  async function ajouter(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const userCode = codeNormalise(code);
    if (!userCode) return;
    setMessage(null);
    const res = await run("screen:pair", () => api.screenPair(userCode, name));
    if (res.ok) {
      setCode("");
      setName("");
      setMessage({ ok: true, text: t("screens.paired") });
    } else if (!res.skipped) {
      setMessage({ ok: false, text: erreurEcran(res.error, t) });
    }
    await charger();
  }

  async function revoquer(screen: ScreenReceiver) {
    if (!(await confirm({
      message: t("screens.revokeConfirm", { name: screen.name }),
      action: t("screens.revoke"),
    }))) return;
    setMessage(null);
    const id = screen.id;
    const res = await run(`screen:${id}:revoke`, () => api.screenRevoke(id));
    if (res.ok) setMessage({ ok: true, text: t("screens.revoked") });
    else if (!res.skipped) setMessage({ ok: false, text: erreurEcran(res.error, t) });
    await charger();
  }

  if (loadError && !data) {
    return (
      <div role="alert" className="grid justify-items-start gap-3 text-muted">
        <p className="m-0">{t("screens.errors.requestFailed")}</p>
        <Btn variante="ghost" onClick={() => void charger()}>{t("screens.retry")}</Btn>
      </div>
    );
  }
  if (!data) return <p className="text-muted">{t("common.loading")}</p>;

  return (
    <div className="grid gap-4">
      <header>
        <h1 className="m-0 font-serif text-[2.1rem] font-normal leading-[1.1] text-deeper">{t("screens.title")}</h1>
        <p className="mt-1 mb-0 max-w-[60ch] text-muted">{t("screens.intro", { mosque: mosqueName })}</p>
      </header>

      {message && (
        <p role="status" className={`m-0 text-[0.95rem] ${message.ok ? "text-green" : "text-[#7f2122]"}`}>
          {message.text}
        </p>
      )}
      {loadError && <p role="status" className="m-0 text-[0.88rem] text-[#7f2122]">{t("screens.errors.requestFailed")}</p>}

      <Card>
        <Kicker>{t("screens.setupTitle")}</Kicker>
        <p className="m-0 text-[0.92rem] text-muted">{t("screens.setup")}</p>
      </Card>

      <Card>
        <Kicker>{t("screens.pairTitle")}</Kicker>
        <form className="grid gap-3 sm:grid-cols-[minmax(0,12rem)_minmax(0,1fr)_auto] sm:items-end" onSubmit={(e) => void ajouter(e)}>
          <Field label={t("screens.code")}>
            <input
              className={`${inputClass} font-mono uppercase tracking-[0.15em]`}
              value={code}
              maxLength={16}
              autoComplete="off"
              spellCheck={false}
              placeholder="ABCD-2345"
              onChange={(e) => setCode(e.target.value.toUpperCase())}
            />
          </Field>
          <Field label={t("screens.name")}>
            <input
              className={inputClass}
              value={name}
              maxLength={60}
              placeholder={t("screens.namePlaceholder")}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          <BusyBtn type="submit" busy={!!enCours("screen:pair")} disabled={codeNormalise(code).length !== 9}>
            {t("screens.pair")}
          </BusyBtn>
        </form>
      </Card>

      <Card>
        <Kicker>{t("screens.list")}</Kicker>
        {data.screens.length === 0 && <p className="m-0 text-muted">{t("screens.none")}</p>}
        <ul className="m-0 grid list-none gap-4 p-0">
          {data.screens.map((screen) => {
            const id = String(screen.id);
            const busyAudio = !!enCours(`screen:${id}:audio`);
            const busyIdle = !!enCours(`screen:${id}:idle`);
            const busyRename = !!enCours(`screen:${id}:rename-save`);
            const busyRevoke = !!enCours(`screen:${id}:revoke`);
            const shortAgent = agentCourt(screen.user_agent);
            return (
              <li key={id} className="grid gap-2 border-b border-line pb-4 last:border-b-0 last:pb-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span aria-hidden className={`inline-block size-2.5 rounded-full ${screen.online ? "bg-green" : "bg-dot-off"}`} />
                  {rename?.id === screen.id ? (
                    <form
                      className="flex flex-wrap items-center gap-2"
                      onSubmit={(e) => {
                        e.preventDefault();
                        const nextName = rename.name.trim();
                        if (!nextName) {
                          setMessage({ ok: false, text: t("screens.errors.name_required") });
                          return;
                        }
                        void modifier(screen.id, "rename-save", { name: nextName })
                          .then((ok) => { if (ok) setRename(null); });
                      }}
                    >
                      <input
                        className={`${inputClass} !py-1.5`}
                        value={rename.name}
                        maxLength={60}
                        autoFocus
                        aria-label={t("screens.name")}
                        onChange={(e) => setRename({ id: screen.id, name: e.target.value })}
                      />
                      <BusyBtn type="submit" busy={busyRename} disabled={!rename.name.trim()}>{t("screens.save")}</BusyBtn>
                      <Btn variante="ghost" onClick={() => setRename(null)}>{t("screens.cancel")}</Btn>
                    </form>
                  ) : (
                    <strong className="text-[1.05rem]">{screen.name}</strong>
                  )}
                  <span className="rounded bg-paper-2 px-1.5 py-0.5 text-[0.78rem] font-semibold">
                    {screen.watching ? t("screens.watching") : screen.online ? t("screens.online") : t("screens.offline")}
                  </span>
                </div>
                <p className="m-0 text-[0.88rem] text-muted">
                  {t("screens.lastSeen", { when: depuis(screen.last_seen, t) })}
                  {screen.user_agent && <> · <span title={screen.user_agent}>{t("screens.userAgent", { agent: shortAgent })}</span></>}
                </p>
                <div className="grid gap-1">
                  <label className="flex items-center gap-2 text-[0.92rem]">
                    <input
                      type="checkbox"
                      checked={screen.audio}
                      disabled={busyAudio}
                      aria-busy={busyAudio || undefined}
                      onChange={(e) => void modifier(screen.id, "audio", { audio: e.target.checked })}
                    />
                    {t("screens.audio")}
                    {busyAudio && <span aria-hidden className="inline-block size-3 animate-spin rounded-full border-2 border-current border-r-transparent" />}
                  </label>
                  <p className="m-0 text-[0.82rem] text-muted">{t("screens.audioHint")}</p>
                </div>
                <Field label={t("screens.idle")}>
                  <select
                    className={inputClass}
                    value={screen.idle}
                    disabled={busyIdle}
                    aria-busy={busyIdle || undefined}
                    onChange={(e) => void modifier(screen.id, "idle", { idle: e.target.value as ScreenReceiver["idle"] })}
                  >
                    <option value="prayer_times">{t("screens.prayerTimes")}</option>
                    <option value="black">{t("screens.black")}</option>
                  </select>
                </Field>
                <div className="flex flex-wrap gap-2">
                  <BusyBtn
                    variante="ghost"
                    className="min-h-9 px-3 py-1 text-[0.88rem]"
                    busy={busyRename}
                    onClick={() => setRename({ id: screen.id, name: screen.name })}
                  >
                    {t("screens.rename")}
                  </BusyBtn>
                  <BusyBtn
                    variante="dangerGhost"
                    className="min-h-9 px-3 py-1 text-[0.88rem]"
                    busy={busyRevoke}
                    onClick={() => void revoquer(screen)}
                  >
                    {t("screens.revoke")}
                  </BusyBtn>
                </div>
              </li>
            );
          })}
        </ul>
      </Card>
    </div>
  );
}
