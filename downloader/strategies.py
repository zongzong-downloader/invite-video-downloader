"""Export strategies.

Each export kind owns its yt-dlp argument construction. The registry is the
factory boundary: services ask for a strategy by kind and never branch on
format details themselves.
"""
from __future__ import annotations

from typing import Protocol

from .domain import ExportKind, ExportRequest


class ExportStrategy(Protocol):
    def build_args(self, request: ExportRequest) -> list[str]: ...


class VideoExportStrategy:
    def build_args(self, request: ExportRequest) -> list[str]:
        # Cap at 1080p: free-tier CPU/RAM/bandwidth are the binding limits.
        args = ["-f", "bv*[height<=1080]+ba/b[height<=1080]/b"]
        if request.format == "mov":
            args += ["--recode-video", "mov"]
        else:
            args += ["--merge-output-format", request.format]
        return args


class AudioExportStrategy:
    def build_args(self, request: ExportRequest) -> list[str]:
        return ["-x", "--audio-format", request.format, "--audio-quality", "0"]


class SubtitleExportStrategy:
    def build_args(self, request: ExportRequest) -> list[str]:
        return [
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            request.subtitle_lang or "zh.*,en.*",
            "--convert-subs",
            request.format,
        ]


_STRATEGIES: dict[ExportKind, ExportStrategy] = {
    ExportKind.VIDEO: VideoExportStrategy(),
    ExportKind.AUDIO: AudioExportStrategy(),
    ExportKind.SUBTITLE: SubtitleExportStrategy(),
}


def strategy_for(kind: ExportKind) -> ExportStrategy:
    return _STRATEGIES[kind]
