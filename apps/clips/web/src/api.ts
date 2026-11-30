export interface Mosque {
  id: number;
  name: string;
  primary_color?: string | null;
  accent_color?: string | null;
}

export interface Video {
  id: number;
  mosque_id: number;
  title: string;
  speaker?: string | null;
  source_path: string;
  duration_s?: number | null;
  status: string;
}

export interface HabillageState {
  video_id: number;
  status: string;
  options: Record<string, unknown>;
  output_path?: string | null;
}

export interface Clip {
  id: number;
  video_id: number;
  title?: string | null;
  start_s: number;
  end_s: number;
  decision: string;
  output_path?: string | null;
}

export interface Job {
  id: number;
  kind: string;
  target_id: number;
  status: string;
  progress: number;
  output_path?: string | null;
  error?: string | null;
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  if (!r.ok) {
    const txt = await r.text();
    throw new Error(txt || `HTTP ${r.status}`);
  }
  if (r.status === 204) return undefined as T;
  return r.json() as Promise<T>;
}

export interface SadaStatus {
  connected: boolean;
  url: string | null;
  user: { id?: number; name?: string; username?: string } | null;
  mosque: { id: number; name?: string; slug?: string } | null;
  mosques: { id: number; name?: string; slug?: string }[];
}

export const api = {
  listMosques: () => req<{ items: Mosque[] }>('/api/mosques'),
  createMosque: (name: string, primary_color: string) =>
    req<Mosque>('/api/mosques', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, primary_color }),
    }),
  listVideos: () => req<{ items: Video[] }>('/api/videos'),
  uploadVideo: (mosqueId: number, title: string, speaker: string, file: File) => {
    const fd = new FormData();
    fd.append('mosque_id', String(mosqueId));
    fd.append('title', title);
    if (speaker) fd.append('speaker', speaker);
    fd.append('file', file);
    return req<Video>('/api/videos/upload', { method: 'POST', body: fd });
  },
  getHabillage: (videoId: number) => req<HabillageState>(`/api/videos/${videoId}/habillage`),
  saveHabillage: (videoId: number, options: Record<string, unknown>) =>
    req<HabillageState>(`/api/videos/${videoId}/habillage`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ options }),
    }),
  previewHabillage: (videoId: number) =>
    req<{ preview_url: string }>(`/api/videos/${videoId}/habillage/apercu`, { method: 'POST' }),
  renderHabillage: (videoId: number) =>
    req<Job>(`/api/videos/${videoId}/habillage/rendu`, { method: 'POST' }),
  listClips: (videoId: number) => req<{ items: Clip[] }>(`/api/clips?video_id=${videoId}`),
  createClip: (video_id: number, title: string, start_s: number, end_s: number) =>
    req<Clip>('/api/clips', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ video_id, title, start_s, end_s }),
    }),
  patchClip: (clipId: number, body: Partial<Clip>) =>
    req<Clip>(`/api/clips/${clipId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  deleteClip: (clipId: number) => req<void>(`/api/clips/${clipId}`, { method: 'DELETE' }),
  renderClip: (clipId: number) => req<Job>(`/api/clips/${clipId}/rendu`, { method: 'POST' }),
  listJobs: () => req<{ items: Job[] }>('/api/jobs'),
  sadaStatus: () => req<SadaStatus>('/api/sada/status'),
  sadaConnect: (url: string, username: string, password: string, mosque_id?: number) =>
    req<SadaStatus>('/api/sada/connect', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, username, password, mosque_id }),
    }),
  sadaSelectMosque: (mosque_id: number) =>
    req<SadaStatus>('/api/sada/mosque', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mosque_id }),
    }),
  sadaDisconnect: () => req<SadaStatus>('/api/sada/disconnect', { method: 'POST' }),
  sadaUpload: (body: {
    job_id?: number;
    video_id?: number;
    kind?: string;
    title?: string;
    speaker?: string;
    date?: string;
  }) =>
    req<Job>('/api/sada/upload', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
};
