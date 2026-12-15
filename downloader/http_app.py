"""HTTP controller adapter. It translates HTTP <-> application services."""
from __future__ import annotations

import json
import traceback
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from .config import Settings
from .domain import (
    AuthError,
    Clock,
    DomainError,
    ExportRequest,
    MediaExtractor,
    TokenStatus,
)
from .frontend import HTML
from .security import AdminTokenProvider, RateLimiter
from .security import hash_token
from .services import AdminService, DownloadService, TokenService, WorkerQueueService


@dataclass
class Services:
    settings: Settings
    clock: Clock
    extractor: MediaExtractor
    tokens: TokenService
    admin: AdminService
    downloads: DownloadService
    queue: WorkerQueueService
    admin_auth: AdminTokenProvider
    rate_limiter: RateLimiter


def make_handler(services: Services) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = f"InviteDownloader/{services.settings.version}"

        def log_message(self, *args):  # structured events are emitted by services
            pass

        def handle_error(self, request, client_address):
            # Health-check probes routinely close connections early; a broken
            # pipe there is noise, not an application failure.
            import sys

            exc = sys.exc_info()[1]
            if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
                return
            super().handle_error(request, client_address)

        # ---- response helpers -------------------------------------------------
        def _headers(self, content_type: str, length: int) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Admin-Token")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.end_headers()

        def send_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._headers("application/json; charset=utf-8", len(body))
            self.wfile.write(body)

        def send_error_payload(self, exc: DomainError) -> None:
            self.send_json(
                exc.status, {"error": exc.message, "code": exc.code}
            )

        def stream_file(self, path: Path, filename: str) -> None:
            size = path.stat().st_size
            self.send_response(200)
            self.send_header(
                "Content-Disposition",
                f"attachment; filename=\"{quote(filename)}\"",
            )
            self._headers("application/octet-stream", size)
            with path.open("rb") as handle:
                while chunk := handle.read(1024 * 256):
                    self.wfile.write(chunk)

        # ---- request helpers --------------------------------------------------
        def client_key(self) -> str:
            forwarded = self.headers.get("X-Forwarded-For", "")
            if forwarded:
                return forwarded.split(",", 1)[0].strip()
            return self.headers.get("CF-Connecting-IP") or self.client_address[0]

        def read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 64 * 1024:
                raise DomainError("request_too_large", "請求太大", 413)
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                raise DomainError("invalid_json", "請求格式錯誤", 400)
            if not isinstance(payload, dict):
                raise DomainError("invalid_json", "請求格式錯誤", 400)
            return payload

        def require_admin(self) -> None:
            if not services.admin_auth.matches(self.headers.get("X-Admin-Token", "")):
                raise AuthError("管理員權杖錯誤")

        def require_worker(self) -> None:
            expected = services.settings.worker_token_hash
            given = self.headers.get("X-Worker-Token", "")
            if not expected or not given or hash_token(given) != expected:
                raise AuthError("worker 權杖錯誤")

        # ---- routing ----------------------------------------------------------
        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self._headers("text/plain; charset=utf-8", 0)

        def do_GET(self) -> None:
            try:
                parsed = urlparse(self.path)
                if parsed.path == "/":
                    body = HTML.encode("utf-8")
                    self.send_response(200)
                    self._headers("text/html; charset=utf-8", len(body))
                    self.wfile.write(body)
                elif parsed.path == "/api/health":
                    self.send_json(
                        200,
                        {
                            "ok": True,
                            "version": services.settings.version,
                            "yt_dlp": services.extractor.version(),
                            "time": services.clock.now_str(),
                        },
                    )
                elif parsed.path == "/api/admin/pending":
                    self.require_admin()
                    self.send_json(
                        200,
                        {
                            "tokens": [
                                record.public_dict()
                                for record in services.admin.list_tokens()
                            ]
                        },
                    )
                elif parsed.path.startswith("/api/jobs/"):
                    job_id = int(parsed.path.rsplit("/", 1)[-1])
                    token = parse_qs(parsed.query).get("token", [""])[0]
                    self.send_json(200, services.queue.status_for(token, job_id))
                elif parsed.path.startswith("/api/file/"):
                    job_id = int(parsed.path.rsplit("/", 1)[-1])
                    token = parse_qs(parsed.query).get("token", [""])[0]
                    path, filename = services.downloads.authorized_file(token, job_id)
                    self.stream_file(path, filename)
                else:
                    raise DomainError("not_found", "not found", 404)
            except DomainError as exc:
                self.send_error_payload(exc)
            except (ValueError, BrokenPipeError):
                self.send_json(404, {"error": "找不到檔案", "code": "not_found"})
            except Exception:
                traceback.print_exc()
                self.send_json(
                    500, {"error": "伺服器發生錯誤", "code": "internal_error"}
                )

        def do_POST(self) -> None:
            try:
                parsed = urlparse(self.path)
                payload = (
                    {}
                    if parsed.path.startswith("/api/worker/complete/")
                    else self.read_json()
                )
                if parsed.path == "/api/admin/tokens":
                    self.require_admin()
                    record, plaintext = services.tokens.create_token(
                        str(payload.get("label") or "")
                    )
                    self.send_json(
                        200,
                        {"id": record.id, "label": record.label, "token": plaintext},
                    )
                elif parsed.path in ("/api/admin/approve", "/api/admin/revoke"):
                    self.require_admin()
                    status = (
                        TokenStatus.APPROVED
                        if parsed.path.endswith("approve")
                        else TokenStatus.REVOKED
                    )
                    services.admin.set_status(int(payload.get("id")), status)
                    self.send_json(200, {"ok": True, "status": status.value})
                elif parsed.path == "/api/worker/claim":
                    self.require_worker()
                    job = services.queue.claim()
                    self.send_json(200, {"job": job})
                elif parsed.path.startswith("/api/worker/complete/"):
                    self.require_worker()
                    job_id = int(parsed.path.rsplit("/", 1)[-1])
                    filename = parse_qs(parsed.query).get("filename", [""])[0]
                    length = int(self.headers.get("Content-Length") or 0)
                    if length <= 0 or length > 2 * 1024 * 1024 * 1024:
                        raise DomainError("bad_upload", "檔案大小不正確", 400)
                    data = self.rfile.read(length)
                    services.queue.complete(job_id, filename, data)
                    self.send_json(200, {"ok": True})
                elif parsed.path.startswith("/api/worker/fail/"):
                    self.require_worker()
                    job_id = int(parsed.path.rsplit("/", 1)[-1])
                    services.queue.fail(job_id, str(payload.get("error") or "下載失敗"))
                    self.send_json(200, {"ok": True})
                elif parsed.path == "/api/download":
                    self._download(payload)
                else:
                    raise DomainError("not_found", "not found", 404)
            except DomainError as exc:
                self.send_error_payload(exc)
            except Exception:
                traceback.print_exc()
                self.send_json(
                    500, {"error": "伺服器發生錯誤", "code": "internal_error"}
                )

        def _download(self, payload: dict) -> None:
            client = self.client_key()
            if services.rate_limiter.is_limited(client):
                raise DomainError(
                    "rate_limited", "嘗試太多次，請稍後再試", 429
                )
            plaintext = str(payload.get("token") or "").strip()
            try:
                token = services.tokens.require_approved(
                    plaintext, str(payload.get("name") or "")
                )
            except AuthError:
                services.rate_limiter.record_failure(client)
                raise
            request = ExportRequest.from_payload(payload)
            if services.settings.worker_mode:
                job_id = services.queue.enqueue(token, request)
                self.send_json(202, {"job_id": job_id, "status": "queued"})
                return
            result = services.downloads.download(token, request)
            self.send_json(
                200,
                {
                    "job_id": result.job_id,
                    "filename": result.filename,
                    "download_url": (
                        f"/api/file/{result.job_id}?token={quote(plaintext)}"
                    ),
                },
            )

    return Handler
