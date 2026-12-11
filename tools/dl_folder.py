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
    # Capture gdown's own prints so public logs don't carry game names,
    # but show a short error head if the whole call blows up.
    buf = io.StringIO()
    exc_type = None
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            gdown.download_folder(
                url,
                output=output_dir,
                quiet=False,
                remaining_ok=True,
                use_cookies=False,
            )
        after = count_files(output_dir)
        if after > 0:
            success = True
            print(f"attempt {attempt}: ok, {after} files", flush=True)
            break
        else:
            # gdown returned without exception but wrote nothing: dump stderr
            # head to diagnose (first few lines often carry the real error).
            print(f"attempt {attempt}: gdown returned 0 files", flush=True)
            head = "\n".join(buf.getvalue().splitlines()[:5])
            print(f"gdown output head:\n{head}", flush=True)
    except Exception as exc:  # noqa: BLE001
        exc_type = type(exc).__name__
        after = count_files(output_dir)
        new_files = after - before
        before = after
        msg = str(exc)
        missing = msg.count("\n- ")
        print(
            f"attempt {attempt}: {exc_type}: have {after} files "
            f"(+{new_files}), roughly {missing} still missing",
            flush=True,
        )
        # On the first attempt, surface the error head so we can see what's wrong.
        if attempt == 1:
            head = "\n".join(msg.splitlines()[:3])
            print(f"error head: {head}", flush=True)
    if attempt < MAX_ATTEMPTS and not success:
        time.sleep(10)

final = count_files(output_dir)
print(f"total downloaded: {final}", flush=True)
if not success:
    print(f"note: some files were skipped after {MAX_ATTEMPTS} attempts", flush=True)

# Always exit 0 — partial success is still useful.
sys.exit(0)
