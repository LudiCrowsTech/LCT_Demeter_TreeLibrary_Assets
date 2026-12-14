# SPDX-License-Identifier: GPL-3.0-or-later
"""Transfers of the LCT Tree Library mirror tools (standard library only).

- TokenBucket: one shared throttle for all parallel workers.
- Ledbat: delay based rate controller (queuing delay above the base delay -> slow down).
- RttProbe / NetControl: measure the round trip time without admin rights (TCP connect to the default gateway,
  else to the transfer host on 443, else the ping command) and drive the token bucket from it.
- download(): streamed download that resumes a .part file with an HTTP Range request.
- GitHub: the few GitHub REST calls needed to publish release assets (token from `gh auth token`, never printed).
"""

import hashlib
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

USER_AGENT = "LCT-TreeLibrary-Mirror/1.0 (LudiCrows Tech)"
MIB = 1024 * 1024

RETRY_BASE = 2.0                         # seconds between download attempts (grows with each attempt)
stop_event = threading.Event()          # set on Ctrl+C: transfers stop at the next chunk


class Interrupted(Exception):
    pass


# ------------------------------------------------------------------ token bucket

class TokenBucket:
    """Byte throttle shared by every transfer thread. rate is bytes/s, None = unlimited. A consumer that takes more
    than is available goes into debt and sleeps it off, so any chunk size works; the burst is limited to 0.25 s."""

    def __init__(self, rate=None, clock=time.monotonic, sleep=time.sleep):
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self.rate = rate
        self._tokens = 0.0
        self._t = clock()
        self.total = 0                   # bytes that went through

    def set_rate(self, rate):
        with self._lock:
            self._refill()
            self.rate = rate if rate is None or rate > 0 else None

    def _refill(self):
        now = self._clock()
        if self.rate:
            self._tokens = min(self.rate * 0.25, self._tokens + (now - self._t) * self.rate)
        self._t = now

    def chunk_size(self):
        r = self.rate
        if r is None:
            return 256 * 1024
        return int(min(256 * 1024, max(4096, r / 10)))

    def consume(self, n):
        if stop_event.is_set():
            raise Interrupted()
        with self._lock:
            self.total += n
            if not self.rate:
                return
            self._refill()
            self._tokens -= n
            wait = -self._tokens / self.rate if self._tokens < 0 else 0.0
        while wait > 0:
            step = min(wait, 0.2)
            self._sleep(step)
            wait -= step
            if stop_event.is_set():
                raise Interrupted()


# ------------------------------------------------------------------ delay based controller

class Ledbat:
    """LEDBAT-like rate controller. Feed it RTT samples; `rate` is the allowed bytes/s (None = unlimited).
    Base delay = minimum RTT over a sliding window; queuing delay = (min of the last few samples) - base.
    Above the target: multiplicative decrease (at most every `cooldown` s); below: proportional increase."""

    def __init__(self, target=0.025, window=240.0, start_rate=4 * MIB, min_rate=64 * 1024, unlimited_at=1.5e9,
                 filt=3, cooldown=0.4):
        self.target, self.window, self.min_rate, self.unlimited_at = target, window, min_rate, unlimited_at
        self.filt, self.cooldown = filt, cooldown
        self._rate = float(start_rate)
        self._base = deque()                 # (t, rtt), rtt increasing: sliding window minimum
        self._recent = deque(maxlen=filt)
        self._last_dec = -1e9
        self.queue = 0.0
        self.base = None

    @property
    def rate(self):
        return None if self._rate >= self.unlimited_at else self._rate

    def update(self, now, rtt, throughput=None):
        while self._base and self._base[-1][1] >= rtt:
            self._base.pop()
        self._base.append((now, rtt))
        while self._base[0][0] < now - self.window:
            self._base.popleft()
        self.base = self._base[0][1]
        self._recent.append(rtt)
        self.queue = max(0.0, min(self._recent) - self.base) if len(self._recent) >= min(self.filt, 2) else 0.0
        if self.queue > self.target:
            if now - self._last_dec >= self.cooldown:
                off = min(1.0, (self.queue - self.target) / self.target)
                beta = max(0.5, 0.8 - 0.3 * off)
                cur = self._rate if throughput is None else min(self._rate, max(throughput * 1.1, self.min_rate))
                self._rate = max(self.min_rate, cur * beta)
                self._last_dec = now
        else:
            self._rate = min(self.unlimited_at * 2, self._rate * (1.0 + 0.05 * (1.0 - self.queue / self.target)))
        return self.rate


# ------------------------------------------------------------------ RTT measurement

def connect_rtt(host, port, timeout=0.5):
    """TCP connect time in seconds (a refused connection answers in about one round trip too), or None."""
    t = time.perf_counter()
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        s.close()
        return time.perf_counter() - t
    except ConnectionRefusedError:
        dt = time.perf_counter() - t
        return dt if dt < 0.25 else None
    except OSError:
        return None


def default_gateway():
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/net/route") as f:
                for line in f.read().splitlines()[1:]:
                    p = line.split()
                    if p[1] == "00000000":
                        h = p[2]
                        return ".".join(str(int(h[i:i + 2], 16)) for i in (6, 4, 2, 0))
        elif sys.platform.startswith("win"):
            out = subprocess.run(["route", "print", "-4", "0.0.0.0"], capture_output=True, text=True, timeout=10,
                                 creationflags=0x08000000).stdout
            for line in out.splitlines():
                p = line.split()
                if len(p) >= 3 and p[0] == "0.0.0.0" and p[1] == "0.0.0.0" and re.match(r"\d+\.\d+\.\d+\.\d+$", p[2]):
                    return p[2]
        else:
            out = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True, timeout=10).stdout
            m = re.search(r"gateway:\s*(\S+)", out)
            return m.group(1) if m else None
    except Exception:
        pass
    return None


_PING_RE = re.compile(r"[=<]\s*([\d.,]+)\s*ms", re.I)


def parse_ping(text):
    """Round trip time in seconds from the output of the ping command (any language), or None."""
    m = _PING_RE.search(text or "")
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ".")) / 1000.0
    except ValueError:
        return None


def ping_rtt(host):
    cmd = ["ping", "-n", "1", "-w", "1000", host] if sys.platform.startswith("win") else ["ping", "-c", "1", "-W", "1", host]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3,
                           creationflags=0x08000000 if sys.platform.startswith("win") else 0)
        return parse_ping(r.stdout)
    except Exception:
        return None


def detect_probe(host):
    """Pick the RTT method. Returns (sample function, description, interval in s) or (None, 'none', 1)."""
    gw = default_gateway()
    if gw:
        for port in (443, 80, 53, 22, 8080):
            if connect_rtt(gw, port, 0.3) is not None:
                return (lambda: connect_rtt(gw, port, 0.5)), "gateway %s:%d" % (gw, port), 0.1
    if connect_rtt(host, 443, 1.0) is not None:
        return (lambda: connect_rtt(host, 443, 1.0)), "%s:443" % host, 0.2
    if ping_rtt(host) is not None:
        return (lambda: ping_rtt(host)), "ping %s" % host, 1.0
    return None, "none", 1.0


class NetControl:
    """Owns the shared token bucket. mode 'adaptive' (default: delay based), 'full' (no adaptation); max_rate
    (bytes/s) is an optional fixed cap on top of either."""

    def __init__(self, mode="adaptive", max_rate=None, host="github.com", log=print, sample=None, describe=None,
                 interval=None, log_every=3.0):
        self.mode, self.max_rate, self.host, self.log, self.log_every = mode, max_rate, host, log, log_every
        self.bucket = TokenBucket(max_rate)
        self.ctl = Ledbat()
        self._sample, self._desc, self._interval = sample, describe, interval
        self._thread = None
        self._stop = threading.Event()

    def _apply(self):
        limits = [r for r in (self.ctl.rate if self.mode == "adaptive" else None, self.max_rate) if r]
        self.bucket.set_rate(min(limits) if limits else None)

    def start(self):
        if self.mode != "adaptive":
            self._apply()
            return
        if self._sample is None:
            self._sample, self._desc, self._interval = detect_probe(self.host)
        if self._sample is None:
            self.log("[net] no RTT measurement possible: transferring without adaptation")
            self.mode = "full"
            self._apply()
            return
        self.log("[net] adaptive rate, RTT via %s, target queue %d ms" % (self._desc, self.ctl.target * 1000))
        self._apply()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        hist = deque()
        last_log = time.monotonic()
        miss = 0
        while not self._stop.wait(self._interval or 0.1):
            now = time.monotonic()
            hist.append((now, self.bucket.total))
            while hist and hist[0][0] < now - 1.0:
                hist.popleft()
            thr = (hist[-1][1] - hist[0][1]) / max(1e-3, hist[-1][0] - hist[0][0]) if len(hist) > 1 else None
            rtt = self._sample()
            if rtt is None:
                miss += 1
                continue
            miss = 0
            self.ctl.update(now, rtt, thr if thr and thr > 0 else None)
            self._apply()
            if now - last_log >= self.log_every:
                last_log = now
                r = self.bucket.rate
                self.log("[net] limit %s | queue %d ms (base %.1f ms) | now %.1f MB/s | %.0f MB done" % (
                    ("%.1f MB/s" % (r / MIB)) if r else "none", self.ctl.queue * 1000, (self.ctl.base or 0) * 1000,
                    (thr or 0) / MIB, self.bucket.total / MIB))

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(2)


def set_low_priority():
    """Run below normal priority so the transfers never get in the way of the machine."""
    try:
        if sys.platform.startswith("win"):
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.GetCurrentProcess.restype = wintypes.HANDLE                # a 64-bit pseudo handle
            k.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k.SetPriorityClass(k.GetCurrentProcess(), 0x00004000)       # BELOW_NORMAL_PRIORITY_CLASS
        else:
            os.nice(10)
    except Exception:
        pass


# ------------------------------------------------------------------ downloads

def _sha256_md5(path, algo):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


class DownloadError(Exception):
    pass


def download(url, path, bucket=None, md5=None, sha256=None, size=None, tries=4, timeout=60, progress=None):
    """Download url to path. The data goes to path.part first; an interrupted download continues from there with
    an HTTP Range request (a server that ignores Range restarts it). Verifies size, md5 and sha256 when given.
    A finished file is never downloaded again by this function's callers (it is only replaced atomically)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    last = None
    for attempt in range(tries):
        try:
            have = part.stat().st_size if part.exists() else 0
            headers = {"User-Agent": USER_AGENT}
            if have:
                headers["Range"] = "bytes=%d-" % have
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                status = getattr(r, "status", None) or r.getcode()
                mode = "ab" if (have and status == 206) else "wb"
                got = 0
                with open(part, mode) as f:
                    while True:
                        chunk = r.read(bucket.chunk_size() if bucket else 256 * 1024)
                        if not chunk:
                            break
                        if bucket:
                            bucket.consume(len(chunk))
                        elif stop_event.is_set():
                            raise Interrupted()
                        f.write(chunk)
                        got += len(chunk)
                        if progress:
                            progress(len(chunk))
                cl = r.headers.get("Content-Length")
                if cl is not None and got != int(cl):
                    raise IOError("connection closed early (%d of %s bytes)" % (got, cl))
            n = part.stat().st_size
            if size and n != size:
                part.unlink()
                raise DownloadError("size mismatch (%d, expected %d)" % (n, size))
            if md5 and _sha256_md5(part, "md5") != md5.lower():
                part.unlink()
                raise DownloadError("md5 mismatch")
            if sha256 and _sha256_md5(part, "sha256") != sha256.lower():
                part.unlink()
                raise DownloadError("sha256 mismatch")
            os.replace(part, path)
            return n
        except Interrupted:
            raise
        except urllib.error.HTTPError as ex:
            last = ex
            if ex.code == 416:                  # the .part is not a prefix of the file (or is complete): start over
                if part.exists():
                    part.unlink()
            elif ex.code in (400, 401, 403, 404, 410):
                break
        except Exception as ex:                 # network hiccup: keep the .part and continue from it
            last = ex
        if stop_event.wait(min(10, RETRY_BASE * (attempt + 1))):
            raise Interrupted()
    raise last if last else DownloadError("download failed")


def sha256_stream(url, bucket=None, timeout=120, progress=None):
    """(size, sha256) of a remote file, streamed without keeping it."""
    h = hashlib.sha256()
    n = 0
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        while True:
            chunk = r.read(bucket.chunk_size() if bucket else 256 * 1024)
            if not chunk:
                break
            if bucket:
                bucket.consume(len(chunk))
            elif stop_event.is_set():
                raise Interrupted()
            h.update(chunk)
            n += len(chunk)
            if progress:
                progress(len(chunk))
        cl = r.headers.get("Content-Length")
        if cl is not None and n != int(cl):
            raise IOError("connection closed early (%d of %s bytes)" % (n, cl))
    return n, h.hexdigest()


# ------------------------------------------------------------------ parallel helper

def run_parallel(tasks, jobs, stop_on_error=False):
    """Run callables in a thread pool. Returns [(result, error)] in task order. Ctrl+C stops the transfers
    cleanly (KeyboardInterrupt is re-raised after the workers have stopped)."""
    results = [None] * len(tasks)
    failed = threading.Event()

    def wrap(i, fn):
        if stop_on_error and failed.is_set():
            return (None, Interrupted("skipped after an earlier error"))
        try:
            return (fn(), None)
        except Exception as ex:
            failed.set()
            return (None, ex)

    pool = ThreadPoolExecutor(max_workers=max(1, jobs))
    try:
        futs = [pool.submit(wrap, i, fn) for i, fn in enumerate(tasks)]
        for i, f in enumerate(futs):
            results[i] = f.result()
    except KeyboardInterrupt:
        stop_event.set()
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    pool.shutdown(wait=True)
    return results


# ------------------------------------------------------------------ GitHub

def gh_token():
    """The token of the logged in GitHub CLI. Never printed or logged."""
    try:
        r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        raise RuntimeError("the gh CLI was not found (install it and run `gh auth login`)")
    tok = r.stdout.strip()
    if r.returncode != 0 or not tok:
        raise RuntimeError("`gh auth token` gave no token (run `gh auth login`)")
    return tok


class GitHubError(Exception):
    pass


class GitHub:
    """Minimal GitHub REST client for release assets. api / uploads are base URLs (replaceable for tests)."""

    def __init__(self, repo, token, bucket=None, api="https://api.github.com", uploads="https://uploads.github.com"):
        self.repo, self._token, self.bucket = repo, token, bucket
        self.api, self.uploads = api.rstrip("/"), uploads.rstrip("/")

    def _headers(self, extra=None):
        h = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
             "Authorization": "Bearer " + self._token}
        h.update(extra or {})
        return h

    def _json(self, method, path, body=None, ok=(200, 201, 204), none_on=()):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.api + path, data=data, method=method,
                                     headers=self._headers({"Content-Type": "application/json"} if data else None))
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
                return json.loads(raw.decode()) if raw else {}
        except urllib.error.HTTPError as ex:
            if ex.code in none_on:
                return None
            raise GitHubError("GitHub %s %s failed: HTTP %d %s" % (method, path, ex.code, ex.read()[:200].decode("utf-8", "replace")))
        except urllib.error.URLError as ex:
            raise GitHubError("GitHub %s %s failed: %s" % (method, path, ex.reason))

    def get_release(self, tag):
        return self._json("GET", "/repos/%s/releases/tags/%s" % (self.repo, urllib.parse.quote(tag)), none_on=(404,))

    def ensure_release(self, tag, title, notes, create=True):
        rel = self.get_release(tag)
        if rel is None and create:
            rel = self._json("POST", "/repos/%s/releases" % self.repo,
                             {"tag_name": tag, "name": title, "body": notes, "draft": False, "prerelease": False,
                              "make_latest": "false"})
        return rel

    def list_assets(self, release):
        out = {}
        page = 1
        while True:
            items = self._json("GET", "/repos/%s/releases/%d/assets?per_page=100&page=%d" % (self.repo, release["id"], page))
            for a in items:
                out[a["name"]] = dict(id=a["id"], size=a.get("size", 0), state=a.get("state", "uploaded"))
            if len(items) < 100:
                return out
            page += 1

    def delete_asset(self, asset_id):
        self._json("DELETE", "/repos/%s/releases/assets/%d" % (self.repo, asset_id))

    def upload(self, release, path, name, progress=None):
        """POST a file as a release asset (streamed through the shared bucket). Never replaces an existing one."""
        path = Path(path)
        size = path.stat().st_size
        u = urllib.parse.urlparse(self.uploads)
        conn_cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
        conn = conn_cls(u.hostname, u.port, timeout=120)
        try:
            conn.putrequest("POST", "%s/repos/%s/releases/%d/assets?name=%s" % (
                u.path.rstrip("/"), self.repo, release["id"], urllib.parse.quote(name)))
            for k, v in self._headers({"Content-Type": "application/zip", "Content-Length": str(size)}).items():
                conn.putheader(k, v)
            conn.endheaders()
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(self.bucket.chunk_size() if self.bucket else 256 * 1024)
                    if not chunk:
                        break
                    if self.bucket:
                        self.bucket.consume(len(chunk))
                    elif stop_event.is_set():
                        raise Interrupted()
                    conn.send(chunk)
                    if progress:
                        progress(len(chunk))
            resp = conn.getresponse()
            body = resp.read()
            if resp.status != 201:
                raise GitHubError("upload of %s failed: HTTP %d %s" % (name, resp.status, body[:200].decode("utf-8", "replace")))
        finally:
            conn.close()


# ------------------------------------------------------------------ command line glue (shared by the tools)

def add_args(ap):
    ap.add_argument("--jobs", type=int, default=4, help="parallel transfers (default 4)")
    ap.add_argument("--full", action="store_true", help="no rate adaptation: transfer at maximum speed")
    ap.add_argument("--max-rate", type=float, default=None, metavar="MB/s", help="fixed cap on the transfer rate")


class session:
    """Context manager: low CPU priority, the shared token bucket (adaptive unless --full) and Ctrl+C handling."""

    def __init__(self, args, host="github.com", log=print):
        self.args, self.host, self.log = args, host, log

    def __enter__(self):
        import mirror_common as mc
        set_low_priority()
        stop_event.clear()
        cap = self.args.max_rate * MIB if getattr(self.args, "max_rate", None) else None
        self.ctl = NetControl("full" if getattr(self.args, "full", False) else "adaptive", cap, self.host, self.log)
        self.ctl.start()
        mc.BUCKET = self.ctl.bucket
        return self.ctl

    def __exit__(self, *exc):
        import mirror_common as mc
        self.ctl.stop()
        mc.BUCKET = None
        return False
