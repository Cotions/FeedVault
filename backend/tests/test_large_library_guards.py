"""Cheap guards for what keeps FeedVault usable on a large library on a slow
filesystem (a FUSE mount, where every stat is a round trip): a folder is
read with no stat per file beyond its posts' own, a delete or a restore
resolves each folder once, and the index keeps what those rely on."""
import os
import sqlite3

from conftest import H
from fakes import owner, write_post

import config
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
    for name in ("islink", "isfile"):
        real = getattr(os.path, name)
        monkeypatch.setattr(os.path, name, lambda p, real=real, name=name: looked.append((name, str(p))) or real(p))
    r = client.post("/api/trash/restore", json={"posts": ["instagram:P07"]}, headers=H).get_json()
    assert r["ok"] and r["posts"] == ["instagram:P07"] and r["errors"] == []
    # Before: an isfile and an islink for each of the folder's ~150 files.
    in_folder = [x for x in looked if os.path.dirname(x[1]) == str(folder)]
    assert len(in_folder) <= 3 * r["files"], in_folder
    monkeypatch.undo()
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
