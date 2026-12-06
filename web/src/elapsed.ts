/** Elapsed time since an ISO timestamp, in plain minutes/hours ("12 min", "3 h 05"). */
export function elapsed(since: string | null): string {
  if (!since) return "";
  const minutes = Math.max(0, Math.round((Date.now() - new Date(since).getTime()) / 60000));
  if (Number.isNaN(minutes)) return "";
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")}`;
}
