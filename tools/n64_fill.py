#!/usr/bin/env python3
"""Rebuild a complete N64 folder from partial zips plus the original Drive folder.

Usage: n64_fill.py OUT_DIR SOURCE_FOLDER_ID PART_ID [PART_ID ...]

1. Download the (possibly cut-off) part zips and stream-extract them.
2. Drop any game zip that fails an integrity test (the cut-off last entries).
3. List the original Drive folder and work out which games are still missing.
4. Download each missing game; up to 3 attempts per game, spread over 3 passes
   a few minutes apart (Google's per-file limit eases with time). Skip after 3.
5. Put every good game in OUT_DIR/Emulation/roms/n64 and write REPORT.txt.

Only counts go to stdout (public logs); names go to REPORT.txt.
"""
import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile

import gdown

MAX_ATTEMPTS = 3
PASS_GAP_SECONDS = 180

out_dir, source_id, part_ids = sys.argv[1], sys.argv[2], sys.argv[3:]
tmp = os.environ.get("RUNNER_TEMP", "/tmp")
have_dir = os.path.join(tmp, "n64_have")
dl_dir = os.path.join(tmp, "n64_dl")
os.makedirs(have_dir, exist_ok=True)
os.makedirs(dl_dir, exist_ok=True)
dest = os.path.join(out_dir, "Emulation", "roms", "n64")
os.makedirs(dest, exist_ok=True)

COPY_OF = re.compile(r"^(Copy of )+", re.I)


def key(name):
    return COPY_OF.sub("", os.path.basename(name)).strip().lower()


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        return fn(*a, **kw)


def good_zip(path):
    try:
        with zipfile.ZipFile(path) as z:
            return z.testzip() is None and len(z.namelist()) > 0
    except Exception:  # noqa: BLE001
        return False


# 1) partial parts
for n, pid in enumerate(part_ids, 1):
    target = os.path.join(dl_dir, f"part{n}.zip")
    for attempt in range(MAX_ATTEMPTS):
        try:
            if quiet(gdown.download, id=pid, output=target, quiet=True, resume=True):
                break
        except Exception:  # noqa: BLE001
            time.sleep(15)
    if os.path.exists(target):
        subprocess.run(["bsdtar", "-xf", target, "-C", have_dir], capture_output=True)
        os.remove(target)
        print(f"part {n}: extracted", flush=True)
    else:
        print(f"part {n}: could not download", flush=True)

have = {}
broken = 0
for root, _, files in os.walk(have_dir):
    for f in files:
        p = os.path.join(root, f)
        if f.lower().endswith(".zip") and good_zip(p):
            have[key(f)] = p
        else:
            os.remove(p)
            broken += 1
print(f"from partial zips: {len(have)} good games, {broken} broken/cut-off removed", flush=True)

# 2) original folder listing
listing = quiet(gdown.download_folder, id=source_id, output=os.path.join(tmp, "n64_list"),
                skip_download=True, quiet=True) or []
source = {key(f.path): f for f in listing if f.path.lower().endswith(".zip")}
missing = {k: f for k, f in source.items() if k not in have}
print(f"original folder: {len(source)} games, {len(missing)} missing", flush=True)

# 3) fetch missing, 3 passes
attempts = {k: 0 for k in missing}
fetched = {}
for pass_no in range(1, MAX_ATTEMPTS + 1):
    todo = [k for k in missing if k not in fetched and attempts[k] < MAX_ATTEMPTS]
    if not todo:
        break
    if pass_no > 1:
        time.sleep(PASS_GAP_SECONDS)
    got_this_pass = 0
    for k in todo:
        attempts[k] += 1
        target = os.path.join(dl_dir, f"g{len(fetched)}_{attempts[k]}.zip")
        try:
            out = quiet(gdown.download, id=missing[k].id, output=target, quiet=True)
        except Exception:  # noqa: BLE001
            out = None
        if out and os.path.exists(out) and good_zip(out):
            fetched[k] = out
            got_this_pass += 1
        elif os.path.exists(target):
            os.remove(target)
    print(f"pass {pass_no}: got {got_this_pass}, still missing {len(missing) - len(fetched)}", flush=True)

# 4) assemble
def final_name(k, path):
    src = source.get(k)
    base = os.path.basename(src.path) if src else os.path.basename(path)
    return COPY_OF.sub("", base).strip()

for k, p in list(have.items()) + list(fetched.items()):
    shutil.move(p, os.path.join(dest, final_name(k, p)))

skipped = sorted(os.path.basename(missing[k].path) for k in missing if k not in fetched)
total = len(os.listdir(dest))
with open(os.path.join(out_dir, "REPORT.txt"), "w") as f:
    f.write(f"N64 games in this download: {total} of {len(source)} in the original folder\n")
    f.write(f"  {len(have)} from your partial zips, {len(fetched)} downloaded fresh\n\n")
    if skipped:
        f.write(f"Skipped after {MAX_ATTEMPTS} tries ({len(skipped)}), Google blocked these:\n")
        for s in skipped:
            f.write(f"  {s}\n")
print(f"N64 total: {total} of {len(source)} ({len(skipped)} skipped)", flush=True)
