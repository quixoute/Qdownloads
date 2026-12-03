import { createFileRoute } from "@tanstack/react-router";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import {
  CheckCircle2,
  Download,
  Film,
  Loader2,
  Music,
  RefreshCw,
  Settings2,
  Trash2,
  XCircle,
} from "lucide-react";
import {
  api,
  DEFAULT_API_BASE,
  formatBytes,
  formatDuration,
  getApiBase,
  getApiKey,
  isValidMediaUrl,
  setApiBase,
  setApiKey,
  type Job,
  type MediaFormat,
  type MediaInfo,
} from "@/lib/api";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "Qdownloads — Self-hosted MP3 & MP4 downloader" },
      { name: "description", content: "Paste a link, pick MP3 or MP4 and quality, and download through your own yt-dlp server." },
      { property: "og:title", content: "Qdownloads — Self-hosted MP3 & MP4 downloader" },
      { property: "og:description", content: "Paste a link, pick MP3 or MP4 and quality, and download through your own yt-dlp server." },
      { property: "og:type", content: "website" },
      { name: "twitter:card", content: "summary_large_image" },
    ],
  }),
  component: Index,
});

const MP3_QUALITIES = [
  { value: "320", label: "320 kbps" },
  { value: "256", label: "256 kbps" },
  { value: "192", label: "192 kbps" },
  { value: "128", label: "128 kbps" },
];
const MP4_ALL = ["2160", "1440", "1080", "720", "480", "360"];

const ACTIVE = new Set(["queued", "downloading", "processing"]);

function statusLabel(job: Job) {
  switch (job.status) {
    case "queued":
      return "Waiting in queue…";
    case "downloading":
      return `Downloading ${job.progress.toFixed(0)}%${job.speed ? ` · ${formatBytes(job.speed)}/s` : ""}${job.eta ? ` · ${job.eta}s left` : ""}`;
    case "processing":
      return "Converting with FFmpeg…";
    case "completed":
      return `Ready · ${formatBytes(job.size)}`;
    case "error":
      return job.error ?? "Failed";
  }
}

function Index() {
  const [url, setUrl] = useState("");
  const [info, setInfo] = useState<MediaInfo | null>(null);
  const [infoLoading, setInfoLoading] = useState(false);
  const [format, setFormat] = useState<MediaFormat>("mp4");
  const [quality, setQuality] = useState("best");
  const [error, setError] = useState<string | null>(null);
  const [current, setCurrent] = useState<Job | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [online, setOnline] = useState<boolean | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [baseInput, setBaseInput] = useState("");
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [agreed, setAgreed] = useState(false);
  const esRef = useRef<EventSource | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const infoRequestRef = useRef(0);

  const refresh = useCallback(async () => {
    try {
      const list = await api.listJobs();
      setJobs(list);
      setOnline(true);
    } catch {
      setOnline(false);
    }
  }, []);

  useEffect(() => {
    setBaseInput(getApiBase());
    setApiKeyInput(getApiKey());
    void refresh();
    return () => {
      esRef.current?.close();
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [refresh]);

  // Poll history while anything is running
  useEffect(() => {
    if (!jobs.some((j) => ACTIVE.has(j.status))) return;
    const t = setInterval(() => void refresh(), 2000);
    return () => clearInterval(t);
  }, [jobs, refresh]);

  const follow = (job: Job) => {
    esRef.current?.close();
    if (pollRef.current) clearInterval(pollRef.current);
    pollRef.current = null;
    setCurrent(job);
    const es = new EventSource(api.eventsUrl(job.id));
    esRef.current = es;
    es.onmessage = (e) => {
      const j = JSON.parse(e.data as string) as Job;
      setCurrent(j);
      if (!ACTIVE.has(j.status)) {
        es.close();
        void refresh();
      }
    };
    es.onerror = () => {
      // Fall back to polling if SSE drops
      es.close();
      if (pollRef.current) clearInterval(pollRef.current);
      pollRef.current = setInterval(async () => {
        try {
          const j = await api.getJob(job.id);
          setCurrent(j);
          if (!ACTIVE.has(j.status)) {
            if (pollRef.current) clearInterval(pollRef.current);
            pollRef.current = null;
            void refresh();
          }
        } catch {
          if (pollRef.current) clearInterval(pollRef.current);
          pollRef.current = null;
        }
      }, 1500);
    };
  };

  const fetchInfo = async (e?: FormEvent) => {
    e?.preventDefault();
    setError(null);
    setInfo(null);
    const requestId = ++infoRequestRef.current;
    if (!isValidMediaUrl(url)) {
      setError("Please paste a valid http(s) link.");
      return;
    }
    setInfoLoading(true);
    try {
      const data = await api.info(url.trim());
      if (requestId !== infoRequestRef.current) return;
      setInfo(data);
      setFormat(data.has_video ? "mp4" : "mp3");
      setQuality(data.has_video ? "best" : "192");
    } catch (err) {
      if (requestId === infoRequestRef.current) setError(err instanceof Error ? err.message : "Could not read that link.");
    } finally {
      if (requestId === infoRequestRef.current) setInfoLoading(false);
    }
  };

  const start = async () => {
    setError(null);
    try {
      const job = await api.createJob(url.trim(), format, quality);
      follow({ ...job, title: job.title ?? info?.title ?? null });
      void refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start download.");
    }
  };

  const remove = async (id: string) => {
    try {
      await api.deleteJob(id);
      if (current?.id === id) setCurrent(null);
      void refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed.");
    }
  };

  const cleanup = async (hours: number | null) => {
    const what = hours === null ? "all finished downloads" : `downloads older than ${hours}h`;
    if (!confirm(`Delete ${what} from the server?`)) return;
    try {
      await api.cleanup(hours);
      setCurrent((c) => (c && ACTIVE.has(c.status) ? c : null));
      void refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Cleanup failed.");
    }
  };

  const saveBase = () => {
    setApiBase(baseInput);
    setApiKey(apiKeyInput);
    setBaseInput(getApiBase());
    setOnline(null);
    void refresh();
    setShowSettings(false);
  };

  const videoQualities = [
    { value: "best", label: "Best available" },
    ...MP4_ALL.filter((h) => !info || info.heights.some((x) => x >= Number(h))).map((h) => ({
      value: h,
      label: `${h}p`,
    })),
  ];
  const qualities = format === "mp3" ? MP3_QUALITIES : videoQualities;
  const busy = !!current && ACTIVE.has(current.status);

  return (
    <div className="min-h-screen bg-background">
      <header className="bg-primary text-primary-foreground">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-3">
          <span className="text-lg font-bold tracking-tight">Qdownloads</span>
          <div className="flex items-center gap-3 text-sm">
            <span className="flex items-center gap-1.5 opacity-90">
              <span
                className={`h-2 w-2 rounded-full ${online === null ? "bg-primary-foreground/50" : online ? "bg-success" : "bg-destructive"}`}
              />
              {online === null ? "Checking…" : online ? "Server online" : "Server offline"}
            </span>
            <button
              onClick={() => setShowSettings((s) => !s)}
              className="rounded-md p-1.5 hover:bg-primary-foreground/10"
              aria-label="Server settings"
            >
              <Settings2 className="h-5 w-5" />
            </button>
          </div>
        </div>
        <div className="mx-auto max-w-3xl px-4 pb-24 pt-10 text-center">
          <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">Video & Audio Downloader</h1>
          <p className="mt-3 text-base opacity-85 sm:text-lg">
            Convert links to MP3 or MP4 on your own self-hosted server. Fast, private, no ads.
          </p>
        </div>
      </header>

      <main className="mx-auto -mt-16 max-w-3xl space-y-6 px-4 pb-16">
        {showSettings && (
          <section className="rounded-2xl bg-card p-5 shadow-panel">
            <h2 className="font-semibold">Server settings</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Address of your Qdownloads API (Docker). Default: {DEFAULT_API_BASE}
            </p>
            <div className="mt-3 flex flex-col gap-2">
              <input
                aria-label="API base URL"
                value={baseInput}
                onChange={(e) => setBaseInput(e.target.value)}
                placeholder="http://localhost:8000"
                className="min-w-0 rounded-lg border border-input bg-background px-3 py-2 text-sm outline-hidden focus:ring-2 focus:ring-ring"
              />
              <input
                aria-label="API key"
                type="password"
                autoComplete="current-password"
                value={apiKeyInput}
                onChange={(e) => setApiKeyInput(e.target.value)}
                placeholder="Qdownloads API key"
                className="min-w-0 rounded-lg border border-input bg-background px-3 py-2 text-sm outline-hidden focus:ring-2 focus:ring-ring"
              />
              <button onClick={saveBase} className="self-start rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90">
                Save settings
              </button>
            </div>
            <div className="mt-4 flex flex-wrap gap-2 border-t border-border pt-4">
              <span className="w-full text-sm font-medium">Cleanup</span>
              <button onClick={() => cleanup(24)} className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-muted">
                Older than 24h
              </button>
              <button onClick={() => cleanup(168)} className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-muted">
                Older than 7 days
              </button>
              <button onClick={() => cleanup(null)} className="rounded-lg border border-destructive/40 px-3 py-1.5 text-sm text-destructive hover:bg-destructive/5">
                Delete all finished
              </button>
            </div>
          </section>
        )}

        <section className="rounded-2xl bg-card p-5 shadow-panel sm:p-8">
          <form onSubmit={fetchInfo} className="flex flex-col gap-3 sm:flex-row">
            <input
              aria-label="Media link"
              type="url"
              placeholder="Paste a video or audio link here…"
              value={url}
              onChange={(e) => {
                setUrl(e.target.value);
                infoRequestRef.current += 1;
                setInfoLoading(false);
                setInfo(null);
              }}
              className="min-w-0 flex-1 rounded-xl border border-input bg-background px-4 py-3 outline-hidden focus:ring-2 focus:ring-ring"
            />
            <button
              type="submit"
              disabled={infoLoading || !url}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-primary px-6 py-3 font-semibold text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
            >
              {infoLoading && <Loader2 className="h-4 w-4 animate-spin" />}
              Fetch
            </button>
          </form>

          {error && (
            <p role="alert" className="mt-4 rounded-lg bg-destructive/10 px-4 py-2.5 text-sm text-destructive">
              {error}
            </p>
          )}

          {info && (
            <div className="mt-6 space-y-6">
              <div className="flex flex-col gap-4 sm:flex-row">
                {info.thumbnail && (
                  <img
                    src={info.thumbnail}
                    alt=""
                    className="aspect-video w-full shrink-0 rounded-xl bg-muted object-cover sm:w-48"
                  />
                )}
                <div className="min-w-0">
                  <h2 className="line-clamp-2 font-semibold">{info.title}</h2>
                  <p className="mt-1 text-sm text-muted-foreground">
                    {[info.uploader, info.extractor, formatDuration(info.duration)].filter(Boolean).join(" · ")}
                  </p>
                </div>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <span className="mb-2 block text-sm font-medium">Format</span>
                  <div className="grid grid-cols-2 gap-2">
                    {(["mp3", "mp4"] as const).map((f) => (
                      <button
                        key={f}
                        type="button"
                        disabled={f === "mp4" && !info.has_video}
                        onClick={() => {
                          setFormat(f);
                          setQuality(f === "mp3" ? "192" : "best");
                        }}
                        aria-pressed={format === f}
                        className={`inline-flex items-center justify-center gap-2 rounded-xl border px-4 py-2.5 text-sm font-semibold disabled:opacity-40 ${
                          format === f ? "border-primary bg-accent text-accent-foreground" : "border-border hover:bg-muted"
                        }`}
                      >
                        {f === "mp3" ? <Music className="h-4 w-4" /> : <Film className="h-4 w-4" />}
                        {f.toUpperCase()}
                      </button>
                    ))}
                  </div>
                </div>
                <label className="block">
                  <span className="mb-2 block text-sm font-medium">Quality</span>
                  <select
                    value={quality}
                    onChange={(e) => setQuality(e.target.value)}
                    className="w-full rounded-xl border border-input bg-background px-3 py-2.5 text-sm outline-hidden focus:ring-2 focus:ring-ring"
                  >
                    {qualities.map((q) => (
                      <option key={q.value} value={q.value}>
                        {q.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <label className="flex items-start gap-2 text-sm text-muted-foreground">
                <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} className="mt-0.5" />
                I own this media or have permission to download it.
              </label>

              <button
                onClick={start}
                disabled={busy || !agreed}
                className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-primary px-6 py-3.5 font-semibold text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
              >
                <Download className="h-5 w-5" />
                Start download
              </button>
            </div>
          )}

          {current && (
            <div className="mt-6 rounded-xl border border-border bg-muted/50 p-4">
              <div className="flex items-center justify-between gap-3">
                <p className="min-w-0 truncate text-sm font-medium">{current.title ?? current.url}</p>
                <span className="shrink-0 text-xs uppercase text-muted-foreground">
                  {current.format} · {current.quality}
                </span>
              </div>
              <div className="mt-3 h-2 overflow-hidden rounded-full bg-border">
                <div
                  className={`h-full transition-all ${current.status === "error" ? "bg-destructive" : current.status === "completed" ? "bg-success" : "bg-primary"}`}
                  style={{ width: `${current.status === "error" ? 100 : current.progress}%` }}
                />
              </div>
              <div className="mt-2 flex items-center justify-between gap-3">
                <p className={`text-sm ${current.status === "error" ? "text-destructive" : "text-muted-foreground"}`}>
                  {statusLabel(current)}
                </p>
                {current.status === "completed" && api.fileUrl(current) && (
                  <a
                    href={api.fileUrl(current) ?? undefined}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-success px-3 py-1.5 text-sm font-semibold text-success-foreground"
                  >
                    <Download className="h-4 w-4" /> Download file
                  </a>
                )}
              </div>
            </div>
          )}
        </section>

        <section className="rounded-2xl bg-card p-5 shadow-panel sm:p-6">
          <div className="flex items-center justify-between">
            <h2 className="font-semibold">Recent downloads</h2>
            <button onClick={() => void refresh()} className="rounded-md p-1.5 text-muted-foreground hover:bg-muted" aria-label="Refresh">
              <RefreshCw className="h-4 w-4" />
            </button>
          </div>
          {online === false ? (
            <p className="mt-4 text-sm text-muted-foreground">
              Can't reach the downloader at <code className="rounded bg-muted px-1">{baseInput}</code>. Start it with{" "}
              <code className="rounded bg-muted px-1">docker compose up -d</code> or change the address in settings.
            </p>
          ) : jobs.length === 0 ? (
            <p className="mt-4 text-sm text-muted-foreground">No downloads yet.</p>
          ) : (
            <ul className="mt-3 divide-y divide-border">
              {jobs.map((j) => (
                <li key={j.id} className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-3 py-3">
                  {j.status === "completed" ? (
                    <CheckCircle2 className="h-5 w-5 text-success" />
                  ) : j.status === "error" ? (
                    <XCircle className="h-5 w-5 text-destructive" />
                  ) : (
                    <Loader2 className="h-5 w-5 animate-spin text-primary" />
                  )}
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium">{j.filename ?? j.title ?? j.url}</p>
                    <p className="truncate text-xs text-muted-foreground">
                      {j.format.toUpperCase()} · {j.quality} · {new Date(j.created_at * 1000).toLocaleString()} · {statusLabel(j)}
                    </p>
                  </div>
                  <div className="flex items-center gap-1">
                    {j.status === "completed" && (
                      <a href={api.fileUrl(j) ?? undefined} className="rounded-md p-2 text-primary hover:bg-accent" aria-label={`Download ${j.filename ?? ""}`}>
                        <Download className="h-4 w-4" />
                      </a>
                    )}
                    {!ACTIVE.has(j.status) && (
                      <button onClick={() => void remove(j.id)} className="rounded-md p-2 text-muted-foreground hover:bg-muted hover:text-destructive" aria-label="Delete">
                        <Trash2 className="h-4 w-4" />
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <p className="text-center text-xs text-muted-foreground">
          Only download media you own or are authorized to save. Qdownloads does not bypass DRM or access controls.
        </p>
      </main>
    </div>
  );
}