#!/usr/bin/env python3
import subprocess, sys
cmd=[sys.executable,"-m","PyInstaller","--noconfirm","--onefile","--windowed","--name","puppy-crawl","--collect-all","crawlcore","puppy_crawl.py"]
print("Running:"," ".join(cmd)); raise SystemExit(subprocess.call(cmd))
