"""A rescan, a restore and a sync's re-index read only the posts that
changed (scanner._reusable): an unchanged post is kept as indexed from the
index and the folder's listing, its metadata file not read. What they
leave must be what reading every file leaves."""
import json
import os
import shutil

import pytest

from conftest import H
from fakes import (YT_DLP, base_name, fake_video, gallery_dl_case, owner, png, post_node, write_meta, write_post,
                   yt_dlp_case)

import config
import db
import parsers
import scanner
import trash

ALICE = owner("alice.example", 111, "Alice Example")
T0 = 1717243200


@pytest.fixture
def spy():
    """This file's own patches, undone mid-test (to check the index against
    a read of every file) without undoing the env fixture's and the tool
    guard's, as undoing the shared monkeypatch would: the real config and database
    then."""
    patches = pytest.MonkeyPatch()
    yield patches
    patches.undo()


def reads(spy):
    """The metadata files the parsers read from now on."""
    out = []
    for mod in (parsers.instaloader, parsers.gallery_dl, parsers.yt_dlp):
        real = mod._load
        spy.setattr(mod, "_load", lambda p, real=real: out.append(os.path.basename(p)) or real(p))
    return out


def library(env):
    """Instagram (instaloader), X and TikTok (gallery-dl), TikTok (yt-dlp)."""
    media = env["media"]
    for i in range(6):
        write_post(media / "alice", f"P{i}", T0 + i * 3600, ALICE, "carousel" if i % 2 else "image",
                   caption=f"post {i}", slides=[False, True] if i % 2 else None)
    gallery_dl_case("twitter/four_photos", media / "x")
    gallery_dl_case("twitter/video", media / "x")
    gallery_dl_case("tiktok/photos", media / "tt")
    yt_dlp_case("tiktok/video", media / "ytdlp")


def state():
    """What the index holds about the posts, their files and their authors."""
    conn = db.connect()
    q = {
        "posts": "SELECT id, kind, author_id, author_handle, text, hashtags, tool, side_files, meta_path, "
                 "meta_mtime, meta_size, missing FROM posts ORDER BY id",
        "media": "SELECT post_id, idx, kind, path, poster_path, missing FROM media ORDER BY path",
        "profiles": "SELECT * FROM profiles ORDER BY platform, author_id",
        "unmatched": "SELECT path, reason FROM unmatched ORDER BY path",
        "copies": "SELECT post_id, meta_path FROM copies ORDER BY meta_path",
        "account_files": "SELECT * FROM account_files ORDER BY path",
    }
    return {k: [tuple(r) for r in conn.execute(sql)] for k, sql in q.items()}


def read_all(env):
    """The index as a scan that reads every file leaves it: none is kept
    without its post_profiles row."""
    conn = db.connect()
    with conn:
        conn.execute("DELETE FROM post_profiles")
        conn.execute("DELETE FROM skipped_meta")
    scanner.scan(env["roots"])
    return state()


def test_a_rescan_of_an_unchanged_library_reads_no_metadata(env, spy):
    library(env)
    first = scanner.scan(env["roots"])
    assert first["added"] == 6 + 3 + 1 and not first["errors"]
    before = state()
    assert before["profiles"]                  # gallery-dl's authors: kept although their files are not read
    read = reads(spy)
    report = scanner.scan(env["roots"])
    assert read == []
    assert (report["added"], report["updated"], report["missing"]) == (0, 0, 0)
    assert state() == before


def test_a_database_from_before_reads_each_post_once_more(env, spy):
    library(env)
    scanner.scan(env["roots"])
    db.connect().execute("DELETE FROM post_profiles")    # as migration 41 leaves an existing index
    db.connect().commit()
    read = reads(spy)
    scanner.scan(env["roots"])
    assert len(read) >= 10
    read.clear()
    scanner.scan(env["roots"])
    assert read == []


def test_an_edited_metadata_file_is_read_again_and_only_it(env, spy):
    library(env)
    scanner.scan(env["roots"])
    base = str(env["media"] / "alice" / sorted(os.listdir(env["media"] / "alice"))[0].split(".")[0])
    write_meta(base, post_node("P0", T0, ALICE, "a new caption #edited", "GraphImage"))
    read = reads(spy)
    report = scanner.scan(env["roots"])
    assert read == [os.path.basename(base) + ".json"]
    assert report["updated"] == 1
    conn = db.connect()
    assert conn.execute("SELECT text FROM posts WHERE id = 'instagram:P0'").fetchone()[0] == "a new caption #edited"
    spy.undo()
    assert state() == read_all(env)


def test_a_post_whose_files_are_gone_is_marked_missing(env, spy):
    library(env)
    scanner.scan(env["roots"])
    folder = env["media"] / "alice"
    first = sorted(os.listdir(folder))[0].split(".")[0]
    for n in os.listdir(folder):
        if n.startswith(first):
            os.remove(folder / n)
    read = reads(spy)
    report = scanner.scan(env["roots"])
    assert read == [] and report["missing"] == 1
    conn = db.connect()
    assert conn.execute("SELECT missing FROM posts WHERE id = 'instagram:P0'").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM posts WHERE missing = 1").fetchone()[0] == 1


def test_a_media_file_gone_or_added_reads_its_post_again(env, spy):
    library(env)
    scanner.scan(env["roots"])
    folder = env["media"] / "alice"
    carousel = sorted(n for n in os.listdir(folder) if n.endswith("_2.mp4"))[0]
    os.remove(folder / carousel)               # one slide's video, by hand
    read = reads(spy)
    scanner.scan(env["roots"])
    assert read == [carousel.split("_2.")[0] + ".json"]
    shutil.copy(folder / sorted(os.listdir(folder))[0], folder / carousel.replace("_2.mp4", "_3.jpg"))
    read.clear()
    scanner.scan(env["roots"])                 # a slide that is new: no new metadata
    assert read == [carousel.split("_2.")[0] + ".json"]
    spy.undo()
    assert state() == read_all(env)


def test_a_new_post_and_a_new_item_of_a_post(env, spy):
    library(env)
    # The X post with three of its four photos, the fourth downloaded later.
    for n in os.listdir(env["media"] / "x"):
        if n.startswith("491623932184993703_4"):
            os.remove(env["media"] / "x" / n)
    scanner.scan(env["roots"])
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM media WHERE post_id = 'twitter:491623932184993703'").fetchone()[0] == 3
    gallery_dl_case("twitter/four_photos", env["media"] / "x")
    write_post(env["media"] / "alice", "P9", T0 + 99 * 3600, ALICE, "image")
    read = reads(spy)
    report = scanner.scan(env["roots"])
    assert report["added"] == 1
    assert conn.execute("SELECT COUNT(*) FROM media WHERE post_id = 'twitter:491623932184993703'").fetchone()[0] == 4
    # The new post alone in its folder; the X folder read whole (the new
    # item gives a post the index has); TikTok's not at all.
    assert [n for n in read if not n.startswith(("4916", "7229"))] == [base_name(T0 + 99 * 3600) + ".json"]
    spy.undo()
    assert state() == read_all(env)


def test_a_restore_reads_only_the_posts_it_puts_back(env, client, spy):
    folder = env["media"] / "alice"
    for i in range(20):
        write_post(folder, f"P{i:02d}", T0 + i * 3600, ALICE, "carousel", slides=[False, True])
    gallery_dl_case("tiktok/photos", env["media"] / "tt")
    scanner.scan(env["roots"])
    before = state()
    assert client.post("/api/delete", json={"posts": ["instagram:P07"]}, headers=H).get_json()["ok"]
    conn = db.connect()
    item = conn.execute("SELECT id FROM media WHERE post_id = 'tiktok:5228323407601338200' AND idx = 2"
                        ).fetchone()[0]
    assert client.post("/api/delete", json={"media": [item]}, headers=H).get_json()["media"] == [item]

    read, stats = reads(spy), []
    real = scanner._stat
    spy.setattr(scanner, "_stat", lambda p: stats.append(p) or real(p))
    r = client.post("/api/trash/restore", json={"posts": ["instagram:P07", "tiktok:5228323407601338200"]},
                    headers=H).get_json()
    assert r["ok"] and not r["errors"] and sorted(r["posts"]) == ["instagram:P07", "tiktok:5228323407601338200"]
    # P07's metadata, and the TikTok post's (its item's JSON stayed put:
    # the item's file coming back joins it to the post again); no other
    # post of P07's folder even looked at.
    p07 = base_name(T0 + 7 * 3600)
    assert [n for n in read if not n.startswith("5228")] == [p07 + ".json"]
    assert [p for p in stats if os.path.dirname(p) == str(folder)] == [str(folder / p07) + ".json"]
    spy.undo()
    after = state()
    assert after["posts"] == before["posts"] and after["media"] == before["media"]
    assert after == read_all(env)


def test_a_sync_reindex_reads_only_new_and_changed_posts(env, spy):
    folder = env["media"] / "alice"
    for i in range(10):
        write_post(folder, f"P{i}", T0 + i * 3600, ALICE, "image")
    yt_dlp_case("tiktok/video", env["media"] / "ytdlp")
    scanner.scan(env["roots"])
    write_post(folder, "P10", T0 + 10 * 3600, ALICE, "video")
    read = reads(spy)
    report = scanner.index_dirs(env["roots"], [str(folder), str(env["media"] / "ytdlp")], new=True)
    assert report["added"] == 1
    assert len(read) == 1 and read[0].endswith(".json")
    conn = db.connect()
    assert conn.execute("SELECT first_seen > 0 FROM posts WHERE id = 'instagram:P10'").fetchone()[0] == 1
    spy.undo()
    assert state() == read_all(env)


def test_the_newest_profile_of_an_account_is_kept_by_a_rescan(env, spy):
    # Two posts of one author in a folder: the newer one's view of them wins;
    # its file changed to say nothing about them, the older one's does.
    gallery_dl_case("twitter/four_photos", env["media"] / "x")
    gallery_dl_case("twitter/video", env["media"] / "x")
    scanner.scan(env["roots"])
    conn = db.connect()
    newest = conn.execute("SELECT source FROM profiles WHERE author_id = '118761114'").fetchone()[0]
    assert newest.endswith("7229170821903326388_1.mp4.json")
    with open(newest) as f:
        data = json.load(f)
    for key in ("author", "user"):
        if isinstance(data.get(key), dict):
            data[key].pop("description", None)
            data[key].pop("url", None)
    with open(newest, "w") as f:
        json.dump(data, f)
    reads(spy)
    scanner.scan(env["roots"])
    kept = conn.execute("SELECT source FROM profiles WHERE author_id = '118761114'").fetchone()
    spy.undo()
    assert state() == read_all(env)
    assert kept is not None and kept[0].endswith("491623932184993703_1.jpg.json")


def test_a_delete_leaves_the_manifest_cache_as_a_read_would(env, client, spy):
    for i in range(5):
        write_post(env["media"] / "alice", f"P{i}", T0 + i * 3600, ALICE, "image")
    scanner.scan(env["roots"])
    assert client.post("/api/delete", json={"posts": ["instagram:P0"]}, headers=H).get_json()["ok"]
    trash.items(env["roots"])                  # the manifest read and cached
    opened = []
    spy.setattr(trash, "open", lambda p, *a, **k: opened.append(p) or open(p, *a, **k), raising=False)
    r = client.post("/api/delete", json={"posts": ["instagram:P1", "instagram:P2"]}, headers=H).get_json()
    assert r["ok"] and len(r["posts"]) == 2
    listed = trash.items(env["roots"])
    assert opened == []                        # its own lines taken as written
    assert {e["post"] for e in listed["entries"]} == {"instagram:P0", "instagram:P1", "instagram:P2"}
    spy.undo()
    cached = trash._load(str(env["media"]))
    trash._cache.clear()
    fresh = trash._load(str(env["media"]))
    assert cached[0] == fresh[0]
    strip = lambda gs: sorted((g["key"], g["seq"], g["public"]["post"], g["paths"]) for g in gs)  # noqa: E731
    assert strip(cached[1]) == strip(fresh[1])
    # A manifest changed by someone else meanwhile is read again.
    with open(os.path.join(trash.trash_dir(str(env["media"])), trash.MANIFEST), "ab") as f:
        f.write(b"\n")
    r = client.post("/api/delete", json={"posts": ["instagram:P3"]}, headers=H).get_json()
    assert r["ok"]
    assert {e["post"] for e in trash.items(env["roots"])["entries"]} >= {"instagram:P3", "instagram:P0"}


# --- metadata files skipped on purpose (long videos) ------------------------

LONG = "YouTube video longer than 3 min: left to ChannelVault"


def video(folder, vid, seconds):
    """A YouTube video of ``seconds`` as yt-dlp writes it (info JSON, video,
    thumbnail). Returns the info JSON's name."""
    with open(os.path.join(YT_DLP, "youtube", "video", "@somechannel-20050424-AAAAAAAAAA1.info.json")) as f:
        data = json.load(f)
    data.update(id=vid, display_id=vid, duration=seconds, webpage_url=f"https://www.youtube.com/watch?v={vid}")
    os.makedirs(folder, exist_ok=True)
    base = os.path.join(folder, f"@somechannel-20050424-{vid}")
    with open(base + ".info.json", "w") as f:
        json.dump(data, f)
    if not os.path.exists(base + ".webm"):
        fake_video(base + ".webm")
        png(base + ".webp")
    return os.path.basename(base) + ".info.json"


def skipped_rows():
    return {r[0]: json.loads(r[1]) for r in db.connect().execute("SELECT name, names FROM skipped_meta")}


def test_a_long_video_skipped_is_not_read_again_while_unchanged(env, spy):
    library(env)
    yt = env["media"] / "yt"
    long1, long2 = video(yt, "LONGLONG001", 3000), video(yt, "LONGLONG002", 600)
    video(yt, "SHORTSHORT1", 60)
    first = scanner.scan(env["roots"])
    before = state()
    assert [r for r in before["unmatched"] if r[1] == LONG] == \
        [(str(yt / long1.replace(".info.json", ".webm")), LONG), (str(yt / long2.replace(".info.json", ".webm")), LONG)]
    assert sorted(skipped_rows()) == [long1, long2]
    read = reads(spy)
    report = scanner.scan(env["roots"])
    assert read == []
    assert report["unmatched"] == first["unmatched"] and not report["errors"]
    assert state() == before
    spy.undo()
    assert state() == read_all(env)


def test_a_skipped_file_edited_gone_or_joined_is_read_again(env, spy):
    yt = env["media"] / "yt"
    edited, gone, joined = (video(yt, f"LONGLONG00{i}", 3000) for i in range(3))
    scanner.scan(env["roots"])
    video(yt, "LONGLONG000", 60)               # now short: a post
    for n in os.listdir(yt):
        if n.startswith(gone.replace(".info.json", ".")):
            os.remove(yt / n)
    (yt / joined.replace(".info.json", ".en.vtt")).write_text("WEBVTT\n")
    read = reads(spy)
    report = scanner.scan(env["roots"])
    assert set(read) == {edited, joined}
    assert report["added"] == 1
    assert [r for r in state()["unmatched"] if r[1] == LONG] == \
        [(str(yt / joined.replace(".info.json", ".webm")), LONG)]
    assert skipped_rows() == {joined: sorted([joined, joined.replace(".info.json", ".en.vtt"),
                                              joined.replace(".info.json", ".webm"),
                                              joined.replace(".info.json", ".webp")])}
    read.clear()
    scanner.scan(env["roots"])
    assert read == []
    spy.undo()
    assert state() == read_all(env)


def test_a_new_limit_reads_skipped_files_again(env, spy):
    yt = env["media"] / "yt"
    name = video(yt, "LONGLONG001", 300)
    scanner.scan(env["roots"])
    assert skipped_rows()
    cfg = config.load()
    cfg["youtube_max_seconds"] = 600
    config.save(cfg)
    read = reads(spy)
    report = scanner.scan(env["roots"])
    assert name in read and report["added"] == 1
    assert state()["unmatched"] == [] and skipped_rows() == {}


def test_a_sync_reindex_does_not_read_skipped_files(env, spy):
    yt = env["media"] / "yt"
    long1, long2 = video(yt, "LONGLONG001", 3000), video(yt, "LONGLONG002", 3000)
    scanner.scan(env["roots"])
    short = video(yt, "SHORTSHORT1", 60)
    read = reads(spy)
    report = scanner.index_dirs(env["roots"], [str(yt)], new=True)
    assert set(read) == {short} and report["added"] == 1
    assert sorted(skipped_rows()) == [long1, long2]
    spy.undo()
    assert state() == read_all(env)
    # One gone: its row too (its Unmatched line waits for a full scan, as before).
    for n in os.listdir(yt):
        if n.startswith(long2.replace(".info.json", ".")):
            os.remove(yt / n)
    read = reads(spy)
    scanner.index_dirs(env["roots"], [str(yt)])
    assert read == [] and sorted(skipped_rows()) == [long1]
