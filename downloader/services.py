"""Application services: use cases expressed against domain ports."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .config import Settings, parse_seed_hashes
from .domain import (
    AuthError,
    Clock,
    DomainError,
    ExportRequest,
    JobRepository,
    MediaExtractor,
    NotFoundError,
    Notifier,
    PendingApprovalError,
    RateLimitError,
    TokenRecord,
    TokenRepository,
    TokenStatus,
    ValidationError,
)
from .security import UrlValidator, generate_invite_token, hash_token


@dataclass(frozen=True)
class DownloadResult:
    job_id: int
    filename: str


class TokenService:
    def __init__(
        self,
        tokens: TokenRepository,
        notifier: Notifier,
        clock: Clock,
    ):
        self._tokens = tokens
        self._notifier = notifier
        self._clock = clock

    def create_token(self, label: str) -> tuple[TokenRecord, str]:
        label = label.strip()
        if not label:
            raise ValidationError("要給這組權杖一個名字")
        plaintext = generate_invite_token()
        record = self._tokens.create(label, hash_token(plaintext), self._clock.now_str())
        return record, plaintext

    def find(self, plaintext: str) -> TokenRecord | None:
        plaintext = plaintext.strip()
        if not plaintext:
            return None
        return self._tokens.get_by_hash(hash_token(plaintext))

    def require_approved(self, plaintext: str, claimed_name: str) -> TokenRecord:
        record = self.find(plaintext)
        if record is None:
            raise AuthError()
        if record.status == TokenStatus.REVOKED:
            raise AuthError("這組權杖已被停用")
        if record.status == TokenStatus.APPROVED:
            return record
        name = claimed_name.strip() or record.label
        transitioned = self._tokens.mark_pending(
            record.id, name, self._clock.now_str()
        )
        if transitioned:
            self._notifier.notify(
                "approval_request",
                {
                    "token_id": record.id,
                    "label": record.label,
                    "claimed_name": name,
                },
            )
        raise PendingApprovalError()


class AdminService:
    def __init__(
        self,
        tokens: TokenRepository,
        notifier: Notifier,
        clock: Clock,
        settings: Settings,
    ):
        self._tokens = tokens
        self._notifier = notifier
        self._clock = clock
        self._settings = settings

    def seed_from_environment(self) -> None:
        now = self._clock.now_str()
        for raw, status in (
            (self._settings.pending_token_hashes, TokenStatus.PENDING),
            (self._settings.approved_token_hashes, TokenStatus.APPROVED),
            (self._settings.revoked_token_hashes, TokenStatus.REVOKED),
        ):
            for label, token_hash in parse_seed_hashes(raw):
                self._tokens.seed(label, token_hash, status, now)

    def list_tokens(self) -> list[TokenRecord]:
        return self._tokens.list_all()

    def set_status(self, token_id: int, status: TokenStatus) -> None:
        self._tokens.set_status(token_id, status, self._clock.now_str())
        self._notifier.notify(f"token_{status.value}", {"token_id": token_id})


class DownloadService:
    def __init__(
        self,
        settings: Settings,
        tokens: TokenRepository,
        jobs: JobRepository,
        extractor: MediaExtractor,
        url_validator: UrlValidator,
        notifier: Notifier,
        clock: Clock,
    ):
        self._settings = settings
        self._tokens = tokens
        self._jobs = jobs
        self._extractor = extractor
        self._url_validator = url_validator
        self._notifier = notifier
        self._clock = clock
        self._token_locks: dict[int, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._global_slots = threading.BoundedSemaphore(
            settings.max_concurrent_downloads
        )

    def _lock_for(self, token_id: int) -> threading.Lock:
        with self._locks_guard:
            return self._token_locks.setdefault(token_id, threading.Lock())

    def download(self, token: TokenRecord, request: ExportRequest) -> DownloadResult:
        self._url_validator.validate(request.url)
        token_lock = self._lock_for(token.id)
        if not token_lock.acquire(blocking=False):
            raise RateLimitError("上一支還在下載中")
        if not self._global_slots.acquire(blocking=False):
            token_lock.release()
            raise RateLimitError("目前有人正在下載，請稍後再試")
        started = time.monotonic()
        job = None
        try:
            job = self._jobs.create(token.id, request, self._clock.now_str())
            job_dir = self._settings.downloads_dir / str(job.id)
            final_path = self._extractor.extract(
                request, job_dir, self._clock.file_base_name()
            )
            self._jobs.complete(job.id, final_path.name, final_path)
            self._tokens.record_download(token.id, self._clock.now_str())
            self._notifier.notify(
                "download_completed",
                {
                    "job_id": job.id,
                    "token_id": token.id,
                    "host": UrlValidator.host_of(request.url),
                    "kind": request.kind.value,
                    "format": request.format,
                    "seconds": round(time.monotonic() - started, 2),
                },
            )
            return DownloadResult(job_id=job.id, filename=final_path.name)
        except DomainError as exc:
            if job is not None:
                self._jobs.fail(job.id, exc.message)
            self._notifier.notify(
                "download_failed",
                {
                    "job_id": job.id if job else None,
                    "token_id": token.id,
                    "host": UrlValidator.host_of(request.url),
                    "kind": request.kind.value,
                    "format": request.format,
                    "code": exc.code,
                    "seconds": round(time.monotonic() - started, 2),
                },
            )
            raise
        finally:
            self._global_slots.release()
            token_lock.release()

    def authorized_file(self, plaintext_token: str, job_id: int) -> tuple[Path, str]:
        token = self._tokens.get_by_hash(hash_token(plaintext_token.strip()))
        job = self._jobs.get(job_id)
        if (
            token is None
            or job is None
            or job.token_id != token.id
            or job.status != "done"
            or not job.filepath
            or not job.filename
        ):
            raise NotFoundError()
        path = Path(job.filepath)
        if not path.exists():
            raise NotFoundError("檔案已不存在")
        return path, job.filename


class WorkerQueueService:
    """Render-side queue: the assistant's computer polls outbound, downloads
    through its own IP, and uploads the finished file back. Render never
    needs an inbound connection to the worker."""

    def __init__(
        self,
        settings: Settings,
        tokens: TokenRepository,
        jobs: JobRepository,
        url_validator: UrlValidator,
        notifier: Notifier,
        clock: Clock,
    ):
        self._settings = settings
        self._tokens = tokens
        self._jobs = jobs
        self._url_validator = url_validator
        self._notifier = notifier
        self._clock = clock

    def enqueue(self, token: TokenRecord, request: ExportRequest) -> int:
        self._url_validator.validate(request.url)
        job = self._jobs.create(token.id, request, self._clock.now_str(), queued=True)
        self._notifier.notify(
            "job_queued",
            {"job_id": job.id, "token_id": token.id,
             "host": UrlValidator.host_of(request.url),
             "kind": request.kind.value, "format": request.format},
        )
        return job.id

    def claim(self):
        job = self._jobs.claim_next_queued()
        if job is None:
            return None
        return {
            "job_id": job.id,
            "url": job.url,
            "kind": job.kind.value,
            "format": job.format,
            "subtitle_lang": job.subtitle_lang,
        }

    def complete(self, job_id: int, filename: str, data: bytes) -> None:
        job = self._jobs.get(job_id)
        if job is None or job.status != "running":
            raise NotFoundError("找不到工作")
        safe_name = Path(filename).name
        job_dir = self._settings.downloads_dir / str(job_id)
        job_dir.mkdir(parents=True, exist_ok=True)
        path = job_dir / safe_name
        path.write_bytes(data)
        self._jobs.complete(job_id, safe_name, path)
        self._tokens.record_download(job.token_id, self._clock.now_str())
        self._notifier.notify(
            "download_completed",
            {"job_id": job_id, "token_id": job.token_id, "via": "worker",
             "bytes": len(data)},
        )

    def fail(self, job_id: int, error: str) -> None:
        self._jobs.fail(job_id, error)
        self._notifier.notify("download_failed", {"job_id": job_id, "via": "worker"})

    def status_for(self, plaintext_token: str, job_id: int) -> dict:
        token = self._tokens.get_by_hash(hash_token(plaintext_token.strip()))
        job = self._jobs.get(job_id)
        if token is None or job is None or job.token_id != token.id:
            raise NotFoundError("找不到工作")
        return {
            "job_id": job.id,
            "status": job.status,
            "filename": job.filename,
            "error": job.error,
        }
