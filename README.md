# 邀請制影片下載器 Demo

大王定案規則：

- 一人一組專屬權杖，權杖**不會過期**，使用者**不用設密碼**，只能用大王發的權杖。
- 第一次使用權杖會進入待審核，系統寫入 `data/notifications.jsonl` 並通知奴隸，奴隸再通知大王；大王說通過，奴隸才啟用。
- 匯出檔案用 Asia/Taipei 純時間命名：`YYYYMMDDHHMM.<副檔名>`，例如 `202612151151.mp4`。
- 影片：MP4 / MKV / WEBM / MOV；音頻：MP3 / M4A / OPUS / WAV / FLAC；字幕：SRT / VTT / ASS。
- 底層參考開源平台 yt-dlp（抓取協議/extractor）＋ ffmpeg（合併與轉檔）。
- yt-dlp 每 24 小時自動檢查更新；下載失敗時強制更新一次再重試；更新失敗會退回上一版。
- 只抓公開內容；私人帳號、付費牆、DRM 不繞過。內部網路位址會被擋下（防 SSRF）。

## 目前狀態

Demo 跑在奴隸的電腦上（`127.0.0.1:8765`），還沒有公開到網路上，
親朋好友還連不進來。正式公開需要再接一台後端主機或 Cloudflare Tunnel，
並加上 HTTPS、流量與檔案大小控管。

## 操作（奴隸執行）

```bash
.venv/bin/python app.py serve                 # 啟動
.venv/bin/python app.py create-token 親友名字   # 生成一組權杖（只顯示一次）
.venv/bin/python app.py pending               # 看誰在等審核
.venv/bin/python app.py approve <id>          # 大王通過後啟用
.venv/bin/python app.py revoke <id>           # 停用某組權杖
.venv/bin/python app.py update                # 手動更新 yt-dlp 協議
```

權杖原文不存資料庫，只存 SHA-256 雜湊；管理員權杖放在
`data/admin_token.txt`（權限 600），不要外傳。
