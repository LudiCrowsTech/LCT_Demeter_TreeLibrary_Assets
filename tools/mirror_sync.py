#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bring the published mirror up to date in one command (run by hand, never scheduled).

  python mirror_sync.py            dry run (default): what would be built, uploaded and published
  python mirror_sync.py --go       do it
  python mirror_sync.py --go --no-push     commit mirror.json and README.md but do not push

Steps, in this order; the first failure stops the run with an error:
  a. build the new or missing archives (mirror_build)
  b. verify them locally
  c. upload the archives that are not online yet (GitHub REST API, one release per pack)
  d. verify the uploaded archives online (download and sha256)
  e. only then commit and push mirror.json and README.md in the LibraryMirror git repository
  f. copy mirror.json into the add-on (the bundled index)
The index is never published before its archives are online and verified. Published archives are never
overwritten: a rebuilt archive that differs gets a new name (__v2, ...). Run it again after an interruption
(Ctrl+C, shutdown): finished work is skipped and partial downloads continue. Standard library only.
"""

import argparse
import contextlib
import subprocess
import sys

import mirror_build as mb
import mirror_common as mc
import mirror_net
import mirror_upload
import mirror_verify

ORDER = ("build", "verify_local", "upload", "verify_remote", "git", "bundle")
COMMIT_FILES = ("mirror.json", "README.md", "sources.json")
COMMIT_MESSAGE = "chore: update mirror index"


class SyncError(Exception):
    pass


class Ctx:
    def __init__(self, args, log=print):
        self.args, self.log = args, log
        self.wanted_res = [r.strip().lower() for r in args.res.split(",") if r.strip()]
        self.only = {x.strip().lower() for x in args.only.split(",") if x.strip()}
        self.idx = None
        self.plans = []
        self.catalog = {}
        self.gh = None
        self.published = None            # {(tag, name)} known to be online, None = unknown
        self.bucket = None


# ------------------------------------------------------------------ helpers (replaceable in tests)

def git(*args, cwd=None):
    r = subprocess.run(["git", *args], cwd=str(cwd or mc.MIRROR_DIR), capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def make_github(args, bucket):
    return mirror_net.GitHub(args.repo, mirror_net.gh_token(), bucket)


def published_set(gh, idx):
    """{(tag, name)} of the archives online, from the release listings (read only)."""
    out = set()
    for tag in sorted({f.get("tag") for _k, _r, _rec, f, _n in mc.iter_files(idx) if f.get("tag")}):
        rel = gh.ensure_release(tag, "", "", create=False)
        if rel:
            out.update((tag, n) for n, a in gh.list_assets(rel).items() if a["state"] == "uploaded")
    return out


def preflight_git():
    code, top = git("rev-parse", "--show-toplevel")
    from pathlib import Path
    if code != 0 or Path(top).resolve() != mc.MIRROR_DIR.resolve():
        raise SyncError("LibraryMirror is not a git repository of its own (run git init there and add the "
                        "remote first): nothing was built or uploaded")


# ------------------------------------------------------------------ steps

def step_build(ctx):
    todo, _assets = mb.gather(ctx.args.packs, ctx.args.refresh_barks, ctx.only)
    plans, refused, failed = mb.plan_assets(todo)
    for key, why in refused:
        ctx.log("REFUSED  %s: %s" % (key, why))
    if failed:
        raise SyncError("planning failed: " + "; ".join("%s (%s)" % kv for kv in failed))
    ctx.plans = plans
    ctx.catalog = {mc.key_of(a["source"], a["asset_id"]): dict(a, source_url=p["source_url"], credits=p["credits"])
                   for a, p in plans}
    ctx.idx = mb.new_index()
    counts = mb.planned_tags(plans, ctx.wanted_res)
    over = [t for t, n in counts.items() if n > mc.MAX_RELEASE_ASSETS]
    err = mb.check_release_sizes(ctx.idx) or ("too many assets for one release (limit %d): %s" % (
        mc.MAX_RELEASE_ASSETS, ", ".join(over)) if over else None)
    if err:
        raise SyncError(err)
    results = mb.run_builds(plans, ctx.wanted_res, ctx.idx, ctx.published, ctx.args.jobs, ctx.args.refresh)
    stats = {}
    errors = []
    for key, r, res, ex in results:
        if ex is not None:
            errors.append("%s %s: %s" % (key, r, ex))
            continue
        stats[res] = stats.get(res, 0) + 1
        if res != "skipped":
            ctx.log("%-9s %s %s" % (res, key, r))
    if errors:
        raise SyncError("build failed: " + "; ".join(errors))
    ctx.log("build: " + ", ".join("%d %s" % (n, k) for k, n in sorted(stats.items())))
    mb.write_readme(ctx.catalog)


def step_verify_local(ctx):
    n, bad = mirror_verify.check_local(ctx.idx, ctx.published, quiet=True)
    if bad:
        raise SyncError("local verification: %d of %d archives have problems" % (bad, n))
    ctx.log("verify local: %d archives ok" % n)


def step_upload(ctx):
    n, problems = mirror_upload.upload_all(ctx.gh, ctx.idx, ctx.args.jobs, go=True, log=ctx.log)
    if problems:
        raise SyncError("upload: " + "; ".join(problems))
    ctx.log("upload: %d archives uploaded" % n)


def step_verify_remote(ctx):
    n, bad = mirror_verify.check_remote(ctx.idx, ctx.bucket, ctx.args.jobs, quiet=True)
    if bad:
        raise SyncError("online verification: %d of %d archives have problems (nothing was published)" % (bad, n))
    ctx.log("verify online: %d archives ok" % n)


def step_git(ctx):
    code, out = git("add", "--", *COMMIT_FILES)
    if code != 0:
        raise SyncError("git add failed: " + out)
    code, out = git("status", "--porcelain", "--", *COMMIT_FILES)
    if code != 0:
        raise SyncError("git status failed: " + out)
    if out.strip():
        code, out = git("commit", "-m", COMMIT_MESSAGE)
        if code != 0:
            raise SyncError("git commit failed: " + out)
        ctx.log("committed: " + COMMIT_MESSAGE)
    else:
        ctx.log("nothing to commit")
    if ctx.args.no_push:
        ctx.log("--no-push: not pushed")
        return
    code, out = git("push")
    if code != 0:
        raise SyncError("git push failed: " + out)
    ctx.log("pushed")


def step_bundle(ctx):
    ctx.log("bundled index -> %s" % mb.bundle_index(ctx.args.addon))


# ------------------------------------------------------------------ dry run

def report(ctx):
    todo, assets = mb.gather(ctx.args.packs, ctx.args.refresh_barks, ctx.only)
    plans, refused, failed = mb.plan_assets(todo)
    for key, why in refused:
        print("REFUSED  %s: %s" % (key, why))
    for key, why in failed:
        print("FAILED   %s: %s" % (key, why))
    idx = mb.new_index()
    online = "unknown (no GitHub token: run `gh auth login`)" if ctx.published is None else "%d archives" % len(ctx.published)
    print("%d assets, %d planned, online: %s" % (len(assets), len(plans), online))
    stat, size = {}, {}
    for a, plan in plans:
        tag = mb._tag_of(a)
        for r in mc.RES:
            if r in plan["variants"] and r in ctx.wanted_res:
                st = mb.classify(a, r, idx, ctx.published)
                stat.setdefault(tag, {}).setdefault(st, 0)
                stat[tag][st] += 1
                if st != "have":
                    size[tag] = size.get(tag, 0) + mb.variant_size(plan["variants"][r])
    print("\nstep a: build")
    for tag in sorted(stat):
        c = stat[tag]
        print("  %-22s have %3d, new %3d, rebuild %3d   download ~%s" % (
            tag, c.get("have", 0), c.get("new", 0), c.get("rebuild", 0), mc.human(size.get(tag, 0))))
    err = mb.check_release_sizes(idx) or next(("%s would hold more than %d assets" % (t, mc.MAX_RELEASE_ASSETS)
                                              for t, n in mb.planned_tags(plans, ctx.wanted_res).items()
                                              if n > mc.MAX_RELEASE_ASSETS), None)
    if err:
        print("  ERROR: " + err)
    pending = 0
    if ctx.published is not None:
        pending = sum(1 for _k, _r, _rec, f, _n in mc.iter_files(idx) if (f.get("tag"), f["name"]) not in ctx.published)
    print("step b: verify the new archives locally")
    print("step c: upload to the releases (%d archives of the current index not online yet, plus every new one)" % pending)
    print("step d: download them again and compare sha256")
    print("step e: commit%s %s" % ("" if ctx.args.no_push else " and push", " and ".join(COMMIT_FILES[:2])))
    print("step f: copy mirror.json into the add-on")
    print("\ndry run: nothing was changed (use --go)")
    return 1 if (failed or err) else 0


# ------------------------------------------------------------------ archive state
# The public repo is kept archived (read-only for everyone) between syncs: a sync unarchives it, works, and
# archives it again, also after an error or Ctrl+C.

def gh_cli(*args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise SyncError("gh %s failed: %s" % (args[0] if args else "", (r.stderr or r.stdout).strip()[:300]))
    return r.stdout


def set_archived(repo, archived, log=print):
    state = gh_cli("repo", "view", repo, "--json", "isArchived", "-q", ".isArchived").strip() == "true"
    if state == archived:
        return
    gh_cli("repo", "archive" if archived else "unarchive", repo, "--yes")
    log("repo %s %s" % (repo, "archived (read-only)" if archived else "unarchived for the sync"))


# ------------------------------------------------------------------ main

def run(args, log=print):
    """Run the steps. Returns the exit code."""
    ctx = Ctx(args, log)
    bad = [r for r in ctx.wanted_res if r not in mc.RES]
    if bad:
        log("ERROR: unknown resolution %s" % ",".join(bad))
        return 2
    go = args.go
    unarchived = False
    try:
        if go:
            preflight_git()
            if not getattr(args, 'keep_unarchived', True):     # Namespaces built by hand (tests) leave the repo alone
                set_archived(args.repo, False, log)
                unarchived = True
        with (mirror_net.session(args, "uploads.github.com", log) if go else contextlib.nullcontext()) as ctl:
            ctx.bucket = ctl.bucket if ctl else None
            try:
                ctx.gh = make_github(args, ctx.bucket)
                ctx.published = published_set(ctx.gh, mb.new_index())
            except (RuntimeError, mirror_net.GitHubError) as ex:
                if go:
                    raise SyncError(str(ex))
                ctx.gh, ctx.published = None, None
            if not go:
                return report(ctx)
            for name in ORDER:
                log("== step %s" % name)
                globals()["step_" + name](ctx)
    except SyncError as ex:
        log("ERROR: %s" % ex)
        return 1
    except mirror_net.GitHubError as ex:
        log("ERROR: %s" % ex)
        return 1
    except KeyboardInterrupt:
        log("\ninterrupted: nothing was published; run the same command again to resume")
        return 130
    finally:
        if unarchived:
            try:
                set_archived(args.repo, True, log)
            except SyncError as ex:
                log("WARNING: could not archive the repo again: %s" % ex)
    log("\nsync done")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="show what would happen (the default)")
    ap.add_argument("--go", action="store_true", help="really build, upload and publish")
    ap.add_argument("--no-push", action="store_true", help="commit mirror.json and README.md but do not push")
    ap.add_argument("--res", default=",".join(mc.RES), help="resolutions, e.g. 2k,4k (default: all)")
    ap.add_argument("--only", default="", help="comma separated asset ids")
    ap.add_argument("--refresh", action="store_true", help="also download the archives that are up to date again, to "
                    "find changes at the sources (a changed archive becomes a new version, __v2, ...)")
    ap.add_argument("--refresh-barks", action="store_true", help="refetch the Poly Haven bark list first")
    ap.add_argument("--packs", default=str(mc.DEFAULT_PACKS), help="folder with the pack manifests")
    ap.add_argument("--addon", default=str(mc.DEFAULT_ADDON), help="add-on folder (bundled index)")
    ap.add_argument("--repo", default=mc.REPO)
    ap.add_argument("--keep-unarchived", action="store_true", help="do not unarchive/archive the repo around the "
                    "sync (it stays as it is)")
    mirror_net.add_args(ap)
    args = ap.parse_args(argv)
    if args.go and args.dry_run:
        ap.error("--go and --dry-run exclude each other")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
