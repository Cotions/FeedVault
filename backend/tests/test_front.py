"""The front server (native/, feedvault-front) in front of the Flask app,
both real, on loopback ports of their own: every answer through it is the
one Flask gives directly, whether the front served the file itself or
handed the request on. Status, body and headers, request by request, for
the media routes (ranges, conditional requests, every check that keeps a
path in the media roots) and for the API (gzip, ETag, 304, the
X-FeedVault and Host rules)."""
import http.client
import os
import shutil
import socket
import threading
import time
from email.utils import parsedate_to_datetime

import pytest
from werkzeug.serving import make_server

import app as app_module
import config
import db
import native
import scanner
from fakes import owner, png, write_post

ALICE = owner("alice", 111, "Alice")
TS = 1717243200
# Headers that differ between two answers by nature: the moment, the
# server's name, and each connection's own.
IGNORED = {"date", "expires", "server", "connection", "keep-alive", "transfer-encoding", "x-feedvault-front"}


@pytest.fixture
def front(env, monkeypatch, tool_guard):
    """Flask on a loopback port, the front on another: {front, flask,
    handle, media ids}."""
    exe = native.path(native.FRONT)
    tool_guard.allow(exe, "FeedVault's own front server (native/), built from this repo")
    monkeypatch.setenv("FEEDVAULT_FRONT_TRACE", "1")
    monkeypatch.setattr(config, "_library_listeners", [])
    media = env["media"]
    ids = {}

    img = write_post(media / "alice", "IMG", TS, ALICE, "image") + ".jpg"
    vid = write_post(media / "alice", "VID", TS + 60, ALICE, "video") + ".mp4"
    with open(vid, "wb") as f:                     # long enough for ranges
        f.write(bytes(range(256)) * 4000)
    odd = write_post(media / "alice", "ODD", TS + 120, ALICE, "image") + ".jpg"
    scanner.scan(env["roots"])
    conn = db.connect()
    rows = {r["path"]: r["id"] for r in conn.execute("SELECT id, path FROM media")}
    ids["img"], ids["vid"], ids["odd"] = rows[img], rows[vid], rows[odd]

    def point(key, path, poster=None):
        """Media row ``key`` (a copy of the image's row) recorded at ``path``."""
        conn.execute("INSERT INTO media (post_id, idx, path, kind, poster_path, size, missing) "
                     "SELECT post_id, idx + 100 + ?, ?, kind, ?, size, 0 FROM media WHERE id = ?",
                     (len(ids), path, poster, ids["img"]))
        ids[key] = conn.execute("SELECT id FROM media WHERE path = ?", (path,)).fetchone()[0]

    # Names the headers must quote or encode.
    for key, name in (("accent", "café – été.jpg"), ("quote", 'say "hi" now.jpg'), ("bare", "noextension"),
                      ("upper", "LOUD.PNG"), ("dotted", ".hidden.jpg"), ("html", "page.html")):
        path = os.path.join(media, "alice", name)
        shutil.copyfile(img, path)
        point(key, path)
    # A poster named .image: its type is read from its first bytes.
    poster = os.path.join(media, "alice", "thumb.image")
    png(poster, (10, 200, 30))
    shutil.copyfile(img, os.path.join(media, "alice", "posted.jpg"))
    point("sniffed", os.path.join(media, "alice", "posted.jpg"), poster)
    # Paths the backend refuses (a 404): each must reach it and be refused there.
    outside = env["tmp"] / "outside"
    outside.mkdir()
    shutil.copyfile(img, outside / "secret.jpg")
    os.symlink(outside / "secret.jpg", os.path.join(media, "alice", "link.jpg"))
    point("symlink_out", os.path.join(media, "alice", "link.jpg"))
    point("outside", str(outside / "secret.jpg"))
    trash = os.path.join(media, ".feedvault-trash", "x")
    os.makedirs(trash)
    shutil.copyfile(img, os.path.join(trash, "gone.jpg"))
    point("trashed", os.path.join(trash, "gone.jpg"))
    point("missing", os.path.join(media, "alice", "nope.jpg"))
    point("folder", os.path.join(media, "alice"))
    os.mkfifo(os.path.join(media, "alice", "pipe.jpg"))
    point("fifo", os.path.join(media, "alice", "pipe.jpg"))
    conn.commit()

    server = make_server("127.0.0.1", 0, app_module.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    public = app_module._listen(0)
    stopped = []
    handle = native.start_front(public, server.server_port, stopped.append)
    public_port = public.getsockname()[1]
    public.close()
    yield {"front": public_port, "flask": server.server_port, "handle": handle, "ids": ids,
           "stopped": stopped, "env": env}
    handle.stop()
    server.shutdown()


def ask(port, method, path, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        hdrs = {"Host": f"localhost:{port}", **(headers or {})}
        conn.request(method, path, headers={k: v for k, v in hdrs.items() if v is not None})
        r = conn.getresponse()
        body = r.read()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, body
    finally:
        conn.close()


def same(f, method, path, headers=None):
    """The answer through the front, after checking it is Flask's own.
    -> (status, headers, body, the side that made it)."""
    hdrs = dict(headers or {})
    # The Host each server sees names its own port, as a browser's would.
    a = ask(f["front"], method, path, hdrs)
    b = ask(f["flask"], method, path, hdrs)
    side = a[1].get("x-feedvault-front")
    assert a[0] == b[0], (path, headers, a[0], b[0], a[2][:200], b[2][:200])
    assert a[2] == b[2], (path, headers)
    ha = {k: v for k, v in a[1].items() if k not in IGNORED}
    hb = {k: v for k, v in b[1].items() if k not in IGNORED}
    assert ha == hb, (path, headers, side)
    if "expires" in b[1]:
        delta = parsedate_to_datetime(a[1]["expires"]) - parsedate_to_datetime(b[1]["expires"])
        assert abs(delta.total_seconds()) <= 2
    else:
        assert "expires" not in a[1]
    return a[0], a[1], a[2], side


CONDITIONS = [
    {},
    {"Range": "bytes=0-"},
    {"Range": "bytes=2-5"},
    {"Range": "bytes=-3"},
    {"Range": "bytes=10-999999999"},
    {"Range": "bytes=999999999-"},                   # 416: the backend's
    {"Range": "bytes=0-1,4-5"},                      # several: the backend's
    {"Range": "bytes=-0"},
    {"Range": "items=0-1"},
    {"Range": "bytes = 0-1"},
    {"If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT"},
    {"If-Modified-Since": "Fri, 01 Jan 2100 00:00:00 GMT"},
    {"If-Modified-Since": "garbage"},
    {"If-None-Match": '"nope"'},
    {"If-None-Match": "*"},
    {"If-Range": '"nope"', "Range": "bytes=0-3"},
    {"If-Match": '"nope"'},
    {"Origin": "https://elsewhere.example"},         # another site: refused by the backend
    {"Origin": "http://localhost:1"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Sec-Fetch-Site": "same-origin"},
    {"Host": "evil.example"},                        # DNS rebinding: refused by the backend
]


def test_media_answers_are_flasks(front):
    ids = front["ids"]
    for key in ("img", "vid", "accent", "quote", "bare", "upper", "dotted", "html"):
        for method in ("GET", "HEAD"):
            for cond in CONDITIONS:
                status, headers, _, side = same(front, method, f"/media/{ids[key]}", cond)
                if not cond or cond.get("Range") in ("bytes=0-", "bytes=2-5", "bytes=-3") \
                        or "If-Modified-Since" in cond and cond["If-Modified-Since"] != "garbage" \
                        or "If-None-Match" in cond or cond.get("Sec-Fetch-Site") == "same-origin" \
                        or cond.get("Origin") == "http://localhost:1":
                    assert side == "native", (key, method, cond)
                    assert status in (200, 206, 304)
        # Its validators, sent back: a 304 either way.
        _, headers, _, _ = same(front, "GET", f"/media/{ids[key]}")
        for cond in ({"If-None-Match": headers["etag"]}, {"If-None-Match": "W/" + headers["etag"]},
                     {"If-None-Match": f'"x", {headers["etag"]}'},
                     {"If-Modified-Since": headers["last-modified"]},
                     {"If-Modified-Since": headers["last-modified"], "If-None-Match": '"x"'},
                     {"If-None-Match": headers["etag"], "Range": "bytes=0-3"}):
            status, _, _, side = same(front, "GET", f"/media/{ids[key]}", cond)
            assert side == "native" and status in (200, 206, 304), cond


def test_posters_and_thumbnails(front):
    ids = front["ids"]
    status, headers, _, side = same(front, "GET", f"/media/{ids['sniffed']}/poster")
    assert (status, headers["content-type"], side) == (200, "image/png", "native")
    # The first thumbnail is made by the backend; once cached, it is served here.
    status, _, _, side = same(front, "GET", f"/media/{ids['img']}/thumb")
    assert status == 200
    for cond in CONDITIONS[:5]:
        status, headers, _, side = same(front, "GET", f"/media/{ids['img']}/thumb", cond)
        assert side == "native" and headers["content-type"] == "image/jpeg"
    for suffix in ("/thumb", "/poster"):
        same(front, "GET", f"/media/{ids['vid']}{suffix}")


def test_paths_out_of_the_roots_are_never_served(front):
    ids = front["ids"]
    for key in ("symlink_out", "outside", "trashed", "missing", "folder", "fifo"):
        # (Not a FIFO's thumbnail: the backend's Pillow would wait on it.)
        for suffix in ("", "/poster") if key == "fifo" else ("", "/poster", "/thumb"):
            status, _, body, side = same(front, "GET", f"/media/{ids[key]}{suffix}")
            assert status == 404 and side == "proxy", (key, suffix)
            assert b"secret" not in body
    for path in ("/media/99999", "/media/007", f"/media/{ids['img']}/", "/media/%31", "/media/1x",
                 "/media/99999999999999999999", "/media/-1", "/media/avatars/x.jpg", "/trash/abc/thumb"):
        status, _, _, side = same(front, "GET", path)
        assert side == "proxy" and status < 500, path


def test_other_methods_go_to_the_backend(front):
    ids = front["ids"]
    for method in ("POST", "PUT", "DELETE", "OPTIONS"):
        status, _, _, side = same(front, method, f"/media/{ids['img']}")
        assert side == "proxy" and status in (200, 404, 405), method


def test_the_api_is_flasks(front):
    gz = {"Accept-Encoding": "gzip", "X-FeedVault": "1"}
    status, headers, body, side = same(front, "GET", "/api/posts?limit=50", gz)
    assert status == 200 and side == "proxy"
    # A small body is not gzipped: the rule is the backend's either way.
    etag = headers["etag"]
    status, _, body, _ = same(front, "GET", "/api/posts?limit=50", {**gz, "If-None-Match": etag})
    assert status == 304 and body == b""
    assert same(front, "GET", "/api/stats")[0] == 403                     # no X-FeedVault
    assert same(front, "GET", "/api/stats", {"X-FeedVault": "1", "Host": "evil.example"})[0] == 403
    assert same(front, "GET", "/api/stats", {"X-FeedVault": "1", "Origin": "https://elsewhere.example"})[0] == 403
    status, _, _, _ = same(front, "GET", "/", {})
    assert status == 200
    status, headers, _, _ = same(front, "GET", "/userscript/feedvault.user.js")
    assert status == 200


def test_a_request_body_and_a_streamed_answer_go_through(front):
    conn = http.client.HTTPConnection("127.0.0.1", front["front"], timeout=10)
    body = b'{"tag": "x"}'
    conn.request("POST", "/api/tags", body=body, headers={
        "Host": f"localhost:{front['front']}", "X-FeedVault": "1", "Content-Type": "application/json"})
    r = conn.getresponse()
    r.read()
    assert r.status < 500
    # A large file comes whole, in order.
    vid = front["ids"]["vid"]
    status, headers, data, side = same(front, "GET", f"/media/{vid}")
    assert side == "native" and len(data) == 256 * 4000 and data[:256] == bytes(range(256))


def test_the_front_follows_the_library(front, tmp_path):
    """Media roots changed in the config: the old root's files are not
    served from here a moment later (the backend then answers, and refuses)."""
    img = front["ids"]["img"]
    assert same(front, "GET", f"/media/{img}")[3] == "native"
    other = tmp_path / "other"
    other.mkdir()
    cfg = config.load()
    cfg["media_roots"] = [str(other)]
    config.save(cfg)
    for _ in range(100):
        status, _, _, side = same(front, "GET", f"/media/{img}")
        if side == "proxy":
            break
        time.sleep(0.02)
    assert (status, side) == (404, "proxy")


def test_the_front_ends_with_the_backend(front):
    handle = front["handle"]
    handle.stop()                                  # stdin closed, as when the backend exits
    assert handle.proc.returncode == 0
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", front["front"]), timeout=1).close()
    assert front["stopped"] == []                  # an expected end is not reported


def test_a_front_that_dies_is_reported(front):
    handle = front["handle"]
    handle.proc.kill()
    for _ in range(100):
        if front["stopped"]:
            break
        time.sleep(0.02)
    assert front["stopped"] and front["stopped"][0] != 0


def raw(port, request):
    """The status line of a request sent as these bytes."""
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(request.encode())
        return s.makefile("rb").readline()


def test_headers_the_backend_checks_reach_it_unchanged(front):
    """A request whose Connection header names Origin and Sec-Fetch-Site,
    or whose target is absolute-form with another host: the backend reached
    through the front refuses it, as it does reached directly."""
    img = front["ids"]["img"]
    named = ("GET {path} HTTP/1.1\r\nHost: localhost\r\nX-FeedVault: 1\r\nOrigin: https://elsewhere.example\r\n"
             "Sec-Fetch-Site: cross-site\r\nConnection: close, origin, sec-fetch-site\r\n\r\n")
    absolute = "GET http://evil.example{path} HTTP/1.1\r\nHost: localhost\r\nX-FeedVault: 1\r\nConnection: close\r\n\r\n"
    for request in (named, absolute):
        for path in ("/api/stats", f"/media/{img}"):
            direct = raw(front["flask"], request.format(path=path))
            through = raw(front["front"], request.format(path=path))
            assert direct.startswith(b"HTTP/1.1 403"), (request, path, direct)
            assert through.startswith(b"HTTP/1.1 403"), (request, path, through)
    # An absolute-form target on this machine still works.
    ok = raw(front["front"], f"GET http://localhost{f'/media/{img}'} HTTP/1.1\r\nHost: evil.example\r\nConnection: close\r\n\r\n")
    assert ok.startswith(b"HTTP/1.1 200"), ok


def test_a_library_message_it_cannot_read_serves_nothing_here(front):
    """The old library's roots may be the ones just removed: after a message
    the front cannot read (a root that is not UTF-8), media go to the
    backend, until a message it reads."""
    img = front["ids"]["img"]
    assert same(front, "GET", f"/media/{img}")[3] == "native"
    state = native.library_state()
    front["handle"].publish({**state, "roots": ["/nowhere/\udc80"]})
    for _ in range(100):
        side = ask(front["front"], "GET", f"/media/{img}")[1].get("x-feedvault-front")
        if side == "proxy":
            break
        time.sleep(0.02)
    assert side == "proxy"
    front["handle"].publish(state)
    for _ in range(100):
        side = ask(front["front"], "GET", f"/media/{img}")[1].get("x-feedvault-front")
        if side == "native":
            break
        time.sleep(0.02)
    assert side == "native"
