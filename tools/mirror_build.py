#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the LCT Tree Library asset mirror: one archive per asset and resolution.

Collects every asset listed by the add-on pack manifests (lct_treelibrary/packs/*.json) plus the extra list in
sources.json (snow, wood and the Poly Haven bark set), asks the source APIs which resolutions each one offers,
downloads the files and writes archives/<source>__<asset_id>__<res>.zip (meta.json + payload/). The index
mirror.json is updated after every archive, so an interrupted run resumes where it stopped.

  python mirror_build.py --dry-run             sizes from the APIs, nothing is downloaded
  python mirror_build.py --res 2k,4k           only these resolutions
  python mirror_build.py --only wood_0027      only these assets (comma separated asset ids)
  python mirror_build.py --refresh-barks       refetch the Poly Haven bark list into sources.json first
  python mirror_build.py --readme              regenerate the asset list of README.md (APIs only)
  python mirror_build.py --bundle              copy mirror.json into the add-on folder
  python mirror_build.py --refresh             download again from the sources (changed archives become __v2, ...) (bundled index)

Standard library only.
"""

import argparse
import json
import os
import re
import shutil
import sys
import urllib.parse
import zipfile
from pathlib import Path

import mirror_common as mc

PH_API = "https://api.polyhaven.com"
ACG_API = "https://ambientcg.com/api/v2/full_json?id=%s&include=downloadData"
TC_SITE = "https://www.texturecan.com"
TC_PAGE = TC_SITE + "/details/%d/"
BARK_MAX = 14
ZIP_DATE = (2024, 1, 1, 0, 0, 0)      # fixed timestamp: the same input gives the same archive

# Poly Haven texture maps the add-on uses (same rules as lct_treelibrary/mirror.py: keep them in sync)
TEX_KEYS = {'diffuse': 'albedo', 'diff': 'albedo', 'nor_gl': 'normal', 'rough': 'roughness', 'ao': 'ao',
            'displacement': 'height', 'disp': 'height', 'translucent': 'translucency'}


# ------------------------------------------------------------------ asset list

def polyhaven_barks():
    """Poly Haven texture ids that are tree bark (the rule of core.polyhaven_barks in the add-on)."""
    data = mc.http_json(PH_API + "/assets?t=textures")
    out = []
    for k, v in data.items():
        cats = [c.lower() for c in v.get("categories", [])]
        tags = [t.lower() for t in v.get("tags", [])]
        if "bark" in cats or ("bark" in tags and ("tree" in tags or "wood" in tags or "trunk" in tags)) \
                or "bark" in k.lower():
            if any(x in k.lower() for x in ("debris", "chips", "mulch", "floor", "ground")):
                continue
            out.append((k, v))
    out.sort(key=lambda kv: -kv[1].get("download_count", 0))
    return [k for k, _ in out[:BARK_MAX]]


def default_sources(barks):
    assets = [{"source": "polyhaven", "asset_id": "snow_02", "kind": "snow"},
              {"source": "polyhaven", "asset_id": "oak_veneer_02", "kind": "wood"},
              {"source": "polyhaven", "asset_id": "rough_wood", "kind": "wood"}]
    assets += [{"source": "polyhaven", "asset_id": b, "kind": "bark", "sets": ["bark_set"]} for b in barks]
    return {"format": 1,
            "licenses": list(mc.DEFAULT_LICENSES),
            "note": "Extra assets to mirror besides the pack manifests. The bark_set entries are the Poly Haven "
                    "bark list (top %d by downloads) frozen as explicit ids; refresh with --refresh-barks." % BARK_MAX,
            "assets": assets}


def load_sources(refresh):
    """sources.json (created on first use; --refresh-barks refetches the frozen Poly Haven bark list)."""
    data = mc.load_json(mc.SOURCES_PATH)
    if data is None or refresh:
        print("fetching the Poly Haven bark list ...")
        barks = polyhaven_barks()
        base = data or default_sources([])
        keep = [a for a in base.get("assets", []) if "bark_set" not in (a.get("sets") or ())]
        data = dict(base)
        data["assets"] = keep + [{"source": "polyhaven", "asset_id": b, "kind": "bark", "sets": ["bark_set"]}
                                 for b in barks]
        data["format"] = 1
        data.setdefault("licenses", list(mc.DEFAULT_LICENSES))
        mc.save_json(mc.SOURCES_PATH, data)
        print("  %d bark ids -> %s" % (len(barks), mc.SOURCES_PATH.name))
    return data


def collect(packs_dir, sources):
    """{key: {source, asset_id, kind, kinds, page, sets, pack, licenses}} from the manifests (base pack first) and
    sources.json (pack 'extra'). An asset listed by several packs belongs to the first one."""
    out = {}

    def add(a, pack):
        source, aid, kind = a.get("source", "polyhaven"), a.get("asset_id"), a.get("kind")
        if not aid or not kind:
            return
        key = mc.key_of(source, aid)
        cur = out.get(key)
        if cur is None:
            cur = out[key] = dict(source=source, asset_id=aid, kind=kind, kinds=[], page=0, sets=[], pack=pack,
                                  licenses=[])
        if kind not in cur["kinds"]:
            cur["kinds"].append(kind)
        lic = a.get("license") or "CC0"
        if lic not in cur["licenses"]:
            cur["licenses"].append(lic)
        if (kind == "plant") != (cur["kind"] == "plant"):
            print("warning: %s is listed both as a model and as a texture" % key)
        if a.get("page"):
            cur["page"] = int(a["page"])
        for s_ in a.get("sets") or ():
            if s_ not in cur["sets"]:
                cur["sets"].append(s_)

    files = sorted(Path(packs_dir).glob("*.json"), key=lambda f: (f.name != "base.json", f.name))
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        pack = data.get("id") or f.stem
        for sp in data.get("species", []):
            for a in sp.get("assets", []):
                add(a, pack)
    for a in (sources or {}).get("assets", []):
        add(a, mc.EXTRA_PACK)
    return out


class Refused(Exception):
    """An asset whose license is not on the allowlist."""


# ------------------------------------------------------------------ planning (APIs only, no payload download)

def payload_path(url):
    """Path of a file inside the archive: the URL path (without the leading /file/)."""
    p = urllib.parse.unquote(urllib.parse.urlparse(url).path).lstrip("/")
    if p.startswith("file/"):
        p = p[5:]
    parts = [x for x in p.split("/") if x not in ("", ".", "..")]
    return "payload/" + "/".join(parts)


def _file(url, size=0, md5=None, path=None):
    return dict(url=url, path=path or payload_path(url), size=int(size or 0), md5=md5)


def _pick_fmt(fmt_dict):
    for f in ("jpg", "png", "exr"):
        if f in fmt_dict:
            return f, fmt_dict[f]
    for k, v in fmt_dict.items():
        return k, v
    return None, None


PH_INFO_KEEP = ("name", "type", "authors", "tags", "categories", "category", "dimensions", "date_published",
                "max_resolution")
ACG_INFO_KEEP = ("assetId", "displayName", "dimensionX", "dimensionY", "dimensionZ", "dataType", "displayCategory")


def plan_polyhaven(a):
    aid = a["asset_id"]
    info = mc.http_json("%s/info/%s" % (PH_API, aid))
    files = mc.http_json("%s/files/%s" % (PH_API, aid))
    if isinstance(info.get("license"), str):
        a = dict(a, licenses=a.get("licenses", []) + [info["license"]])
    check_license(a)
    info = {k: v for k, v in info.items() if k in PH_INFO_KEEP}      # asset data only: no page text, no thumbnails
    model = a["kind"] == "plant"
    authors = list((info.get("authors") or {}).keys())
    plan = dict(type="model" if model else "texture", credits=", ".join(authors), authors=authors,
                source_url="https://polyhaven.com/a/" + aid, variants={}, source_meta={})
    if model:
        blend = files.get("blend") or {}
        for r in mc.RES:
            if r not in blend or "blend" not in blend[r]:
                continue
            b = blend[r]["blend"]
            fl = [_file(b["url"], b.get("size"), b.get("md5"))]
            inc = {}
            for rel, f in (b.get("include") or {}).items():
                x = _file(f["url"], f.get("size"), f.get("md5"))
                fl.append(x)
                inc[rel] = dict(url=x["path"], size=x["size"], md5=x["md5"])
            lf = {"blend": {r: {"blend": dict(url=fl[0]["path"], size=fl[0]["size"], md5=fl[0]["md5"], include=inc)}}}
            plan["variants"][r] = dict(files=fl, meta=dict(polyhaven=dict(info=info, files=lf)))
    else:
        offered = set()
        for key, fmts in files.items():
            if TEX_KEYS.get(key.lower()) == "albedo" and isinstance(fmts, dict):
                offered.update(fmts.keys())
        for r in mc.RES:
            if r not in offered:
                continue
            fl, lf, roles = [], {}, set()
            for key, fmts in files.items():
                role = TEX_KEYS.get(key.lower())
                if role is None or not isinstance(fmts, dict) or not fmts:
                    continue
                r_ = r if r in fmts else sorted(fmts.keys())[0]
                fmt, f = _pick_fmt(fmts[r_])
                if not f or "url" not in f:
                    continue
                x = _file(f["url"], f.get("size"), f.get("md5"))
                fl.append(x)
                roles.add(role)
                lf.setdefault(key, {}).setdefault(r_, {})[fmt] = dict(url=x["path"], size=x["size"], md5=x["md5"])
            if "albedo" in roles:
                plan["variants"][r] = dict(files=fl, meta=dict(polyhaven=dict(info=info, files=lf)))
    return plan


def plan_ambientcg(a):
    aid = a["asset_id"]
    data = mc.http_json(ACG_API % aid)
    found = data.get("foundAssets") or []
    if not found:
        raise RuntimeError("unknown ambientCG asset")
    info = found[0]
    links = {}
    for d in (info.get("downloadFolders") or {}).values():
        for dl in ((d.get("downloadFiletypeCategories") or {}).get("zip") or {}).get("downloads") or []:
            attr = str(dl.get("attribute", "")).upper()
            if attr.endswith("-JPG") and dl.get("fullDownloadPath"):
                links.setdefault(attr[:-4].lower(), dl)
    if isinstance(info.get("license"), str):
        a = dict(a, licenses=a.get("licenses", []) + [info["license"]])
    check_license(a)
    keep = {k: v for k, v in info.items() if k in ACG_INFO_KEEP}
    plan = dict(type="zip", credits="ambientCG", authors=["ambientCG"], source_url="https://ambientcg.com/a/" + aid,
                variants={}, source_meta={})
    for r in mc.RES:
        if r in links:
            dl = links[r]
            path = "payload/%s_%s-JPG.zip" % (aid, r.upper())
            plan["variants"][r] = dict(files=[_file(dl["fullDownloadPath"], dl.get("size"), None, path)],
                                       meta=dict(ambientcg=dict(info=keep, payload=path)))
    return plan


def plan_texturecan(a):
    check_license(a)
    aid, page = a["asset_id"], int(a.get("page") or 0)
    if page <= 0:
        raise RuntimeError("TextureCan asset without a page number")
    html = mc.http_get(TC_PAGE % page).decode("utf-8", "replace")
    pat = r'/downloads/%s/%s_(\d+)k_[A-Za-z0-9]+\.zip' % (re.escape(aid), re.escape(aid))
    links = {}
    for m in re.finditer(pat, html):
        links.setdefault("%dk" % int(m.group(1)), m.group(0))
    if not links:
        raise RuntimeError("no download link on the TextureCan page")
    plan = dict(type="zip", credits="TextureCan", authors=["TextureCan"], source_url=TC_PAGE % page,
                variants={}, source_meta={})
    for r in mc.RES:
        if r in links:
            path = "payload/%s_%s.zip" % (aid, r)
            url = TC_SITE + links[r]
            plan["variants"][r] = dict(files=[_file(url, mc.http_size(url), None, path)],
                                       meta=dict(texturecan=dict(page=page, payload=path)))
    return plan


ALLOWED = {"licenses": list(mc.DEFAULT_LICENSES)}       # replaced from sources.json by the callers


def check_license(a):
    bad = [x for x in (a.get("licenses") or ["CC0"]) if not mc.license_ok(x, ALLOWED["licenses"])]
    if bad:
        raise Refused("license %s is not on the allowlist (%s)" % (", ".join(bad), ", ".join(ALLOWED["licenses"])))


def make_plan(a):
    src = a["source"]
    if src == "polyhaven":
        return plan_polyhaven(a)
    if src == "ambientcg":
        return plan_ambientcg(a)
    if src == "texturecan":
        return plan_texturecan(a)
    raise RuntimeError("unknown source '%s'" % src)


def variant_size(v):
    return sum(f["size"] for f in v["files"])


# ------------------------------------------------------------------ archives

def make_meta(a, plan, res, variant):
    meta = dict(format=1, source=a["source"], asset_id=a["asset_id"], kind=a["kind"], type=plan["type"], res=res,
                page_url=plan["source_url"], license=mc.LICENSE, authors=plan["authors"], credits=plan["credits"])
    meta.update(variant["meta"])
    return meta


def write_zip(path, meta, work, rels):
    """Deterministic deflate archive: meta.json first, then payload files sorted by name."""
    path = Path(path)
    part = path.with_name(path.name + ".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        items = [("meta.json", None)] + [(r, work / r) for r in sorted(rels)]
        for name, src in items:
            zi = zipfile.ZipInfo(name, ZIP_DATE)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            if src is None:
                z.writestr(zi, json.dumps(meta, indent=2, sort_keys=True))
                continue
            with open(src, "rb") as f, z.open(zi, "w", force_zip64=True) as dst:
                shutil.copyfileobj(f, dst, 1 << 20)
    part.replace(path)


def _tag_of(a):
    return mc.pack_tag(a.get("pack") or mc.EXTRA_PACK)


def _is_published(published, tag, name):
    """Unknown remote state (None) counts as published: an archive is never replaced under its own name then."""
    return published is None or (tag, name) in published


def classify(a, res, idx, published=None):
    """What a build would do for one archive: 'have' (nothing), 'new' or 'rebuild' (missing locally, not published)."""
    key = mc.key_of(a["source"], a["asset_id"])
    cur = ((idx["assets"].get(key) or {}).get("files") or {}).get(res)
    if cur is None:
        return "new"
    p = mc.ARCHIVES / cur["name"]
    if p.is_file() and p.stat().st_size == cur["size"] and mc.sha256_file(p) == cur["sha256"]:
        return "have"
    if not p.is_file() and published is not None and (cur.get("tag") or _tag_of(a), cur["name"]) in published:
        return "have"
    return "rebuild"


def build_archive(a, plan, res, variant, idx, published=None, force=False):
    """Download the payload of one resolution and write its archive. Returns 'built' | 'versioned' | 'skipped' |
    'toolarge'. A published archive is never overwritten: if the rebuilt archive differs from it, it is stored
    under a new name (<name>__v2.zip, ...) and the index keeps both, the newest first.
    published: set of (release tag, file name) known to be online; None = unknown (treated as published).
    force: download again even when the archive is up to date (finds changes at the source)."""
    base = mc.archive_name(a["source"], a["asset_id"], res)
    key = mc.key_of(a["source"], a["asset_id"])
    tag = _tag_of(a)
    with mc.INDEX_LOCK:
        cur = dict(((idx["assets"].get(key) or {}).get("files") or {}).get(res) or {}) or None
    state = classify(a, res, idx, published)
    if state == "have" and not force:
        if cur and not cur.get("tag"):
            with mc.INDEX_LOCK:
                idx["assets"][key]["files"][res]["tag"] = tag
                mc.save_json(mc.INDEX_PATH, idx)
        return "skipped"
    expected = variant_size(variant)
    if expected > mc.MAX_ARCHIVE:
        return "toolarge"
    work = mc.ARCHIVES / ".work" / base[:-4]
    tmp = mc.ARCHIVES / (base + ".new")
    mc.ARCHIVES.mkdir(parents=True, exist_ok=True)
    for f in variant["files"]:
        target = work / f["path"]
        if target.is_file() and (not f["size"] or target.stat().st_size == f["size"]):
            continue                                  # finished before an interruption
        mc.download(f["url"], target, f["md5"], f["size"] if a["source"] != "polyhaven" else None)
    meta = make_meta(a, plan, res, variant)
    write_zip(tmp, meta, work, [f["path"] for f in variant["files"]])
    shutil.rmtree(work, ignore_errors=True)
    size = tmp.stat().st_size
    sha = mc.sha256_file(tmp)
    if size > mc.MAX_ARCHIVE:
        tmp.unlink()
        return "toolarge"
    name, versioned = base, False
    if cur:
        if sha == cur["sha256"]:
            name = cur["name"]
        elif _is_published(published, cur.get("tag") or tag, cur["name"]):
            n = 2 + len(cur.get("previous") or [])
            name = "%s__v%d.zip" % (base[:-4], n)
            versioned = True
        else:
            name = cur["name"]                         # never uploaded: replacing it is harmless
    os.replace(tmp, mc.ARCHIVES / name)
    new = dict(name=name, size=size, sha256=sha, tag=tag)
    with mc.INDEX_LOCK:
        rec = idx["assets"].setdefault(key, {})
        rec.update(kind=a["kind"], license=mc.LICENSE, credits=plan["credits"], source_url=plan["source_url"])
        if a["sets"]:
            rec["sets"] = sorted(set(rec.get("sets") or []) | set(a["sets"]))
        files = rec.setdefault("files", {})
        old = files.get(res)
        if old and versioned:
            new["previous"] = [{k: v for k, v in old.items() if k != "previous"}] + list(old.get("previous") or [])
        elif old and old.get("previous"):
            new["previous"] = old["previous"]
        files[res] = new
        mc.save_json(mc.INDEX_PATH, idx)
    return "versioned" if versioned else "built"


def check_release_sizes(idx, extra=0):
    """Error text when a release would hold more than GitHub allows (1000 assets), else None."""
    counts = {}
    for _k, _r, _rec, f, _n in mc.iter_files(idx):
        counts[f.get("tag") or "?"] = counts.get(f.get("tag") or "?", 0) + 1
    over = {t: n for t, n in counts.items() if n + extra > mc.MAX_RELEASE_ASSETS}
    if over:
        return "too many assets for one release (limit %d): %s" % (
            mc.MAX_RELEASE_ASSETS, ", ".join("%s has %d" % kv for kv in sorted(over.items())))
    return None


def planned_tags(plans, wanted_res):
    """{release tag: number of archives the plans would put in it}."""
    out = {}
    for a, plan in plans:
        for r in plan["variants"]:
            if r in wanted_res:
                out[_tag_of(a)] = out.get(_tag_of(a), 0) + 1
    return out


def plan_assets(todo):
    """Ask the source APIs about every asset. Returns (plans [(asset, plan)], refused [(key, why)], failed [(key, why)])."""
    plans, refused, failed = [], [], []
    for a in todo:
        key = mc.key_of(a["source"], a["asset_id"])
        try:
            plans.append((a, make_plan(a)))
        except Refused as ex:
            refused.append((key, str(ex)))
        except Exception as ex:
            failed.append((key, str(ex)))
    return plans, refused, failed


def run_builds(plans, wanted_res, idx, published=None, jobs=1, force=False):
    """Build every wanted archive (in parallel). Returns [(key, res, status | None, error | None)]."""
    import mirror_net
    items = []
    for a, plan in plans:
        for r in mc.RES:
            if r in plan["variants"] and r in wanted_res:
                items.append((a, plan, r))

    def task(a, plan, r):
        return lambda: build_archive(a, plan, r, plan["variants"][r], idx, published, force)
    results = mirror_net.run_parallel([task(*i) for i in items], jobs)
    out = []
    for (a, plan, r), (res, err) in zip(items, results):
        if isinstance(err, mirror_net.Interrupted) and mirror_net.stop_event.is_set():
            raise KeyboardInterrupt()
        out.append((mc.key_of(a["source"], a["asset_id"]), r, res, err))
    return out


def bundle_index(addon):
    dst = Path(addon) / "mirror.json"
    if not mc.INDEX_PATH.is_file():
        mc.save_json(mc.INDEX_PATH, mc.empty_index())
    shutil.copyfile(mc.INDEX_PATH, dst)
    return dst


# ------------------------------------------------------------------ README

README_BEGIN = "<!-- ASSETS:BEGIN -->"
README_END = "<!-- ASSETS:END -->"


def write_readme(catalog):
    f = mc.README_PATH
    text = f.read_text(encoding="utf-8") if f.exists() else ""
    if README_BEGIN not in text or README_END not in text:
        print("README.md has no asset markers: not updated")
        return
    rows = ["| Asset | Source | Kind | Author / credit | License |", "| --- | --- | --- | --- | --- |"]
    names = {"polyhaven": "Poly Haven", "ambientcg": "ambientCG", "texturecan": "TextureCan"}
    for key, c in sorted(catalog.items(), key=lambda kv: (kv[1]["source"], kv[0].lower())):
        rows.append("| [%s](%s) | %s | %s | %s | CC0 |" % (c["asset_id"], c["source_url"], names.get(c["source"], c["source"]),
                                                         ", ".join(c["kinds"]), c["credits"]))
    a, b = text.index(README_BEGIN), text.index(README_END)
    f.write_text(text[:a + len(README_BEGIN)] + "\n\n" + "\n".join(rows) + "\n\n" + text[b:], encoding="utf-8", newline="\n")
    print("README.md: %d assets listed" % len(catalog))


# ------------------------------------------------------------------ main

def gather(packs_dir, refresh_barks=False, only=()):
    """(assets to handle [asset dict], all assets {key: dict}). Sets the license allowlist from sources.json."""
    sources = load_sources(refresh_barks)
    ALLOWED["licenses"] = list(sources.get("licenses") or mc.DEFAULT_LICENSES)
    assets = collect(packs_dir, sources)
    todo = [a for a in assets.values() if not only or a["asset_id"].lower() in only]
    return todo, assets


def new_index():
    idx = mc.load_index()
    idx["repo"] = idx.get("repo") or mc.REPO
    return idx


def main(argv=None):
    import mirror_net
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="list the expected sizes, download nothing")
    ap.add_argument("--res", default=",".join(mc.RES), help="resolutions to build, e.g. 2k,4k (default: all)")
    ap.add_argument("--only", default="", help="comma separated asset ids")
    ap.add_argument("--refresh-barks", action="store_true", help="refetch the Poly Haven bark list into sources.json")
    ap.add_argument("--readme", action="store_true", help="regenerate the asset list of README.md (ignores --only)")
    ap.add_argument("--bundle", action="store_true", help="copy mirror.json into the add-on folder")
    ap.add_argument("--refresh", action="store_true", help="download everything from the sources again; an archive that "
                    "came out different is stored as a new version (__v2, ...), never over the old one")
    ap.add_argument("--packs", default=str(mc.DEFAULT_PACKS), help="folder with the pack manifests")
    ap.add_argument("--addon", default=str(mc.DEFAULT_ADDON), help="add-on folder (for --bundle)")
    mirror_net.add_args(ap)
    args = ap.parse_args(argv)

    wanted_res = [r.strip().lower() for r in args.res.split(",") if r.strip()]
    bad = [r for r in wanted_res if r not in mc.RES]
    if bad:
        ap.error("unknown resolution %s (use %s)" % (",".join(bad), ",".join(mc.RES)))
    only = {x.strip().lower() for x in args.only.split(",") if x.strip()}

    if args.bundle:
        print("bundled %s -> %s" % (mc.INDEX_PATH.name, bundle_index(args.addon)))
        if not (args.dry_run or args.readme or args.only or args.refresh_barks):
            return 0

    todo, assets = gather(args.packs, args.refresh_barks, set() if args.readme else only)
    print("%d assets (manifests + sources.json)" % len(assets))
    if only and not args.readme:
        missing = only - {a["asset_id"].lower() for a in todo}
        if missing:
            print("not in the asset list: %s" % ", ".join(sorted(missing)))
    plans, refused, failed = plan_assets(todo)
    for key, why in refused:
        print("REFUSED  %s: %s" % (key, why))
    for key, why in failed:
        print("FAILED   %s: %s" % (key, why))
    catalog = {mc.key_of(a["source"], a["asset_id"]): dict(a, source_url=p["source_url"], credits=p["credits"])
               for a, p in plans}
    if args.readme:
        write_readme(catalog)
        return 1 if failed else 0
    idx = new_index()
    stats = dict(built=0, versioned=0, skipped=0, toolarge=0, failed=len(failed))
    if args.dry_run:
        totals = {r: [0, 0] for r in mc.RES}            # res -> [archives, bytes]
        for a, plan in plans:
            key = mc.key_of(a["source"], a["asset_id"])
            for r in mc.RES:
                if r not in plan["variants"] or r not in wanted_res:
                    continue
                size = variant_size(plan["variants"][r])
                flag = "  TOO LARGE (> %s)" % mc.human(mc.MAX_ARCHIVE) if size > mc.MAX_ARCHIVE else ""
                print("%-34s %-3s %10s  [%s]%s" % (key, r, mc.human(size), _tag_of(a), flag))
                totals[r][0] += 1
                totals[r][1] += size
        print()
        for r in mc.RES:
            if r in wanted_res:
                print("total %s: %3d archives, %9s" % (r, totals[r][0], mc.human(totals[r][1])))
        print("total: %d archives, %s (sizes from the source APIs; %d assets failed, %d refused)" % (
            sum(t[0] for t in totals.values()), mc.human(sum(t[1] for t in totals.values())), len(failed), len(refused)))
        for tag, n in sorted(planned_tags(plans, wanted_res).items()):
            print("  %-22s %4d archives%s" % (tag, n, "  OVER THE LIMIT" if n > mc.MAX_RELEASE_ASSETS else ""))
        return 1 if failed else 0
    err = check_release_sizes(idx)
    counts = planned_tags(plans, wanted_res)
    if err or any(n > mc.MAX_RELEASE_ASSETS for n in counts.values()):
        print("ERROR: " + (err or "too many assets for one release (limit %d)" % mc.MAX_RELEASE_ASSETS))
        return 1
    try:
        with mirror_net.session(args, "github.com"):
            for key, r, res, ex in run_builds(plans, wanted_res, idx, None, args.jobs, args.refresh):
                if ex is not None:
                    print("FAILED   %s %s: %s" % (key, r, ex))
                    stats["failed"] += 1
                    continue
                stats[res] += 1
                print("%-9s %s %s" % (res, key, r))
                if res == "toolarge":
                    print("          skipped: archive over %s (GitHub release asset limit)" % mc.human(mc.MAX_ARCHIVE))
    except KeyboardInterrupt:
        print("\ninterrupted: run the same command again to resume")
        return 130
    try:
        (mc.ARCHIVES / ".work").rmdir()
    except OSError:
        pass
    print("\nbuilt %(built)d, new versions %(versioned)d, skipped %(skipped)d, too large %(toolarge)d, failed %(failed)d" % stats)
    return 1 if stats["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
