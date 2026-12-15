# Incident and feedback log

Purpose: record what actually happened, separate evidence from hypotheses,
and turn each failure into a check or rule. Newest first.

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
