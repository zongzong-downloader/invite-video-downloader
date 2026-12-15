"""Composition root and command-line interface.

This is the only module that knows which concrete adapters are used.
"""
from __future__ import annotations

import json
import sys
from http.server import ThreadingHTTPServer

from .adapters import CompositeNotifier, JsonlNotifier, TaipeiClock, WebhookNotifier, YtDlpExtractor
from .config import Settings
from .domain import TokenStatus
from .http_app import Services, make_handler
from .repositories import Database, SqliteJobRepository, SqliteTokenRepository
from .security import AdminTokenProvider, RateLimiter, UrlValidator
from .services import AdminService, DownloadService, TokenService, WorkerQueueService


def build_services(settings: Settings) -> Services:
    clock = TaipeiClock(settings.timezone_name)
    notifiers = [JsonlNotifier(settings.notify_log, clock)]
    if settings.notify_webhook_url:
        notifiers.append(WebhookNotifier(settings.notify_webhook_url, clock))
    notifier = CompositeNotifier(notifiers)

    database = Database(settings.db_path)
    token_repository = SqliteTokenRepository(database)
    job_repository = SqliteJobRepository(database)
    extractor = YtDlpExtractor(settings, notifier)

    return Services(
        settings=settings,
        clock=clock,
        extractor=extractor,
        tokens=TokenService(token_repository, notifier, clock),
        admin=AdminService(token_repository, notifier, clock, settings),
        downloads=DownloadService(
            settings=settings,
            tokens=token_repository,
            jobs=job_repository,
            extractor=extractor,
            url_validator=UrlValidator(settings.allow_fake_ip_dns),
            notifier=notifier,
            clock=clock,
        ),
        queue=WorkerQueueService(
            settings=settings,
            tokens=token_repository,
            jobs=job_repository,
            url_validator=UrlValidator(settings.allow_fake_ip_dns),
            notifier=notifier,
            clock=clock,
        ),
        admin_auth=AdminTokenProvider(settings.admin_token_file),
        rate_limiter=RateLimiter(),
    )


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    command = args[0] if args else "serve"
    settings = Settings.from_env()
    services = build_services(settings)

    if command == "serve":
        services.admin_auth.token()  # create local admin token if needed
        services.admin.seed_from_environment()
        services.extractor.version()  # warm cache before health checks arrive
        services.extractor.start_background_updater()
        print(
            f"invite-downloader v{settings.version} on "
            f"http://{settings.host}:{settings.port} "
            f"yt-dlp {services.extractor.version()}",
            flush=True,
        )
        ThreadingHTTPServer(
            (settings.host, settings.port), make_handler(services)
        ).serve_forever()
        return 0
    if command == "create-token":
        record, plaintext = services.tokens.create_token(args[1])
        print(
            json.dumps(
                {"id": record.id, "label": record.label, "token": plaintext},
                ensure_ascii=False,
            )
        )
        return 0
    if command == "pending":
        for record in services.admin.list_tokens():
            print(record.public_dict())
        return 0
    if command in ("approve", "revoke"):
        status = TokenStatus.APPROVED if command == "approve" else TokenStatus.REVOKED
        services.admin.set_status(int(args[1]), status)
        print(status.value, args[1])
        return 0
    if command == "worker":
        from .worker import run_worker

        return run_worker()
    if command == "update":
        print("yt-dlp", services.extractor.update(force=True))
        return 0
    print("commands: serve | create-token <label> | pending | approve <id> | "
          "revoke <id> | update")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
