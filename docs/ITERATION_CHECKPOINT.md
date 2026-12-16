# Iteration checkpoint — 2026-12-16

## Authorization and budget (user, 2026-12-16 09:48 Asia/Taipei)

- User authorized self-iteration of the invite-only video downloader.
- Usage at start: 74% of free weekly limit (user saw 76%). Hard cap: do
  not exceed 88%. Stop new work at 86–87% to leave room for the final
  report. Check usage with `subscription-status status` between stages.
- Follow the existing architecture/design patterns (Ports & Adapters,
  Repository, Strategy/Factory, DI). Record every step and error; search
  the web when stuck; never repeat a recorded mistake. Final deliverable:
  a complete report to the user.
- Never use the user's IG session/cookies, never register accounts with
  free public SMS inboxes. Those were explicitly discussed and refused.

## State at start

- Local repo `~/workspace/video-downloader-demo`, main at v1.2.2
  (worker fake-IP DNS default). Render public site still v1.2.1;
  GitHub main has web-edited v1.2.1 commits not in local history.
- Public site: https://invite-video-downloader.onrender.com
  Render auto-deploy does NOT trigger on GitHub push; manual
  "Deploy latest commit" in Render dashboard is required.
- Worker process on this VM dies silently every few hours (bare nohup).
  At checkpoint time it was DOWN again. Restart:
  `cd ~/workspace/video-downloader-demo && (setsid nohup python3 app.py worker >> data/worker.log 2>&1 < /dev/null &)`
- Local venv now has yt-dlp[default,curl-cffi] installed manually.

## Known bugs / gaps to fix, in priority order

1. `downloader/adapters.py` update() rollback reinstalls `yt-dlp==<before>`
   WITHOUT `[default,curl-cffi]` extras, stripping curl-cffi and breaking
   `--impersonate chrome`. Fix rollback spec to keep extras.
2. extract() must degrade gracefully when impersonate target is
   unavailable: retry once without `--impersonate`, and never show raw
   tracebacks to users. Sanitize errors to the last `ERROR:` line plus a
   plain-language hint.
3. Worker supervision: hook or watchdog that restarts the worker after
   silent death and only wakes the agent if restart keeps failing.
   Hooks poll with a bash script; script may restart worker itself and
   stay silent. Test with dry_run before enabling.
4. Honest support claims: page placeholder says IG/YouTube/TikTok but
   only YouTube public + direct files are verified. IG anonymous hits a
   login wall (share link redirects to /accounts/login/). Test TikTok
   with a real public URL, test IG embed/oEmbed/mirror fallbacks without
   any session, record results in docs/TEST_MATRIX.md, and make page
   wording match evidence.
5. Queued-job timeout surface: if a job waits too long, user should see a
   plain explanation instead of endless `queued` (frontend poll limit
   exists at 120×5s; verify wording).

## Rules from incidents (do not repeat)

- Frontend inline JS: HTML is a raw string; regression test runs
  `node --check`. Verify format dropdown in a real browser after deploy.
- Worker host DNS is fake-IP 198.18.0.0/15; worker allows it by default.
- Verify deployed version via /api/health before claiming live.
- Plaintext invite/admin/worker tokens never in git, memory, or chat.
  The user's test token was already given to him in chat; do not repeat
  it in reports.
- Every fix: branch, regression test, scripts/check.sh, changelog,
  incident entry, merge, annotated tag.

## Report requirement

Final report in the iteration chat: usage start/end %, what was fixed
(with versions/tags), test matrix pass/fail per platform, what is still
unsupported and why, deploy state (local vs GitHub vs Render), and next
options with cost. Stop before 88% even if scope remains; list what was
cut.
