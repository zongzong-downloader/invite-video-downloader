#!/usr/bin/env python3
"""Invite-only video downloader demo.

Rules set by 大王:
- One token per person, tokens never expire, no user passwords.
- First use of a token -> pending; 奴隸 notifies 大王; only 大王's
  approval activates the token.
- Downloaded files are named with pure Asia/Taipei YYYYMMDDHHMM.
- yt-dlp (extractor/protocol layer) auto-updates; a failed download
  triggers one update + one retry.
"""
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
DOWNLOADS = BASE / "downloads"
DB_PATH = DATA / "app.db"
NOTIFY_LOG = DATA / "notifications.jsonl"
ADMIN_TOKEN_FILE = DATA / "admin_token.txt"
LAST_UPDATE_FILE = DATA / "last_ytdlp_update.txt"
VENV_BIN = BASE / ".venv" / "bin"
YTDLP = str(VENV_BIN / "yt-dlp")
PIP = str(VENV_BIN / "pip")
TZ = ZoneInfo("Asia/Taipei")
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8765"))

VIDEO_FORMATS = {"mp4", "mkv", "webm", "mov"}
AUDIO_FORMATS = {"mp3", "m4a", "opus", "wav", "flac"}
SUBTITLE_FORMATS = {"srt", "vtt", "ass"}
_token_locks = {}
_locks_guard = threading.Lock()
_auth_failures = {}  # ip -> [timestamps], public-deployment rate limit
_auth_guard = threading.Lock()


def now_str():
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")


def file_base_name():
    return datetime.now(TZ).strftime("%Y%m%d%H%M")


def db():
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS tokens(
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          label TEXT NOT NULL,
          claimed_name TEXT,
          token_hash TEXT NOT NULL UNIQUE,
          status TEXT NOT NULL DEFAULT 'unused',
          created_at TEXT NOT NULL,
          first_used_at TEXT,
          approved_at TEXT,
          last_used_at TEXT,
          download_count INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS jobs(
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          token_id INTEGER NOT NULL,
          url TEXT NOT NULL,
          kind TEXT NOT NULL,
          format TEXT NOT NULL,
          status TEXT NOT NULL,
          filename TEXT,
          filepath TEXT,
          error TEXT,
          created_at TEXT NOT NULL
        );
        """
    )
    return conn


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def seed_approved_tokens():
    """Seed pre-approved token hashes from env (cloud deploys have no
    persistent disk). Format: label:sha256hex,label2:sha256hex"""
    raw = os.environ.get("APPROVED_TOKEN_HASHES", "").strip()
    if not raw:
        return
    conn = db()
    for pair in raw.split(","):
        if ":" not in pair:
            continue
        label, token_hash = pair.split(":", 1)
        conn.execute(
            "INSERT OR IGNORE INTO tokens(label, token_hash, status, "
            "created_at, approved_at) VALUES(?,?, 'approved', ?, ?)",
            (label.strip(), token_hash.strip(), now_str(), now_str()))
    conn.commit()
    conn.close()


def admin_token():
    env_token = os.environ.get("ADMIN_TOKEN", "").strip()
    if env_token:
        return env_token
    DATA.mkdir(parents=True, exist_ok=True)
    if ADMIN_TOKEN_FILE.exists():
        return ADMIN_TOKEN_FILE.read_text().strip()
    token = "admin_" + secrets.token_urlsafe(32)
    ADMIN_TOKEN_FILE.write_text(token)
    os.chmod(ADMIN_TOKEN_FILE, 0o600)
    return token


def notify(event, payload):
    DATA.mkdir(parents=True, exist_ok=True)
    record = {"time": now_str(), "event": event, **payload}
    with NOTIFY_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"[notify] {json.dumps(record, ensure_ascii=False)}", flush=True)


def create_token(label):
    token = "inv_" + secrets.token_urlsafe(24)
    conn = db()
    cur = conn.execute(
        "INSERT INTO tokens(label, token_hash, created_at) VALUES(?,?,?)",
        (label, hash_token(token), now_str()),
    )
    conn.commit()
    token_id = cur.lastrowid
    conn.close()
    return token_id, token


def find_token(token):
    if not token:
        return None
    conn = db()
    row = conn.execute(
        "SELECT * FROM tokens WHERE token_hash=?", (hash_token(token),)
    ).fetchone()
    conn.close()
    return row


def ytdlp_version():
    try:
        return subprocess.run([YTDLP, "--version"], capture_output=True,
                              text=True, timeout=30).stdout.strip()
    except Exception:
        return "unknown"


def update_ytdlp(force=False):
    """Auto-update the extractor/protocol layer (yt-dlp)."""
    if not force and LAST_UPDATE_FILE.exists():
        try:
            last = float(LAST_UPDATE_FILE.read_text().strip())
            if time.time() - last < 24 * 3600:
                return ytdlp_version()
        except ValueError:
            pass
    before = ytdlp_version()
    result = subprocess.run([PIP, "install", "-q", "-U", "yt-dlp[default,curl-cffi]"],
                            capture_output=True, text=True, timeout=600)
    after = ytdlp_version()
    if result.returncode != 0 or after == "unknown":
        # Roll back to the previously working version.
        if before != "unknown":
            subprocess.run([PIP, "install", "-q", f"yt-dlp=={before}"],
                           capture_output=True, text=True, timeout=600)
        notify("ytdlp_update_failed", {"before": before})
        return ytdlp_version()
    DATA.mkdir(parents=True, exist_ok=True)
    LAST_UPDATE_FILE.write_text(str(time.time()))
    if after != before:
        notify("ytdlp_updated", {"before": before, "after": after})
    return after


def validate_url(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("連結必須是 http/https 網址")
    host = parsed.hostname.lower()
    if host == "localhost" or host.endswith(".local"):
        raise ValueError("不允許抓取內部網路位址")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise ValueError("找不到這個網站")
    fake_ip_net = ipaddress.ip_network("198.18.0.0/15")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        # 奴隸電腦的 DNS 用 198.18.0.0/15 fake-IP 代理公開網站，
        # 這個範圍在 demo 環境要放行；其他私有位址一律擋下。
        if ip in fake_ip_net:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ValueError("不允許抓取內部網路位址")
    return url


def run_download(token_row, url, kind, fmt, sub_lang):
    validate_url(url)
    if kind == "video" and fmt not in VIDEO_FORMATS:
        raise ValueError("不支援的影片格式")
    if kind == "audio" and fmt not in AUDIO_FORMATS:
        raise ValueError("不支援的音頻格式")
    if kind == "subtitle" and fmt not in SUBTITLE_FORMATS:
        raise ValueError("不支援的字幕格式")

    conn = db()
    cur = conn.execute(
        "INSERT INTO jobs(token_id,url,kind,format,status,created_at) "
        "VALUES(?,?,?,?, 'running', ?)",
        (token_row["id"], url, kind, fmt, now_str()),
    )
    job_id = cur.lastrowid
    conn.commit()
    conn.close()

    base = file_base_name()
    job_dir = DOWNLOADS / str(job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    out_template = str(job_dir / f"{base}.%(ext)s")

    def build_cmd():
        cmd = [YTDLP, "--no-playlist", "--max-filesize", "2G", "--extractor-args", "youtube:player_client=default,android_vr,tv_embedded,web_safari",
               "--socket-timeout", "30", "-o", out_template]
        if kind == "video":
            cmd += ["-f", "bv*+ba/b"]
            if fmt == "mov":
                cmd += ["--recode-video", "mov"]
            else:
                cmd += ["--merge-output-format", fmt]
        elif kind == "audio":
            cmd += ["-x", "--audio-format", fmt, "--audio-quality", "0"]
        else:
            cmd += ["--skip-download", "--write-subs", "--write-auto-subs",
                    "--sub-langs", sub_lang or "zh.*,en.*",
                    "--convert-subs", fmt]
        cmd.append(url)
        return cmd

    def attempt():
        return subprocess.run(build_cmd(), capture_output=True, text=True,
                              timeout=900)

    update_ytdlp()
    result = attempt()
    if result.returncode != 0:
        # Protocol may have changed: update extractors, retry once.
        update_ytdlp(force=True)
        result = attempt()

    files = [p for p in job_dir.iterdir() if p.is_file()
             and not p.name.endswith((".part", ".ytdl"))]
    if result.returncode != 0 or not files:
        err = (result.stderr or result.stdout or "下載失敗").strip()[-800:]
        conn = db()
        conn.execute("UPDATE jobs SET status='failed', error=? WHERE id=?",
                     (err, job_id))
        conn.commit(); conn.close()
        raise RuntimeError(err)

    # Prefer the requested extension; rename subtitles to pure timestamp.
    chosen = next((p for p in files if p.suffix.lstrip(".") == fmt), files[0])
    final = job_dir / f"{base}.{chosen.suffix.lstrip('.')}"
    if chosen != final:
        chosen.replace(final)
    for extra in job_dir.iterdir():
        if extra != final and extra.is_file():
            extra.unlink()

    conn = db()
    conn.execute(
        "UPDATE jobs SET status='done', filename=?, filepath=? WHERE id=?",
        (final.name, str(final), job_id))
    conn.execute(
        "UPDATE tokens SET download_count=download_count+1, last_used_at=? "
        "WHERE id=?", (now_str(), token_row["id"]))
    conn.commit(); conn.close()
    return job_id, final.name


HTML = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>邀請制影片下載</title>
<style>body{font-family:system-ui,sans-serif;max-width:640px;margin:40px auto;padding:0 16px;line-height:1.6}
label{display:block;margin-top:14px;font-weight:600}input,select{width:100%;padding:10px;margin-top:4px;box-sizing:border-box}
button{margin-top:18px;padding:12px 20px;width:100%;font-size:16px;cursor:pointer}
#msg{margin-top:16px;white-space:pre-wrap}</style></head><body>
<h1>邀請制影片下載</h1>
<p>一人一組專屬權杖，不用設密碼，權杖不會過期。第一次使用需等管理員通過。</p>
<label>你的名字<input id="name" autocomplete="name"></label>
<label>權杖<input id="token" autocomplete="off"></label>
<label>影片連結<input id="url" placeholder="貼上 IG / YouTube / TikTok 等公開影片連結"></label>
<label>匯出類型<select id="kind">
<option value="video">影片</option><option value="audio">音頻</option>
<option value="subtitle">字幕</option></select></label>
<label>格式<select id="fmt"></select></label>
<button id="go">開始下載</button><div id="msg"></div>
<script>
const formats={video:['mp4','mkv','webm','mov'],audio:['mp3','m4a','opus','wav','flac'],subtitle:['srt','vtt','ass']};
const kind=document.getElementById('kind'),fmt=document.getElementById('fmt'),msg=document.getElementById('msg');
function fill(){fmt.innerHTML=formats[kind.value].map(f=>`<option>${f}</option>`).join('')}
kind.onchange=fill;fill();
document.getElementById('go').onclick=async()=>{
  msg.textContent='處理中，請稍等…';
  const body={name:name.value,token:token.value.trim(),url:url.value.trim(),kind:kind.value,format:fmt.value};
  const r=await fetch('/api/download',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const d=await r.json();
  if(!r.ok){msg.textContent=d.error||'失敗';return}
  msg.innerHTML='完成：'+d.filename+'\\n<a href="'+d.download_url+'">點此下載檔案</a>';
};
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")

    def do_OPTIONS(self):
        self.send_response(204)
        self.cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def auth_rate_limited(self):
        ip = self.headers.get("CF-Connecting-IP") or self.client_address[0]
        now = time.time()
        with _auth_guard:
            hits = [t for t in _auth_failures.get(ip, []) if now - t < 600]
            _auth_failures[ip] = hits
            return len(hits) >= 20

    def record_auth_failure(self):
        ip = self.headers.get("CF-Connecting-IP") or self.client_address[0]
        with _auth_guard:
            _auth_failures.setdefault(ip, []).append(time.time())

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 64 * 1024:
            raise ValueError("請求太大")
        return json.loads(self.rfile.read(length) or b"{}")

    def is_admin(self):
        given = self.headers.get("X-Admin-Token", "")
        return hmac.compare_digest(given, admin_token())

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            body = HTML.encode()
            self.send_response(200)
            self.cors_headers()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/api/health":
            self.send_json(200, {"ok": True, "yt_dlp": ytdlp_version(),
                                 "time": now_str()})
        elif parsed.path == "/api/admin/pending":
            if not self.is_admin():
                return self.send_json(403, {"error": "管理員權杖錯誤"})
            conn = db()
            rows = conn.execute(
                "SELECT id,label,claimed_name,status,first_used_at,"
                "download_count FROM tokens ORDER BY id").fetchall()
            conn.close()
            self.send_json(200, {"tokens": [dict(r) for r in rows]})
        elif parsed.path.startswith("/api/file/"):
            job_id = parsed.path.rsplit("/", 1)[-1]
            token = parse_qs(parsed.query).get("token", [""])[0]
            row = find_token(token)
            conn = db()
            job = conn.execute("SELECT * FROM jobs WHERE id=?",
                               (job_id,)).fetchone()
            conn.close()
            if not row or not job or job["token_id"] != row["id"] \
                    or job["status"] != "done":
                return self.send_json(404, {"error": "找不到檔案"})
            path = Path(job["filepath"])
            if not path.exists():
                return self.send_json(404, {"error": "檔案已不存在"})
            data = path.read_bytes()
            self.send_response(200)
            self.cors_headers()
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{job["filename"]}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            data = self.read_json()
        except Exception:
            return self.send_json(400, {"error": "請求格式錯誤"})

        if parsed.path == "/api/admin/tokens":
            if not self.is_admin():
                return self.send_json(403, {"error": "管理員權杖錯誤"})
            label = str(data.get("label") or "").strip()
            if not label:
                return self.send_json(400, {"error": "要給這組權杖一個名字"})
            token_id, token = create_token(label)
            return self.send_json(200, {"id": token_id, "label": label,
                                        "token": token})

        if parsed.path in ("/api/admin/approve", "/api/admin/revoke"):
            if not self.is_admin():
                return self.send_json(403, {"error": "管理員權杖錯誤"})
            status = "approved" if parsed.path.endswith("approve") else "revoked"
            conn = db()
            conn.execute(
                "UPDATE tokens SET status=?, approved_at=? WHERE id=?",
                (status, now_str() if status == "approved" else None,
                 data.get("id")))
            conn.commit(); conn.close()
            notify("token_" + status, {"token_id": data.get("id")})
            return self.send_json(200, {"ok": True, "status": status})

        if parsed.path == "/api/download":
            if self.auth_rate_limited():
                return self.send_json(429, {"error": "嘗試太多次，請稍後再試"})
            row = find_token(str(data.get("token") or "").strip())
            if not row:
                self.record_auth_failure()
                return self.send_json(403, {"error": "權杖不正確"})
            if row["status"] == "revoked":
                return self.send_json(403, {"error": "這組權杖已被停用"})
            if row["status"] != "approved":
                conn = db()
                conn.execute(
                    "UPDATE tokens SET status='pending', claimed_name=?, "
                    "first_used_at=COALESCE(first_used_at,?) WHERE id=?",
                    (str(data.get("name") or row["label"]), now_str(),
                     row["id"]))
                conn.commit(); conn.close()
                if row["status"] == "unused":
                    notify("approval_request", {
                        "token_id": row["id"], "label": row["label"],
                        "claimed_name": str(data.get("name") or row["label"]),
                    })
                return self.send_json(202, {
                    "error": "已通知管理員，等大王通過後這組權杖就能用了"})
            with _locks_guard:
                lock = _token_locks.setdefault(row["id"], threading.Lock())
            if not lock.acquire(blocking=False):
                return self.send_json(429, {"error": "上一支還在下載中"})
            try:
                job_id, filename = run_download(
                    row, str(data.get("url") or "").strip(),
                    str(data.get("kind") or "video"),
                    str(data.get("format") or "mp4"),
                    str(data.get("subtitle_lang") or ""))
            except Exception as e:
                return self.send_json(400, {"error": str(e)})
            finally:
                lock.release()
            token = str(data.get("token")).strip()
            return self.send_json(200, {
                "job_id": job_id, "filename": filename,
                "download_url": f"/api/file/{job_id}?token={token}"})

        self.send_json(404, {"error": "not found"})


def cli():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if cmd == "serve":
        admin_token()
        seed_approved_tokens()
        print(f"demo on http://{HOST}:{PORT} yt-dlp {ytdlp_version()}",
              flush=True)
        ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
    elif cmd == "create-token":
        token_id, token = create_token(sys.argv[2])
        print(json.dumps({"id": token_id, "label": sys.argv[2],
                          "token": token}, ensure_ascii=False))
    elif cmd == "pending":
        conn = db()
        for r in conn.execute("SELECT id,label,claimed_name,status,"
                              "first_used_at,download_count FROM tokens"):
            print(dict(r))
        conn.close()
    elif cmd in ("approve", "revoke"):
        status = "approved" if cmd == "approve" else "revoked"
        conn = db()
        conn.execute("UPDATE tokens SET status=?, approved_at=? WHERE id=?",
                     (status, now_str() if status == "approved" else None,
                      int(sys.argv[2])))
        conn.commit(); conn.close()
        print(status, sys.argv[2])
    elif cmd == "update":
        print("yt-dlp", update_ytdlp(force=True))
    else:
        print(__doc__)


if __name__ == "__main__":
    cli()
