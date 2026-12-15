"""Configuration value object.

All environment access is concentrated here so the rest of the system can be
tested with explicit settings instead of global state.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _read_version(base_dir: Path) -> str:
    env_version = os.environ.get("APP_VERSION", "").strip()
    if env_version:
        return env_version
    version_file = base_dir / "VERSION"
    if version_file.exists():
        return version_file.read_text(encoding="utf-8").strip() or "unknown"
    return "unknown"


def parse_seed_hashes(raw: str) -> list[tuple[str, str]]:
    """Parse ``label:sha256hex,label2:sha256hex`` seed configuration."""
    seeds: list[tuple[str, str]] = []
    for pair in raw.split(","):
        pair = pair.strip()
        if not pair or ":" not in pair:
            continue
        label, token_hash = pair.split(":", 1)
        label = label.strip()
        token_hash = token_hash.strip().lower()
        if label and len(token_hash) == 64:
            seeds.append((label, token_hash))
    return seeds


@dataclass(frozen=True)
class Settings:
    base_dir: Path
    host: str = "127.0.0.1"
    port: int = 8765
    timezone_name: str = "Asia/Taipei"
    max_file_size: str = "2G"
    max_concurrent_downloads: int = 1
    download_timeout_seconds: int = 900
    allow_fake_ip_dns: bool = False
    notify_webhook_url: str = ""
    worker_mode: bool = False
    worker_token_hash: str = ""
    impersonate_chrome: bool = True
    approved_token_hashes: str = ""
    pending_token_hashes: str = ""
    revoked_token_hashes: str = ""
    version: str = "unknown"

    @property
    def data_dir(self) -> Path:
        return self.base_dir / "data"

    @property
    def downloads_dir(self) -> Path:
        return self.base_dir / "downloads"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def notify_log(self) -> Path:
        return self.data_dir / "notifications.jsonl"

    @property
    def admin_token_file(self) -> Path:
        return self.data_dir / "admin_token.txt"

    @property
    def last_update_file(self) -> Path:
        return self.data_dir / "last_ytdlp_update.txt"

    @property
    def venv_bin(self) -> Path:
        return self.base_dir / ".venv" / "bin"

    @property
    def ytdlp_bin(self) -> str:
        return str(self.venv_bin / "yt-dlp")

    @property
    def pip_bin(self) -> str:
        return str(self.venv_bin / "pip")

    @classmethod
    def from_env(cls, base_dir: Path | None = None) -> "Settings":
        base = (base_dir or Path(__file__).resolve().parent.parent).resolve()
        return cls(
            base_dir=base,
            host=os.environ.get("HOST", "127.0.0.1"),
            port=int(os.environ.get("PORT", "8765")),
            max_concurrent_downloads=max(
                1, int(os.environ.get("MAX_CONCURRENT_DOWNLOADS", "1"))
            ),
            allow_fake_ip_dns=os.environ.get("ALLOW_FAKE_IP_DNS", "") == "1",
            notify_webhook_url=os.environ.get("NOTIFY_WEBHOOK_URL", "").strip(),
            worker_mode=os.environ.get("WORKER_MODE", "") == "1",
            worker_token_hash=os.environ.get("WORKER_TOKEN_HASH", "").strip().lower(),
            impersonate_chrome=os.environ.get("IMPERSONATE_CHROME", "1") == "1",
            approved_token_hashes=os.environ.get("APPROVED_TOKEN_HASHES", ""),
            pending_token_hashes=os.environ.get("PENDING_TOKEN_HASHES", ""),
            revoked_token_hashes=os.environ.get("REVOKED_TOKEN_HASHES", ""),
            version=_read_version(base),
        )
