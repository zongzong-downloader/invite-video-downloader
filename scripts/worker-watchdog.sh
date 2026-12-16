#!/usr/bin/env bash
# Restart the polling worker if it died silently. Silent on success/no-op;
# logs restarts to data/watchdog.log. Safe to run from cron/hook every few min.
set -u
cd "$(dirname "$0")/.." || exit 1
if pgrep -f "^python3 app.py worker" >/dev/null 2>&1; then exit 0; fi
mkdir -p data
echo "$(TZ=Asia/Taipei date '+%F %T') worker down, restarting" >> data/watchdog.log
setsid nohup python3 app.py worker >> data/worker.log 2>&1 < /dev/null &
sleep 3
if pgrep -f "^python3 app.py worker" >/dev/null 2>&1; then
  echo "$(TZ=Asia/Taipei date '+%F %T') worker restarted ok" >> data/watchdog.log
  exit 0
fi
echo "$(TZ=Asia/Taipei date '+%F %T') worker restart FAILED" >> data/watchdog.log
exit 1
