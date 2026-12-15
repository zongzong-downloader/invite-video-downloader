"""Outbound polling worker.

Runs on the assistant's computer, whose IP YouTube accepts. It polls Render
for queued jobs (outbound only, no inbound port needed), downloads through
the local yt-dlp/ffmpeg, and uploads the finished file back to Render for
the user to download.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path

from .adapters import CompositeNotifier, JsonlNotifier, TaipeiClock, YtDlpExtractor
from .config import Settings
from .domain import ExportKind, ExportRequest
from .security import UrlValidator


def allow_fake_ip_dns() -> bool:
    """The worker host resolves public names through a fake-IP DNS proxy
    (198.18.0.0/15), so instagram.com/youtube.com appear as benchmark-range
    addresses. Without this allowance the SSRF guard rejects every public
    URL as an internal address. Other private/loopback/link-local ranges
    stay blocked. Set ALLOW_FAKE_IP_DNS=0 to disable on hosts with normal
    DNS. See docs/INCIDENTS.md, 2026-12-16 worker entry.
    """
    return os.environ.get("ALLOW_FAKE_IP_DNS", "1") == "1"


def _request(url: str, token: str, data: bytes | None = None,
             content_type: str = "application/json", timeout: int = 120) -> dict:
    request = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": content_type, "X-Worker-Token": token},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read()
    return json.loads(body) if body else {}


def run_worker() -> int:
    settings = Settings.from_env()
    base_url = os.environ.get(
        "WORKER_BASE_URL", "https://invite-video-downloader.onrender.com"
    ).rstrip("/")
    token_file = settings.data_dir / "worker_token.txt"
    token = os.environ.get("WORKER_TOKEN", "").strip() or token_file.read_text().strip()
    clock = TaipeiClock(settings.timezone_name)
    notifier = CompositeNotifier([JsonlNotifier(settings.notify_log, clock)])
    extractor = YtDlpExtractor(settings, notifier)
    validator = UrlValidator(allow_fake_ip_dns())
    print(f"worker polling {base_url}", flush=True)
    while True:
        try:
            claimed = _request(f"{base_url}/api/worker/claim", token, b"{}")
            job = claimed.get("job")
            if not job:
                time.sleep(5)
                continue
            print(f"claimed job {job['job_id']}", flush=True)
            try:
                request = ExportRequest(
                    url=job["url"],
                    kind=ExportKind(job["kind"]),
                    format=job["format"],
                    subtitle_lang=job.get("subtitle_lang", ""),
                )
                validator.validate(request.url)
                job_dir = settings.downloads_dir / f"worker-{job['job_id']}"
                final = extractor.extract(request, job_dir, clock.file_base_name())
                data = final.read_bytes()
                _request(
                    f"{base_url}/api/worker/complete/{job['job_id']}"
                    f"?filename={final.name}",
                    token,
                    data,
                    content_type="application/octet-stream",
                    timeout=600,
                )
                print(f"completed job {job['job_id']} {final.name} {len(data)} bytes",
                      flush=True)
            except Exception as exc:
                print(f"job {job['job_id']} failed: {exc}", flush=True)
                try:
                    _request(
                        f"{base_url}/api/worker/fail/{job['job_id']}",
                        token,
                        json.dumps({"error": str(exc)[-800:]}).encode(),
                    )
                except Exception:
                    pass
        except Exception as exc:
            print(f"poll error: {type(exc).__name__} {exc}", flush=True)
            time.sleep(15)
