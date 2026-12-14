#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Back up a library folder into LibraryMirror/library and record SHA-256 sums.

  python backup_library.py                     mirror the library folder (robocopy /MIR on Windows) and write
                                               library_SHA256SUMS.txt
  python backup_library.py --source <dir>      another library folder
  python backup_library.py --check             verify the copy against library_SHA256SUMS.txt

/MIR makes the copy identical to the source: files deleted from the source are deleted from the copy.
Standard library only.
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

import mirror_common as mc

DEFAULT_SOURCE = r"F:\script_addon_cust\library\LCT_TreeLibrary"
DEFAULT_DEST = mc.MIRROR_DIR / "library"
SUMS = mc.MIRROR_DIR / "library_SHA256SUMS.txt"


def mirror_folder(src, dst):
    src, dst = Path(src), Path(dst)
    if not src.is_dir():
        raise SystemExit("source folder not found: %s" % src)
    if sys.platform.startswith("win") and shutil.which("robocopy"):
        r = subprocess.run(["robocopy", str(src), str(dst), "/MIR", "/R:2", "/W:1", "/NFL", "/NDL", "/NP", "/NJH", "/NJS"],
                           capture_output=True, text=True)
        if r.returncode >= 8:                      # robocopy: 0-7 are success codes
            raise SystemExit("robocopy failed (%d):\n%s" % (r.returncode, (r.stdout + r.stderr)[-2000:]))
        return
    dst.mkdir(parents=True, exist_ok=True)
    keep = set()
    for root, _dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for f in files:
            s, d = Path(root) / f, dst / rel / f
            keep.add(d)
            if not d.exists() or d.stat().st_size != s.stat().st_size or d.stat().st_mtime_ns != s.stat().st_mtime_ns:
                shutil.copy2(s, d)
    for root, dirs, files in os.walk(dst, topdown=False):
        for f in files:
            if Path(root) / f not in keep:
                (Path(root) / f).unlink()
        for d in dirs:
            p = Path(root) / d
            if not any(p.iterdir()):
                p.rmdir()


def scan(folder):
    """{posix relative path: sha256} of every file under folder."""
    out = {}
    folder = Path(folder)
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            out[p.relative_to(folder).as_posix()] = mc.sha256_file(p)
    return out


def write_sums(folder, sums_path):
    sums = scan(folder)
    with open(sums_path, "w", encoding="utf-8", newline="\n") as f:
        for rel, h in sums.items():
            f.write("%s  %s\n" % (h, rel))
    return len(sums)


def check(folder, sums_path):
    if not Path(sums_path).is_file():
        raise SystemExit("%s not found: run the backup first" % sums_path)
    want = {}
    for line in Path(sums_path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            h, rel = line.split("  ", 1)
            want[rel] = h
    have = scan(folder)
    bad = 0
    for rel in sorted(want):
        if rel not in have:
            print("MISSING   %s" % rel)
            bad += 1
        elif have[rel] != want[rel]:
            print("CHANGED   %s" % rel)
            bad += 1
    for rel in sorted(set(have) - set(want)):
        print("EXTRA     %s" % rel)
        bad += 1
    print("%d files checked, %d problems" % (len(want), bad))
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", default=DEFAULT_SOURCE)
    ap.add_argument("--dest", default=str(DEFAULT_DEST))
    ap.add_argument("--sums", default=str(SUMS))
    ap.add_argument("--check", action="store_true", help="verify the copy against the sums file")
    args = ap.parse_args(argv)
    if args.check:
        return 1 if check(args.dest, args.sums) else 0
    mirror_folder(args.source, args.dest)
    n = write_sums(args.dest, args.sums)
    print("backed up %s -> %s (%d files, sums in %s)" % (args.source, args.dest, n, Path(args.sums).name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
