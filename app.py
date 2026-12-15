#!/usr/bin/env python3
"""Entrypoint only. Architecture lives in the ``downloader`` package."""

from downloader.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
