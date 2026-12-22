import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import { en } from "./locales/en";
import { fr } from "./locales/fr";

export const LANGUAGES = [
  { code: "fr", label: "Français", dir: "ltr" },
  { code: "en", label: "English", dir: "ltr" },
];

/** i18n key of an audit action: the server stores “live.commande”, the label lives in
 *  `audit.action_live_commande`. One rule, used by every screen that shows the log. */
export function auditActionKey(action: string) {
  return `audit.action_${action.replace(/\./g, "_").replace(/-/g, "_")}`;
}

const choisi = typeof localStorage !== "undefined" ? localStorage.getItem("sada.lang") : null;

i18n.use(initReactI18next).init({
  resources: { fr: { translation: fr }, en: { translation: en } },
  lng: choisi ?? "fr",
  fallbackLng: "fr",
  interpolation: { escapeValue: false },
  // Repli global : une clé absente des deux langues ne s'affiche jamais telle quelle
  // (« clips.kinds.modele ») ; on rend le repli local s'il existe, sinon le dernier segment lisible.
  // En développement, la clé manquante est signalée en console pour qu'on la traduise.
  parseMissingKeyHandler: (cle: string, repli?: string) => {
    if (import.meta.env.DEV) console.warn(`i18n : clé manquante « ${cle} »`);
    return repli ?? (cle.split(".").pop() ?? "").replace(/_/g, " ");
  },
});

export function setLanguage(code: string) {
  i18n.changeLanguage(code);
  localStorage.setItem("sada.lang", code);
  const lang = LANGUAGES.find((l) => l.code === code);
  document.documentElement.lang = code;
  document.documentElement.dir = lang?.dir ?? "ltr";
}

export default i18n;
