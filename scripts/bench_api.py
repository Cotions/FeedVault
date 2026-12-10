#!/usr/bin/env python3
"""Server time of the GETs the Feed, Post, Person and Creators pages make,
on a demo vault: which are worth answering natively (native/, api_*.rs),
and how much that gained. Run it once per checkout on the same vault:

    python scripts/make_demo.py --large 40000 /tmp/fv-bench/vault
    python scripts/bench_api.py --vault /tmp/fv-bench/vault --repo . --port 3417

Prints one JSON object:

- ``warm``: p50/p95 (ms) of each GET asked again and again on a kept-alive
  connection (what the backend caches until the next write is cached);
- ``after_write``: the same, with a write between two asks (a review
  decision set and cleared): what read the decisions is computed again,
  what did not stays cached (db._memo's per-table counts, and the front's);
- ``busy``: requests per second and p50/p95 of the page loads, 8 threads
  at once (the pages loading in several tabs while the hashing worker or a
  scan holds Python's lock), with a write every 50 ms.

The vault must be one make_demo.py made (its .feedvault-demo marker). The
port must be free and never 3380 or 3389. Nothing leaves this machine.
"""
import argparse
import http.client
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time

RESERVED = {3380, 3389}


def fail(msg):
    sys.exit(f"bench_api: {msg}")


def ask(conn, method, path, body=None):
    headers = {"X-FeedVault": "1", "Accept-Encoding": "gzip", "Host": "localhost"}
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body)
    conn.request(method, path, body=body, headers=headers)
    r = conn.getresponse()
    data = r.read()
    if r.status >= 400 and not (r.status == 404 and "/api/posts/" in path):
        fail(f"{method} {path}: HTTP {r.status} {data[:200]!r}")
    return data


def wait_ready(port, proc, timeout=1800):
    until = time.time() + timeout
    while time.time() < until:
        if proc.poll() is not None:
            fail("the backend exited")
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            scan = json.loads(ask(conn, "GET", "/api/scan"))
            dup = json.loads(ask(conn, "GET", "/api/duplicates/status"))
            conn.close()
            if not scan.get("running") and not dup.get("running"):
                return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    fail("not ready in time")


def pct(xs, p):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))], 2)


def pages(vault):
    """The GETs of the four pages, from the vault's own ids: [(page, path)]."""
    c = sqlite3.connect(os.path.join(vault, "data", "feedvault.db"))
    person = c.execute("SELECT person_id FROM person_accounts GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1").fetchone()[0]
    platform, post_id = c.execute("SELECT platform, post_id FROM posts ORDER BY posted_at DESC LIMIT 1 OFFSET 7").fetchone()
    platform2, author = c.execute("SELECT platform, author_id FROM posts WHERE author_id IS NOT NULL "
                                  "GROUP BY 1, 2 ORDER BY COUNT(*) DESC LIMIT 1").fetchone()
    tag = c.execute("SELECT name FROM tags ORDER BY id LIMIT 1").fetchone()[0]
    c.close()
    return [
        ("feed", "/api/posts?limit=60&offset=0&sort=posted"),
        ("feed", "/api/posts?limit=60&offset=600&sort=posted"),
        ("feed", "/api/posts?limit=60&offset=0&sort=saved&order=asc&kind=video"),
        ("feed", f"/api/posts?limit=60&offset=0&tag={tag}"),
        ("feed", "/api/posts?limit=60&offset=0&new=1"),
        ("feed", f"/api/posts?limit=60&offset=0&platform={platform2}&author={author}"),
        ("feed", "/api/posts/summary"),
        ("feed", "/api/authors"),
        ("feed", "/api/people"),
        ("feed", "/api/tags"),
        ("feed", "/api/collections"),
        ("post", f"/api/posts/{platform}/{post_id}"),
        ("person", f"/api/people/{person}"),
        ("person", f"/api/posts?person={person}&limit=24"),
        ("person", f"/api/stats?person={person}"),
        ("creators", "/api/new"),
        ("creators", "/api/stats"),
    ]


def a_write(conn, post):
    ask(conn, "POST", "/api/review", {"posts": [post], "decision": "keep"})
    ask(conn, "POST", "/api/review", {"posts": [post], "decision": None})


def timed(conn, path):
    t = time.perf_counter()
    ask(conn, "GET", path)
    return (time.perf_counter() - t) * 1000


def warm(port, paths, n):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    out = {}
    for path in paths:
        for _ in range(3):
            ask(conn, "GET", path)
        took = [timed(conn, path) for _ in range(n)]
        out[path] = {"p50": pct(took, 50), "p95": pct(took, 95)}
    return out


def after_write(port, paths, n, post):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    out = {}
    for path in paths:
        took = []
        for _ in range(n):
            a_write(conn, post)
            took.append(timed(conn, path))
        out[path] = {"p50": pct(took, 50), "p95": pct(took, 95)}
    return out


def busy(port, paths, post, seconds=10, threads=8):
    stop, took, lock = threading.Event(), [], threading.Lock()

    def reader(k):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        i = k
        while not stop.is_set():
            ms = timed(conn, paths[i % len(paths)])
            i += 1
            with lock:
                took.append(ms)

    def writer():
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        while not stop.is_set():
            a_write(conn, post)
            time.sleep(0.05)

    ts = [threading.Thread(target=reader, args=(k,), daemon=True) for k in range(threads)]
    ts.append(threading.Thread(target=writer, daemon=True))
    for t in ts:
        t.start()
    time.sleep(seconds)
    stop.set()
    for t in ts:
        t.join()
    return {"requests_per_s": round(len(took) / seconds), "p50": pct(took, 50), "p95": pct(took, 95)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("-n", type=int, default=50)
    a = ap.parse_args()
    vault, repo = os.path.abspath(a.vault), os.path.abspath(a.repo)
    if not os.path.exists(os.path.join(vault, ".feedvault-demo")):
        fail(f"{vault} is not a demo vault (no .feedvault-demo)")
    if a.port in RESERVED or not 1024 < a.port < 65536:
        fail("--port: a free port, never 3380 or 3389")
    env = {**os.environ, "FEEDVAULT_CONFIG": os.path.join(vault, "config.json"), "FEEDVAULT_PORT": str(a.port),
           "FEEDVAULT_NO_BROWSER": "1"}
    log = open(os.path.join(os.path.dirname(vault), f"backend-{a.port}.log"), "a")
    proc = subprocess.Popen([sys.executable, os.path.join(repo, "backend", "app.py")], env=env, stdout=log,
                            stderr=log, cwd=os.path.dirname(vault))
    try:
        wait_ready(a.port, proc)
        listed = pages(vault)
        paths = [p for _, p in listed]
        c = sqlite3.connect(os.path.join(vault, "data", "feedvault.db"))
        post = c.execute("SELECT id FROM posts ORDER BY posted_at LIMIT 1").fetchone()[0]
        c.close()
        print(json.dumps({"warm": warm(a.port, paths, a.n),
                          "after_write": after_write(a.port, paths, max(10, a.n // 2), post),
                          "busy": busy(a.port, paths, post)}, indent=2))
    finally:
        proc.terminate()
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
