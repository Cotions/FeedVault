"""Browser-captured single-post saves (POST /api/save/capture, save_capture.py)."""
import io
import json
import os
import sqlite3

import pytest

from conftest import H
import db
import save
import save_capture


# Minimal valid headers for magic-byte sniffing.
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
MP4_BYTES = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"


def _post_capture(client, meta, files, headers=None):
    data = {"meta": json.dumps(meta) if isinstance(meta, dict) else meta}
    for key, val in files:
        data.setdefault(key, [])
        if isinstance(data[key], list):
            data[key].append(val)
    return client.post(
        "/api/save/capture",
        data=data,
        content_type="multipart/form-data",
        headers=headers or {**H, "Origin": "https://www.instagram.com"},
    )


def test_instagram_single_image_capture_places_indexes_and_remembers(env, client):
    r = _post_capture(
        client,
        {
            "platform": "instagram",
            "id": "CapImg12345",
            "author": "alice",
            "author_id": "42",
            "posted_at": 1717243200,
            "caption": "hello from browser",
        },
        [("file", (io.BytesIO(JPEG_BYTES), "anything.bin"))],
    )
    assert r.status_code == 200
    body = r.get_json()
    assert body["ok"] is True
    assert body["have"] is True
    assert body["captured"] is True
    assert body["post"]["id"] == "instagram:CapImg12345"

    conn = db.connect()
    assert "instagram:CapImg12345" in save.saved_posts(conn)
    saved_dir = os.path.join(env["media"], "_saved")
    assert any(n.endswith(".jpg") for n in os.listdir(saved_dir))

    # Second capture of the same shortcode is a no-op returning have=True, captured=False.
    r2 = _post_capture(
        client,
        {"platform": "instagram", "id": "CapImg12345"},
        [("file", (io.BytesIO(JPEG_BYTES), "dup.jpg"))],
    )
    assert r2.status_code == 200
    assert r2.get_json()["have"] is True
    assert r2.get_json()["captured"] is False


def test_instagram_video_with_poster_and_existing_owner_folder(env, client):
    owner_dir = os.path.join(env["media"], "instagram", "bob")
    os.makedirs(owner_dir, exist_ok=True)

    r = _post_capture(
        client,
        {
            "platform": "instagram",
            "id": "CapVid98765",
            "author": "bob",
            "author_id": "99",
            "posted_at": 1717329600,
            "caption": "reel caption",
        },
        [
            ("file", (io.BytesIO(MP4_BYTES), "reel")),
            ("poster_1", (io.BytesIO(JPEG_BYTES), "thumb")),
        ],
    )
    assert r.status_code == 200
    body = r.get_json()
    assert body["ok"] is True
    assert body["post"]["id"] == "instagram:CapVid98765"

    files = os.listdir(owner_dir)
    assert any(n.endswith(".mp4") for n in files)
    assert any(n.endswith(".jpg") for n in files)


def test_instagram_carousel_capture(env, client):
    r = _post_capture(
        client,
        {"platform": "instagram", "id": "CapCar54321", "author": "carol", "posted_at": 1717416000},
        [
            ("file", (io.BytesIO(JPEG_BYTES), "slide1")),
            ("file", (io.BytesIO(PNG_BYTES), "slide2")),
            ("file", (io.BytesIO(MP4_BYTES), "slide3")),
        ],
    )
    assert r.status_code == 200
    post_id = r.get_json()["post"]["id"]
    assert post_id == "instagram:CapCar54321"
    detail = client.get("/api/posts/instagram/CapCar54321", headers=H).get_json()
    assert len(detail["media"]) == 3


def test_redgifs_video_capture(env, client):
    r = _post_capture(
        client,
        {
            "platform": "redgifs",
            "id": "SunnyBreezyFox",
            "author": "creator1",
            "posted_at": 1717502400,
            "caption": "nice clip",
            "tags": ["nature", "loop"],
            "likes": 12,
            "views": 340,
        },
        [("file", (io.BytesIO(MP4_BYTES), "video.mp4"))],
        headers={**H, "Origin": "https://www.redgifs.com"},
    )
    assert r.status_code == 200
    body = r.get_json()
    assert body["ok"] is True
    assert body["have"] is True
    assert body["captured"] is True
    assert body["post"]["id"] == "redgifs:sunnybreezyfox"

    detail = client.get("/api/posts/redgifs/sunnybreezyfox", headers=H).get_json()
    assert detail["author"]["handle"] == "creator1"
    assert detail["text"] == "nice clip"
    assert len(detail["media"]) == 1


def _media_rows(pid):
    return [dict(r) for r in db.connect().execute(
        "SELECT idx, kind, path, poster_path FROM media WHERE post_id = ? ORDER BY idx", (pid,))]


def _media_files(pid):
    return [os.path.basename(m["path"]) for m in _media_rows(pid)]


def _archive_entries(env):
    path = os.path.join(env["tmp"], "data", "gallery-dl", "archive.sqlite3")
    if not os.path.exists(path):
        return set()
    conn = sqlite3.connect(path)
    try:
        return {row[0] for row in conn.execute("SELECT entry FROM archive")}
    finally:
        conn.close()


def _staging_left(env):
    saving = os.path.join(env["tmp"], "data", "gallery-dl", "saving")
    return [n for n in os.listdir(saving) if n.startswith("cap-")] if os.path.isdir(saving) else []


def test_reddit_gallery_capture(env, client):
    r = _post_capture(
        client,
        {
            "platform": "reddit",
            "id": "1ABC2DE",
            "author": "redditor_99",
            "posted_at": 1717588800,
            "caption": "Cool gallery",
            "media_names": ["firstimg01", "secondimg2"],
        },
        [
            ("file", (io.BytesIO(JPEG_BYTES), "img1")),
            ("file", (io.BytesIO(PNG_BYTES), "img2")),
        ],
        headers={**H, "Origin": "https://www.reddit.com"},
    )
    assert r.status_code == 200
    body = r.get_json()
    assert body["ok"] is True and body["captured"] is True
    assert body["post"]["id"] == "reddit:1abc2de"

    detail = client.get("/api/posts/reddit/1abc2de", headers=H).get_json()
    assert detail["author"]["handle"] == "redditor_99"
    assert detail["text"] == "Cool gallery"
    assert detail["posted_at"] == 1717588800
    assert detail["url"] == "https://www.reddit.com/comments/1abc2de"
    # Both files, in the order they were sent.
    assert _media_files("reddit:1abc2de") == ["1abc2de_1.jpg", "1abc2de_2.png"]
    assert [m["kind"] for m in detail["media"]] == ["image", "image"]
    # A new account's folder, as a gallery-dl save of it would use.
    assert os.path.dirname(_media_rows("reddit:1abc2de")[0]["path"]) == os.path.join(env["media"], "reddit", "redditor_99")
    # gallery-dl's archive entries ("{filename}"): a sync of the account skips it.
    assert {"redditfirstimg01", "redditsecondimg2"} <= _archive_entries(env)
    assert _staging_left(env) == []

    # Already saved: answered without writing anything.
    r2 = _post_capture(
        client, {"platform": "reddit", "id": "1abc2de"},
        [("file", (io.BytesIO(JPEG_BYTES), "x"))], headers={**H, "Origin": "https://www.reddit.com"},
    )
    assert r2.status_code == 200 and r2.get_json()["captured"] is False


def test_twitter_video_capture_with_poster(env, client):
    r = _post_capture(
        client,
        {
            "platform": "twitter",
            "id": "1790000000000000123",
            "author": "@x_user",
            "author_id": "998877",
            "posted_at": 1717675200,
            "caption": "tweet text #Loop",
            "tags": ["Loop"],
            "likes": 42,
            "views": 1000,
        },
        [
            ("file", (io.BytesIO(MP4_BYTES), "clip.mp4")),
            ("poster_1", (io.BytesIO(JPEG_BYTES), "thumb")),
        ],
        headers={**H, "Origin": "https://x.com"},
    )
    assert r.status_code == 200
    assert r.get_json()["post"]["id"] == "twitter:1790000000000000123"
    tw = client.get("/api/posts/twitter/1790000000000000123", headers=H).get_json()
    assert tw["author"]["handle"] == "x_user"
    assert tw["author"]["id"] == "998877"
    assert tw["text"] == "tweet text #Loop"
    assert tw["posted_at"] == 1717675200
    assert tw["stats"]["likes"] == 42 and tw["stats"]["views"] == 1000
    assert tw["url"] == "https://x.com/x_user/status/1790000000000000123"
    assert len(tw["media"]) == 1
    video = _media_rows("twitter:1790000000000000123")[0]
    assert video["kind"] == "video"
    assert os.path.basename(video["poster_path"]) == "1790000000000000123_poster.jpg"
    # The tweet's archive entry ("{tweet_id}_{retweet_id}_{num}").
    assert "twitter1790000000000000123_0_1" in _archive_entries(env)


def test_bluesky_capture_reads_handle_and_did(env, client):
    r = _post_capture(
        client,
        {
            "platform": "bluesky",
            "id": "3kxyz234567ab",
            "author": "Alice.bsky.social",
            "author_id": "did:plc:abcdefghijklmnopqrstuvwx",
            "posted_at": 1717761600,
            "caption": "hello sky",
            "media_names": ["bafkreiaaaa", "bafkreibbbb"],
        },
        [
            ("file", (io.BytesIO(JPEG_BYTES), "p1")),
            ("file", (io.BytesIO(PNG_BYTES), "p2")),
        ],
        headers={**H, "Origin": "https://bsky.app"},
    )
    assert r.status_code == 200
    assert r.get_json()["post"]["id"] == "bluesky:3kxyz234567ab"
    bs = client.get("/api/posts/bluesky/3kxyz234567ab", headers=H).get_json()
    assert bs["author"]["handle"] == "alice.bsky.social"
    assert bs["author"]["id"] == "did:plc:abcdefghijklmnopqrstuvwx"
    assert bs["text"] == "hello sky"
    assert bs["posted_at"] == 1717761600
    assert bs["url"] == "https://bsky.app/profile/alice.bsky.social/post/3kxyz234567ab"
    assert _media_files("bluesky:3kxyz234567ab") == ["3kxyz234567ab_1.jpg", "3kxyz234567ab_2.png"]
    assert {"blueskybafkreiaaaa", "blueskybafkreibbbb"} <= _archive_entries(env)


@pytest.mark.parametrize("platform,author,author_id", [
    ("reddit", "..", None),
    ("reddit", "../../etc", None),
    ("twitter", "a/b", "12ab"),
    ("twitter", "x" * 21, "-1"),
    ("bluesky", "did:plc:abcdefghijklmnopqrstuvwx", "did:evil:x"),
    ("bluesky", "../..", "did:plc:short"),
    ("bluesky", "a" * 254, None),
    ("redgifs", "..", None),
])
def test_capture_drops_unsafe_authors(env, client, platform, author, author_id):
    meta = save_capture.parse_meta({
        "platform": platform, "id": VALID_IDS[platform], "author": author, "author_id": author_id,
        "media_names": ["../evil", ".hidden", "ok_name"],
    })
    assert meta["author"] is None
    assert meta["author_id"] is None
    assert meta["media_names"] == [None, None, "ok_name"]


VALID_IDS = {"reddit": "1abc2de", "twitter": "1790000000000000123", "bluesky": "3kxyz234567ab",
             "redgifs": "sunnybreezyfox"}


@pytest.mark.parametrize("platform", ["reddit", "twitter", "bluesky"])
@pytest.mark.parametrize("bad_id", ["../x", "1abc/2de", "", "a" * 300, "1abc2de\n"])
def test_capture_rejects_unsafe_ids(env, client, platform, bad_id):
    r = _post_capture(client, {"platform": platform, "id": bad_id}, [("file", (io.BytesIO(JPEG_BYTES), "x"))])
    assert r.status_code == 400
    assert "invalid" in r.get_json()["error"]


@pytest.mark.parametrize("platform", ["reddit", "twitter", "bluesky", "redgifs"])
def test_failed_capture_leaves_nothing(env, client, platform):
    # The second file is not media: nothing is placed, indexed or left staged.
    files = [
        ("file", (io.BytesIO(MP4_BYTES if platform == "redgifs" else JPEG_BYTES), "a")),
        ("file", (io.BytesIO(b"<html><script>alert(1)</script></html>" + b" " * 64), "b.jpg")),
    ]
    if platform == "redgifs":
        files = [("file", (io.BytesIO(b"#!/bin/sh\necho hi" + b" " * 64), "v.mp4"))]
    r = _post_capture(client, {"platform": platform, "id": VALID_IDS[platform], "author": "someone"}, files)
    assert r.status_code == 400
    assert "unsupported media" in r.get_json()["error"]
    assert _staging_left(env) == []
    assert not any(files for _, _, files in os.walk(env["media"]))
    pid = f"{platform}:{save_capture.PLATFORMS[platform]['normalize_id'](VALID_IDS[platform])}"
    assert save.have_id(db.connect(), pid) is None


def test_oversized_upload_is_refused_and_cleaned(env, client, monkeypatch):
    monkeypatch.setattr(save_capture, "MAX_FILE_BYTES", 100)
    monkeypatch.setattr(save_capture, "CHUNK_SIZE", 32)
    big = JPEG_BYTES + b"\0" * 500
    r = _post_capture(client, {"platform": "bluesky", "id": "3kxyz234567ab"}, [("file", (io.BytesIO(big), "big"))])
    assert r.status_code == 400
    assert "size limit" in r.get_json()["error"]
    assert _staging_left(env) == []
    assert not any(files for _, _, files in os.walk(env["media"]))


def test_too_many_files_refused(env, client):
    files = [("file", (io.BytesIO(JPEG_BYTES), f"f{i}")) for i in range(save_capture.MAX_FILES + 1)]
    r = _post_capture(client, {"platform": "reddit", "id": "1abc2de"}, files)
    assert r.status_code == 400
    assert "at most" in r.get_json()["error"]


def test_video_poster_never_replaces_its_video(env, client):
    # A "poster" that is itself a video is dropped, not written over the video.
    for platform, pid in (("instagram", "CapVidPoster1"), ("twitter", "1790000000000000999")):
        r = _post_capture(
            client,
            {"platform": platform, "id": pid, "author": "vidowner"},
            [
                ("file", (io.BytesIO(MP4_BYTES), "v")),
                ("poster_1", (io.BytesIO(b"\x1a\x45\xdf\xa3" + b"\0" * 32), "p")),
            ],
        )
        assert r.status_code == 200, r.get_json()
        detail = client.get(f"/api/posts/{platform}/{pid}", headers=H).get_json()
        assert len(detail["media"]) == 1
        video = _media_rows(f"{platform}:{pid}")[0]
        assert video["kind"] == "video" and not video.get("poster_path")
        with open(video["path"], "rb") as f:
            assert f.read() == MP4_BYTES


def test_capture_rejects_bad_inputs_and_spoofed_files(env, client):
    # Unsupported platform
    r = _post_capture(
        client,
        {"platform": "tiktok", "id": "1234567890"},
        [("file", (io.BytesIO(MP4_BYTES), "v.mp4"))],
    )
    assert r.status_code == 400
    assert r.get_json()["ok"] is False

    # Invalid shortcode
    r = _post_capture(
        client,
        {"platform": "instagram", "id": "../etc/passwd"},
        [("file", (io.BytesIO(JPEG_BYTES), "x.jpg"))],
    )
    assert r.status_code == 400

    # Spoofed non-media bytes named .jpg
    r = _post_capture(
        client,
        {"platform": "instagram", "id": "Spoof12345"},
        [("file", (io.BytesIO(b"<html><script>alert(1)</script></html>"), "fake.jpg"))],
    )
    assert r.status_code == 400
    assert "unsupported media" in r.get_json()["error"]

    # Missing files
    r = _post_capture(client, {"platform": "instagram", "id": "NoFile12345"}, [])
    assert r.status_code == 400


def test_capture_poster_that_is_a_video_never_replaces_the_video(env, client):
    """A poster_<n> is written only when it is an image: one sniffed as a
    video used to be written over its video's own file and then removed,
    leaving the post without its video."""
    owner_dir = os.path.join(env["media"], "instagram", "dave")
    os.makedirs(owner_dir, exist_ok=True)
    video = MP4_BYTES + b"the real video"
    r = _post_capture(
        client,
        {"platform": "instagram", "id": "CapPst24680", "author": "dave", "posted_at": 1717329600},
        [
            ("file", (io.BytesIO(video), "reel")),
            ("poster_1", (io.BytesIO(MP4_BYTES + b"not a poster"), "thumb")),
            ("poster_99", (io.BytesIO(JPEG_BYTES), "stray")),
        ],
    )
    assert r.status_code == 200, r.get_json()
    mp4s = [n for n in os.listdir(owner_dir) if n.endswith(".mp4")]
    assert len(mp4s) == 1
    with open(os.path.join(owner_dir, mp4s[0]), "rb") as f:
        assert f.read() == video
    assert not [n for n in os.listdir(owner_dir) if n.endswith(".jpg")]


def test_capture_body_and_parts_are_capped_before_anything_is_spooled(env, client, monkeypatch):
    """Werkzeug spools every part of a multipart body to a temp file before
    the route runs: the request's size and its number of parts are capped
    (413, JSON), and nothing is saved."""
    import save_capture
    monkeypatch.setattr(save_capture, "MAX_BODY_BYTES", 4096)
    r = _post_capture(
        client,
        {"platform": "instagram", "id": "CapBig13579"},
        [("file", (io.BytesIO(JPEG_BYTES + b"\0" * 10_000), "big.jpg"))],
    )
    assert r.status_code == 413
    assert r.get_json() == {"ok": False, "error": "the request body is too large"}
    assert "instagram:CapBig13579" not in save.saved_posts(db.connect())

    monkeypatch.setattr(save_capture, "MAX_BODY_BYTES", 10 * 1024 * 1024)
    monkeypatch.setattr(save_capture, "MAX_PARTS", 4)
    r = _post_capture(
        client,
        {"platform": "instagram", "id": "CapMany1357"},
        [("file", (io.BytesIO(JPEG_BYTES), f"{i}.jpg")) for i in range(6)],
    )
    assert r.status_code == 413
    assert "instagram:CapMany1357" not in save.saved_posts(db.connect())


def test_every_other_request_body_is_capped(env, client, monkeypatch):
    """A JSON body (or an avatar) past MAX_BODY is a JSON 413 before a route
    reads it, never held in memory whole."""
    import app as app_module
    assert app_module.app.config["MAX_CONTENT_LENGTH"] == app_module.MAX_BODY == 64 * 1024 * 1024
    monkeypatch.setitem(app_module.app.config, "MAX_CONTENT_LENGTH", 1024)
    r = client.post("/api/saved", data=json.dumps({"ids": ["instagram:x" * 200]}),
                    content_type="application/json", headers=H)
    assert r.status_code == 413
    assert r.get_json()["ok"] is False


def test_capture_takes_a_body_past_the_global_cap(env, client, monkeypatch):
    """The 64 MB cap on every other request does not apply to a capture: its
    own MAX_BODY_BYTES is the limit there."""
    import app as app_module
    monkeypatch.setitem(app_module.app.config, "MAX_CONTENT_LENGTH", 1024)
    r = _post_capture(
        client,
        {"platform": "instagram", "id": "CapLarge2468"},
        [("file", (io.BytesIO(JPEG_BYTES + b"\0" * 10_000), "large.jpg"))],
    )
    assert r.status_code == 200, r.get_json()
    assert "instagram:CapLarge2468" in save.saved_posts(db.connect())
