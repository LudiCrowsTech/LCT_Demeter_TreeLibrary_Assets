#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify the mirror archives against mirror.json.

  python mirror_verify.py             local archives: presence, size, sha256, zip integrity, meta.json
  python mirror_verify.py --remote    download every archive from its release and check size and sha256
                                      (use after uploading; archives already verified online are remembered
                                      in archives/.remote_ok.json, so an interrupted run resumes)

Exit code 0 when everything is fine, 1 otherwise. Standard library only.
"""

import argparse
import json
import sys
import zipfile

import mirror_common as mc
import mirror_net


def check_local(idx, published=None, quiet=False):
    """Check the local archives. Returns (checked, problems). Older versions are checked when present; a missing
    newest archive is a problem unless it is known to be online (published: set of (tag, name))."""
    bad = 0
    n = 0
    for key, res, rec, f, newest in mc.iter_files(idx):
        path = mc.ARCHIVES / f["name"]
        if not path.is_file():
            if not newest or (published is not None and (f.get("tag"), f["name"]) in published):
                continue
        n += 1
        problem = None
        if not path.is_file():
            problem = "missing"
        elif path.stat().st_size != f["size"]:
            problem = "size %d, index says %d" % (path.stat().st_size, f["size"])
        elif mc.sha256_file(path) != f["sha256"]:
            problem = "sha256 mismatch"
        else:
            try:
                with zipfile.ZipFile(path) as z:
                    bad_member = z.testzip()
                    if bad_member:
                        problem = "corrupt member %s" % bad_member
                    else:
                        meta = json.loads(z.read("meta.json").decode("utf-8"))
                        src, aid = key.split("/", 1)
                        if meta.get("source") != src or meta.get("asset_id") != aid or meta.get("res") != res:
                            problem = "meta.json does not match the index"
            except Exception as ex:
                problem = "bad zip: %s" % ex
        if problem or not quiet:
            print("%-6s %s%s" % ("OK" if problem is None else "BAD", f["name"], "" if problem is None else "  (%s)" % problem))
        bad += problem is not None
    return n, bad


def _ok_cache():
    return mc.load_json(mc.ARCHIVES / ".remote_ok.json", {}) or {}


def check_remote(idx, bucket=None, jobs=1, quiet=False):
    """Download every archive of the index from its release and compare size and sha256. Returns (checked, problems)."""
    ok = _ok_cache()
    todo = []
    n = 0
    for key, res, rec, f, newest in mc.iter_files(idx):
        n += 1
        if ok.get(f["name"]) == f["sha256"]:
            continue
        todo.append(f)

    def task(f):
        def run():
            url = mc.file_url(idx, f)
            size, sha = mirror_net.sha256_stream(url, bucket)
            if size != f["size"]:
                return "size %d, index says %d" % (size, f["size"])
            if sha != f["sha256"]:
                return "sha256 mismatch"
            return None
        return run
    bad = 0
    for f, (problem, err) in zip(todo, mirror_net.run_parallel([task(f) for f in todo], jobs)):
        if err is not None:
            if isinstance(err, mirror_net.Interrupted):
                raise KeyboardInterrupt()
            problem = "download failed: %s" % err
        if problem is None:
            ok[f["name"]] = f["sha256"]
            if mc.ARCHIVES.is_dir():
                mc.save_json(mc.ARCHIVES / ".remote_ok.json", ok)
        else:
            bad += 1
        if problem or not quiet:
            print("%-6s %s%s" % ("OK" if problem is None else "BAD", f["name"], "" if problem is None else "  (%s)" % problem))
    return n, bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--remote", action="store_true", help="check the uploaded archives instead of the local ones")
    ap.add_argument("--forget", action="store_true", help="with --remote: ignore the list of archives already verified")
    mirror_net.add_args(ap)
    args = ap.parse_args(argv)
    idx = mc.load_index()
    if args.remote:
        if args.forget and (mc.ARCHIVES / ".remote_ok.json").is_file():
            (mc.ARCHIVES / ".remote_ok.json").unlink()
        try:
            with mirror_net.session(args) as ctl:
                n, bad = check_remote(idx, ctl.bucket, args.jobs)
        except KeyboardInterrupt:
            print("\ninterrupted: run again to resume")
            return 130
    else:
        n, bad = check_local(idx)
    print("\n%d archives checked, %d with problems" % (n, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
