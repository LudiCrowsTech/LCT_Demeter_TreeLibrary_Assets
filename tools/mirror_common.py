# SPDX-License-Identifier: GPL-3.0-or-later
# Shared helpers of the LCT Tree Library mirror tools (plain Python 3.10+, standard library only).

import hashlib
import json
import os
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

MIRROR_DIR = Path(__file__).resolve().parent.parent          # the folder that becomes the public repository
ARCHIVES = MIRROR_DIR / "archives"
INDEX_PATH = MIRROR_DIR / "mirror.json"
SOURCES_PATH = MIRROR_DIR / "sources.json"
README_PATH = MIRROR_DIR / "README.md"
DEFAULT_PACKS = MIRROR_DIR.parent / "lct_treelibrary" / "packs"
DEFAULT_ADDON = MIRROR_DIR.parent / "lct_treelibrary"

REPO = "LudiCrowsTech/LCT_Demeter_TreeLibrary_Assets"
EXTRA_PACK = "extra"                       # pack of the assets that come from sources.json only
MAX_RELEASE_ASSETS = 1000                  # GitHub allows 1000 assets per release
DEFAULT_LICENSES = ["CC0"]
INDEX_LOCK = threading.Lock()              # the index is updated by parallel builds
BUCKET = None                              # shared net.TokenBucket (None = unthrottled), set by mirror_sync

RES = ("1k", "2k", "4k", "8k")
MAX_ARCHIVE = int(1.9 * 10 ** 9)           # GitHub release assets are limited to 2 GB
USER_AGENT = "LCT-TreeLibrary-Mirror/1.0 (LudiCrows Tech)"      # sent with every request of these tools
LICENSE = "CC0 1.0"
PH_API_HOST = "api.polyhaven.com"
_ph_api = threading.Semaphore(2)           # at most 2 concurrent Poly Haven API requests
PH_API_DELAY = 0.25                        # and a pause between them


def pack_tag(pack):
    """GitHub release tag of a pack (one release per pack)."""
    return "pack-" + "".join(c if c.isalnum() or c in "-_" else "_" for c in str(pack).lower())


def license_ok(lic, allowed):
    """True when a license string ('CC0', 'CC0 1.0', ...) is in the allowlist (compared without case and version)."""
    def norm(x):
        x = str(x or "").lower().strip()
        for junk in (" 1.0", "-1.0", " "):
            x = x.replace(junk, "")
        return x
    return norm(lic) in {norm(a) for a in (allowed or DEFAULT_LICENSES)}


def archive_name(source, asset_id, res):
    return "%s__%s__%s.zip" % (source, asset_id, res)


def key_of(source, asset_id):
    return "%s/%s" % (source, asset_id)


# ------------------------------------------------------------------ http

def _open(url, method="GET", timeout=60):
    req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


def retrying(fn, tries=3):
    last = None
    for i in range(tries):
        try:
            return fn()
        except Exception as ex:           # network hiccup: wait and retry; a 404 is final
            last = ex
            if getattr(ex, "code", None) in (400, 401, 403, 404, 410):
                break
            time.sleep(2 * (i + 1))
    raise last


def http_get(url, timeout=60):
    def go():
        with _open(url, timeout=timeout) as r:
            return r.read()
    return retrying(go)


def http_json(url):
    """GET a JSON document. Requests to the Poly Haven API are limited to 2 at a time with a pause after each."""
    if urllib.parse.urlparse(url).hostname == PH_API_HOST:
        with _ph_api:
            try:
                return json.loads(http_get(url).decode("utf-8"))
            finally:
                time.sleep(PH_API_DELAY)
    return json.loads(http_get(url).decode("utf-8"))


def http_size(url):
    """Content-Length of a URL from a HEAD request, or 0 when unknown."""
    try:
        def go():
            with _open(url, "HEAD", 30) as r:
                return int(r.headers.get("Content-Length") or 0)
        return retrying(go, 2)
    except Exception:
        return 0


def download(url, path, md5=None, size=None):
    """Download to path (resumable, through the shared throttle). Verifies md5 and size when given."""
    import mirror_net
    return mirror_net.download(url, path, bucket=BUCKET, md5=md5, size=size)


# ------------------------------------------------------------------ files

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json(path, data):
    path = Path(path)
    tmp = path.with_name(path.name + ".part")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, sort_keys=True, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def empty_index():
    return {"format": 1, "repo": REPO, "assets": {}}


def load_index(path=None):
    idx = load_json(path or INDEX_PATH)
    if idx is None:
        return empty_index()
    if idx.get("format") != 1 or not isinstance(idx.get("assets"), dict):
        raise SystemExit("%s is not a format 1 mirror index" % (path or INDEX_PATH))
    return idx


def iter_archives(idx):
    """(key, res, record, file info) for every archive of an index."""
    for key, rec in sorted(idx["assets"].items()):
        for res, f in sorted((rec.get("files") or {}).items(), key=lambda kv: int(kv[0].rstrip("k") or 0)):
            yield key, res, rec, f


def iter_files(idx, previous=True):
    """(key, res, record, file info, is_newest) for every archive of an index, older versions included."""
    for key, rec in sorted(idx["assets"].items()):
        for res, f in sorted((rec.get("files") or {}).items(), key=lambda kv: int(kv[0].rstrip("k") or 0)):
            yield key, res, rec, f, True
            if previous:
                for old in f.get("previous") or []:
                    yield key, res, rec, old, False


def file_url(idx, f):
    """Download URL of an archive: its own 'url', else its release 'tag' (+ index 'repo'), else the old
    index-wide base_url."""
    if f.get("url"):
        return f["url"]
    name = quote_name(f["name"])
    if f.get("tag") and idx.get("repo"):
        return "https://github.com/%s/releases/download/%s/%s" % (idx["repo"], quote_name(f["tag"]), name)
    if idx.get("base_url"):
        return idx["base_url"].rstrip("/") + "/" + name
    raise ValueError("no download location for %s" % f["name"])


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1000.0


def quote_name(name):
    return urllib.parse.quote(name)
