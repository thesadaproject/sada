import { useState } from "react";
import { useTranslation } from "react-i18next";
import { type Session } from "../api";
import { Btn, Field, inputClass } from "@sada/ui";

/** Où lire les pages légales : le site public, dans la langue de l'interface quand elle existe. */
const SITE = "https://sadakhutbah.org";
const PAGES = {
  fr: { mentions: "/mentions-legales/", donnees: "/confidentialite/", cookies: "/cookies/" },
  en: { mentions: "/en/legal-notice/", donnees: "/en/privacy/", cookies: "/en/cookies/" },
};

export default function Login({ onLogin }: { onLogin: (s: Session) => void }) {
  const { t, i18n } = useTranslation();
  const pages = PAGES[i18n.language === "en" ? "en" : "fr"];
  const [erreur, setErreur] = useState("");
  const [envoi, setEnvoi] = useState(false);

  const envoyer = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setErreur("");
    setEnvoi(true);
    const formulaire = e.currentTarget;
    const saisie = new FormData(formulaire);
    try {
      const { pre } = await fetch("/api/v1/login-challenge", { credentials: "same-origin" }).then((r) => r.json());
      const corps = new URLSearchParams(saisie as unknown as Record<string, string>);
      corps.set("pre", pre);
      const r = await fetch("/api/v1/login", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: corps,
        credentials: "same-origin",
      });
      if (!r.ok) {
        setErreur(t(r.status === 429 ? "login.locked" : "login.bad"));
        return;
      }
      onLogin((await r.json()) as Session);
    } finally {
      setEnvoi(false);
    }
  };

  return (
    <div className="flex min-h-dvh items-center justify-center px-4 py-10">
      <div className="w-full max-w-[400px]">
        <div className="mb-5 text-center">
          <img src="/sada-mark-encre.svg" alt="" width="167" height="64" className="mx-auto mb-3 h-[64px] w-auto" />
          <p className="font-serif text-[2rem] leading-none text-deeper">{t("app.name")}</p>
        </div>
        <form onSubmit={envoyer} className="rounded-[10px] border border-line bg-white p-6.5">
          <h1 className="mb-4 font-serif text-[1.55rem] font-normal text-deeper">{t("login.title")}</h1>
          <div className="grid gap-3.5">
            <Field label={t("login.user")}>
              <input name="username" autoComplete="username" required className={inputClass} />
            </Field>
            <Field label={t("login.password")}>
              <input name="password" type="password" autoComplete="current-password" required className={inputClass} />
            </Field>
            {erreur && <p className="rounded-lg bg-err-bg px-3 py-2 text-[0.9rem] text-[#7a1f20]">{erreur}</p>}
            <Btn type="submit" disabled={envoi}>{t("login.submit")}</Btn>
          </div>
        </form>
        {/* Information sur les cookies : seuls des cookies techniques sont posés (pas de bandeau à valider). */}
        <p className="mt-4 text-center text-[0.85rem] leading-relaxed text-muted">
          {t("login.legalNote")}{" "}
          <a className="underline decoration-line underline-offset-4 hover:text-deep" href={SITE + pages.cookies} target="_blank" rel="noreferrer">
            {t("login.legalCookies")}
          </a>
          {" · "}
          <a className="underline decoration-line underline-offset-4 hover:text-deep" href={SITE + pages.mentions} target="_blank" rel="noreferrer">
            {t("login.legalMentions")}
          </a>
          {" · "}
          <a className="underline decoration-line underline-offset-4 hover:text-deep" href={SITE + pages.donnees} target="_blank" rel="noreferrer">
            {t("login.legalData")}
          </a>
        </p>
      </div>
    </div>
  );
}
