"""Domain models, errors, and ports.

This module has no HTTP, SQLite, or subprocess dependencies. Application
services depend on these abstractions; concrete adapters implement them.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol


class DomainError(Exception):
    """Expected failure with a stable code and user-facing message."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class ValidationError(DomainError):
    def __init__(self, message: str):
        super().__init__("validation_error", message, 400)


class AuthError(DomainError):
    def __init__(self, message: str = "權杖不正確"):
        super().__init__("auth_error", message, 403)


class PendingApprovalError(DomainError):
    def __init__(self):
        super().__init__(
            "pending_approval",
            "已通知管理員，等大王通過後這組權杖就能用了",
            202,
        )


class RateLimitError(DomainError):
    def __init__(self, message: str):
        super().__init__("rate_limited", message, 429)


class NotFoundError(DomainError):
    def __init__(self, message: str = "找不到檔案"):
        super().__init__("not_found", message, 404)


class DownloadError(DomainError):
    def __init__(self, message: str):
        super().__init__("download_failed", message, 400)


class TokenStatus(str, Enum):
    UNUSED = "unused"
    PENDING = "pending"
    APPROVED = "approved"
    REVOKED = "revoked"


class ExportKind(str, Enum):
    VIDEO = "video"
    AUDIO = "audio"
    SUBTITLE = "subtitle"


SUPPORTED_FORMATS: dict[ExportKind, frozenset[str]] = {
    ExportKind.VIDEO: frozenset({"mp4", "mkv", "webm", "mov"}),
    ExportKind.AUDIO: frozenset({"mp3", "m4a", "opus", "wav", "flac"}),
    ExportKind.SUBTITLE: frozenset({"srt", "vtt", "ass"}),
}


@dataclass(frozen=True)
class TokenRecord:
    id: int
    label: str
    claimed_name: str | None
    token_hash: str
    status: TokenStatus
    created_at: str
    first_used_at: str | None = None
    approved_at: str | None = None
    last_used_at: str | None = None
    download_count: int = 0

    def public_dict(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "claimed_name": self.claimed_name,
            "status": self.status.value,
            "first_used_at": self.first_used_at,
            "download_count": self.download_count,
        }


@dataclass(frozen=True)
class JobRecord:
    id: int
    token_id: int
    url: str
    kind: ExportKind
    format: str
    status: str
    filename: str | None = None
    filepath: str | None = None
    error: str | None = None
    created_at: str = ""
    subtitle_lang: str = ""


@dataclass(frozen=True)
class ExportRequest:
    url: str
    kind: ExportKind
    format: str
    subtitle_lang: str = ""

    @classmethod
    def from_payload(cls, payload: dict) -> "ExportRequest":
        url = str(payload.get("url") or "").strip()
        if not url:
            raise ValidationError("請貼上影片連結")
        try:
            kind = ExportKind(str(payload.get("kind") or "video").lower())
        except ValueError:
            raise ValidationError("不支援的匯出類型")
        fmt = str(payload.get("format") or "mp4").lower().strip()
        if fmt not in SUPPORTED_FORMATS[kind]:
            raise ValidationError("不支援的匯出格式")
        return cls(
            url=url,
            kind=kind,
            format=fmt,
            subtitle_lang=str(payload.get("subtitle_lang") or "").strip(),
        )


class Clock(Protocol):
    def now_str(self) -> str: ...
    def file_base_name(self) -> str: ...


class Notifier(Protocol):
    def notify(self, event: str, payload: dict) -> None: ...


class TokenRepository(Protocol):
    def create(self, label: str, token_hash: str, created_at: str) -> TokenRecord: ...
    def get_by_hash(self, token_hash: str) -> TokenRecord | None: ...
    def list_all(self) -> list[TokenRecord]: ...
    def seed(self, label: str, token_hash: str, status: TokenStatus, now: str) -> None: ...
    def mark_pending(self, token_id: int, claimed_name: str, now: str) -> bool: ...
    def set_status(self, token_id: int, status: TokenStatus, now: str) -> None: ...
    def record_download(self, token_id: int, now: str) -> None: ...


class JobRepository(Protocol):
    def create(self, token_id: int, request: ExportRequest, now: str) -> JobRecord: ...
    def get(self, job_id: int) -> JobRecord | None: ...
    def complete(self, job_id: int, filename: str, filepath: Path) -> None: ...
    def fail(self, job_id: int, error: str) -> None: ...
    def claim_next_queued(self) -> JobRecord | None: ...


class MediaExtractor(Protocol):
    def version(self) -> str: ...
    def update(self, force: bool = False) -> str: ...
    def schedule_update(self, force: bool = False) -> bool: ...
    def start_background_updater(self) -> None: ...
    def extract(self, request: ExportRequest, job_dir: Path, base_name: str) -> Path: ...
