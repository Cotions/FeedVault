"""Cheap guards for what keeps FeedVault usable on a large library on a slow
filesystem (a FUSE mount, where every stat is a round trip): a folder is
read with no stat per file beyond its posts' own, a delete or a restore
resolves each folder once, the index keeps what those rely on, the
Duplicates page is read in a number of queries that does not grow with its
groups, and a tool is not looked up on PATH again on every request."""
import json
import os
import random
import shutil
import sqlite3

from conftest import H
from fakes import owner, write_post

import config
import db
import hashing
import jobs
import scanner
import trash

ALICE = owner("alice.example", 111, "Alice Example")


def test_realpath_resolving_each_folder_once_is_realpath(tmp_path):
    root = tmp_path / "root"
    (root / "a" / "b").mkdir(parents=True)
    (root / "a" / "b" / "file.jpg").write_bytes(b"x")
    os.symlink(root / "a", root / "link_dir")
    os.symlink(root / "a" / "b" / "file.jpg", root / "a" / "link_file.jpg")
    os.symlink(root / "nowhere", root / "a" / "dangling.jpg")
    os.symlink("..", root / "a" / "up")
    os.symlink(root / "a" / "loop", root / "a" / "loop")
    paths = [str(root / p) for p in (
        "a/b/file.jpg", "link_dir/b/file.jpg", "a/link_file.jpg", "link_dir/link_file.jpg", "a/dangling.jpg",
        "a/up/a/b/file.jpg", "a/up", "a/missing/x.jpg", "a/b/../b/file.jpg", "a/b/.", "a/b/..", "a/loop",
        "link_dir", "a/b/", ".")] + ["/", "relative/x.jpg", "x.jpg"]

    @trash._resolving
    def resolve_all():
        return [trash._realpath(p) for p in paths] + [trash._realpath(p) for p in paths]  # the second from the cache

    assert resolve_all() == [os.path.realpath(p) for p in paths] * 2
    assert getattr(trash._real, "cache", None) is None             # nothing kept past the call


def test_restoring_a_post_reads_its_folder_without_a_stat_per_file(env, client, monkeypatch):
    folder = env["media"] / "alice"
    for i in range(30):
        write_post(folder, f"P{i:02d}", 1717243200 + i * 3600, ALICE, "carousel", slides=[False, True])
    os.symlink(folder / os.listdir(folder)[0], folder / "a-link.jpg")
    scanner.scan(env["roots"])
    r = client.post("/api/delete", json={"posts": ["instagram:P07"]}, headers=H).get_json()
    assert r["ok"] and r["files"] > 1

    looked = []
    with monkeypatch.context() as mp:
        for name in ("islink", "isfile"):
            real = getattr(os.path, name)
            mp.setattr(os.path, name, lambda p, real=real, name=name: looked.append((name, str(p))) or real(p))
        r = client.post("/api/trash/restore", json={"posts": ["instagram:P07"]}, headers=H).get_json()
        assert r["ok"] and r["posts"] == ["instagram:P07"] and r["errors"] == []
        # Before: an isfile and an islink for each of the folder's ~150 files.
        in_folder = [x for x in looked if os.path.dirname(x[1]) == str(folder)]
        assert len(in_folder) <= 3 * r["files"], in_folder
    assert client.get("/api/posts/instagram/P07", headers=H).status_code == 200
    # The symlink, still read as one (it stays in the roots: a post's file, not unmatched).
    assert scanner.scan(env["roots"])["added"] == 0


def test_a_rescan_does_not_lstat_every_file(env, monkeypatch):
    folder = env["media"] / "alice"
    for i in range(20):
        write_post(folder, f"P{i:02d}", 1717243200 + i * 3600, ALICE, "image")
    scanner.scan(env["roots"])
    looked = []
    real = os.path.islink
    monkeypatch.setattr(os.path, "islink", lambda p: looked.append(str(p)) or real(p))
    assert scanner.scan(env["roots"])["added"] == 0
    assert not [p for p in looked if os.path.dirname(p) == str(folder)]


def test_meta_path_stays_unique(env):
    """scanner._index_post skips its DELETE of other rows at a post's
    metadata file when its own row is there: only right while no two posts
    can have the same meta_path."""
    conn = sqlite3.connect(config.db_path(config.load()))
    unique = [row for row in conn.execute("PRAGMA index_list(posts)") if row[2]]
    cols = {tuple(c[2] for c in conn.execute(f"PRAGMA index_info('{row[1]}')")) for row in unique}
    assert ("meta_path",) in cols


def _duplicate_groups(env, first, count):
    """``count`` groups of each kind, numbered from ``first``: a post and an
    extra copy of it (copies), a picture saved under two post ids (content),
    two pictures whose dHashes are one bit apart (similar)."""
    near, rng = [], random.Random(first)
    for n in range(first, first + count):
        base = write_post(env["media"] / f"c{n}", f"C{n}", 1717243200 + n, owner(f"c{n}", 1000 + n), "image")
        shutil.copytree(env["media"] / f"c{n}", env["media"] / f"c{n}-copy")
        a = write_post(env["media"] / f"o{n}", f"O{n}", 1717243200 + n, owner(f"o{n}", 2000 + n), "image")
        b = write_post(env["media"] / f"r{n}", f"R{n}", 1717246800 + n, owner(f"r{n}", 3000 + n), "image")
        shutil.copyfile(a + ".jpg", b + ".jpg")
        for k in "ab":
            p = write_post(env["media"] / f"s{n}{k}", f"S{n}{k}", 1717243200 + n, owner(f"s{n}{k}", 4000 + n), "image")
            with open(p + ".jpg", "ab") as f:                          # no two of these share a file
                f.write(f"{n}{k}".encode())
            near.append(p + ".jpg")
        with open(base + ".jpg", "ab") as f:
            f.write(f"c{n}".encode())
        with open(a + ".jpg", "ab") as f:
            f.write(f"o{n}".encode())
        shutil.copyfile(a + ".jpg", b + ".jpg")
    scanner.scan(env["roots"])
    conn = db.connect()
    hashing.run_pass(conn)
    for a, b in zip(near[::2], near[1::2]):
        value = 0
        while not 20 < value.bit_count() < 44:
            value = rng.getrandbits(64)
        for path, v in ((a, value), (b, value ^ 1)):
            conn.execute("UPDATE media_hash SET dhash = ? WHERE path = ?", (hashing.to_db(v), path))
    conn.commit()


def _statements(client, kind):
    """The SQL statements of a cold /api/duplicates of a kind, and its groups."""
    with db._cache_lock:
        db._cache.clear()
    conn, seen = db.connect(), []
    conn.set_trace_callback(seen.append)
    try:
        r = client.get(f"/api/duplicates?kind={kind}&limit=500", headers=H).get_json()
    finally:
        conn.set_trace_callback(None)
    return len(seen), r["total"]


def test_duplicates_are_read_in_queries_that_do_not_grow_with_the_groups(env, client):
    """Before, each member was read on its own: its post, its files, its
    summary (counts, cover, tags) and each file's hashes, about 2,000
    queries for a cold load on a large library."""
    _duplicate_groups(env, 0, 2)
    few = {kind: _statements(client, kind) for kind in ("copies", "content", "similar")}
    assert {kind: total for kind, (_, total) in few.items()} == {"copies": 2, "content": 2, "similar": 2}
    _duplicate_groups(env, 2, 10)
    many = {kind: _statements(client, kind) for kind in ("copies", "content", "similar")}
    assert {kind: total for kind, (_, total) in many.items()} == {"copies": 12, "content": 12, "similar": 12}
    for kind in many:
        assert many[kind][0] == few[kind][0] <= 25, (kind, few[kind], many[kind])


def test_a_tool_is_not_looked_up_again_on_every_request(env, client, monkeypatch, tool_guard):
    """GET /api/sources asked for ffmpeg once per yt-dlp source, as a list
    of covers does once per video (thumbs.have_ffmpeg): each lookup read
    config.json and looked in every folder of PATH."""
    monkeypatch.setattr(jobs, "TOOL_CACHE_SECONDS", 60)
    folders = [tool_guard.dir / f"path{n}" for n in range(5)]
    for d in folders:
        d.mkdir()
    exe = folders[-1] / "ffmpeg"
    exe.write_text("#!/bin/false\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, folders)))
    jobs.forget_tools()
    for n in range(3):
        assert client.post("/api/sources", json={"tool": "yt-dlp", "target": f"https://www.youtube.com/@chan{n}"},
                           headers=H).status_code == 200
    jobs.forget_tools()
    looked = []
    real = os.stat
    monkeypatch.setattr(os, "stat", lambda p, *a, **k: looked.append(str(p)) or real(p, *a, **k))
    assert client.get("/api/sources", headers=H).status_code == 200
    in_path = [p for p in looked if os.path.dirname(p) in map(str, folders)]
    assert in_path                                                    # the first request looks
    looked.clear()
    for _ in range(3):
        assert len(client.get("/api/sources", headers=H).get_json()["sources"]) == 3
    assert [p for p in looked if os.path.dirname(p) in map(str, folders)] == []
    assert jobs.tool_path("ffmpeg") == str(exe)

    # Settings changed (a config write), or PATH: looked up again.
    exe.unlink()
    assert jobs.tool_path("ffmpeg") == str(exe)                       # still the cached answer
    config.save(config.load())
    assert jobs.tool_path("ffmpeg") is None
    exe.write_text("#!/bin/false\n")
    exe.chmod(0o755)
    assert jobs.tool_path("ffmpeg") is None                           # cached: not there
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, reversed(folders))))
    assert jobs.tool_path("ffmpeg") == str(exe)
    exe.unlink()                                                      # removed by hand: seen once expired
    assert jobs.tool_path("ffmpeg") == str(exe)
    later = jobs.time.monotonic() + 61
    monkeypatch.setattr(jobs.time, "monotonic", lambda: later)
    assert jobs.tool_path("ffmpeg") is None

    # A path set in Settings: found from the cache, still checked on every lookup.
    exe.write_text("#!/bin/false\n")
    exe.chmod(0o755)
    cfg = config.load()
    cfg["tools"] = {"ffmpeg": str(exe)}
    config.save(cfg)
    assert jobs.tool_path("ffmpeg") == str(exe)
    exe.chmod(0o775)                                                  # someone else could swap it now
    assert jobs.tool_path("ffmpeg") is None and "refused" in jobs.tool_lookup("ffmpeg")[1]


def _count_fs(mp, calls):
    """Record each os.stat, lstat, scandir and listdir (os.path's go through them)."""
    for name in ("stat", "lstat", "scandir", "listdir"):
        real = getattr(os, name)
        mp.setattr(os, name, lambda *a, real=real, name=name, **k:
                   calls.append((name, str(a[0]) if a else ".")) or real(*a, **k))


def _trash_two_folders(env, client, alice=30, bob=3):
    for i in range(alice):
        write_post(env["media"] / "alice", f"A{i:02d}", 1717243200 + i * 3600, ALICE, "carousel",
                   slides=[False, True])
    for i in range(bob):
        write_post(env["media"] / "bob", f"B{i:02d}", 1717243200 + i * 3600, ALICE, "image")
    scanner.scan(env["roots"])
    posts = [f"instagram:A{i:02d}" for i in range(alice)] + [f"instagram:B{i:02d}" for i in range(bob)]
    assert client.post("/api/delete", json={"posts": posts}, headers=H).get_json()["ok"]
    return str(env["media"] / trash.TRASH_NAME)


def test_a_cold_trash_list_lists_each_folder_once(env, client, monkeypatch):
    """GET /api/trash/items measured the page shown with an lstat per
    trashed file (about 260 for a page of 60 posts): a listing of each
    folder now, the sizes from the manifest. "Check for missing files" too."""
    base = _trash_two_folders(env, client)
    lines = [json.loads(line) for line in open(os.path.join(base, trash.MANIFEST), encoding="utf-8")]
    assert len(lines) > 120
    on_disk = sum(os.lstat(line["to"]).st_size for line in lines)

    def cold(method, url):
        calls = []
        with monkeypatch.context() as mp:
            mp.setattr(trash, "_measured", {})             # as after a start: nothing measured yet
            _count_fs(mp, calls)
            r = client.open(url, method=method, headers=H).get_json()
        in_trash = [c for c in calls if c[1].startswith(base + os.sep) and c[1] != os.path.join(base, trash.MANIFEST)]
        return r, calls, in_trash

    r, calls, in_trash = cold("GET", "/api/trash/items?limit=60")
    assert r["total"] == 33 and r["trash"]["files"] == len(lines) and r["trash"]["bytes"] == on_disk
    assert not any(e["missing"] for e in r["entries"])
    assert sorted(in_trash) == [("scandir", os.path.join(base, "alice")), ("scandir", os.path.join(base, "bob"))]
    assert len(calls) <= 10, calls

    r, calls, in_trash = cold("POST", "/api/trash/check")
    assert r == {"ok": True, "entries": 33, "files": len(lines), "bytes": on_disk, "missing": 0}
    assert sorted(in_trash) == [("scandir", os.path.join(base, "alice")), ("scandir", os.path.join(base, "bob"))]

    # A file moved out by hand is still seen (an lstat, for the name the listing did not show).
    gone = next(line for line in lines if line["post"] == "instagram:A29" and line["role"] == "media")
    os.remove(gone["to"])
    r, calls, in_trash = cold("GET", "/api/trash/items?limit=60")
    e = next(e for e in r["entries"] if e["post"] == "instagram:A29")
    assert e["missing"] is True and [x["post"] for x in r["entries"] if x["missing"]] == ["instagram:A29"]
    assert e["files"] == sum(line["post"] == "instagram:A29" for line in lines) - 1
    assert e["bytes"] == sum(line["size"] for line in lines if line["post"] == "instagram:A29" and line is not gone)
    assert sorted(in_trash) == [("lstat", gone["to"]), ("scandir", os.path.join(base, "alice")),
                                ("scandir", os.path.join(base, "bob"))]


def test_a_lone_file_in_a_big_trash_folder_is_not_found_by_listing_it(env, client, monkeypatch):
    """Listing a folder reads it whole at worst (a FUSE readdir a page at a
    time): two files among thousands are cheaper lstat'ed."""
    base = _trash_two_folders(env, client, alice=4, bob=0)
    monkeypatch.setattr(trash, "NAMES_PER_READ", 1)
    calls = []
    with monkeypatch.context() as mp:
        mp.setattr(trash, "_measured", {})
        _count_fs(mp, calls)
        r = client.get("/api/trash/items?limit=1", headers=H).get_json()
    assert r["entries"][0]["files"] > 1 and not r["entries"][0]["missing"]
    in_trash = [c for c in calls if c[1].startswith(base + os.sep) and not c[1].endswith(trash.MANIFEST)]
    assert {name for name, _ in in_trash} == {"lstat"} and len(in_trash) == r["entries"][0]["files"]


def test_a_trash_thumbnail_does_not_resolve_the_whole_path(env, client, monkeypatch):
    """Each thumbnail of the Trash page resolved its trash folder and its
    file (os.path.realpath: an lstat per component of both, the root's
    own included): only the components below the trash folder now."""
    base = _trash_two_folders(env, client, alice=5, bob=0)
    urls = [e["thumb_url"] for e in client.get("/api/trash/items", headers=H).get_json()["entries"]]
    assert len(urls) == 5 and all(urls)
    for url in urls:
        assert client.get(url, headers=H).status_code == 200           # made once
    calls = []
    with monkeypatch.context() as mp:
        _count_fs(mp, calls)
        for url in urls:
            assert client.get(url, headers=H).status_code == 200
    lstats = [p for name, p in calls if name == "lstat"]
    assert all(p.startswith(base + os.sep) for p in lstats), lstats
    assert len(lstats) == 2 * len(urls)                                 # alice/, then the file


def test_inside_trash_is_realpath_inside_the_trash(tmp_path):
    real_root = tmp_path / "disk" / "media"
    base = real_root / trash.TRASH_NAME
    (base / "a" / "b").mkdir(parents=True)
    (base / "a" / "b" / "f.jpg").write_bytes(b"x")
    (base / trash.MANIFEST).write_text("")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f.jpg").write_bytes(b"x")
    os.symlink(real_root, tmp_path / "linked-root")
    os.symlink(outside, base / "out")                                   # a folder out of the trash
    os.symlink(outside / "f.jpg", base / "a" / "out.jpg")
    os.symlink(base / "a" / "b", base / "in")                           # one that stays inside
    os.symlink(base / "a" / "b" / "f.jpg", base / "a" / "in.jpg")
    os.symlink(base / trash.MANIFEST, base / "a" / "manifest.jpg")
    os.symlink(tmp_path / "nowhere", base / "a" / "dangling.jpg")
    os.symlink("..", base / "a" / "up")
    rels = ["a/b/f.jpg", "a/missing/x.jpg", "a/b", "out/f.jpg", "a/out.jpg", "in/f.jpg", "a/in.jpg",
            "a/manifest.jpg", trash.MANIFEST, "a/dangling.jpg", "a/up/f.jpg", "a/up/../../f.jpg", "a/../a/b/f.jpg",
            "a/./b/f.jpg", "a//b/f.jpg", "a/b/", "../media/x.jpg", "../../outside/f.jpg", "in/../f.jpg"]

    def rule(path, root):
        b, real = os.path.realpath(os.path.join(root, trash.TRASH_NAME)), os.path.realpath(path)
        return real.startswith(b + os.sep) and real != os.path.join(b, trash.MANIFEST)

    for root in (str(real_root), str(tmp_path / "linked-root")):
        tb = os.path.join(root, trash.TRASH_NAME)
        paths = [f"{tb}/{r}" for r in rels] + [str(outside / "f.jpg"), tb, tb + "/", str(base / "a/b/f.jpg")]
        got = {p: trash._inside_trash(p, root) for p in paths}
        assert got == {p: rule(p, root) for p in paths}
        assert got[f"{tb}/a/b/f.jpg"] and got[f"{tb}/in/f.jpg"] and not got[f"{tb}/out/f.jpg"]
