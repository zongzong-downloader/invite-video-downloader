"""Concrete adapters for clock, notifications, and yt-dlp/ffmpeg."""
from __future__ import annotations

import json
import subprocess
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Settings
from .domain import DownloadError, ExportRequest, Notifier
from .security import normalize_media_url
from .strategies import strategy_for

# Extras are load-bearing: [default] brings yt-dlp-ejs/deno helpers and
# [curl-cffi] provides --impersonate chrome. Any install/rollback spec
# without them silently breaks impersonation (see docs/INCIDENTS.md).
YTDLP_SPEC = "yt-dlp[default,curl-cffi]"


def sanitize_download_error(raw: str, url: str = "") -> str:
    """Last ERROR line + plain-language hint; never leak tracebacks."""
    lines = [ln.strip() for ln in (raw or "").splitlines() if ln.strip()]
    errors = [ln for ln in lines if "ERROR" in ln and "Traceback" not in ln]
    detail = errors[-1] if errors else "下載失敗"
    detail = detail.split("ERROR:", 1)[-1].strip()[:300]
    low = (raw or "").lower()
    if "login" in low or "accounts/login" in low:
        hint = "這個連結需要登入才能看。IG share 連結這次跳了登入牆，請改貼 reel 原始連結（instagram.com/reel/...）再試；私人帳號內容不支援。"
    elif "unable to obtain file audio codec" in low or "no audio" in low:
        hint = "這支影片可能沒有音軌，抓不到音頻；請改選影片格式。"
    elif "certificate_verify_failed" in low or "ssl" in low:
        hint = "抓取端網路憑證驗證失敗（worker 網路問題），不是你的連結壞掉；稍後再試或通知管理員。"
    elif "403" in low or "forbidden" in low:
        hint = "來源網站暫時拒絕抓取（HTTP 403），奴隸已自動換方式重試仍失敗；稍後再試一次，或換一條連結。"
    elif "412" in low or "precondition failed" in low:
        hint = "Bilibili 風控暫時擋下抓取（HTTP 412），稍後再試；大會員／地區限定內容不支援。"
    elif "unsupported url" in low:
        hint = "這個連結類型不支援，請貼單支公開影片的連結，不要貼個人頁或搜尋頁。"
    elif "private" in low or "unavailable" in low or "404" in low:
        hint = "影片可能是私人的、已刪除或地區限制，匿名抓不到。"
    elif "impersonate" in low:
        hint = "瀏覽器模擬元件暫時不可用，已自動降級重試仍失敗；稍後再試。"
    else:
        hint = "已觸發抓取協議更新，稍後再試一次可能就好了。"
    return f"{detail}\n{hint}"



class TaipeiClock:
    def __init__(self, timezone_name: str = "Asia/Taipei"):
        self._tz = ZoneInfo(timezone_name)

    def now_str(self) -> str:
        return datetime.now(self._tz).strftime("%Y-%m-%d %H:%M:%S")

    def file_base_name(self) -> str:
        return datetime.now(self._tz).strftime("%Y%m%d%H%M")


class JsonlNotifier:
    """Append structured events locally and mirror them to stdout logs."""

    def __init__(self, log_path: Path, clock: TaipeiClock):
        self._log_path = log_path
        self._clock = clock

    def notify(self, event: str, payload: dict) -> None:
        record = {"time": self._clock.now_str(), "event": event, **payload}
        line = json.dumps(record, ensure_ascii=False)
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            # Logging must never break the user request; stdout still records it.
            pass
        print(f"[event] {line}", flush=True)


class WebhookNotifier:
    """Optional push notification adapter enabled by NOTIFY_WEBHOOK_URL."""

    def __init__(self, url: str, clock: TaipeiClock):
        self._url = url
        self._clock = clock

    def notify(self, event: str, payload: dict) -> None:
        body = json.dumps(
            {"time": self._clock.now_str(), "event": event, **payload},
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            self._url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=10):
                pass
        except Exception as exc:  # notification failure is not user failure
            print(f"[event] webhook_failed {type(exc).__name__}", flush=True)


class CompositeNotifier:
    def __init__(self, notifiers: list[Notifier]):
        self._notifiers = notifiers

    def notify(self, event: str, payload: dict) -> None:
        for notifier in self._notifiers:
            notifier.notify(event, payload)


class YtDlpExtractor:
    """Adapter around the yt-dlp extractor/protocol layer plus ffmpeg."""

    def __init__(self, settings: Settings, notifier: Notifier):
        self._settings = settings
        self._notifier = notifier
        self._version_cache: str | None = None
        self._update_lock = threading.Lock()
        self._updating = False

    def version(self, refresh: bool = False) -> str:
        """Cached version lookup.

        Health checks must never spawn yt-dlp: on a 0.1-vCPU free instance
        that subprocess can exceed Render's 5-second health-check timeout
        while a download is running, causing the instance to be restarted.
        """
        if self._version_cache is not None and not refresh:
            return self._version_cache
        try:
            result = subprocess.run(
                [self._settings.ytdlp_bin, "--version"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self._version_cache = result.stdout.strip() or "unknown"
        except Exception:
            self._version_cache = "unknown"
        return self._version_cache

    def update(self, force: bool = False) -> str:
        settings = self._settings
        if not force and settings.last_update_file.exists():
            try:
                last = float(settings.last_update_file.read_text().strip())
                if time.time() - last < 24 * 3600:
                    return self.version()
            except (OSError, ValueError):
                pass
        before = self.version()
        result = subprocess.run(
            [settings.pip_bin, "install", "-q", "-U", YTDLP_SPEC],
            capture_output=True,
            text=True,
            timeout=600,
        )
        after = self.version(refresh=True)
        if result.returncode != 0 or after == "unknown":
            if before != "unknown":
                subprocess.run(
                    [settings.pip_bin, "install", "-q", f"{YTDLP_SPEC}=={before}"],
                    capture_output=True,
                    text=True,
                    timeout=600,
                )
            self._notifier.notify("ytdlp_update_failed", {"before": before})
            return self.version(refresh=True)
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.last_update_file.write_text(str(time.time()), encoding="utf-8")
        if after != before:
            self._notifier.notify(
                "ytdlp_updated", {"before": before, "after": after}
            )
        return after

    def schedule_update(self, force: bool = False) -> bool:
        """Run the heavy pip update off the request path, at most one at a time."""
        with self._update_lock:
            if self._updating:
                return False
            self._updating = True

        def run() -> None:
            try:
                self.update(force=force)
            except Exception as exc:
                self._notifier.notify(
                    "ytdlp_update_failed", {"error": type(exc).__name__}
                )
            finally:
                with self._update_lock:
                    self._updating = False

        threading.Thread(target=run, daemon=True, name="ytdlp-updater").start()
        return True

    def start_background_updater(self) -> None:
        def loop() -> None:
            time.sleep(60)
            while True:
                self.schedule_update()
                time.sleep(24 * 3600)

        threading.Thread(target=loop, daemon=True, name="ytdlp-scheduler").start()

    def _build_command(
        self, request: ExportRequest, job_dir: Path, base_name: str,
        impersonate: bool | None = None,
    ) -> list[str]:
        command = [
            self._settings.ytdlp_bin,
            "--no-playlist",
            "--max-filesize",
            self._settings.max_file_size,
            "--extractor-args",
            "youtube:player_client=default,android_vr,web_safari",
            "--socket-timeout",
            "30",
            "--concurrent-fragments",
            "1",
            "--buffer-size",
            "16K",
            "--http-chunk-size",
            "1M",
            "--no-mtime",
            "-o",
            str(job_dir / f"{base_name}.%(ext)s"),
        ]
        if self._settings.impersonate_chrome if impersonate is None else impersonate:
            command += ["--impersonate", "chrome"]
        command += strategy_for(request.kind).build_args(request)
        command.append(normalize_media_url(request.url))
        return command

    def extract(self, request: ExportRequest, job_dir: Path, base_name: str) -> Path:
        job_dir.mkdir(parents=True, exist_ok=True)
        command = self._build_command(request, job_dir, base_name)

        def attempt() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=self._settings.download_timeout_seconds,
            )

        # Never run pip inside a user request: it starves the tiny free-tier
        # CPU and trips the platform health check. The background updater
        # keeps yt-dlp current; a failure schedules a forced update so the
        # next attempt uses the newest extractor protocol.
        result = attempt()
        raw = (result.stderr or "") + (result.stdout or "")
        if (result.returncode != 0 and "--impersonate" in command
                and "impersonate" in raw.lower()):
            # curl-cffi missing/broken must degrade, not fail the job.
            self._notifier.notify("impersonate_unavailable_degraded", {})
            command = self._build_command(request, job_dir, base_name,
                                          impersonate=False)
            result = attempt()
            raw = (result.stderr or "") + (result.stdout or "")
        if result.returncode != 0 and ("403" in raw or "Forbidden" in raw):
            # Source sites intermittently 403 one transport fingerprint;
            # retry once with impersonation toggled before failing the job.
            self._notifier.notify("http403_retry_toggle_impersonate", {})
            for partial in job_dir.iterdir():
                if partial.is_file():
                    partial.unlink()
            command = self._build_command(
                request, job_dir, base_name,
                impersonate="--impersonate" not in command)
            result = attempt()

        files = [
            path
            for path in job_dir.iterdir()
            if path.is_file() and not path.name.endswith((".part", ".ytdl"))
        ]
        if result.returncode != 0 or not files:
            self.schedule_update(force=True)
            raise DownloadError(sanitize_download_error(
                (result.stderr or "") + (result.stdout or ""), request.url))

        chosen = next(
            (path for path in files if path.suffix.lstrip(".") == request.format),
            files[0],
        )
        final = job_dir / f"{base_name}.{chosen.suffix.lstrip('.')}"
        if chosen != final:
            chosen.replace(final)
        for extra in job_dir.iterdir():
            if extra != final and extra.is_file():
                extra.unlink()
        return final
