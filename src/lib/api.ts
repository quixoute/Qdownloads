export type MediaFormat = "mp3" | "mp4";
export type JobStatus = "queued" | "downloading" | "processing" | "completed" | "error";

export interface MediaInfo {
  title: string | null;
  uploader: string | null;
  duration: number | null;
  thumbnail: string | null;
  extractor: string | null;
  webpage_url: string;
  heights: number[];
  has_video: boolean;
}

export interface Job {
  id: string;
  url: string;
  format: MediaFormat;
  quality: string;
  status: JobStatus;
  progress: number;
  title: string | null;
  filename: string | null;
  size: number | null;
  speed: number | null;
  eta: number | null;
  error: string | null;
  created_at: number;
  finished_at: number | null;
  download_url: string | null;
}

const STORAGE_KEY = "qdownloads.apiBase";
const API_KEY_STORAGE = "qdownloads.apiKey";

export function getApiKey(): string {
  if (typeof window === "undefined") return "";
  return localStorage.getItem(API_KEY_STORAGE) ?? "";
}

export function setApiKey(value: string) {
  const key = value.trim();
  if (key) localStorage.setItem(API_KEY_STORAGE, key);
  else localStorage.removeItem(API_KEY_STORAGE);
}
export const DEFAULT_API_BASE =
  (import.meta.env["VITE_API_BASE_URL"] as string | undefined) ?? "http://localhost:8000";

export function getApiBase(): string {
  if (typeof window === "undefined") return DEFAULT_API_BASE;
  return (localStorage.getItem(STORAGE_KEY) || DEFAULT_API_BASE).replace(/\/+$/, "");
}

export function setApiBase(value: string) {
  const v = value.trim().replace(/\/+$/, "");
  if (v) localStorage.setItem(STORAGE_KEY, v);
  else localStorage.removeItem(STORAGE_KEY);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${getApiBase()}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(getApiKey() ? { Authorization: `Bearer ${getApiKey()}` } : {}), ...(init?.headers ?? {}) },
    });
  } catch {
    throw new Error(`Can't reach the downloader at ${getApiBase()}. Is the Docker service running?`);
  }
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") msg = body.detail;
    } catch {
      /* ignore */
    }
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

export const api = {
  health: () => request<{ ok: boolean; ffmpeg: boolean; yt_dlp: string }>("/api/health"),
  info: (url: string) => request<MediaInfo>("/api/info", { method: "POST", body: JSON.stringify({ url }) }),
  createJob: (url: string, format: MediaFormat, quality: string) =>
    request<Job>("/api/jobs", { method: "POST", body: JSON.stringify({ url, format, quality }) }),
  listJobs: () => request<Job[]>("/api/jobs"),
  getJob: (id: string) => request<Job>(`/api/jobs/${id}`),
  deleteJob: (id: string) => request<{ deleted: string }>(`/api/jobs/${id}`, { method: "DELETE" }),
  cleanup: (older_than_hours: number | null) =>
    request<{ count: number }>("/api/cleanup", {
      method: "POST",
      body: JSON.stringify(older_than_hours === null ? {} : { older_than_hours }),
    }),
  fileUrl: (job: Job) => (job.download_url ? `${getApiBase()}${job.download_url}?api_key=${encodeURIComponent(getApiKey())}` : null),
  eventsUrl: (id: string) => `${getApiBase()}/api/jobs/${id}/events?api_key=${encodeURIComponent(getApiKey())}`,
};

export function isValidMediaUrl(value: string): boolean {
  try {
    const u = new URL(value.trim());
    return (u.protocol === "http:" || u.protocol === "https:") && !!u.hostname;
  } catch {
    return false;
  }
}

export function formatBytes(n: number | null | undefined): string {
  if (!n) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(v < 10 && i > 0 ? 1 : 0)} ${units[i]}`;
}

export function formatDuration(s: number | null | undefined): string {
  if (!s) return "—";
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = Math.floor(s % 60);
  const mm = h ? String(m).padStart(2, "0") : String(m);
  return `${h ? `${h}:` : ""}${mm}:${String(sec).padStart(2, "0")}`;
}