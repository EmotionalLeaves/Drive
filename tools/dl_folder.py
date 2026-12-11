#!/usr/bin/env python3
"""Robust Google Drive folder downloader.

Downloads a public folder with gdown, but:
  - skips files already fully downloaded (so retries are cheap),
  - retries the whole folder listing up to MAX_ATTEMPTS times so individual
    file failures get a second chance,
  - accepts partial success and reports it, instead of failing the job.

Nothing about file names is printed; only counts.
"""
import contextlib
import io
import os
import sys
import time

import gdown

MAX_ATTEMPTS = 3

folder_id = sys.argv[1]
output_dir = sys.argv[2]
os.makedirs(output_dir, exist_ok=True)

# Skip files already on disk so a retry doesn't re-download the whole folder.
_orig_download = gdown.download


def _skip_existing(*args, **kwargs):
    out = kwargs.get("output")
    if out is None and len(args) >= 2:
        out = args[1]
    if out and os.path.exists(out) and os.path.getsize(out) > 0:
        return out
    return _orig_download(*args, **kwargs)


gdown.download = _skip_existing

url = f"https://drive.google.com/drive/folders/{folder_id}"


def count_files(d):
    n = 0
    for _, _, files in os.walk(d):
        n += len(files)
    return n


success = False
before = 0
for attempt in range(1, MAX_ATTEMPTS + 1):
    print(f"=== attempt {attempt}/{MAX_ATTEMPTS} ===", flush=True)
    # Suppress gdown's stderr so public logs don't carry game filenames.
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            gdown.download_folder(
                url,
                output=output_dir,
                quiet=True,
                remaining_ok=True,
                use_cookies=False,
            )
        success = True
        after = count_files(output_dir)
        print(f"attempt {attempt}: ok, {after} files", flush=True)
        break
    except Exception as exc:  # noqa: BLE001
        after = count_files(output_dir)
        new_files = after - before
        before = after
        # Rough failure count from gdown's message (line count of the dash list)
        msg = str(exc)
        missing = msg.count("\n- ")
        print(
            f"attempt {attempt}: have {after} files (+{new_files}), "
            f"roughly {missing} still missing",
            flush=True,
        )
        if attempt < MAX_ATTEMPTS:
            time.sleep(10)

final = count_files(output_dir)
print(f"total downloaded: {final}", flush=True)
if not success:
    print(f"note: some files were skipped after {MAX_ATTEMPTS} attempts", flush=True)

# Always exit 0 — partial success is still useful.
sys.exit(0)
