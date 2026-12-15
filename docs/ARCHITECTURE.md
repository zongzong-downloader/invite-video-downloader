# Architecture

## Decision before implementation

The downloader is a small service, so the goal is clear boundaries without
framework weight. The v1.1 refactor keeps the public API and deployment model,
but replaces the 545-line monolith with a layered Ports & Adapters design.

```text
Browser
  -> HTTP controller (downloader/http_app.py)
      -> application services (downloader/services.py)
          -> domain models / errors / ports (downloader/domain.py)
          -> export strategies (downloader/strategies.py)
          -> adapters
              - SQLite repositories (downloader/repositories.py)
              - yt-dlp + ffmpeg process adapter (downloader/adapters.py)
              - notification adapters (downloader/adapters.py)
              - URL/token/rate-limit security (downloader/security.py)
Composition root: downloader/cli.py; app.py is only the entrypoint.
```

## Design patterns used, and why

- **Ports & Adapters (Hexagonal Architecture):** services depend on
  `TokenRepository`, `JobRepository`, `MediaExtractor`, and `Notifier`
  protocols, not on SQLite, subprocesses, or HTTP.
- **Repository:** all SQL lives in repositories; services never build SQL.
- **Strategy + Factory/Registry:** video, audio, and subtitle exports each
  build their own yt-dlp arguments; adding a kind means adding a strategy.
- **Dependency Injection / Composition Root:** `cli.build_services()` is the
  only place concrete adapters are wired together. Tests inject fakes.
- **Value Objects:** `Settings` and `ExportRequest` validate/normalize input
  once instead of passing loose dictionaries through the system.
- **Domain errors:** expected failures carry a stable code, HTTP status, and
  user-facing message. Unexpected errors are logged with context and returned
  as a generic 500 instead of leaking stack traces.
- **Observer-style notifications:** approval and update events go through a
  notifier port; JSONL/stdout is the default adapter and an optional webhook
  adapter can be enabled by environment variable.

## Invariants

1. One token per person; no expiry; no user passwords; plaintext tokens are
   never stored, only SHA-256 hashes.
2. First use of an unapproved token becomes `pending` and emits exactly one
   `approval_request` event for that transition.
3. Only approved tokens can download. Revoked tokens stay revoked unless an
   administrator explicitly changes them.
4. Output filename is pure Asia/Taipei `YYYYMMDDHHMM.<ext>`.
5. Only public http/https content is fetched. Private, loopback, link-local,
   and reserved destinations are blocked.
6. Free-tier safety: one download at a time per token and a configurable
   global concurrency limit (default 1) to avoid exhausting 512 MB RAM.
7. yt-dlp checks for updates daily; a failed download triggers one forced
   update and one retry; a failed update rolls back to the previous version.

## Version-control and release rules

- `main` is the releasable branch. Refactors happen on a feature branch and
  merge only after `scripts/check.sh` passes.
- Semantic versions: patch = fix, minor = compatible feature/refactor,
  major = incompatible API or token-rule change.
- Every release updates `VERSION`, `CHANGELOG.md`, and `/api/health` output,
  then gets an annotated Git tag such as `v1.1.0`.
- Secrets, databases, downloads, virtualenvs, and helper binaries are ignored
  by Git and must never be committed or uploaded.
- Deployment order: tests -> local smoke test -> commit/tag -> upload/push ->
  Render deploy -> health check -> bad-token check -> real download check.
- Rollback order: redeploy the previous tagged source on Render; do not edit
  production code in place without a corresponding commit.

## Feedback loop

Every production failure gets an entry in `docs/INCIDENTS.md` with evidence,
impact, root cause or explicitly-labelled hypothesis, fix, and the prevention
check added so the same mistake is caught earlier next time.
