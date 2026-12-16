# Test matrix — verified support claims

Last verified: 2026-12-16 (worker host, yt-dlp 2026.12.12, --impersonate chrome, anonymous, no account session/cookies)

| Claim | Result | Evidence |
|---|---|---|
| YouTube public video/audio | PASS | Public job completed via worker queue 2026-12-15 (MP3 delivered from Render); extraction re-verified 2026-12-16 |
| Bilibili public video | PASS | BV13x41117TL downloaded anonymously as merged 720p MP4 (116 MB, 554s) 2026-12-16; formats up to 1080p listed. Multi-part ?p= preserved by normalizer (unit-tested, not download-tested). Premium/region-locked untested/unsupported |
| TikTok public video | PASS | @zachking public video downloaded as MP4 (4.45 MB) 2026-12-16. Without impersonation the worker host hits SSL cert failure; with impersonation it works. One earlier attempt stalled on CDN, retry succeeded |
| Instagram public reel (canonical /reel/ URL) | PASS (video) | Public reel downloaded as MP4 (1.95 MB) 2026-12-16 anonymously. That reel had no audio track, so MP3 extraction correctly cannot work for it |
| Instagram share URL (/share/...) | PASS (with impersonation) | Real share link downloaded as MP3 anonymously 2026-12-16. Earlier login-wall failures traced to missing curl-cffi impersonation package. Occasional login walls still possible; /reel/ link is the fallback |
| Instagram oEmbed/embed | Metadata only | oEmbed returned 200 metadata; not a download path, not used |
| Direct media file URL | PASS (2026-12-15) | Approved direct-MP4 download succeeded on Render. 2026-12-16 worker-host retest hit SSL cert failure from the fake-IP proxy for one sample host; not re-verified on worker |
| Private / login-gated content | Unsupported by design | No user session/cookies are ever used |
| Subtitles | Untested this round | Strategy exists; not re-verified 2026-12-16, do not claim |

Rules: page wording must match this matrix. Re-run after yt-dlp major updates or platform breakage reports.
