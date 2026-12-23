#!/usr/bin/env python3
"""入口：无参数开 GUI，有参数走 CLI（crawl/batch/sitemap/extract/demo）。"""
from crawlcore.cli import main
if __name__ == "__main__":
    raise SystemExit(main())
