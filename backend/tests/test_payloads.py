"""JSON answers on the way (app._slim_json): an ETag and a 304 for a GET
that has not changed, gzip for a large one, files left as they are; and
the counts the pages poll, cached until the next commit."""
import gzip
import json

from conftest import H
from fakes import owner, write_post

import db
import hashing
import scanner

ALICE = owner("alice.example", 111, "Alice")
GZ = {**H, "Accept-Encoding": "gzip"}


def indexed(env, n=1):
    for i in range(n):
        write_post(env["media"], f"P{i}", 1717243200 + i * 3600, ALICE, "image")
    scanner.scan(env["roots"])


def test_a_get_answers_304_while_unchanged(env, client):
    indexed(env)
    r = client.get("/api/stats", headers=H)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-cache"
    etag = r.headers["ETag"]
    again = client.get("/api/stats", headers={**H, "If-None-Match": etag})
    assert again.status_code == 304 and again.data == b""
    # Changed (a decision): the new body, with another tag.
    assert client.post("/api/review", headers=H, json={"posts": ["instagram:P0"], "decision": "keep"}).status_code == 200
    changed = client.get("/api/stats", headers={**H, "If-None-Match": etag})
    assert changed.status_code == 200 and changed.get_json()["kept"] == 1
    assert changed.headers["ETag"] != etag


def test_a_write_has_no_etag(env, client):
    indexed(env)
    r = client.post("/api/review", headers=H, json={"posts": ["instagram:P0"], "decision": "keep"})
    assert r.status_code == 200 and "ETag" not in r.headers


def test_large_json_is_gzipped_when_accepted(env, client):
    indexed(env, 8)
    plain = client.get("/api/posts?limit=60", headers=H)
    assert "Content-Encoding" not in plain.headers           # not asked for: as it was
    assert len(plain.data) >= 1024
    r = client.get("/api/posts?limit=60", headers=GZ)
    assert r.headers["Content-Encoding"] == "gzip" and "Accept-Encoding" in r.headers["Vary"]
    assert json.loads(gzip.decompress(r.data)) == plain.get_json()
    assert r.headers["ETag"] == plain.headers["ETag"]        # one ETag whatever the encoding
    small = client.get("/api/scan", headers=GZ)
    assert "Content-Encoding" not in small.headers and small.get_json() is not None


def test_files_are_never_gzipped(env, client):
    indexed(env)
    mid = client.get("/api/posts/instagram/P0", headers=H).get_json()["media"][0]["id"]
    r = client.get(f"/media/{mid}", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and "Content-Encoding" not in r.headers and r.data.startswith(b"\x89PNG")
    r = client.get(f"/media/{mid}", headers={"Accept-Encoding": "gzip", "Range": "bytes=0-3"})
    assert r.status_code == 206 and r.data == b"\x89PNG" and "Content-Encoding" not in r.headers


def test_polled_counts_follow_commits(env, client):
    """stats, tags, new posts and the hashing counts are cached (db._memo)
    but never stale: any commit drops them."""
    indexed(env, 2)
    assert client.get("/api/stats", headers=H).get_json()["kept"] == 0
    assert client.get("/api/tags", headers=H).get_json() == []
    client.post("/api/review", headers=H, json={"posts": ["instagram:P0"], "decision": "keep"})
    client.post("/api/tags/apply", headers=H, json={"posts": ["instagram:P1"], "add": ["sky"]})
    assert client.get("/api/stats", headers=H).get_json()["kept"] == 1
    assert [t["name"] for t in client.get("/api/tags", headers=H).get_json()] == ["sky"]
    counts = lambda: (lambda s: (s["hashed"], s["fingerprinted"]))(  # noqa: E731
        client.get("/api/duplicates/status", headers=H).get_json())
    assert counts() == (0, 0)
    hashing.run_pass(db.connect())                            # pictures fingerprinted
    assert counts()[1] == 2
