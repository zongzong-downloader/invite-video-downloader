#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

python3 -m compileall -q app.py downloader tests
python3 -m unittest discover -s tests -v

# Secret guard: tracked files must not contain invite/admin token plaintext.
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  if git grep --untracked -nE 'inv_[A-Za-z0-9_-]{20,}|admin_[A-Za-z0-9_-]{20,}' -- . ':!docs/INCIDENTS.md' >/dev/null; then
    echo 'ERROR: possible token plaintext in tracked files' >&2
    exit 1
  fi
fi

echo 'check passed'
