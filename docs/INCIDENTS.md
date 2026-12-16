# Incident and feedback log

Purpose: record what actually happened, separate evidence from hypotheses,
and turn each failure into a check or rule. Newest first.

## 2026-12-16 — Self-iteration: rollback stripped extras, IG claim corrected (v1.3.0)

- Evidence: update() rollback installed bare `yt-dlp==<before>` without
  `[default,curl-cffi]`, which would remove curl-cffi and break
  `--impersonate chrome` after any failed update. Worker was found dead
  again at iteration start. Anonymous tests: IG canonical /reel/ URL
  downloaded fine (1.95 MB MP4; that reel has no audio track, so MP3
  post-processing failed with ffprobe audio-codec error), IG /share/
  redirects to login, TikTok public video downloaded (4.45 MB MP4) only
  with impersonation (without it: SSL cert failure on worker host).
- Fix: single YTDLP_SPEC constant for install+rollback, impersonate
  degrade-retry, sanitized errors with hints, URL canonicalization,
  honest page wording + docs/TEST_MATRIX.md, queued-timeout wording,
  worker watchdog script + 5-minute hook (dry-run silent, enabled).
- Rule added: optional-dependency extras are part of the dependency;
  every install/rollback spec must carry them. Support claims live in
  the test matrix, not in placeholder text. Watchdog pgrep must anchor
  to `^python3 app.py worker` or it matches its own invoking shell.

## 2026-12-16 — Queued forever, then SSRF false positive (v1.2.2)

- Evidence: at 00:26 the user's Instagram audio job sat in `queued`. The
  worker process restarted at 20:47 was no longer running and its log had
  no error, consistent with the VM/process being replaced. After restart
  it claimed the job but failed it with “不允許抓取內部網路位址”:
  the worker host resolves www.instagram.com to 198.18.44.21 (fake-IP DNS
  proxy, 198.18.0.0/15), and the restart had omitted `ALLOW_FAKE_IP_DNS=1`.
- Fix: worker allows fake-IP DNS by default (`ALLOW_FAKE_IP_DNS=0`
  disables), with a regression test mocking fake-IP resolution. The
  running worker was restarted with the allowance and validation of the
  user's Instagram URL passes; the failed job must be resubmitted.
- Rule added: required runtime flags belong in code defaults or a launcher
  script, not in the operator's memory. Before telling the user to retry,
  confirm the worker process is alive; a queued job with no worker waits
  forever. Longer term the worker needs supervision/auto-restart instead
  of a bare nohup process.

## 2026-12-15 — Frontend script dead on arrival (v1.2.1)

- Evidence: the user opened the public page, filled name/token/URL, chose
  audio, and reported no reaction; the format select was empty. Extracting
  the inline script and running `node --check` reproduced a SyntaxError:
  the JS escape `'\n'` had been turned into a real newline inside a JS
  string literal because the HTML was a plain Python string. One bad
  literal killed the entire script, so formats never populated and the
  button had no handler. Backend health and API checks could not see this.
- Fix: frontend HTML is now a Python raw string, the format select ships
  with default options in markup, and a regression test runs
  `node --check` on the extracted inline script.
- Rule added: any release that touches the frontend must verify the page
  in a real browser (format options populated, button reacts), not only
  `/api/health` and API-level download checks. Also confirm the local
  worker process is actually running before telling the user to try,
  since queued jobs wait forever when it is down.

## 2026-12-15 — Worker queue solved YouTube 403 (v1.2.0)

- User insight: fetch through the assistant computer's IP and return the
  file through Render. The worker polls Render outbound, so no inbound port
  or public IP on the assistant computer is required.
- Evidence: public job 1 queued on Render, claimed by the local worker,
  completed as `202612151904.mp3` (355,821 bytes), and downloaded back from
  Render successfully. Chrome impersonation alone (v1.1.2) still returned
  403, confirming the Render datacenter IP was the blocker, not User-Agent.
- Operational limit: the worker is a process on the assistant computer; if
  that VM restarts or the process dies, jobs stay queued until it is
  restarted. There is no systemd user bus in this environment.

## 2026-12-15 — YouTube still returns 403 from Render datacenter IP

- Evidence: after v1.1.1, health responded in about 0.4s, bad token was
  rejected, and an approved direct-MP4 download succeeded in about 8s with a
  pure Taipei timestamp filename. The same approved token requesting YouTube
  audio failed after about 39s with repeated HTTP 403 API-page errors and an
  unsupported `tv_embedded` client warning; health stayed up afterwards.
- Interpretation: the health-timeout defect is fixed, but YouTube is blocking
  or challenging the Render datacenter IP / missing PO-token context. This is
  separate from the earlier restart incident.
- Next options, not yet implemented: add a maintained PO-token provider
  sidecar, move the backend to Oracle Always Free or another host, or use a
  user-approved cookies flow. Do not claim YouTube works on Render until a
  real YouTube download succeeds there.

## 2026-12-15 — v1.1.0 download returned 502; health check timed out

- Evidence: health and bad-token checks passed, then an approved direct-MP4
  download returned Render 502 and health briefly returned 502 before
  recovering. Render logs showed no OOM, exit code, download event, or
  yt-dlp update message. Events showed "HTTP health check failed (timed out
  after 5 seconds)", instance restart at 18:25:59, and recovery at 18:26.
  Logs also contained BrokenPipeError tracebacks from probe requests.
- Root cause supported by evidence: `/api/health` spawned `yt-dlp --version`
  on every check while download work saturated the free instance, so the
  5-second health check timed out and Render restarted the instance. Memory
  exhaustion was not supported by the logs.
- Fix in v1.1.1: cache yt-dlp version and warm it before listening; move pip
  updates to a background updater; reduce fragment concurrency/buffers; cap
  video at 1080p; suppress broken-pipe probe noise.
- Prevention: health endpoints must be O(1) and subprocess-free; release
  verification must include a real approved download plus health checks
  during/after it, and platform logs must be inspected before naming OOM.

## 2026-12-15 — Render YouTube retry outcome unknown after interruption

- Evidence: the post-fix YouTube MP3 test request was interrupted before its
  result was observed. A later health check at 18:18 Asia/Taipei returned
  HTTP 200, yt-dlp 2026.12.12.
- Impact: YouTube success on the lighter player-client build was not proven.
- Rule added: after any interrupted external action, check current state
  before retrying; never report success or failure from an unobserved result.

## 2026-12-15 — Render returned 502 during YouTube tests after impersonation

- Evidence: after adding deno plus `--impersonate chrome`, health initially
  recovered, then YouTube audio/subtitle attempts returned Render 502 pages;
  health later recovered without a code change.
- Hypothesis, not proven: the free 512 MB instance ran out of memory or the
  process restarted under extraction load. Render logs were not inspected, so
  memory exhaustion must not be stated as a proven root cause.
- Fix: removed browser impersonation, switched to lighter YouTube player
  clients, and in v1.1 added a global concurrency limit plus streamed file
  responses instead of loading whole files into RAM.
- Prevention: test one variable at a time; capture status and timing; inspect
  platform logs before naming a root cause; keep free-tier memory limits in
  the architecture invariants.

## 2026-12-15 — YouTube blocked the first Render extraction

- Evidence: approved-token YouTube MP3 request failed with HTTP 403 / player
  response extraction failure and a warning that no supported JavaScript
  runtime was present.
- Fix: installed deno in the Docker image and kept yt-dlp auto-update with
  one forced update + retry on failure.
- Prevention: health output reports yt-dlp version; release checks include a
  real platform download, not only a direct-file download.

## 2026-12-15 — Community cobalt instances failed for YouTube

- Evidence: five community instances either required YouTube login
  verification, required instance verification, or failed to load.
- Lesson: a public static page plus third-party community APIs is not a
  reliable backend for this product.
- Rule added: the owned yt-dlp/ffmpeg backend is the primary path; community
  instances must not be presented as the dependable solution.

## 2026-12-15 — Muse public sharing refused the cobalt-based page

- Evidence: sharing was refused because the page used an unsupported external
  data-submission integration.
- Lesson: a static public page is not equivalent to a hosted backend, and
  platform policy is part of the architecture constraint set.
- Rule added: verify hosting capabilities and policy before promising a
  public URL; do not retry the same share request unchanged.

## 2026-12-15 — Local backend could not be exposed from the assistant VM

- Evidence: Cloudflare Tunnel, bore, localtunnel, and pinggy were tested and
  blocked by the VM network; the VM has outbound web access but no public
  inbound endpoint.
- Lesson: “has a computer” does not imply “can host a public server.”
- Rule added: choose hosting by inbound reachability, process execution,
  memory, persistence, cost, and policy before building around it.
