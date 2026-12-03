# Qdownloads

Self-hosted yt-dlp downloader dashboard (MP3 / MP4). The dashboard talks to your own FastAPI + yt-dlp + FFmpeg server running in Docker Compose. Files are stored only in a local Docker volume.

> Only download media you own or are authorized to download. No DRM or access-control circumvention is implemented.

## 1. Run the downloader server

Requirements: Docker + Docker Compose v2.

```bash
cp .env.example .env
docker compose up -d --build
curl http://localhost:8000/api/health
```

Files persist in the `downloads` Docker volume. Stop with `docker compose down`. Add `-v` only if you also want to delete downloaded files.

## 2. Run the dashboard

Requirements: Bun (or a compatible Node package manager).

```bash
bun install
bun run dev
```

Open http://localhost:8080. The dashboard calls `VITE_API_BASE_URL` (default `http://localhost:8000`). You can change the API address from the settings button in the header. If the dashboard runs on another origin, set `CORS_ORIGINS` in `.env` to that origin.

## Configuration

| Variable | Meaning |
| --- | --- |
| `API_PORT` | Host port for the API (default 8000) |
| `CORS_ORIGINS` | Comma-separated allowed dashboard origins, `*` for any |
| `MAX_CONCURRENT_DOWNLOADS` | Parallel jobs |
| `MAX_DURATION_SECONDS` | Reject longer media (0 = no limit) |
| `RETENTION_HOURS` | Auto-delete finished files after N hours (0 = off) |
| `ALLOWED_DOMAINS` | Optional comma-separated domain allowlist |
| `VITE_API_BASE_URL` | Default API address used by the dashboard |

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Status, FFmpeg presence, yt-dlp version |
| POST | `/api/info` | Metadata preview |
| POST | `/api/jobs` | Start an asynchronous download |
| GET | `/api/jobs` / `/api/jobs/{id}` | Download history and job status |
| GET | `/api/jobs/{id}/events` | Server-sent progress events |
| GET | `/api/jobs/{id}/file` | Download finished file |
| DELETE | `/api/jobs/{id}` | Delete a finished job |
| POST | `/api/cleanup` | Bulk cleanup |

Quality options: MP3 320/256/192/128 kbps; MP4 best available or up to 2160p.

## Tests

```bash
cd backend
pip install pytest
python -m pytest -q tests
```

Lovable source project: https://lovable.dev/projects/c8f0fdd5-fdf3-4a64-8cbc-b2c0fa5dc086
