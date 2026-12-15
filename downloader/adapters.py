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
from .strategies import strategy_for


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
            [settings.pip_bin, "install", "-q", "-U", "yt-dlp[default,curl-cffi]"],
            capture_output=True,
            text=True,
            timeout=600,
        )
        after = self.version(refresh=True)
        if result.returncode != 0 or after == "unknown":
            if before != "unknown":
                subprocess.run(
                    [settings.pip_bin, "install", "-q", f"yt-dlp=={before}"],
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
        self, request: ExportRequest, job_dir: Path, base_name: str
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
        if self._settings.impersonate_chrome:
            command += ["--impersonate", "chrome"]
        command += strategy_for(request.kind).build_args(request)
        command.append(request.url)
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

        files = [
            path
            for path in job_dir.iterdir()
            if path.is_file() and not path.name.endswith((".part", ".ytdl"))
        ]
        if result.returncode != 0 or not files:
            self.schedule_update(force=True)
            error = (result.stderr or result.stdout or "下載失敗").strip()[-800:]
            raise DownloadError(error + "\n已觸發抓取協議更新，稍後再試一次可能就好了")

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
