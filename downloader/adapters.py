"""Concrete adapters for clock, notifications, and yt-dlp/ffmpeg."""
from __future__ import annotations

import json
import subprocess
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

    def version(self) -> str:
        try:
            result = subprocess.run(
                [self._settings.ytdlp_bin, "--version"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            return result.stdout.strip() or "unknown"
        except Exception:
            return "unknown"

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
        after = self.version()
        if result.returncode != 0 or after == "unknown":
            if before != "unknown":
                subprocess.run(
                    [settings.pip_bin, "install", "-q", f"yt-dlp=={before}"],
                    capture_output=True,
                    text=True,
                    timeout=600,
                )
            self._notifier.notify("ytdlp_update_failed", {"before": before})
            return self.version()
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.last_update_file.write_text(str(time.time()), encoding="utf-8")
        if after != before:
            self._notifier.notify(
                "ytdlp_updated", {"before": before, "after": after}
            )
        return after

    def _build_command(
        self, request: ExportRequest, job_dir: Path, base_name: str
    ) -> list[str]:
        command = [
            self._settings.ytdlp_bin,
            "--no-playlist",
            "--max-filesize",
            self._settings.max_file_size,
            "--extractor-args",
            "youtube:player_client=default,android_vr,tv_embedded,web_safari",
            "--socket-timeout",
            "30",
            "-o",
            str(job_dir / f"{base_name}.%(ext)s"),
        ]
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

        self.update()
        result = attempt()
        if result.returncode != 0:
            # The platform protocol may have changed: update once, retry once.
            self.update(force=True)
            result = attempt()

        files = [
            path
            for path in job_dir.iterdir()
            if path.is_file() and not path.name.endswith((".part", ".ytdl"))
        ]
        if result.returncode != 0 or not files:
            error = (result.stderr or result.stdout or "下載失敗").strip()[-800:]
            raise DownloadError(error)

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
