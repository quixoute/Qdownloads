# Qdownloads

Self-hosted yt-dlp downloader dashboard (MP3 / MP4). The React dashboard talks to a FastAPI + yt-dlp + FFmpeg service running in Docker Compose. Files are stored in a persistent Docker volume.

> Only download media you own or are authorized to download. Qdownloads does not bypass DRM or access controls.

## 1. Configure the API

Requirements: Docker + Docker Compose v2.

```bash
cp .env.example .env
```

Generate a strong API key and put it in `.env` as `QDOWNLOADS_API_KEY`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Replace the example placeholder. The API refuses to start with a missing or short key. Keep this key private.

Start the API:

```bash
docker compose up -d --build
curl http://localhost:8000/api/health
```

The health endpoint is public. Every other API endpoint requires the key. Open the dashboard settings and enter the same API key. The dashboard stores it in browser local storage; use it only in a trusted browser profile.

By default Docker publishes the API on `127.0.0.1` only. Do not change `API_BIND_ADDRESS` to `0.0.0.0` unless you have deliberately configured a trusted reverse proxy, TLS, firewall rules and access controls.

## 2. Run the dashboard

Requirements: Bun (or a compatible Node package manager).

```bash
bun install
bun run dev
```

Open http://localhost:8080. The dashboard calls `VITE_API_BASE_URL` (default `http://localhost:8000`). The API key and API address can be changed from the settings button. If the dashboard runs on another origin, add its exact origin to `CORS_ORIGINS` in `.env` and restart the API.

## 3. Configuration

| Variable | Meaning |
| --- | --- |
| `QDOWNLOADS_API_KEY` | Required random API secret (minimum 24 characters) |
| `API_BIND_ADDRESS` | Host bind address; defaults to `127.0.0.1` |
| `API_PORT` | Host port (default 8000) |
| `CORS_ORIGINS` | Comma-separated exact browser origins; wildcard is rejected |
| `MAX_CONCURRENT_DOWNLOADS` | Concurrent workers (1–4) |
| `MAX_QUEUED_JOBS` | Maximum additional active/queued jobs (1–100) |
| `MAX_DURATION_SECONDS` | Maximum media duration (default 7200 seconds) |
| `MAX_FILE_SIZE_MB` | Maximum output/download size (default 1024 MB) |
| `RATE_LIMIT_PER_MINUTE` | Requests per client IP per minute |
| `RETENTION_HOURS` | Automatically remove completed/failed jobs after N hours (0 disables) |
| `ALLOWED_DOMAINS` | Optional comma-separated source-domain allowlist |
| `VITE_API_BASE_URL` | Default API address used by the dashboard |

Invalid numeric settings cause startup to fail with a clear error rather than silently running with unsafe values.

## 4. Network security notes

The API validates HTTP(S) URLs, rejects credentials, local hostnames and non-global IP addresses, and checks DNS answers before handing a URL to yt-dlp. This is useful defense-in-depth, **not a complete SSRF boundary**: yt-dlp may follow redirects and fetch manifests, fragments, thumbnails or other secondary URLs, and DNS can change after validation.

For any deployment reachable by untrusted users, enforce outbound network policy outside the application (host firewall or an egress-filtering proxy) so the container cannot reach loopback, private, link-local, metadata-service or internal network ranges. Allow only the public destinations required by the media sources you support. Do not treat CORS or the URL validator as a substitute for egress filtering.

SSE and direct browser downloads use the API key as a query parameter because native EventSource and anchor downloads cannot attach an Authorization header. Avoid shared/public browser profiles and use HTTPS if accessing the dashboard remotely; query strings may be recorded by proxies and access logs.

## 5. Storage and operations

Files persist in the `downloads` Docker volume. Stop with `docker compose down`. Add `-v` only if you also want to delete downloaded files.

The compose configuration applies non-root execution, drops Linux capabilities, enables no-new-privileges, and sets container CPU, memory and PID limits. These resource limits may need adjustment for large media and slower machines.

## 6. API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Status, FFmpeg presence, yt-dlp version (public) |
| POST | `/api/info` | Metadata preview |
| POST | `/api/jobs` | Start an asynchronous download |
| GET | `/api/jobs` / `/api/jobs/{id}` | Download history and job status |
| GET | `/api/jobs/{id}/events` | Server-sent progress events |
| GET | `/api/jobs/{id}/file` | Download finished file |
| DELETE | `/api/jobs/{id}` | Delete a finished job |
| POST | `/api/cleanup` | Bulk cleanup |
| GET | `/api/stats` | Job and storage statistics |

All routes except health require `Authorization: Bearer <QDOWNLOADS_API_KEY>`. SSE and browser file URLs accept the key in `api_key` query parameter.

Quality options: MP3 320/256/192/128 kbps; MP4 best available or up to 2160p. Resolution-specific format fallbacks remain capped at the selected height.

## 7. Tests

```bash
cd backend
pip install -r requirements.txt pytest
python -m pytest -q tests
```

Lovable source project: https://lovable.dev/projects/c8f0fdd5-fdf3-4a64-8cbc-b2c0fa5dc086
