#!/usr/bin/env python3
"""Sort a pile of ROMs / disc images into EmuDeck's Emulation/ layout.

Usage: sort_roms.py INPUT_DIR OUTPUT_DIR

INPUT_DIR is the extracted contents of the source archive (any nesting).
OUTPUT_DIR receives Emulation/roms/<system>/..., Emulation/bios/... and
REPORT.txt. Only per-system counts are printed to stdout (logs are public);
game names go into REPORT.txt only.
"""
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from collections import defaultdict

# ---- extension -> EmuDeck folder (cartridge / unambiguous formats) ----------
EXT_MAP = {
    "nes": "nes", "unf": "nes", "unif": "nes", "fds": "fds",
    "sfc": "snes", "smc": "snes", "fig": "snes", "swc": "snes", "bs": "snes",
    "z64": "n64", "n64": "n64", "v64": "n64", "ndd": "n64dd",
    "gb": "gb", "gbc": "gbc", "gba": "gba", "agb": "gba",
    "nds": "nds", "dsi": "nds",
    "3ds": "n3ds", "cia": "n3ds", "cci": "n3ds", "cxi": "n3ds", "3dsx": "n3ds",
    "nsp": "switch", "xci": "switch", "nsz": "switch", "xcz": "switch",
    "wua": "wiiu", "wux": "wiiu", "rpx": "wiiu", "wud": "wiiu",
    "wbfs": "wii",
    "md": "genesis", "gen": "genesis", "smd": "genesis", "68k": "genesis",
    "sms": "mastersystem", "gg": "gamegear", "sg": "sg-1000", "32x": "sega32x",
    "pce": "pcengine", "sgx": "supergrafx",
    "a26": "atari2600", "a52": "atari5200", "a78": "atari7800",
    "lnx": "atarilynx", "lyx": "atarilynx", "j64": "atarijaguar", "jag": "atarijaguar",
    "ngp": "ngp", "ngc": "ngpc", "ngpc": "ngpc",
    "ws": "wonderswan", "wsc": "wonderswancolor",
    "vb": "virtualboy", "vboy": "virtualboy",
    "col": "colecovision", "int": "intellivision", "vec": "vectrex",
    "min": "pokemini", "gdi": "dreamcast", "cdi": "dreamcast",
    "cso": "psp", "zso": "psp", "vpk": "psvita",
    "p8": "pico8", "tic": "tic80",
}
DISC_EXTS = {"iso", "bin", "img", "chd", "cue", "rvz", "gcz", "wia", "pbp", "m3u", "ecm"}
ARCHIVE_EXTS = {"zip", "7z", "rar"}
JUNK = {"txt", "nfo", "jpg", "jpeg", "png", "url", "sfv", "md5", "ds_store", "ini", "db", "html", "htm", "pdf"}
BIOS_RE = re.compile(r"^(scph\d+|ps2-.*|bios.*|gba_bios|dc_boot|dc_flash|syscard\d?|sega_101|mpr-\d+|"
                     r"bios_cd_[eju]|.*\.rom$|kick.*|prod\.keys|title\.keys)", re.I)

report = []          # (system, relative path in output)
counts = defaultdict(int)
unsorted = []


COPY_OF_RE = re.compile(r"^(Copy of )+", re.I)


def clean_name(name):
    return COPY_OF_RE.sub("", name)


def ext_of(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def place(src, system, out_root, rel_name=None):
    """Move src into Emulation/roms/<system>/ (or bios), avoiding clobbering."""
    if system == "_bios":
        dest_dir = os.path.join(out_root, "Emulation", "bios")
    elif system == "_unsorted":
        dest_dir = os.path.join(out_root, "Emulation", "_unsorted")
    else:
        dest_dir = os.path.join(out_root, "Emulation", "roms", system)
    os.makedirs(dest_dir, exist_ok=True)
    name = clean_name(rel_name or os.path.basename(src))
    dest = os.path.join(dest_dir, name)
    if os.path.exists(dest) and os.path.getsize(dest) == os.path.getsize(src):
        # Same game from two sources: keep one copy.
        os.remove(src)
        counts["_duplicates_skipped"] += 1
        return dest
    if os.path.exists(dest):
        base, dot, ext = name.rpartition(".")
        i = 2
        while os.path.exists(dest):
            dest = os.path.join(dest_dir, f"{base} ({i}).{ext}" if dot else f"{name} ({i})")
            i += 1
    shutil.move(src, dest)
    rel = os.path.relpath(dest, out_root)
    report.append((system, rel))
    counts[system] += 1
    return dest


# ---- disc identification ----------------------------------------------------
SIGS = [
    (b"PSP GAME", "psp"), (b"PSP_GAME", "psp"), (b"UMD_DATA", "psp"),
    (b"PS3_GAME", "ps3"), (b"PS3_DISC", "ps3"),
    (b"BOOT2", "ps2"),
    (b"SEGA SEGASATURN", "saturn"),
    (b"SEGA SEGAKATANA", "dreamcast"),
    (b"SEGADISCSYSTEM", "segacd"), (b"SEGA MEGA DRIVE", "segacd"), (b"SEGA GENESIS", "segacd"),
    (b"PC Engine CD-ROM SYSTEM", "pcenginecd"),
    (b"MICROSOFT*XBOX*MEDIA", "xbox"),
    (b"Sony Computer Entertainment Inc.", "psx"),  # PS1 licence sector
    (b"cdrom:", "psx"),
    (b"PLAYSTATION", "psx"),
]


def scan_bytes(data):
    hits = {sys_ for sig, sys_ in SIGS if sig in data}
    for sys_ in ("psp", "ps3", "ps2", "saturn", "dreamcast", "segacd", "pcenginecd", "xbox", "psx"):
        if sys_ in hits:
            return sys_
    return None


def nintendo_disc(head):
    if len(head) >= 0x20:
        if head[0x18:0x1C] == b"\x5D\x1C\x9E\xA3":
            return "wii"
        if head[0x1C:0x20] == b"\xC2\x33\x9F\x3D":
            return "gc"
    return None


def identify_image(path, chunk=96 * 1024 * 1024):
    """Return EmuDeck system for a raw .iso/.bin/.img, or None."""
    with open(path, "rb") as f:
        head = f.read(0x40)
        n = nintendo_disc(head)
        if n:
            return n
        f.seek(0)
        data = f.read(chunk)
    return scan_bytes(data)


def identify_rvz_like(path):
    with open(path, "rb") as f:
        h = f.read(0x60)
    if h[:4] in (b"RVZ\x01", b"WIA\x01") and len(h) >= 0x4C:
        t = struct.unpack(">I", h[0x48:0x4C])[0]
        return {1: "gc", 2: "wii"}.get(t)
    if h[:4] == b"\x01\xC0\x0B\xB1":  # GCZ magic (little-endian 0xB10BC001)
        t = struct.unpack("<I", h[4:8])[0]
        return {0: "gc", 1: "wii"}.get(t)
    return None


def identify_chd(path):
    try:
        info = subprocess.run(["chdman", "info", "-i", path], capture_output=True, text=True, timeout=120).stdout
    except Exception:
        return None
    if "DVD" in info and "CHT2" not in info:
        # DVD-type CHD: PS2 is by far the most common; check PSP anyway.
        sysname = extract_chd_scan(path, dvd=True)
        return sysname or "ps2"
    if "CHGD" in info:
        return "dreamcast"
    return extract_chd_scan(path, dvd=False)


def extract_chd_scan(path, dvd):
    tmp = tempfile.mkdtemp(dir=os.environ.get("RUNNER_TEMP", "/tmp"))
    try:
        if dvd:
            out = os.path.join(tmp, "d.iso")
            cmd = ["chdman", "extractdvd", "-i", path, "-o", out]
        else:
            out = os.path.join(tmp, "d.cue")
            cmd = ["chdman", "extractcd", "-i", path, "-o", out, "-ob", os.path.join(tmp, "d.bin")]
            out = os.path.join(tmp, "d.bin")
        subprocess.run(cmd, capture_output=True, timeout=1800)
        if os.path.exists(out):
            return identify_image(out)
    except Exception:
        pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return None


def identify_pbp(path):
    with open(path, "rb") as f:
        data = f.read(4 * 1024 * 1024)
    if b"PSISOIMG" in data or b"PSTITLEIMG" in data:
        return "psx"
    return "psp"


def cue_tracks(cue_path):
    files = []
    try:
        with open(cue_path, "r", errors="ignore") as f:
            for line in f:
                m = re.match(r'\s*FILE\s+"(.+?)"', line, re.I) or re.match(r"\s*FILE\s+(\S+)", line, re.I)
                if m:
                    files.append(m.group(1))
    except OSError:
        pass
    return files


def gdi_tracks(gdi_path):
    files = []
    try:
        with open(gdi_path, "r", errors="ignore") as f:
            for line in list(f)[1:]:
                m = re.match(r'\s*\d+\s+\d+\s+\d+\s+\d+\s+("?)(.+?)\1\s+\d+\s*$', line)
                if m:
                    files.append(m.group(2))
    except OSError:
        pass
    return files


# ---- archives ---------------------------------------------------------------
def list_archive(path):
    e = ext_of(path)
    try:
        if e == "zip":
            with zipfile.ZipFile(path) as z:
                return [i.filename for i in z.infolist() if not i.is_dir()]
        out = subprocess.run(["7z", "l", "-slt", "-ba", path], capture_output=True, text=True, timeout=300).stdout
        return [l[7:] for l in out.splitlines() if l.startswith("Path = ")]
    except Exception:
        return None


def extract_archive(path, dest):
    os.makedirs(dest, exist_ok=True)
    r = subprocess.run(["7z", "x", "-y", f"-o{dest}", path], capture_output=True, timeout=3600)
    return r.returncode == 0


# ---- main walk --------------------------------------------------------------
def process_dir(root, out_root, depth=0):
    all_files = []
    for d, _, fs in os.walk(root):
        for f in fs:
            all_files.append(os.path.join(d, f))
    consumed = set()

    # 1) inner archives
    for p in all_files:
        if ext_of(p) not in ARCHIVE_EXTS or p in consumed:
            continue
        members = list_archive(p)
        consumed.add(p)
        if not members:
            place(p, "_unsorted", out_root)
            continue
        exts = {ext_of(m) for m in members} - JUNK - {""}
        cart_systems = {EXT_MAP[e] for e in exts if e in EXT_MAP and EXT_MAP[e] not in ("dreamcast", "psp", "psvita", "switch", "wiiu", "wii", "n3ds")}
        if len(cart_systems) == 1 and not (exts & DISC_EXTS) and len(members) <= 3:
            # Zipped cartridge ROM: emulators read these directly, keep zipped.
            place(p, cart_systems.pop(), out_root)
        elif not exts & (set(EXT_MAP) | DISC_EXTS | ARCHIVE_EXTS) or (
                exts <= {"bin"} and len(members) > 3):
            # Zip full of oddly named chip dumps: an arcade (MAME/FBNeo) set, keep as-is.
            place(p, "arcade", out_root)
        else:
            sub = tempfile.mkdtemp(dir=os.environ.get("RUNNER_TEMP", "/tmp"))
            if extract_archive(p, sub):
                os.remove(p)
                process_dir(sub, out_root, depth + 1)
                shutil.rmtree(sub, ignore_errors=True)
            else:
                place(p, "_unsorted", out_root)

    remaining = [p for p in all_files if p not in consumed and os.path.exists(p)]
    by_dir = defaultdict(list)
    for p in remaining:
        by_dir[os.path.dirname(p)].append(p)

    # 2) cue / gdi / m3u sets (keep tracks together)
    for d, files in by_dir.items():
        lower = {os.path.basename(f).lower(): f for f in files}
        for f in list(files):
            e = ext_of(f)
            if e not in ("cue", "gdi") or f in consumed:
                continue
            tracks = cue_tracks(f) if e == "cue" else gdi_tracks(f)
            track_paths = [lower.get(os.path.basename(t).lower()) for t in tracks]
            track_paths = [t for t in track_paths if t]
            if e == "gdi":
                system = "dreamcast"
            else:
                system = identify_image(track_paths[0]) if track_paths else None
                system = system or "psx"
            game_dir = None
            if len(track_paths) > 1:
                # Multi-track game: give it its own folder so tracks stay together.
                base = os.path.splitext(os.path.basename(f))[0]
                game_dir = base
            for t in [f] + track_paths:
                consumed.add(t)
                if game_dir:
                    _place_in_sub(t, system, out_root, game_dir)
                else:
                    place(t, system, out_root)

    # 3) everything else
    for p in remaining:
        if p in consumed or not os.path.exists(p):
            continue
        name = os.path.basename(p)
        e = ext_of(name)
        consumed.add(p)
        if e in JUNK or name.startswith("._"):
            os.remove(p)
            continue
        parent = os.path.basename(os.path.dirname(p)).lower()
        if parent in ("bios", "system", "firmware") or BIOS_RE.match(name):
            if e not in EXT_MAP or e in ("rom",):
                place(p, "_bios", out_root)
                continue
        if e in EXT_MAP:
            place(p, EXT_MAP[e], out_root)
        elif e in ("iso", "img"):
            place(p, identify_image(p) or "_unsorted", out_root)
        elif e == "bin":
            sysname = None
            with open(p, "rb") as fh:
                head = fh.read(0x200)
            if head[0x100:0x104] == b"SEGA":
                sysname = "genesis"
            elif os.path.getsize(p) > 32 * 1024 * 1024:
                sysname = identify_image(p)
            elif os.path.getsize(p) <= 64 * 1024:
                sysname = "atari2600"
            place(p, sysname or "_unsorted", out_root)
        elif e in ("rvz", "gcz", "wia"):
            place(p, identify_rvz_like(p) or "gc", out_root)
        elif e == "chd":
            place(p, identify_chd(p) or "_unsorted", out_root)
        elif e == "pbp":
            place(p, identify_pbp(p), out_root)
        elif e == "m3u":
            place(p, "psx", out_root)
        else:
            place(p, "_unsorted", out_root)


def _place_in_sub(src, system, out_root, sub):
    dest_dir = os.path.join(out_root, "Emulation", "roms", system, clean_name(sub))
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, clean_name(os.path.basename(src)))
    shutil.move(src, dest)
    report.append((system, os.path.relpath(dest, out_root)))
    counts[system] += 1


def main():
    src, out = sys.argv[1], sys.argv[2]
    os.makedirs(out, exist_ok=True)
    process_dir(src, out)
    with open(os.path.join(out, "REPORT.txt"), "w") as f:
        f.write("Where every file went (paths are inside the Emulation folder's parent)\n\n")
        for system in sorted(counts):
            if system.startswith("_dup"):
                continue
            f.write(f"== {system} ({counts[system]}) ==\n")
            for s, rel in sorted(report):
                if s == system:
                    f.write(f"  {rel}\n")
            f.write("\n")
        f.write("_unsorted = couldn't tell which console these are for; move them by hand.\n")
        f.write("bios = system files; EmuDeck reads them from Emulation/bios.\n")
    for system in sorted(counts):
        print(f"{system}: {counts[system]}")


if __name__ == "__main__":
    main()
