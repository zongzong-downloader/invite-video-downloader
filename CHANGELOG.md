# Changelog

## 1.1.0 — 2026-12-15

- Refactored the monolith into layered modules using Ports & Adapters,
  Repository, Strategy/Factory, Dependency Injection, value objects, and
  domain errors.
- Added automated tests with fake extractor/repository dependencies.
- Added structured event logging, global download concurrency limit, and
  streamed file downloads to reduce free-tier memory pressure.
- Added pending/revoked token-hash seeding and optional notification webhook.
- `/api/health` now reports the application version.
- Added architecture, incident-feedback, and release/rollback documentation.

## 1.0.0 — 2026-12-15

- Baseline invite-only downloader deployed on Render free Docker service.
- Token approval lifecycle, yt-dlp/ffmpeg exports, Taipei timestamp
  filenames, SSRF guard, rate limiting, and yt-dlp auto-update.
