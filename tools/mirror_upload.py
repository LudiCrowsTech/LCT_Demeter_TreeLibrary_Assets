#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Upload the mirror archives to the GitHub releases (one release per pack, tag pack-<pack>).

  python mirror_upload.py          dry run: lists what would be uploaded
  python mirror_upload.py --go     create the releases if needed and upload the archives missing online

Uses the GitHub REST API with the token of `gh auth token` (never printed). An archive is missing when its
release has no asset of that name. An asset that exists with another size is an error: published archives are
never replaced (a changed archive gets a new name, see mirror_build.py). An interrupted upload leaves a partial
asset that is removed and sent again on the next run. Standard library only.
"""

import argparse
import sys

import mirror_common as mc
import mirror_net

TITLE = "LCT Tree Library assets (%s)"
NOTES = "CC0 assets used by LCT Tree Library, mirrored as a backup. See the README of the repository."


def plan_uploads(gh, idx, create=False):
    """Returns (todo [(file info, release)], remote {tag: {name: asset}} , problems [text]). Without create, a
    missing release yields release None for its files."""
    by_tag = {}
    for key, res, rec, f, newest in mc.iter_files(idx):
        by_tag.setdefault(f.get("tag") or "", []).append(f)
    todo, problems, remote, stale = [], [], {}, []
    for tag, files in sorted(by_tag.items()):
        if not tag:
            problems.append("%d archives have no release tag (run mirror_sync.py)" % len(files))
            continue
        rel = gh.ensure_release(tag, TITLE % tag, NOTES, create=create)
        assets = gh.list_assets(rel) if rel else {}
        remote[tag] = assets
        for f in files:
            a = assets.get(f["name"])
            if a is None:
                todo.append((f, rel))
            elif a["state"] != "uploaded":
                stale.append((a, f, rel))
                todo.append((f, rel))
            elif a["size"] != f["size"]:
                problems.append("%s exists online with another size (%d, index says %d): never overwritten"
                                % (f["name"], a["size"], f["size"]))
    return todo, remote, problems, stale


def upload_all(gh, idx, jobs=1, go=False, log=print):
    """Upload what is missing. Returns (uploaded count, problems)."""
    todo, remote, problems, stale = plan_uploads(gh, idx, create=go)
    if problems:
        return 0, problems
    log("%d archives in the index, %d to upload (%s)" % (
        sum(1 for _ in mc.iter_files(idx)), len(todo), mc.human(sum(f["size"] for f, _r in todo))))
    for f, _rel in todo:
        log("  %-62s %10s" % (f["name"], mc.human(f["size"])))
        if not (mc.ARCHIVES / f["name"]).is_file():
            problems.append("%s is not online and not in archives/ (run mirror_build.py)" % f["name"])
    if problems or not go:
        return 0, problems
    for a, f, rel in stale:
        gh.delete_asset(a["id"])                    # a partial upload of an earlier run
    done = []

    def task(f, rel):
        def run():
            gh.upload(rel, mc.ARCHIVES / f["name"], f["name"])
            done.append(f["name"])
            log("uploaded %d/%d  %s" % (len(done), len(todo), f["name"]))
        return run
    for (f, rel), (_res, err) in zip(todo, mirror_net.run_parallel([task(f, r) for f, r in todo], jobs, True)):
        if err is not None:
            if isinstance(err, mirror_net.Interrupted) and mirror_net.stop_event.is_set():
                raise KeyboardInterrupt()
            if not isinstance(err, mirror_net.Interrupted):
                problems.append("%s: %s" % (f["name"], err))
    return len(done), problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--go", action="store_true", help="really upload (default: dry run)")
    ap.add_argument("--repo", default=mc.REPO)
    mirror_net.add_args(ap)
    args = ap.parse_args(argv)
    idx = mc.load_index()
    try:
        token = mirror_net.gh_token()
    except RuntimeError as ex:
        print("ERROR: %s" % ex)
        return 1
    try:
        with mirror_net.session(args, "uploads.github.com") as ctl:
            gh = mirror_net.GitHub(args.repo, token, ctl.bucket)
            n, problems = upload_all(gh, idx, args.jobs, args.go)
    except KeyboardInterrupt:
        print("\ninterrupted: run again to resume")
        return 130
    except mirror_net.GitHubError as ex:
        print("ERROR: %s" % ex)
        return 1
    for p in problems:
        print("ERROR: %s" % p)
    if not args.go:
        print("\ndry run: nothing uploaded (use --go)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
