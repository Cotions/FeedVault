#!/usr/bin/env python3
"""Before/after numbers for the front server (native/): a backend checkout
started on a demo vault, then timed over HTTP. Run it once per checkout
(the old one from `git worktree add` or `git archive`) on the same vault:

    python scripts/make_demo.py --large 40000 /tmp/fv-bench/vault
    python scripts/bench_front.py --vault /tmp/fv-bench/vault --repo . --port 3395
    python scripts/bench_front.py --vault /tmp/fv-bench/vault --repo /tmp/fv-main --port 3395
    python scripts/bench_front.py --vault /tmp/fv-bench/vault --repo . --dhash

Measures, printing one JSON object:

- ``latency``: p50/p95 (ms) of the GETs the main pages make, 200 each, one
  after the other on a kept-alive connection, as a browser sends them;
- ``video``: MB/s of a 256 MiB video read whole, alone and while four
  threads ask the API without a pause (the pages loading, a poll);
- ``--dhash`` instead: the near-match lookup of a hashing pass, in this
  process (duplicates.videos_to_measure's grouping at SIMILAR_MAX, and the
  similar listing at the default threshold), the median of three.

The vault must be one make_demo.py made (its .feedvault-demo marker). The
port must be free and never 3380 or 3389. Nothing leaves this machine.
"""
import argparse
import http.client
import json
import os
import statistics
import subprocess
import sys
import threading
import time

RESERVED = {3380, 3389}
BIG = 256 * 1024 * 1024


def fail(msg):
    sys.exit(f"bench_front: {msg}")


def get(conn, path):
    conn.request("GET", path, headers={"X-FeedVault": "1", "Accept-Encoding": "gzip"})
    r = conn.getresponse()
    body = r.read()
    if r.status >= 400:
        fail(f"{path}: HTTP {r.status}")
    return body


def wait_ready(port, proc, timeout=1800):
    until = time.time() + timeout
    while time.time() < until:
        if proc.poll() is not None:
            fail("the backend exited")
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            scan = json.loads(get(conn, "/api/scan"))
            dup = json.loads(get(conn, "/api/duplicates/status"))
            conn.close()
            if not scan.get("running") and not dup.get("running"):
                return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    fail("not ready in time")


def big_video(vault):
    """A placeholder video of the vault made 256 MiB (once): its media id."""
    import sqlite3
    conn = sqlite3.connect(os.path.join(vault, "data", "feedvault.db"))
    row = conn.execute("SELECT id, path FROM media WHERE kind = 'video' AND missing = 0 ORDER BY id LIMIT 1").fetchone()
    conn.close()
    if row is None:
        fail("no video in the vault")
    if os.path.getsize(row[1]) != BIG:
        block = os.urandom(1 << 20)
        with open(row[1], "wb") as f:
            for _ in range(BIG >> 20):
                f.write(block)
    return row[0]


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def latency(port, paths, n=200):
    out = {}
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    for path in paths:
        for _ in range(5):
            get(conn, path)
        took = []
        for _ in range(n):
            t = time.perf_counter()
            get(conn, path)
            took.append((time.perf_counter() - t) * 1000)
        out[path] = {"p50": round(pct(took, 50), 2), "p95": round(pct(took, 95), 2)}
    conn.close()
    return out


def read_video(port, mid):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    t = time.perf_counter()
    conn.request("GET", f"/media/{mid}", headers={"Host": f"localhost:{port}"})
    r = conn.getresponse()
    got = 0
    while True:
        chunk = r.read(512 * 1024)
        if not chunk:
            break
        got += len(chunk)
    took = time.perf_counter() - t
    conn.close()
    if got != BIG:
        fail(f"video: {got} bytes")
    return BIG / took / 1e6


def video(port, mid, busy_paths):
    alone = statistics.median(read_video(port, mid) for _ in range(3))
    stop, done = threading.Event(), []

    def hammer(path):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        while not stop.is_set():
            get(conn, path)
            done.append(1)

    threads = [threading.Thread(target=hammer, args=(p,), daemon=True) for p in busy_paths]
    for th in threads:
        th.start()
    time.sleep(1)
    t = time.perf_counter()
    busy = statistics.median(read_video(port, mid) for _ in range(3))
    rate = len(done) / (time.perf_counter() - t + 1)
    stop.set()
    for th in threads:
        th.join()
    return {"alone_MBps": round(alone), "busy_MBps": round(busy), "api_requests_per_s_meanwhile": round(rate)}


def dhash(vault, repo):
    sys.path.insert(0, os.path.join(repo, "backend"))
    os.environ["FEEDVAULT_CONFIG"] = os.path.join(vault, "config.json")
    import config
    import db
    import duplicates
    db.init(config.db_path(config.load()))
    conn = db.connect()

    def timed(fn):
        runs = []
        for _ in range(3):
            duplicates._near.clear()
            t = time.perf_counter()
            fn()
            runs.append(time.perf_counter() - t)
        return round(statistics.median(runs), 3)

    pics = duplicates._pictures(conn)
    hashes = duplicates._hashes(conn)
    return {
        "pictures": len(pics),
        "near_links_at_SIMILAR_MAX_s": timed(lambda: duplicates._near_links(conn, hashes, duplicates.SIMILAR_MAX)),
        "videos_to_measure_s": timed(lambda: duplicates.videos_to_measure(conn)),
        "similar_groups_default_s": timed(lambda: duplicates.all_groups(conn, "similar")),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--port", type=int)
    ap.add_argument("--dhash", action="store_true")
    a = ap.parse_args()
    vault, repo = os.path.abspath(a.vault), os.path.abspath(a.repo)
    if not os.path.exists(os.path.join(vault, ".feedvault-demo")):
        fail(f"{vault} is not a demo vault (no .feedvault-demo)")
    if a.dhash:
        print(json.dumps(dhash(vault, repo), indent=2))
        return
    if a.port is None or a.port in RESERVED or not 1024 < a.port < 65536:
        fail("--port: a free port, never 3380 or 3389")
    mid = big_video(vault)
    env = {**os.environ, "FEEDVAULT_CONFIG": os.path.join(vault, "config.json"), "FEEDVAULT_PORT": str(a.port),
           "FEEDVAULT_NO_BROWSER": "1"}
    log = open(os.path.join(os.path.dirname(vault), f"backend-{a.port}.log"), "a")
    proc = subprocess.Popen([sys.executable, os.path.join(repo, "backend", "app.py")], env=env, stdout=log,
                            stderr=log, cwd=os.path.dirname(vault))
    try:
        wait_ready(a.port, proc)
        pages = ["/api/posts?limit=60&offset=0&sort=posted", "/api/posts/summary", "/api/stats", "/api/config",
                 "/api/people", "/api/tags", "/api/sources", "/api/notifications", "/"]
        busy = ["/api/posts?limit=60&offset=0&sort=posted", "/api/posts/summary", "/api/people",
                "/api/duplicates?kind=similar&offset=0&limit=50"]
        print(json.dumps({"latency": latency(a.port, pages), "video": video(a.port, mid, busy)}, indent=2))
    finally:
        proc.terminate()
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
