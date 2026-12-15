# 邀請制影片下載器

給親朋好友用的邀請制下載器。公開版部署在 Render 免費 Docker 服務：
<https://invite-video-downloader.onrender.com>

## 大王定案規則

- 一人一組專屬權杖，權杖**不會過期**，使用者**不用設密碼**，只能用大王發的權杖。
- 第一次使用權杖會進入待審核並產生 `approval_request` 事件；奴隸通知大王，大王說通過才啟用。
- 匯出檔案用 Asia/Taipei 純時間命名：`YYYYMMDDHHMM.<副檔名>`。
- 影片：MP4 / MKV / WEBM / MOV；音頻：MP3 / M4A / OPUS / WAV / FLAC；字幕：SRT / VTT / ASS。
- 底層使用開源 yt-dlp（抓取協議/extractor）＋ ffmpeg（合併與轉檔），並安裝 deno 供 YouTube extractor 使用。
- yt-dlp 每 24 小時自動檢查更新；下載失敗時強制更新一次再重試；更新失敗會退回上一版。
- 只抓公開內容；私人帳號、付費牆、DRM 不繞過。內部網路位址會被擋下（防 SSRF）。

## 架構

分層與設計模式見 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)：
Ports & Adapters、Repository、Strategy/Factory、Dependency Injection、
value objects 與 domain errors。失敗與回饋紀錄見
[`docs/INCIDENTS.md`](docs/INCIDENTS.md)，版本變更見
[`CHANGELOG.md`](CHANGELOG.md)。

## 操作

```bash
scripts/check.sh                              # 編譯、測試、祕密掃描
.venv/bin/python app.py serve                 # 啟動
.venv/bin/python app.py create-token 親友名字   # 生成一組權杖（只顯示一次）
.venv/bin/python app.py pending               # 看誰在等審核
.venv/bin/python app.py approve <id>          # 大王通過後啟用
.venv/bin/python app.py revoke <id>           # 停用某組權杖
.venv/bin/python app.py update                # 手動更新 yt-dlp 協議
```

權杖原文不存資料庫，只存 SHA-256 雜湊。雲端免費主機磁碟可能是暫時的，
可用環境變數種子保存狀態（格式 `label:sha256hex`，多組用逗號分隔）：

- `PENDING_TOKEN_HASHES`：已發出、等待第一次使用或審核的權杖
- `APPROVED_TOKEN_HASHES`：大王已通過的權杖
- `REVOKED_TOKEN_HASHES`：已停用的權杖
- `NOTIFY_WEBHOOK_URL`：可選，審核與下載事件的 webhook 通知
- `MAX_CONCURRENT_DOWNLOADS`：全域同時下載上限，免費方案預設 `1`

Render 免費方案閒置會休眠，第一次開啟或下載需等待喚醒；公開網址不變。
