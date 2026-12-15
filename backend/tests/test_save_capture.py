"""Browser-captured single-post saves (POST /api/save/capture, save_capture.py)."""
import io
import json
import os

from conftest import H
import db
import save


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
