import { useEffect, useState } from 'react';
import { api, type Clip, type HabillageState, type Job, type Mosque, type SadaStatus, type Video } from './api';
import { Btn, Card, Field, inputClass, Kicker, Logo, Pill, Table, Tabs, tdClass, Title } from '@sada/ui';

const STATUT_JOB: Record<string, { statut: string; label: string }> = {
  pending: { statut: 'attente', label: 'En attente' },
  running: { statut: 'en_cours', label: 'En cours' },
  done: { statut: 'termine', label: 'Terminé' },
  failed: { statut: 'echec', label: 'Échec' },
};

const STATUT_CLIP: Record<string, { statut: string; label: string }> = {
  pending: { statut: 'a_valider', label: 'À valider' },
  kept: { statut: 'valide', label: 'Validé' },
  rejected: { statut: 'rejete', label: 'Rejeté' },
  published: { statut: 'publie', label: 'Publié' },
};

export default function App() {
  const [mosques, setMosques] = useState<Mosque[]>([]);
  const [videos, setVideos] = useState<Video[]>([]);
  const [selectedVideoId, setSelectedVideoId] = useState<number | null>(null);
  const [habillage, setHabillage] = useState<HabillageState | null>(null);
  const [clips, setClips] = useState<Clip[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [previewTick, setPreviewTick] = useState(0);
  const [hasPreview, setHasPreview] = useState(false);
  const [status, setStatus] = useState<string>('');
  const [onglet, setOnglet] = useState<string>('habillage');

  // Formulaire mosquée
  const [mosqueName, setMosqueName] = useState('');
  const [mosqueColor, setMosqueColor] = useState('#1B4332');

  // Formulaire upload
  const [uploadMosqueId, setUploadMosqueId] = useState<string>('');
  const [uploadTitle, setUploadTitle] = useState('');
  const [uploadSpeaker, setUploadSpeaker] = useState('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);

  // Formulaire clip
  const [clipTitle, setClipTitle] = useState('');
  const [clipStart, setClipStart] = useState('0');
  const [clipEnd, setClipEnd] = useState('30');

  // Connexion instance Sadā
  const [sada, setSada] = useState<SadaStatus | null>(null);
  const [sadaUrl, setSadaUrl] = useState('');
  const [sadaUser, setSadaUser] = useState('');
  const [sadaPass, setSadaPass] = useState('');
  const [sadaConnecting, setSadaConnecting] = useState(false);
  const [sadaKind, setSadaKind] = useState('dars');

  const refreshBase = async () => {
    const [mRes, vRes, jRes, sRes] = await Promise.all([
      api.listMosques(),
      api.listVideos(),
      api.listJobs(),
      api.sadaStatus().catch(() => null),
    ]);
    setMosques(mRes.items);
    setVideos(vRes.items);
    setJobs(jRes.items);
    if (sRes) setSada(sRes);
    if (mRes.items.length > 0 && !uploadMosqueId) setUploadMosqueId(String(mRes.items[0].id));
    if (vRes.items.length > 0 && selectedVideoId === null) setSelectedVideoId(vRes.items[0].id);
  };

  const refreshVideoDetails = async (vid: number) => {
    const [h, cRes] = await Promise.all([api.getHabillage(vid), api.listClips(vid)]);
    setHabillage(h);
    setClips(cRes.items);
  };

  useEffect(() => {
    refreshBase().catch((e) => setStatus(String(e)));
  }, []);

  useEffect(() => {
    if (selectedVideoId !== null) {
      setHasPreview(false);
      refreshVideoDetails(selectedVideoId).catch((e) => setStatus(String(e)));
    }
  }, [selectedVideoId]);

  useEffect(() => {
    const active = jobs.some((j) => j.status === 'pending' || j.status === 'running');
    if (!active) return;
    const t = setInterval(() => {
      api.listJobs().then((r) => setJobs(r.items)).catch(() => {});
    }, 1500);
    return () => clearInterval(t);
  }, [jobs]);

  const selectedVideo = videos.find((v) => v.id === selectedVideoId) ?? null;
  const opts = (habillage?.options ?? {}) as Record<string, string>;
  const setOpt = (cle: string, val: string) => {
    if (!habillage) return;
    setHabillage({ ...habillage, options: { ...habillage.options, [cle]: val } });
  };

  const handleCreateMosque = async () => {
    if (!mosqueName.trim()) return;
    await api.createMosque(mosqueName.trim(), mosqueColor);
    setMosqueName('');
    await refreshBase();
    setStatus('Mosquée ajoutée.');
  };

  const handleUpload = async () => {
    if (!uploadFile || !uploadTitle.trim() || !uploadMosqueId) return;
    setUploading(true);
    try {
      const v = await api.uploadVideo(Number(uploadMosqueId), uploadTitle.trim(), uploadSpeaker.trim(), uploadFile);
      setUploadTitle('');
      setUploadSpeaker('');
      setUploadFile(null);
      await refreshBase();
      setSelectedVideoId(v.id);
      setStatus(`Vidéo « ${v.title} » importée.`);
    } catch (e) {
      setStatus(String(e));
    } finally {
      setUploading(false);
    }
  };

  const handleSaveHabillage = async () => {
    if (!selectedVideoId || !habillage) return;
    const updated = await api.saveHabillage(selectedVideoId, habillage.options);
    setHabillage(updated);
    setStatus('Habillage enregistré.');
  };

  const handlePreview = async () => {
    if (!selectedVideoId) return;
    setStatus('Génération de l’aperçu…');
    try {
      await api.previewHabillage(selectedVideoId);
      setHasPreview(true);
      setPreviewTick((t) => t + 1);
      setStatus('Aperçu mis à jour.');
    } catch (e) {
      setStatus(String(e));
    }
  };

  const handleRenderHabillage = async () => {
    if (!selectedVideoId) return;
    const job = await api.renderHabillage(selectedVideoId);
    setJobs((prev) => [job, ...prev]);
    setStatus(`Rendu habillage lancé (tâche #${job.id}).`);
  };

  const handleCreateClip = async () => {
    if (!selectedVideoId || !clipTitle.trim()) return;
    await api.createClip(selectedVideoId, clipTitle.trim(), Number(clipStart), Number(clipEnd));
    setClipTitle('');
    await refreshVideoDetails(selectedVideoId);
    setStatus('Clip ajouté.');
  };

  const handleClipDecision = async (clip: Clip, next: string) => {
    await api.patchClip(clip.id, { decision: next });
    if (selectedVideoId) await refreshVideoDetails(selectedVideoId);
  };

  const handleRenderClip = async (clipId: number) => {
    const job = await api.renderClip(clipId);
    setJobs((prev) => [job, ...prev]);
    setStatus(`Rendu clip lancé (tâche #${job.id}).`);
  };

  const handleDeleteClip = async (clipId: number) => {
    await api.deleteClip(clipId);
    if (selectedVideoId) await refreshVideoDetails(selectedVideoId);
  };

  const handleSadaConnect = async () => {
    if (!sadaUrl.trim() || !sadaUser.trim() || !sadaPass) return;
    setSadaConnecting(true);
    try {
      const res = await api.sadaConnect(sadaUrl.trim(), sadaUser.trim(), sadaPass);
      setSada(res);
      setSadaPass('');
      setStatus(`Connecté à ${res.url}.`);
    } catch (e) {
      setStatus(String(e));
    } finally {
      setSadaConnecting(false);
    }
  };

  const handleSadaSelectMosque = async (mosqueId: number) => {
    try {
      const res = await api.sadaSelectMosque(mosqueId);
      setSada(res);
      setStatus('Mosquée sélectionnée sur Sadā.');
    } catch (e) {
      setStatus(String(e));
    }
  };

  const handleSadaDisconnect = async () => {
    try {
      const res = await api.sadaDisconnect();
      setSada(res);
      setStatus('Déconnecté de Sadā.');
    } catch (e) {
      setStatus(String(e));
    }
  };

  const handleSadaUploadJob = async (jobId: number) => {
    const selectedVideo = videos.find((v) => v.id === selectedVideoId);
    try {
      const job = await api.sadaUpload({
        job_id: jobId,
        kind: sadaKind,
        title: selectedVideo?.title,
        speaker: selectedVideo?.speaker ?? undefined,
      });
      setJobs((prev) => [job, ...prev]);
      setStatus(`Téléversement vers Sadā lancé (tâche #${job.id}).`);
    } catch (e) {
      setStatus(String(e));
    }
  };

  const selectClass = `${inputClass} select-chevron`;

  return (
    <div className="min-h-screen bg-paper text-ink">
      <header className="border-b border-night-line bg-night text-night-ink">
        <div className="mx-auto flex max-w-[1200px] items-center justify-between gap-4 px-5 py-3.5">
          <div className="flex items-center gap-3.5">
            <Logo className="h-7 w-auto text-leaf" />
            <div className="h-5 w-px bg-night-line" aria-hidden="true" />
            <div>
              <p className="m-0 font-serif text-[1.25rem] leading-none text-white">
                Sadā <span className="text-night-muted">·</span> Clips &amp; Habillage
              </p>
              <p className="m-0 mt-0.5 text-[0.78rem] text-night-muted">
                Production vidéo des sermons
              </p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            {status && (
              <span className="rounded-full border border-night-line bg-white/5 px-3 py-1 text-[0.82rem] text-leaf">
                {status}
              </span>
            )}
            <Pill
              statut={sada?.connected ? 'valide' : 'termine'}
              label={
                sada?.connected
                  ? `Connecté · ${sada.mosque?.name || sada.url}`
                  : 'Autonome'
              }
            />
          </div>
        </div>
      </header>

      <main className="mx-auto grid max-w-[1200px] gap-5 px-5 py-6 md:grid-cols-[330px_minmax(0,1fr)]">
        {/* Colonne gauche : Instance Sadā, Mosquées & Vidéos */}
        <aside className="flex flex-col gap-5">
          <Card>
            <Kicker>Publication</Kicker>
            <Title>Instance Sadā</Title>
            {sada?.connected ? (
              <div className="mt-3 space-y-3">
                <div className="rounded-[8px] border border-line bg-paper/60 px-3 py-2 text-[0.88rem]">
                  <p className="m-0 font-semibold text-deeper">{sada.url}</p>
                  <p className="m-0 mt-0.5 text-[0.8rem] text-muted">
                    {sada.user?.name || sada.user?.username || 'Connecté'}
                    {sada.mosque?.name ? ` · ${sada.mosque.name}` : ''}
                  </p>
                </div>
                {sada.mosques.length > 1 && (
                  <Field label="Mosquée cible">
                    <select
                      className={selectClass}
                      value={sada.mosque?.id ? String(sada.mosque.id) : ''}
                      onChange={(e) => e.target.value && handleSadaSelectMosque(Number(e.target.value))}
                    >
                      <option value="">Choisir une mosquée</option>
                      {sada.mosques.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.name || `Mosquée #${m.id}`}
                        </option>
                      ))}
                    </select>
                  </Field>
                )}
                <Field label="Type d'envoi">
                  <select
                    className={selectClass}
                    value={sadaKind}
                    onChange={(e) => setSadaKind(e.target.value)}
                  >
                    <option value="dars">Dars / cours</option>
                    <option value="khutbah">Khutbah</option>
                  </select>
                </Field>
                <Btn variante="ghost" className="w-full" onClick={handleSadaDisconnect}>
                  Déconnecter
                </Btn>
              </div>
            ) : (
              <div className="mt-3 space-y-2.5">
                <Field label="Adresse de l'instance">
                  <input
                    className={inputClass}
                    placeholder="https://sada.exemple.fr"
                    value={sadaUrl}
                    onChange={(e) => setSadaUrl(e.target.value)}
                  />
                </Field>
                <Field label="Identifiant">
                  <input
                    className={inputClass}
                    placeholder="admin"
                    value={sadaUser}
                    onChange={(e) => setSadaUser(e.target.value)}
                  />
                </Field>
                <Field label="Mot de passe">
                  <input
                    type="password"
                    className={inputClass}
                    value={sadaPass}
                    onChange={(e) => setSadaPass(e.target.value)}
                  />
                </Field>
                <Btn
                  className="w-full"
                  disabled={sadaConnecting || !sadaUrl.trim() || !sadaUser.trim() || !sadaPass}
                  onClick={handleSadaConnect}
                >
                  {sadaConnecting ? 'Connexion…' : 'Connecter'}
                </Btn>
              </div>
            )}
          </Card>

          <Card>
            <Kicker>Identité</Kicker>
            <Title>Mosquées</Title>
            <div className="mt-3 space-y-2">
              {mosques.map((m) => (
                <div
                  key={m.id}
                  className="flex items-center justify-between rounded-[8px] border border-line bg-paper/60 px-3 py-2 text-[0.92rem]"
                >
                  <span className="font-semibold text-deeper">{m.name}</span>
                  <span className="flex items-center gap-1.5 text-[0.8rem] text-muted">
                    <span
                      className="inline-block h-3.5 w-3.5 rounded-full border border-line"
                      style={{ background: m.primary_color ?? '#1B4332' }}
                    />
                    {m.primary_color ?? '#1B4332'}
                  </span>
                </div>
              ))}
              {mosques.length === 0 && (
                <p className="m-0 text-[0.9rem] text-muted">Aucune mosquée enregistrée.</p>
              )}
            </div>
            <div className="mt-4 border-t border-line pt-4">
              <Field label="Nouvelle mosquée">
                <div className="flex gap-2">
                  <input
                    className={inputClass}
                    placeholder="Nom de la mosquée"
                    value={mosqueName}
                    onChange={(e) => setMosqueName(e.target.value)}
                  />
                  <input
                    type="color"
                    aria-label="Couleur principale"
                    className="h-[42px] w-12 shrink-0 cursor-pointer rounded-[8px] border border-line bg-white p-1"
                    value={mosqueColor}
                    onChange={(e) => setMosqueColor(e.target.value)}
                  />
                </div>
              </Field>
              <Btn variante="ghost" className="mt-2 w-full" onClick={handleCreateMosque}>
                Ajouter la mosquée
              </Btn>
            </div>
          </Card>

          <Card>
            <Kicker>Médiathèque</Kicker>
            <Title>Vidéos</Title>
            <div className="mt-3 space-y-2">
              {videos.map((v) => {
                const actif = v.id === selectedVideoId;
                return (
                  <button
                    key={v.id}
                    type="button"
                    onClick={() => setSelectedVideoId(v.id)}
                    className={`flex w-full cursor-pointer items-center justify-between rounded-[8px] border px-3 py-2.5 text-left transition-colors ${
                      actif
                        ? 'border-deep bg-paper-2 text-deeper'
                        : 'border-line bg-white text-ink hover:bg-paper'
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="truncate font-semibold">{v.title}</div>
                      <div className="text-[0.82rem] text-muted">
                        {v.speaker || 'Orateur non précisé'} · {v.duration_s ? `${v.duration_s.toFixed(1)} s` : '—'}
                      </div>
                    </div>
                    {actif && <Pill statut="valide" label="Active" />}
                  </button>
                );
              })}
              {videos.length === 0 && (
                <p className="m-0 text-[0.9rem] text-muted">Aucune vidéo importée.</p>
              )}
            </div>

            <div className="mt-4 space-y-3 border-t border-line pt-4">
              <Kicker>Importer un sermon</Kicker>
              <Field label="Mosquée">
                <select
                  className={selectClass}
                  value={uploadMosqueId}
                  onChange={(e) => setUploadMosqueId(e.target.value)}
                >
                  {mosques.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.name}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Titre">
                <input
                  className={inputClass}
                  placeholder="Ex. Sermon du vendredi"
                  value={uploadTitle}
                  onChange={(e) => setUploadTitle(e.target.value)}
                />
              </Field>
              <Field label="Orateur">
                <input
                  className={inputClass}
                  placeholder="Nom de l'imam"
                  value={uploadSpeaker}
                  onChange={(e) => setUploadSpeaker(e.target.value)}
                />
              </Field>
              <Field label="Fichier vidéo">
                <input
                  type="file"
                  accept="video/*"
                  className="block w-full text-[0.88rem] text-muted file:mr-3 file:rounded-[8px] file:border file:border-line file:bg-paper-2 file:px-3 file:py-1.5 file:font-semibold file:text-deep"
                  onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
                />
              </Field>
              <Btn
                variante="plein"
                className="w-full"
                onClick={handleUpload}
                disabled={uploading || !uploadFile || !uploadTitle.trim()}
              >
                {uploading ? 'Import en cours…' : 'Importer la vidéo'}
              </Btn>
            </div>
          </Card>
        </aside>

        {/* Colonne droite : Espace de travail */}
        <div className="flex min-w-0 flex-col gap-5">
          {selectedVideo ? (
            <>
              <Card className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <Kicker>Sermon sélectionné</Kicker>
                  <Title grand>{selectedVideo.title}</Title>
                  <p className="m-0 text-[0.92rem] text-muted">
                    {selectedVideo.speaker || 'Orateur non précisé'}
                    {selectedVideo.duration_s ? ` · ${selectedVideo.duration_s.toFixed(1)} s` : ''}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Btn variante="ghost" onClick={handlePreview}>
                    Aperçu JPG
                  </Btn>
                  <Btn variante="plein" onClick={handleRenderHabillage}>
                    Lancer le rendu MP4
                  </Btn>
                </div>
              </Card>

              <Tabs
                label="Sections de travail"
                valeur={onglet}
                onChange={setOnglet}
                items={[
                  { cle: 'habillage', label: 'Habillage' },
                  { cle: 'clips', label: `Clips (${clips.length})` },
                  { cle: 'jobs', label: `File de rendus (${jobs.length})` },
                ]}
              />

              {onglet === 'habillage' && habillage && (
                <Card>
                  <Kicker>Charte &amp; titrage</Kicker>
                  <Title>Habillage vidéo</Title>
                  <div className="mt-3 grid gap-3 sm:grid-cols-2">
                    <Field label="Modèle">
                      <select
                        className={selectClass}
                        value={opts.template ?? 'sobre'}
                        onChange={(e) => setOpt('template', e.target.value)}
                      >
                        <option value="sobre">Sobre</option>
                        <option value="mosquee">Mosquée</option>
                        <option value="editorial">Éditorial</option>
                      </select>
                    </Field>
                    <Field label="Orateur (bandeau)">
                      <input
                        className={inputClass}
                        value={opts.speaker ?? ''}
                        onChange={(e) => setOpt('speaker', e.target.value)}
                      />
                    </Field>
                    <Field label="Titre d’intro">
                      <input
                        className={inputClass}
                        value={opts.intro_title ?? ''}
                        onChange={(e) => setOpt('intro_title', e.target.value)}
                      />
                    </Field>
                    <Field label="Sous-titre d’intro">
                      <input
                        className={inputClass}
                        value={opts.intro_subtitle ?? ''}
                        onChange={(e) => setOpt('intro_subtitle', e.target.value)}
                      />
                    </Field>
                  </div>

                  <div className="mt-4 flex flex-wrap gap-2">
                    <Btn variante="plein" onClick={handleSaveHabillage}>
                      Enregistrer
                    </Btn>
                    <Btn variante="ghost" onClick={handlePreview}>
                      Actualiser l’aperçu
                    </Btn>
                    <Btn variante="leaf" onClick={handleRenderHabillage}>
                      Lancer le rendu MP4
                    </Btn>
                  </div>

                  {hasPreview && (
                    <div className="mt-4 overflow-hidden rounded-[10px] border border-line bg-night">
                      <img
                        className="block w-full"
                        src={`/api/videos/${selectedVideo.id}/habillage/apercu.jpg?t=${previewTick}`}
                        alt="Aperçu d'habillage"
                      />
                    </div>
                  )}
                </Card>
              )}

              {onglet === 'clips' && (
                <Card>
                  <Kicker>Découpage vertical</Kicker>
                  <Title>Clips ({clips.length})</Title>
                  <div className="mt-3 grid gap-3 sm:grid-cols-[1fr_110px_110px_auto] sm:items-end">
                    <Field label="Titre de l’extrait">
                      <input
                        className={inputClass}
                        placeholder="Ex. La constance dans l'épreuve"
                        value={clipTitle}
                        onChange={(e) => setClipTitle(e.target.value)}
                      />
                    </Field>
                    <Field label="Début (s)">
                      <input
                        type="number"
                        step="0.5"
                        className={inputClass}
                        value={clipStart}
                        onChange={(e) => setClipStart(e.target.value)}
                      />
                    </Field>
                    <Field label="Fin (s)">
                      <input
                        type="number"
                        step="0.5"
                        className={inputClass}
                        value={clipEnd}
                        onChange={(e) => setClipEnd(e.target.value)}
                      />
                    </Field>
                    <Btn variante="plein" onClick={handleCreateClip}>
                      Ajouter
                    </Btn>
                  </div>

                  <div className="mt-4 space-y-2.5">
                    {clips.map((c) => {
                      const meta = STATUT_CLIP[c.decision] ?? { statut: 'a_valider', label: c.decision };
                      return (
                        <div
                          key={c.id}
                          className="flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-line bg-paper/50 px-3.5 py-2.5"
                        >
                          <div>
                            <div className="font-semibold text-deeper">{c.title || `Clip #${c.id}`}</div>
                            <div className="text-[0.84rem] text-muted">
                              {c.start_s.toFixed(1)} s → {c.end_s.toFixed(1)} s ({(c.end_s - c.start_s).toFixed(1)} s)
                            </div>
                          </div>
                          <div className="flex flex-wrap items-center gap-2">
                            <Pill statut={meta.statut} label={meta.label} />
                            <Btn
                              variante="ghost"
                              className="min-h-9! px-3! py-1.5! text-[0.86rem]"
                              onClick={() => handleClipDecision(c, 'kept')}
                            >
                              Valider
                            </Btn>
                            <Btn
                              variante="plein"
                              className="min-h-9! px-3! py-1.5! text-[0.86rem]"
                              onClick={() => handleRenderClip(c.id)}
                            >
                              Rendre MP4
                            </Btn>
                            <Btn
                              variante="dangerGhost"
                              className="min-h-9! px-3! py-1.5! text-[0.86rem]"
                              onClick={() => handleDeleteClip(c.id)}
                            >
                              Supprimer
                            </Btn>
                          </div>
                        </div>
                      );
                    })}
                    {clips.length === 0 && (
                      <p className="m-0 text-[0.9rem] text-muted">Aucun clip défini pour cette vidéo.</p>
                    )}
                  </div>
                </Card>
              )}

              {onglet === 'jobs' && (
                <Card>
                  <Kicker>Exports vidéo</Kicker>
                  <Title>File de rendus</Title>
                  {jobs.length > 0 ? (
                    <Table entetes={['Tâche', 'Type', 'Statut', 'Sortie']}>
                      {jobs.map((j) => {
                        const meta = STATUT_JOB[j.status] ?? { statut: 'attente', label: j.status };
                        return (
                          <tr key={j.id}>
                            <td className={`${tdClass} font-semibold text-deeper`}>#{j.id}</td>
                            <td className={tdClass}>
                              {j.kind === 'habillage'
                                ? 'Habillage complet'
                                : j.kind === 'sada_upload'
                                  ? 'Téléversement Sadā'
                                  : 'Clip vertical'}{' '}
                              (cible #{j.target_id})
                            </td>
                            <td className={tdClass}>
                              <Pill statut={meta.statut} label={meta.label} />
                            </td>
                            <td className={tdClass}>
                              {j.status === 'done' && j.kind === 'sada_upload' && (
                                <span className="font-semibold text-deep">Envoyé sur Sadā</span>
                              )}
                              {j.status === 'done' && j.kind !== 'sada_upload' && (
                                <div className="flex flex-wrap items-center gap-3">
                                  <a
                                    href={`/api/jobs/${j.id}/download`}
                                    className="font-semibold text-deep underline underline-offset-2 hover:text-deeper"
                                  >
                                    Télécharger MP4
                                  </a>
                                  {sada?.connected && sada.mosque && (
                                    <Btn
                                      variante="ghost"
                                      className="min-h-8! px-2.5! py-1! text-[0.82rem]"
                                      onClick={() => handleSadaUploadJob(j.id)}
                                    >
                                      Téléverser sur Sadā
                                    </Btn>
                                  )}
                                </div>
                              )}
                              {j.status === 'failed' && (
                                <span className="text-[0.86rem] text-live">{j.error || 'Erreur'}</span>
                              )}
                              {(j.status === 'pending' || j.status === 'running') && (
                                <span className="text-[0.86rem] text-muted">En traitement…</span>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </Table>
                  ) : (
                    <p className="m-0 text-[0.9rem] text-muted">Aucun rendu lancé.</p>
                  )}
                </Card>
              )}
            </>
          ) : (
            <Card>
              <Kicker>Démarrage</Kicker>
              <Title>Sélectionnez ou importez une vidéo</Title>
              <p className="m-0 text-[0.95rem] text-muted">
                Importez un sermon depuis la colonne de gauche pour configurer son habillage Sadā et générer des clips.
              </p>
            </Card>
          )}
        </div>
      </main>
    </div>
  );
}
