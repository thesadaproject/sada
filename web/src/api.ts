/** JSON API client of the back-office. One rule: no session = back to sign-in. */
import i18n from "./i18n";
export type Session = {
  user: { id: number; name: string; role: string; role_label: string; permissions: string[];
          must_change_password?: boolean; operator?: boolean };
  /** null until a mosque is chosen (hosted mode never opens one by itself). */
  mosque: { id: number; slug: string; name: string; timezone: string; logo: string;
            needs_onboarding?: boolean } | null;
  mosques?: MosqueChoice[];
  /** The operator is inside a mosque as support: every action is audited. */
  support?: boolean;
  csrf: string;
  /** Deployed image tag (main-<run>-<sha>), "dev" outside CI builds. */
  version?: string;
  counts?: { pending: number; failed?: number; tarawih?: number };
};

/** A mosque as the operator's platform screens show it: the orchestrator token never in clear. */
export type PlatformMosque = { id: number; slug: string; name: string; orchestrator_url: string;
                               orchestrator_token: string; has_token: boolean };
export type MosqueChoice = { id: number; slug: string; name: string; access: "member" | "support" };

export type ScreenReceiver = {
  id: number | string;
  name: string;
  online: boolean;
  last_seen: string | null;
  user_agent: string | null;
  audio: boolean;
  idle: "prayer_times" | "black";
  created_at: string;
  watching: boolean;
};

/** Error carrying the HTTP status and the server message, to display it as-is. */
export class ApiError extends Error {
  status: number;
  code?: string;
  constructor(status: number, message: string, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

let surExpiration: (() => void) | null = null;
export function onUnauthorized(fn: () => void) {
  surExpiration = fn;
}

// Session anti-replay token: the server requires it on every write (`X-CSRF`).
let jeton = "";
export function setCsrf(valeur: string) {
  jeton = valeur;
}
export function csrf(): string {
  return jeton;
}

async function demande<T>(chemin: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("X-Sada-Lang", i18n.language || "fr");
  const r = await fetch(`/api/v1${chemin}`, { credentials: "same-origin", ...init, headers });
  if (r.status === 401) {
    surExpiration?.();
    throw new ApiError(401, "connexion requise");
  }
  const json = (r.headers.get("content-type") || "").includes("json") ? await r.json().catch(() => null) : null;
  if (!r.ok) {
    const message = (json && (json.message || json.error)) || `${r.status} ${r.statusText}`;
    throw new ApiError(r.status, message, json?.code);
  }
  return json as T;
}

/** Write: same client, with the session token in a header. */
function ecrire<T>(methode: string, chemin: string, corps?: unknown): Promise<T> {
  return demande<T>(chemin, {
    method: methode,
    headers: { "Content-Type": "application/json", "X-CSRF": jeton },
    body: corps === undefined ? undefined : JSON.stringify(corps),
  });
}

/** A schedule event as the server returns it. */
export type AgendaEvent = {
  id: string; kind: string; kind_label: string; title: string; speaker: string; series: string;
  session: number | null; next_session: number | null; max_min: number | null; publish: boolean;
  mode: "once" | "weekly"; date: string; time: string; weekday: string; after: string; offset_min: number;
  next: string; past: boolean;
};
export type EventsList = {
  items: AgendaEvent[]; total: number; kinds: Record<string, string>;
  weekdays: string[]; prayers: string[]; today: string; replays_missing: number;
};
/** A planned session whose time has passed with no live nor video: its replay is waiting. */
export type PendingReplay = {
  key: string; event: string; day: string; time: string; kind: string; kind_label: string;
  title: string; speaker: string; series: string; session: number | null;
};
export type ReplaysList = { items: PendingReplay[]; total: number };

/** Event form: flat fields, as text (the server reads them back as-is). */
export type EventForm = Record<
  "kind" | "title" | "speaker" | "series" | "session" | "max_min" | "publish" | "mode" | "date" | "time" | "weekday" | "after" | "offset_min",
  string
>;

/** One processing run after the live: transcription, then the clips. The server sends stable
 *  keys (`etat`) and free data (label, dates, error), never interface text. */
export type Traitement = {
  run: string; session: number; label: string; date: string;
  etat: "attente" | "en_cours" | "termine" | "echec";
  debut: string | null; fin: string | null; erreur: string | null;
  /** Current pipeline stage (`audio`, `transcribe`...) and when it started; null outside a run. */
  step?: string | null; step_at?: string | null;
};
export type TraitementsList = { items: Traitement[]; actif: boolean };

/** Metadata of an off-air recording imported from a file (the file itself is the body). */
export type VideoImport = {
  filename: string; kind: string; title: string; speaker: string; series: string;
  session_no: string; date: string;
  /** The planned session the video is the replay of (`uid@YYYY-MM-DD`): one at most. */
  replay?: string;
};

/** Branding options of a video: what is shown, the texts, timings and the logo's place. */
export type HabillageOptions = {
  intro_on: boolean; title: string; subtitle: string; intro_s: number;
  lower_on: boolean; speaker: string; role: string; lower_at: number; lower_s: number;
  logo_on: boolean; logo_pos: "tl" | "tr" | "bl" | "br"; logo_size: "s" | "m" | "l"; logo_opacity: number;
  bar_on: boolean;
  outro_on: boolean; outro_text: string; outro_link: string; outro_s: number;
};

/** Completeness of one subtitle track: `complete` only when the whole sermon is known in that language. */
export type TrackState = { done: number; total: number; complete: boolean };
/** Background completion of the subtitle tracks (translations missing from an older session). */
export type TranslationJob = {
  status: "" | "en_cours" | "pret" | "echec";
  progress: number; error: string; started_at: string; finished_at: string;
};

export type Habillage = {
  options: HabillageOptions;
  status: "" | "en_cours" | "pret" | "echec";
  progress: number; error: string; started_at: string; finished_at: string; duration_s: number | null;
  video_ready: boolean; video_v: number; size_mb: number | null; preview_ready: boolean; preview_v: number;
  /** Langues des .srt alignés sur la vidéo habillée (aucune tant qu'elle n'est pas rendue). */
  subtitles: string[];
  /** Complétude de chaque piste : une piste partielle reste téléchargeable, l'écran le dit. */
  subtitles_state: Record<string, TrackState>;
  translation: TranslationJob;
  has_source: boolean; has_logo: boolean; can_edit: boolean; mosque: string;
  /** seconds of silence cut before the first words (0: nothing cut) */
  silence_cut_s?: number;
  colors: { green: string; gold: string };
};

/** Search across sessions: one entry per session, its matching passages (word, verse or meaning). */
export type SearchHit = {
  type: "word" | "verse" | "semantic";
  start: number;
  lang: string;
  score: number;
  snippet: { text: string; hit: boolean }[];
  verse?: { surah: number; ayah: number; name_ar: string; name: string; name_en: string; name_fr: string };
};
export type SearchResult = {
  id: number; label: string; title: string; speaker: string; date: string | null; kind: string; hits: SearchHit[];
};
export type SearchResponse = { q: string; results: SearchResult[]; semantic: boolean };

export const api = {
  session: () => demande<Session>("/session"),
  logout: () => ecrire<{ ok: boolean }>("POST", "/logout"),
  selectMosque: (mosque_id: number) => ecrire<Session>("POST", "/mosques/select", { mosque_id }),
  leaveMosque: () => ecrire<Session>("POST", "/mosques/leave"),
  dashboard: () => demande<any>("/dashboard"),
  /** Control room: live state, commands, scenes and the health of the two monitors. */
  regie: () => demande<any>("/live/regie"),
  regieMute: (muted: boolean) => ecrire<{ ok: boolean; muted: boolean; mic_muted: boolean }>("POST", "/live/regie/mute", { muted }),
  /** Any scene, built-in or `custom:<slug>`, with the transition shown in the control room. */
  regieScene: (scene: string, transition?: string) => ecrire<any>("POST", "/live/regie/scene", { scene, ...(transition ? { transition } : {}) }),
  /** Asks the Sada Studio for its picture (renewed while the monitor is open), or gives the request back. */
  regiePreview: (on: boolean) => ecrire<{ ok: boolean; requested: boolean; expires_in?: number }>("POST", "/live/regie/preview", { on }),
  regieTransition: (mode: string) => ecrire<any>("POST", "/live/regie/transition", { mode }),
  /** Shows, hides or edits an overlay (qr, banner, logo): the patch is merged on the server. */
  regieOverlay: (kind: string, patch: Record<string, unknown>) => ecrire<any>("PATCH", `/live/regie/overlays/${kind}`, patch),
  /** Studio devices (pairing, list, incidents, schedule) — see docs/studio-devices.md. */
  studioDevices: () => demande<any>("/studio/devices"),
  /** Read-only Sada Screen receivers managed by the current mosque. */
  screenDevices: () => demande<{ screens: ScreenReceiver[] }>("/screen/devices"),
  screenPair: (user_code: string, name?: string) =>
    ecrire<{ screen: ScreenReceiver }>("POST", "/screen/devices/pair",
      { user_code, ...(name?.trim() ? { name: name.trim() } : {}) }),
  screenUpdate: (id: number | string, changes: { name?: string; audio?: boolean; idle?: ScreenReceiver["idle"] }) =>
    ecrire<{ screen: ScreenReceiver }>("PATCH", `/screen/devices/${encodeURIComponent(id)}`, changes),
  screenRevoke: (id: number | string) =>
    ecrire<{ revoked: boolean }>("POST", `/screen/devices/${encodeURIComponent(id)}/revoke`),
  /** Show the Studio's numeric Qur'an position on screens during a live. */
  saveRecitationScreens: (enabled: boolean) =>
    ecrire<{ ok: boolean; recitation_screens: boolean }>("PUT", "/settings/recitation-screens", { enabled }),
  /** French captions of the khutba on paired screens, and who transcribes ("local" | "gladia"). */
  saveCaptions: (captions: { enabled: boolean; engine: string; automatic: boolean; remote_translation: boolean }) =>
    ecrire<{ ok: boolean }>("PUT", "/settings/captions-screens", captions),
  /** Choose Arabic-only or Arabic + French live recitation subtitles for Sada Studio. */
  saveRecitationTranslation: (translation: "ar" | "ar_fr") =>
    ecrire<{ ok: boolean; recitation_translation: "ar" | "ar_fr" }>(
      "PUT", "/settings/recitation-translation", { translation },
    ),
  /** The Sada Studio's installers (latest release), per system; `page` when GitHub could not be read. */
  studioDownload: () => demande<{ version: string | null; page: string; assets: Record<"windows" | "mac_arm64" | "mac_x64" | "linux", string | null> }>("/studio/download"),
  studioPair: (user_code: string, name: string) =>
    ecrire<{ ok: boolean; message: string }>("POST", "/studio/devices/pair", { user_code, name }),
  studioRename: (id: number, name: string) => ecrire<{ ok: boolean; message: string }>("PATCH", `/studio/devices/${id}`, { name }),
  studioRevoke: (id: number) => ecrire<{ ok: boolean; message: string }>("POST", `/studio/devices/${id}/revoke`),
  studioRotate: (id: number) => ecrire<{ ok: boolean; message: string }>("POST", `/studio/devices/${id}/rotate`),
  studioTakeover: () => ecrire<{ ok: boolean; message: string }>("POST", "/live/studio/takeover", { confirm: true }),
  studioAlertPrefs: (body: { email?: string; subscribed?: boolean }) =>
    ecrire<{ ok: boolean; message: string }>("PUT", "/studio/alerts/preferences", body),
  /** Is the mosque on the air right now? One flag, served from the status snapshot (top bar). */
  liveIndicator: () => demande<{ on: boolean }>("/live/indicator"),
  /** Runs after the live, newest first (ten at most). Absent backend: the call answers 404 and the
   *  panel stays hidden. */
  traitements: () => demande<TraitementsList>("/traitements"),
  relancerTraitement: (run: string, session: number) =>
    ecrire<{ ok: boolean; message: string }>("POST", "/traitements/relancer", { run, session }),
  /** Search, filter and paging are done by the server: the list grows over the years. */
  sermons: (opts: { q?: string; mois?: string; pending?: boolean; limit?: number; offset?: number; kind?: string } = {}) => {
    const p = new URLSearchParams();
    if (opts.kind) p.set("kind", opts.kind);
    if (opts.q) p.set("q", opts.q);
    if (opts.mois) p.set("mois", opts.mois);
    if (opts.pending) p.set("pending", "1");
    if (opts.limit) p.set("limit", String(opts.limit));
    if (opts.offset) p.set("offset", String(opts.offset));
    const qs = p.toString();
    return demande<{ items: any[]; total: number; count: number; offset: number; pending: number }>(
      `/sermons${qs ? `?${qs}` : ""}`);
  },
  /** The months that contain khutbas: the period picker is based on them. */
  sermonsMois: (kind = "") => demande<{ items: { mois: string; n: number }[] }>(`/sermons/mois${kind ? `?kind=${kind}` : ""}`),
  sermon: (id: number) => demande<any>(`/sermons/${id}`),
  tarawihNight: (id: number) => demande<any>(`/tarawih/nights/${id}`),
  search: (q: string, limit = 20) => demande<SearchResponse>(`/search?${new URLSearchParams({ q, limit: String(limit) })}`),
  clips: (status = "", limit = 20, offset = 0) => {
    const p = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (status) p.set("status", status);
    return demande<{ items: any[]; tabs: string[]; counts: Record<string, number>; total: number }>(`/clips?${p}`);
  },
  clip: (id: number) => demande<any>(`/clips/${id}`),
  publications: () => demande<any>("/publications"),
  settings: () => demande<any>("/settings"),
  users: () => demande<any>("/users"),
  audit: (page = 0, taille = 25, action = "") =>
    demande<{ items: any[]; total: number; actions: string[] }>(
      `/audit?limit=${taille}&offset=${page * taille}${action ? `&action=${encodeURIComponent(action)}` : ""}`),
  /** Dars and conference schedule (file read by the orchestrator). */
  events: () => demande<EventsList>("/events"),
  folders: (path = "") => demande<any>(`/platform/folders${path ? `?path=${encodeURIComponent(path)}` : ""}`),
  /** The installation's own settings (operator only), opened without any mosque. */
  platform: () => demande<any>("/platform/settings"),
  /** Every mosque with its orchestrator connection (token masked), for the operator's picker. */
  platformMosques: () => demande<{ mosques: PlatformMosque[] }>("/platform/mosques"),

  // Writes
  liveCommande: (cmd: string, corps: Record<string, string> = {}) => ecrire<any>("POST", `/live/${cmd}`, corps),
  importer: (run = "") => ecrire<any>("POST", "/import", { run }),
  decision: (cid: number, decision: string, reason = "") => ecrire<any>("POST", `/clips/${cid}/decision`, { decision, reason }),
  regenerer: (cid: number) => ecrire<any>("POST", `/clips/${cid}/regenerate`),
  /** Clip chosen by hand on the khutba video (bounds in session time, seconds). */
  creerClip: (kid: number, start: number, end: number, kind: string, title: string) =>
    ecrire<{ id: number; message: string }>("POST", `/sermons/${kid}/clips`,
      { start: start.toFixed(2), end: end.toFixed(2), kind, title }),
  bornesClip: (cid: number, start: number, end: number, title: string) =>
    ecrire<any>("POST", `/clips/${cid}/bounds`, { start: start.toFixed(2), end: end.toFixed(2), title }),
  publier: (cid: number, connector: string, caption = "") =>
    ecrire<any>("POST", `/clips/${cid}/publish`, { connector, caption }),
  correction: (kid: number, seg: number, field: string, value: string) =>
    ecrire<any>("POST", `/sermons/${kid}/revisions`, { seg: String(seg), field, value }),
  ajouterSousTitre: (kid: number, start: number, end: number, text: string) =>
    ecrire<any>("POST", `/sermons/${kid}/subtitles`, { start: String(start), end: String(end), text }),
  retirerSousTitre: (kid: number, sid: number) => ecrire<any>("POST", `/sermons/${kid}/subtitles/${sid}/delete`),
  habillage: (kid: number) => demande<Habillage>(`/sermons/${kid}/habillage`),
  /** État des pistes (complétude + traduction de fond) : ce que l'écran interroge pendant l'attente. */
  etatSousTitres: (kid: number) =>
    demande<{ languages: Record<string, TrackState>; translation: TranslationJob }>(
      `/sermons/${kid}/habillage/sous-titres`),
  /** Traduit en fond les passages manquants ; rend la main aussitôt (l'état suit par sondage). */
  traduireSousTitres: (kid: number) =>
    ecrire<Habillage & { message: string }>("POST", `/sermons/${kid}/habillage/sous-titres`),
  habillageApercu: (kid: number, options: HabillageOptions) =>
    ecrire<Habillage & { message: string }>("POST", `/sermons/${kid}/habillage/apercu`, { options }),
  habillageLancer: (kid: number, options: HabillageOptions) =>
    ecrire<Habillage & { message: string }>("POST", `/sermons/${kid}/habillage`, { options }),
  intervenant: (kid: number, imam_id: string, speaker: string) =>
    ecrire<any>("POST", `/sermons/${kid}/speaker`, { imam_id, speaker }),
  motDePasse: (current: string, nouveau: string, confirm: string) =>
    ecrire<any>("POST", "/account/password", { current, new: nouveau, confirm }),
  creerCompte: (corps: Record<string, string>) => ecrire<any>("POST", "/users", corps),
  majCompte: (id: number, corps: Record<string, string>) => ecrire<any>("PATCH", `/users/${id}`, corps),
  mdpCompte: (id: number, password: string) => ecrire<any>("POST", `/users/${id}/password`, { password }),
  reglagesMosquee: (corps: Record<string, string>) => ecrire<any>("PATCH", "/settings/mosque", corps),
  adresseInstance: (public_url: string) => ecrire<any>("PUT", "/platform/public-url", { public_url }),
  modele: (corps: Record<string, string>) => ecrire<any>("PUT", "/platform/model", corps),
  transcription: (corps: Record<string, string>) => ecrire<any>("PUT", "/platform/transcription", corps),
  testerTranscription: () => ecrire<{ ok: boolean; message: string }>("POST", "/platform/transcription/test"),
  dossiers: (corps: Record<string, string>) => ecrire<any>("PUT", "/platform/folders", corps),
  /** Orchestrator of one mosque: sending the mask back keeps the stored token. */
  orchestrateur: (mid: number, url: string, token: string) =>
    ecrire<{ ok: boolean; message: string; mosque: PlatformMosque }>("PUT", `/platform/mosques/${mid}/orchestrator`, { url, token }),
  tarawih: (corps: Record<string, unknown>) => ecrire<any>("PUT", "/settings/tarawih", corps),
  /** Prayer times: the source and its options, a calculated preview (nothing saved), the Mawaqit deduction. */
  prayerSave: (corps: Record<string, unknown>) => ecrire<any>("PUT", "/settings/prayer", corps),
  prayerIdentity: (corps: { accent: string; accent2: string; show_logo: boolean }) =>
    ecrire<any>("PUT", "/settings/prayer/identity", corps),
  prayerPreview: (calc: Record<string, unknown>, month: string) => ecrire<any>("POST", "/settings/prayer/preview", { calc, month }),
  prayerDeduce: (mawaqit_url: string) => ecrire<any>("POST", "/settings/prayer/deduce", { mawaqit_url }),
  prayerDays: (month: string) => demande<any>(`/settings/prayer/days?month=${encodeURIComponent(month)}`),
  prayerDaysSave: (month: string, days: Record<string, string>[]) => ecrire<any>("PUT", "/settings/prayer/days", { month, days }),
  prayerImport: (csv: string) => ecrire<any>("POST", "/settings/prayer/import", { csv }),
  /** The year as a CSV file, downloaded by the browser (the session cookie authorises it). */
  prayerExportUrl: (year: number) => `/api/v1/settings/prayer/export?year=${year}`,
  /** A PDF calendar or a CSV of a period, as a file to save: a refusal comes back as a readable message
   *  (an anchor would save the error as if it were the file). */
  prayerExport: async (q: Record<string, string>): Promise<{ blob: Blob; nom: string }> => {
    const r = await fetch(`/api/v1/settings/prayer/export?${new URLSearchParams(q)}`, {
      credentials: "same-origin", headers: { "X-Sada-Lang": i18n.language || "fr" },
    });
    if (r.status === 401) { surExpiration?.(); throw new ApiError(401, "connexion requise"); }
    if (!r.ok) {
      const json = await r.json().catch(() => null);
      throw new ApiError(r.status, (json && (json.message || json.error)) || `${r.status} ${r.statusText}`);
    }
    const nom = /filename="([^"]+)"/.exec(r.headers.get("content-disposition") || "")?.[1] ?? `prayer-times.${q.format}`;
    return { blob: await r.blob(), nom };
  },
  traitement: (clips: string, enabled: boolean) =>
    ecrire<any>("PUT", "/settings/processing", { clips, enabled: enabled ? "1" : "0" }),
  testerModele: () => ecrire<any>("POST", "/platform/model/test"),
  creerEvenement: (corps: EventForm) => ecrire<{ ok: boolean; message: string; id: string }>("POST", "/events", corps),
  majEvenement: (id: string, corps: EventForm) =>
    ecrire<{ ok: boolean; message: string; id: string }>("PUT", `/events/${encodeURIComponent(id)}`, corps),
  replays: (day?: string) => demande<ReplaysList>(`/replays${day ? `?day=${encodeURIComponent(day)}` : ""}`),
  checkReplays: () => ecrire<{ ok: boolean; message: string }>("POST", "/replays/sweep"),
  markNotHeld: (event: string, day: string) =>
    ecrire<{ ok: boolean }>("POST", `/replays/${encodeURIComponent(event)}/${day}/skip`),
  reopenSession: (event: string, day: string) =>
    ecrire<{ ok: boolean }>("POST", `/replays/${encodeURIComponent(event)}/${day}/reopen`),
  supprimerEvenement: (id: string) =>
    ecrire<{ ok: boolean; message: string }>("DELETE", `/events/${encodeURIComponent(id)}`),
  /** Logo: multipart upload (the browser sets the Content-Type header itself). */
  envoyerLogo: (fichier: File) => {
    const corps = new FormData();
    corps.append("logo", fichier);
    return demande<{ ok: boolean; message: string; logo: string }>("/settings/logo", {
      method: "POST",
      headers: { "X-CSRF": jeton },
      body: corps,
    });
  },
  retirerLogo: () => ecrire<{ ok: boolean; message: string }>("DELETE", "/settings/logo"),
  /** Recorded video (off-air camera), sent in chunks of at most 80 MB: the Cloudflare proxy refuses a
   *  request body over 100 MB or longer than 100 s. Each chunk goes to the offset the server already
   *  holds, so a network cut resumes where it stopped (the offset is read back from the server).
   *  `annuler()` aborts and discards the partial upload. Progress counts bytes confirmed + in flight. */
  importerVideo: (fichier: File, meta: VideoImport, progression: (pct: number) => void) => {
    let courant: XMLHttpRequest | null = null;
    let annule = false;
    let id = "";
    const entetes = { "X-CSRF": jeton, "X-Sada-Lang": i18n.language || "fr" };
    const morceau = (offset: number, fin: number, base: number) =>
      new Promise<{ status: number; json: any }>((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        courant = xhr;
        xhr.open("PUT", `/api/v1/imports/video/uploads/${id}?offset=${offset}`);
        xhr.setRequestHeader("Content-Type", "application/octet-stream");
        for (const [k, v] of Object.entries(entetes)) xhr.setRequestHeader(k, v);
        xhr.upload.onprogress = (e) => {
          if (e.lengthComputable) progression(Math.min(99, Math.round(((base + e.loaded) / fichier.size) * 100)));
        };
        xhr.onload = () => {
          let json: any = null;
          try { json = JSON.parse(xhr.responseText); } catch { /* the status speaks */ }
          resolve({ status: xhr.status, json });
        };
        xhr.onerror = () => reject(new ApiError(0, ""));
        xhr.onabort = () => reject(new ApiError(0, ""));
        xhr.send(fichier.slice(offset, fin));
      });
    const promesse = (async () => {
      const ouverture = await ecrire<{ id: string; chunk: number }>("POST", "/imports/video/uploads", {
        filename: fichier.name, kind: meta.kind, title: meta.title, speaker: meta.speaker,
        series: meta.series, date: meta.date, session_no: meta.session_no || "", size: String(fichier.size),
        replay: meta.replay || "",
      });
      id = ouverture.id;
      const pas = Math.min(ouverture.chunk || 80 * 1024 * 1024, 90 * 1024 * 1024);
      let offset = 0;
      let echecs = 0;
      while (offset < fichier.size) {
        if (annule) throw new ApiError(0, "");
        const fin = Math.min(offset + pas, fichier.size);
        try {
          const r = await morceau(offset, fin, offset);
          if (r.status >= 200 && r.status < 300) { offset = r.json.received; echecs = 0; continue; }
          if (r.status === 409) { offset = r.json.received; continue; }
          if (r.status === 401) surExpiration?.();
          if (r.status < 500 && r.status !== 408 && r.status !== 429) {
            throw new ApiError(r.status, (r.json && (r.json.message || r.json.error)) || `${r.status}`);
          }
          throw new ApiError(0, "");
        } catch (e) {
          if (annule || !(e instanceof ApiError) || e.status !== 0 || ++echecs > 6) throw e;
          await new Promise((ok) => setTimeout(ok, Math.min(30000, 1000 * 2 ** echecs)));
          const etat = await demande<{ received: number }>(`/imports/video/uploads/${id}`).catch(() => null);
          if (etat) offset = etat.received;
        }
      }
      progression(100);
      return ecrire<{ ok: boolean; message: string; run: string }>("POST", `/imports/video/uploads/${id}/complete`);
    })();
    promesse.catch(() => {
      if (id) void ecrire("DELETE", `/imports/video/uploads/${id}`).catch(() => undefined);
    });
    const annuler = () => { annule = true; courant?.abort(); };
    return { annuler, promesse };
  },
  /** Connector credentials: a secret left empty or masked keeps its stored value server-side. */
  saveConnector: (key: string, enabled: boolean, values: Record<string, string>) =>
    ecrire<any>("POST", `/settings/connectors/${key}`, { ...values, enabled: enabled ? "1" : "0" }),
  saveNotifications: (body: Record<string, string>) => ecrire<any>("PUT", "/settings/notifications", body),
  destinations: (targets: Array<{ id?: number; label: string; url: string; enabled: boolean }>) =>
    ecrire<any>("PUT", "/settings/live", { targets }),
  /** Broadcast quality of the mosque: height (720|1080), video_kbps ("" = recommended), fps (25|30). */
  saveQuality: (q: { height: string; video_kbps: string; fps: string }) => ecrire<any>("PUT", "/settings/quality", q),
  /** Video input: a camera address, or "a computer pushes its picture" (the relay's address is built server-side). */
  saveInput: (mode: string, url: string) => ecrire<any>("PUT", "/settings/input", { mode, url }),
  /** Replays bucket (S3 / R2): the secret comes back masked, sending the mask keeps it. */
  stockage: (v: Record<string, any>) => ecrire<any>("PUT", "/platform/storage", v),
  testStockage: (v: Record<string, any>) =>
    ecrire<{ ok: boolean; detail: string }>("POST", "/platform/storage/test", v),
  /** Texts of the live screens (slates): {écran: {champ: texte}}, an empty field means "default". */
  ecrans: (screens: Record<string, Record<string, string>>) => ecrire<any>("PUT", "/settings/screens", { screens }),
  /** Common template texts: the mosque's Arabic lines, never a text invented by the application. */
  variablesEcran: (variables: Record<string, string>) =>
    ecrire<any>("PUT", "/settings/screens/variables", { variables }),
  /** Multipart import of an `ecrans.html` template: the server checks it, keeps it, applies its texts. */
  importerGabarit: (fichier: File) => {
    const corps = new FormData();
    corps.append("file", fichier);
    return demande<any>("/settings/screens/import", {
      method: "POST",
      headers: { "X-CSRF": jeton },
      body: corps,
    });
  },
  /** PNG of one screen, drawn by the engine with the texts currently typed (not saved yet). */
  apercuEcran: async (screen: string, screens: Record<string, Record<string, string>>) => {
    const r = await fetch("/api/v1/settings/screens/preview", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF": jeton },
      body: JSON.stringify({ screen, screens }),
    });
    if (!r.ok) {
      const j = await r.json().catch(() => null);
      throw new ApiError(r.status, (j && (j.message || j.error)) || `${r.status} ${r.statusText}`);
    }
    return URL.createObjectURL(await r.blob());
  },
  /** The wizard is offered once: completing or skipping it records the choice. */
  onboardingDone: (done = true) => ecrire<any>("PUT", "/settings/onboarding", { done }),
  /** The OBS stream key stops working (the picture comes from the Sada Studio). */
  revokeStreamKey: () => ecrire<{ ok: boolean; revoked: boolean }>("DELETE", "/settings/input/key"),
  testInput: (mode: string, url: string) =>
    ecrire<{ ok: boolean; detail: string; url: string }>("POST", "/settings/input/test", { mode, url }),
  testNotifications: () => ecrire<any>("POST", "/settings/notifications/test"),
};
