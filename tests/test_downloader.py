import tempfile
import unittest
from pathlib import Path

from downloader.config import Settings, parse_seed_hashes
from downloader.domain import (
    AuthError,
    ExportKind,
    ExportRequest,
    PendingApprovalError,
    TokenStatus,
    ValidationError,
)
from downloader.repositories import Database, SqliteJobRepository, SqliteTokenRepository
from downloader.security import RateLimiter, UrlValidator, hash_token
from downloader.services import AdminService, DownloadService, TokenService
from downloader.strategies import strategy_for


class FakeClock:
    def now_str(self):
        return "2026-12-15 18:30:00"

    def file_base_name(self):
        return "202612151830"


class FakeNotifier:
    def __init__(self):
        self.events = []

    def notify(self, event, payload):
        self.events.append((event, payload))


class FakeExtractor:
    def version(self):
        return "test"

    def update(self, force=False):
        return "test"

    def schedule_update(self, force=False):
        return True

    def start_background_updater(self):
        pass

    def extract(self, request, job_dir, base_name):
        job_dir.mkdir(parents=True, exist_ok=True)
        path = job_dir / f"{base_name}.{request.format}"
        path.write_bytes(b"fake-media")
        return path


class DownloaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.settings = Settings(base_dir=self.base, version="test")
        self.clock = FakeClock()
        self.notifier = FakeNotifier()
        database = Database(self.settings.db_path)
        self.token_repo = SqliteTokenRepository(database)
        self.job_repo = SqliteJobRepository(database)
        self.tokens = TokenService(self.token_repo, self.notifier, self.clock)
        self.admin = AdminService(
            self.token_repo, self.notifier, self.clock, self.settings
        )
        self.downloads = DownloadService(
            settings=self.settings,
            tokens=self.token_repo,
            jobs=self.job_repo,
            extractor=FakeExtractor(),
            url_validator=UrlValidator(),
            notifier=self.notifier,
            clock=self.clock,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_token_lifecycle_pending_notifies_once_then_approval_works(self):
        record, plaintext = self.tokens.create_token("親友")
        with self.assertRaises(PendingApprovalError):
            self.tokens.require_approved(plaintext, "親友")
        with self.assertRaises(PendingApprovalError):
            self.tokens.require_approved(plaintext, "親友")
        self.assertEqual(
            [event for event, _ in self.notifier.events], ["approval_request"]
        )
        self.admin.set_status(record.id, TokenStatus.APPROVED)
        approved = self.tokens.require_approved(plaintext, "親友")
        self.assertEqual(approved.status, TokenStatus.APPROVED)

    def test_wrong_and_revoked_tokens_are_rejected(self):
        record, plaintext = self.tokens.create_token("親友")
        with self.assertRaises(AuthError):
            self.tokens.require_approved("inv_wrong", "x")
        self.admin.set_status(record.id, TokenStatus.REVOKED)
        with self.assertRaises(AuthError):
            self.tokens.require_approved(plaintext, "親友")

    def test_seed_precedence_does_not_downgrade_approved(self):
        token_hash = hash_token("inv_example")
        self.token_repo.seed("A", token_hash, TokenStatus.APPROVED, self.clock.now_str())
        self.token_repo.seed("A", token_hash, TokenStatus.PENDING, self.clock.now_str())
        self.assertEqual(
            self.token_repo.get_by_hash(token_hash).status, TokenStatus.APPROVED
        )
        self.token_repo.seed("A", token_hash, TokenStatus.REVOKED, self.clock.now_str())
        self.assertEqual(
            self.token_repo.get_by_hash(token_hash).status, TokenStatus.REVOKED
        )

    def test_download_service_uses_fake_extractor_and_timestamp_name(self):
        record, plaintext = self.tokens.create_token("大王")
        self.admin.set_status(record.id, TokenStatus.APPROVED)
        approved = self.tokens.require_approved(plaintext, "大王")
        request = ExportRequest(
            url="https://example.com/video", kind=ExportKind.AUDIO, format="mp3"
        )
        # Avoid DNS dependence in unit tests; URL validation has its own tests.
        self.downloads._url_validator.validate = lambda url: url
        result = self.downloads.download(approved, request)
        self.assertEqual(result.filename, "202612151830.mp3")
        path, filename = self.downloads.authorized_file(plaintext, result.job_id)
        self.assertTrue(path.exists())
        self.assertEqual(filename, "202612151830.mp3")

    def test_export_request_validation(self):
        with self.assertRaises(ValidationError):
            ExportRequest.from_payload(
                {"url": "https://example.com", "kind": "audio", "format": "mp4"}
            )
        request = ExportRequest.from_payload(
            {"url": "https://example.com", "kind": "subtitle", "format": "srt"}
        )
        self.assertEqual(request.kind, ExportKind.SUBTITLE)

    def test_strategies_build_expected_args(self):
        video = strategy_for(ExportKind.VIDEO).build_args(
            ExportRequest("https://example.com", ExportKind.VIDEO, "mov")
        )
        self.assertIn("--recode-video", video)
        self.assertIn("height<=1080", video[1])
        audio = strategy_for(ExportKind.AUDIO).build_args(
            ExportRequest("https://example.com", ExportKind.AUDIO, "flac")
        )
        self.assertEqual(audio[:3], ["-x", "--audio-format", "flac"])
        subs = strategy_for(ExportKind.SUBTITLE).build_args(
            ExportRequest("https://example.com", ExportKind.SUBTITLE, "ass")
        )
        self.assertIn("--write-auto-subs", subs)

    def test_url_validator_blocks_localhost_and_bad_scheme(self):
        validator = UrlValidator()
        with self.assertRaises(ValidationError):
            validator.validate("file:///etc/passwd")
        with self.assertRaises(ValidationError):
            validator.validate("http://localhost:8765")

    def test_ytdlp_version_is_cached_for_health_checks(self):
        from unittest.mock import patch

        from downloader.adapters import YtDlpExtractor

        extractor = YtDlpExtractor(self.settings, self.notifier)
        completed = type("Completed", (), {"stdout": "2026.12.12\n"})()
        with patch(
            "downloader.adapters.subprocess.run", return_value=completed
        ) as run:
            self.assertEqual(extractor.version(), "2026.12.12")
            self.assertEqual(extractor.version(), "2026.12.12")
            self.assertEqual(run.call_count, 1)

    def test_frontend_script_is_valid_javascript(self):
        # Regression: a Python string turned the JS escape '\n' into a real
        # newline inside a JS string literal, so the whole inline script
        # failed to parse: the format list stayed empty and the download
        # button did nothing. The script must reach the browser verbatim.
        import re
        import shutil
        import subprocess

        from downloader.frontend import HTML

        self.assertIn('<option value="mp4">mp4</option>', HTML)
        script = re.search(r"<script>(.*)</script>", HTML, re.S).group(1)
        self.assertIn(r"'\n'", script)
        node = shutil.which("node")
        if node is None:
            self.skipTest("node not available for JS syntax check")
        script_path = self.base / "frontend.js"
        script_path.write_text(script, encoding="utf-8")
        result = subprocess.run(
            [node, "--check", str(script_path)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_worker_allows_fake_ip_dns_by_default(self):
        # Regression: the worker host resolves public names to 198.18.0.0/15
        # fake IPs. Restarting the worker without ALLOW_FAKE_IP_DNS=1 made
        # the SSRF guard reject instagram.com as an internal address and
        # the queued job failed. The worker must allow fake-IP DNS by
        # default while still blocking real private addresses.
        import os
        from unittest.mock import patch

        from downloader.worker import allow_fake_ip_dns

        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(allow_fake_ip_dns())
        with patch.dict(os.environ, {"ALLOW_FAKE_IP_DNS": "0"}):
            self.assertFalse(allow_fake_ip_dns())

        fake = [(None, None, None, "", ("198.18.44.21", 0))]
        with patch("downloader.security.socket.getaddrinfo", return_value=fake):
            url = "https://www.instagram.com/share/example"
            self.assertEqual(UrlValidator(True).validate(url), url)
            with self.assertRaises(ValidationError):
                UrlValidator(False).validate(url)

    def test_rate_limiter_and_seed_parser(self):
        limiter = RateLimiter(limit=2, window_seconds=60)
        limiter.record_failure("1.2.3.4")
        self.assertFalse(limiter.is_limited("1.2.3.4"))
        limiter.record_failure("1.2.3.4")
        self.assertTrue(limiter.is_limited("1.2.3.4"))
        seeds = parse_seed_hashes("A:" + "a" * 64 + ",bad,B:" + "b" * 64)
        self.assertEqual([label for label, _ in seeds], ["A", "B"])

    def test_update_rollback_keeps_ytdlp_extras(self):
        # Regression: rollback installed bare yt-dlp==<ver>, stripping
        # curl-cffi and breaking --impersonate chrome.
        from unittest.mock import patch
        from downloader.adapters import YtDlpExtractor
        extractor = YtDlpExtractor(self.settings, self.notifier)
        calls = []
        def fake_run(cmd, **kw):
            calls.append(cmd)
            rc = 1 if "-U" in cmd else 0
            return type("C", (), {"returncode": rc, "stdout": "", "stderr": ""})()
        with patch.object(extractor, "version", side_effect=["2026.12.12", "unknown", "2026.12.12"]), \
             patch("downloader.adapters.subprocess.run", side_effect=fake_run):
            extractor.update(force=True)
        self.assertIn("yt-dlp[default,curl-cffi]==2026.12.12", calls[-1])

    def test_impersonate_failure_degrades_and_errors_are_sanitized(self):
        from unittest.mock import patch
        from downloader.adapters import YtDlpExtractor, sanitize_download_error
        from downloader.domain import DownloadError
        extractor = YtDlpExtractor(self.settings, self.notifier)
        job_dir = self.base / "job1"
        seen = []
        def fake_run(cmd, **kw):
            seen.append(cmd)
            if "--impersonate" in cmd:
                return type("C", (), {"returncode": 1, "stdout": "",
                    "stderr": "ERROR: impersonate target chrome not available, curl_cffi missing"})()
            job_dir.mkdir(parents=True, exist_ok=True)
            (job_dir / "202612160900.mp4").write_bytes(b"x")
            return type("C", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        req = ExportRequest("https://example.com/v", ExportKind.VIDEO, "mp4")
        with patch("downloader.adapters.subprocess.run", side_effect=fake_run):
            out = extractor.extract(req, job_dir, "202612160900")
        self.assertTrue(out.exists())
        self.assertNotIn("--impersonate", seen[-1])
        msg = sanitize_download_error(
            "Traceback (most recent call last):\nERROR: [Instagram] x: login required")
        self.assertNotIn("Traceback", msg)
        self.assertIn("reel 原始連結", msg)

    def test_http403_retries_with_impersonate_toggled(self):
        from unittest.mock import patch
        from downloader.adapters import YtDlpExtractor
        extractor = YtDlpExtractor(self.settings, self.notifier)
        job_dir = self.base / "job403"
        seen = []
        def fake_run(cmd, **kw):
            seen.append(cmd)
            if len(seen) == 1:
                return type("C", (), {"returncode": 1, "stdout": "",
                    "stderr": "ERROR: unable to download video data: HTTP Error 403: Forbidden"})()
            job_dir.mkdir(parents=True, exist_ok=True)
            (job_dir / "202612161050.mp3").write_bytes(b"x")
            return type("C", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        req = ExportRequest("https://example.com/v", ExportKind.AUDIO, "mp3")
        with patch("downloader.adapters.subprocess.run", side_effect=fake_run):
            out = extractor.extract(req, job_dir, "202612161050")
        self.assertTrue(out.exists())
        self.assertEqual(len(seen), 2)
        self.assertNotEqual("--impersonate" in seen[0], "--impersonate" in seen[1])

    def test_normalize_media_url(self):
        from downloader.security import normalize_media_url
        self.assertEqual(
            normalize_media_url("https://www.instagram.com/reels/ABC123/?igsh=xyz"),
            "https://www.instagram.com/reel/ABC123/")
        self.assertEqual(
            normalize_media_url("https://www.tiktok.com/@a/video/123?is_from_webapp=1"),
            "https://www.tiktok.com/@a/video/123")
        self.assertEqual(
            normalize_media_url("https://www.bilibili.com/video/BV13x41117TL/?spm_id_from=333&p=2"),
            "https://www.bilibili.com/video/BV13x41117TL?p=2")
        self.assertEqual(
            normalize_media_url("https://m.bilibili.com/video/BV13x41117TL?p=1"),
            "https://www.bilibili.com/video/BV13x41117TL")
        share = "https://www.instagram.com/share/xyz"
        self.assertEqual(normalize_media_url(share), share)


if __name__ == "__main__":
    unittest.main()
