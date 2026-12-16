# Changelog

## 1.3.3 — 2026-12-16

- HTTP 403 from a source site now retries once with impersonation toggled
  before failing the job, with a plain-language hint if it still fails.

## 1.3.2 — 2026-12-16

- Instagram share links verified working anonymously with impersonation
  (real MP3 download tested); earlier login-wall failures were caused by
  the missing curl-cffi impersonation package, not the link type itself.
  Page wording and error hints updated: share links usually work, fall
  back to the /reel/ original link if a login wall appears.

## 1.3.1 — 2026-12-16

- Bilibili public videos verified and claimed: anonymous download via
  yt-dlp's built-in BiliBili extractor (720p merged MP4 tested; formats
  up to 1080p listed). URL canonicalization keeps ?p= part selection and
  drops tracking params. HTTP 412 risk-control failures get a plain hint.
  Premium/region-locked content is not supported.

## 1.3.0 — 2026-12-16

- yt-dlp update rollback now reinstalls `yt-dlp[default,curl-cffi]==<ver>`
  instead of bare `yt-dlp==<ver>`, which stripped curl-cffi and broke
  `--impersonate chrome`.
- Missing/broken impersonation degrades gracefully: retry once without
  `--impersonate` instead of failing the job.
- Download errors are sanitized to the last ERROR line plus a
  plain-language hint (login wall, no audio track, SSL, unsupported URL);
  raw tracebacks are never shown to users.
- Instagram/TikTok URLs are canonicalized (tracking params stripped,
  /reels/ -> /reel/). Page wording now matches docs/TEST_MATRIX.md:
  YouTube, TikTok, and IG public reel links are verified; IG share links
  and private/login-gated content are not supported.
- Queued jobs explain themselves after 2 minutes and at the 10-minute
  poll limit instead of an endless spinner message.
- `scripts/worker-watchdog.sh` restarts a silently-dead worker and logs
  to data/watchdog.log; a 5-minute hook runs it and only wakes the agent
  if restart fails.

## 1.2.2 — 2026-12-16

- Worker-only fix: the worker now allows fake-IP DNS (198.18.0.0/15) by
  default, because the worker host resolves public names through a fake-IP
  proxy. Restarting the worker without `ALLOW_FAKE_IP_DNS=1` made the SSRF
  guard reject instagram.com as an internal address. Set
  `ALLOW_FAKE_IP_DNS=0` on hosts with normal DNS. No Render redeploy is
  required for this change; Render stays on 1.2.1 until the next deploy.

## 1.2.1 — 2026-12-15

- Fixed a dead frontend: the inline JavaScript was embedded in a plain
  Python string, so the JS escape `'\n'` became a real newline inside a JS
  string literal. The whole script failed to parse, the format list stayed
  empty, and the download button did nothing.
- The frontend HTML is now a raw string, the format select ships with
  default options in markup, and a regression test syntax-checks the
  inline script with `node --check` when node is available.

## 1.2.0 — 2026-12-15

- Worker-queue architecture: Render accepts and queues jobs; the assistant's
  computer polls outbound, downloads through its own IP (which YouTube
  accepts, unlike Render's datacenter IP), and uploads the file back to
  Render for delivery. No inbound port on the worker is required.
- Frontend polls job status; worker endpoints require a dedicated worker
  token whose SHA-256 hash is configured on Render.

## 1.1.2 — 2026-12-15

- Added Chrome TLS impersonation (`--impersonate chrome`, via curl-cffi) so
  extractor requests look like a real browser at the transport layer.
- Removed the unsupported `tv_embedded` YouTube player client.
- No YouTube account, cookies, or PO token are used.

## 1.1.1 — 2026-12-15

- Fixed Render health-check timeouts during downloads: `/api/health` now
  returns a cached yt-dlp version instead of spawning a subprocess.
- Moved yt-dlp pip updates off the request path into a background updater;
  a failed download schedules a forced protocol update.
- Reduced free-tier load: single concurrent fragment, small buffers, and a
  1080p video cap.
- Suppressed broken-pipe noise from health-check probes.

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
