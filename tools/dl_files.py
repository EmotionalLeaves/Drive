#!/usr/bin/env python3
"""Download Drive files one at a time, extract each, delete the archive.

Usage: dl_files.py OUT_DIR FILE_ID [FILE_ID ...]

Each file gets up to 3 download attempts (with resume); after that it is
skipped. Each archive is extracted into OUT_DIR/<n>/ and then deleted to
keep disk use down. Only counts and sizes are printed (public logs).
"""
import os
import subprocess
import sys
import time

import gdown

MAX_ATTEMPTS = 3
out_dir = sys.argv[1]
ids = [i for a in sys.argv[2:] for i in a.replace(",", " ").split() if i]
os.makedirs(out_dir, exist_ok=True)
dl_dir = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "dl_one")
os.makedirs(dl_dir, exist_ok=True)

ok, skipped = 0, 0
for n, fid in enumerate(ids, 1):
    target = os.path.join(dl_dir, f"src{n}")
    got = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            got = gdown.download(id=fid, output=target, quiet=True, resume=True)
            if got and os.path.getsize(got) > 0:
                break
        except Exception as exc:  # noqa: BLE001
            print(f"source {n}: attempt {attempt} failed ({type(exc).__name__})", flush=True)
        got = None
        time.sleep(15)
    if not got:
        print(f"source {n}: skipped after {MAX_ATTEMPTS} attempts", flush=True)
        skipped += 1
        if os.path.exists(target):
            os.remove(target)
        continue
    size_gb = os.path.getsize(got) / 1e9
    dest = os.path.join(out_dir, f"src{n}")
    os.makedirs(dest, exist_ok=True)
    r = subprocess.run(["7z", "x", "-y", f"-o{dest}", got], capture_output=True)
    os.remove(got)
    files = sum(len(f) for _, _, f in os.walk(dest))
    status = "ok" if r.returncode == 0 else f"7z exit {r.returncode}"
    print(f"source {n}: {size_gb:.2f} GB, {files} files extracted ({status})", flush=True)
    ok += 1

print(f"done: {ok} sources ok, {skipped} skipped", flush=True)
sys.exit(0 if ok else 1)
