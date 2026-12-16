"""The front server (native/, feedvlt-front) in front of the Flask app,
both real, on loopback ports of their own: every answer through it is the
one Flask gives directly, whether the front served the file itself or
handed the request on. Status, body and headers, request by request, for
the media routes (ranges, conditional requests, every check that keeps a
path in the media roots) and for the API (gzip, ETag, 304, the
X-FeedVlt and Host rules)."""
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
IGNORED = {"date", "expires", "server", "connection", "keep-alive", "transfer-encoding", "x-feedvlt-front"}


@pytest.fixture
def front(env, monkeypatch, tool_guard):
    """Flask on a loopback port, the front on another: {front, flask,
    handle, media ids}."""
    exe = native.path(native.FRONT)
    tool_guard.allow(exe, "FeedVlt's own front server (native/), built from this repo")
    monkeypatch.setenv("FEEDVLT_FRONT_TRACE", "1")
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
    trash = os.path.join(media, ".feedvlt-trash", "x")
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
    has_library(public_port)
    yield {"front": public_port, "flask": server.server_port, "handle": handle, "ids": ids,
           "stopped": stopped, "env": env}
    handle.stop()
    server.shutdown()


def has_library(port):
    """Waits until the front has the library: it reads it from its stdin
    after it starts, and until then sends every request to the backend. On
    a busy machine (CI's parallel tests) a test's first request can come
    before that. At most 5 s; a test that wants the backend's answer still
    gets it after."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            if ask(port, "GET", "/api/stats", {"X-FeedVlt": "1"})[1].get("x-feedvlt-front") == "native":
                return
        except OSError:
            pass
        time.sleep(0.02)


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
    side = a[1].get("x-feedvlt-front")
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
    {"If-Range": '"nope"', "Range": "bytes=0-3"},    # no longer the file: the whole of it
    {"If-Range": "Thu, 01 Jan 1970 00:00:00 GMT", "Range": "bytes=0-3"},
    {"If-Range": "garbage", "Range": "bytes=0-3"},   # neither a tag nor a date: the backend's
    {"If-Range": '"nope"'},                          # no Range: ignored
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
                        or cond.get("If-Range", "garbage") != "garbage" \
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
        # A browser resuming a video it holds part of (If-Range): answered
        # natively, a 206 while the file is the one it has, else all of it.
        lm, etag = headers["last-modified"], headers["etag"]
        for cond, want in (({"If-Range": etag}, 206), ({"If-Range": "W/" + etag}, 206), ({"If-Range": lm}, 206),
                           ({"If-Range": lm, "If-None-Match": '"x"'}, 200),
                           ({"If-Range": lm, "If-None-Match": etag}, 206),
                           ({"If-Range": etag, "If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT"}, 206),
                           ({"If-Range": '"x"', "If-None-Match": etag}, 304)):
            for rng in ("bytes=0-3", "bytes=2-", "bytes=-2"):
                status, _, _, side = same(front, "GET", f"/media/{ids[key]}", {**cond, "Range": rng})
                assert (side, status) == ("native", want), (key, cond, rng)
        status, _, _, side = same(front, "GET", f"/media/{ids[key]}",
                                  {"If-Range": etag, "Range": "bytes=999999999-"})
        assert status == 416 and side != "native"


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
    gz = {"Accept-Encoding": "gzip", "X-FeedVlt": "1"}
    status, headers, body, side = same(front, "GET", "/api/posts?limit=50", gz)
    assert status == 200 and side == "native"                          # answered by the front (api.rs)
    # A small body is not gzipped: the rule is the backend's either way.
    etag = headers["etag"]
    status, _, body, _ = same(front, "GET", "/api/posts?limit=50", {**gz, "If-None-Match": etag})
    assert status == 304 and body == b""
    assert same(front, "GET", "/api/stats")[0] == 403                     # no X-FeedVlt
    assert same(front, "GET", "/api/stats", {"X-FeedVlt": "1", "Host": "evil.example"})[0] == 403
    assert same(front, "GET", "/api/stats", {"X-FeedVlt": "1", "Origin": "https://elsewhere.example"})[0] == 403
    status, _, _, _ = same(front, "GET", "/", {})
    assert status == 200
    status, headers, _, _ = same(front, "GET", "/userscript/feedvlt.user.js")
    assert status == 200


def test_a_request_body_and_a_streamed_answer_go_through(front):
    conn = http.client.HTTPConnection("127.0.0.1", front["front"], timeout=10)
    body = b'{"tag": "x"}'
    conn.request("POST", "/api/tags", body=body, headers={
        "Host": f"localhost:{front['front']}", "X-FeedVlt": "1", "Content-Type": "application/json"})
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
    # The front reads the new library from its stdin on a thread of its
    # own: a request sent the same instant may still find the old one, so
    # wait for it to switch before comparing with Flask.
    for _ in range(100):
        if ask(front["front"], "GET", f"/media/{img}")[1].get("x-feedvlt-front") == "proxy":
            break
        time.sleep(0.02)
    status, _, _, side = same(front, "GET", f"/media/{img}")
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
    named = ("GET {path} HTTP/1.1\r\nHost: localhost\r\nX-FeedVlt: 1\r\nOrigin: https://elsewhere.example\r\n"
             "Sec-Fetch-Site: cross-site\r\nConnection: close, origin, sec-fetch-site\r\n\r\n")
    absolute = "GET http://evil.example{path} HTTP/1.1\r\nHost: localhost\r\nX-FeedVlt: 1\r\nConnection: close\r\n\r\n"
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
        side = ask(front["front"], "GET", f"/media/{img}")[1].get("x-feedvlt-front")
        if side == "proxy":
            break
        time.sleep(0.02)
    assert side == "proxy"
    front["handle"].publish(state)
    for _ in range(100):
        side = ask(front["front"], "GET", f"/media/{img}")[1].get("x-feedvlt-front")
        if side == "native":
            break
        time.sleep(0.02)
    assert side == "native"


# ---------------------------------------------------------------------------
# The API routes the front answers itself (native/, api*.rs): on a generated
# library, every answer must be Flask's own, byte for byte, through every
# filter and sort, and fresh after every write.
# ---------------------------------------------------------------------------

import json as _json
import random
from urllib.parse import quote

NATIVE_API = ("/api/posts", "/api/posts/summary", "/api/stats", "/api/authors", "/api/new", "/api/people",
              "/api/tags", "/api/collections", "/api/collections/1")
PLATFORMS = ("instagram", "twitter", "tiktok", "youtube", "elsewhere")
KINDS = ("image", "video", "carousel", "text")
WORDS = ("plants", "kiln", "Café", "über", "night", "sea", "ceramics", "tea", "rain", "glaze", "x_y", "émoji",
         "李小龙", "東京タワー", "ΣΟΦΊΑ", "naïve", "Straße", "Ⅻ", "x²", "ÉCOLE", "Ångström", "kafé", "İstanbul")
TAGS = ("ceramics", "Ceramics2", "two words", "plants", "été", "tag:odd", "a\"quote")
NOW = 1_700_000_000


def _fill(conn, media, rng):
    """A library of every shape the routes read, written straight to the
    database (the scanner's own paths are tested elsewhere): accounts on
    several platforms with handles and names that changed, folder-name
    aliases, people (one muted), muted and Don't sync accounts, renames and
    id files, tags and collections, decisions, new and seen posts, a
    notification, posts without an author or a date, media missing, posters,
    sizes and durations known or not, and files that exist or not."""
    q = conn.execute
    accounts = []
    for k in range(14):
        platform = PLATFORMS[k % len(PLATFORMS)]
        accounts.append((platform, f"{1000 + k}", f"acct.{k}", rng.choice(("Ann", "Zoë 🌿", "Bob \"B\"", None, "李"))))
    # Aliases: folder names standing for an account id (posts rebuilt from file names).
    aliases = [(accounts[0][0], "acct.0", accounts[0][1]), (accounts[1][0], "Old.Name", accounts[1][1]),
               (accounts[2][0], "gone.folder", "999999")]           # its account has no posts: not merged
    for a in aliases:
        q("INSERT INTO account_aliases(platform, alias_id, author_id) VALUES (?, ?, ?)", a)
    people = [(1, "Alice"), (2, "Zoë"), (3, "muted one"), (4, "Ünïcode 😀"), (5, "nobody's")]
    for pid, name in people:
        q("INSERT INTO people(id, name, created_at) VALUES (?, ?, ?)", (pid, name, NOW))
    for (platform, aid, _, _), pid in zip(accounts, (1, 1, 2, 3, 3, 4, 2, None, None, 4, None, 1, None, None)):
        if pid:
            q("INSERT INTO person_accounts(person_id, platform, author_id, at) VALUES (?, ?, ?, ?)",
              (pid, platform, aid, NOW))
    q("INSERT INTO muted_people(person_id, at) VALUES (3, ?)", (NOW,))
    q("INSERT INTO muted_accounts(platform, author_id, at) VALUES (?, ?, ?)", (accounts[7][0], accounts[7][1], NOW))
    q("INSERT INTO muted_accounts(platform, author_id, at) VALUES (?, ?, ?)", (aliases[0][0], aliases[0][1], NOW))
    q("INSERT INTO no_sync_accounts(platform, author_id, at) VALUES (?, ?, ?)", (accounts[8][0], accounts[8][1], NOW))
    q("INSERT INTO no_sync_accounts(platform, author_id, at) VALUES (?, ?, ?)", (aliases[1][0], "Old.Name", NOW))
    q("INSERT INTO account_files(path, platform, author_id, handle, at) VALUES (?, ?, ?, ?, ?)",
      ("/x/id", accounts[3][0], accounts[3][1], "acct.3.file", NOW - 50))
    q("INSERT INTO account_files(path, platform, author_id, handle, at) VALUES (?, ?, ?, ?, ?)",
      ("/x/id2", accounts[4][0], accounts[4][1], "ACCT.4", None))
    q("INSERT INTO handle_renames(platform, author_id, old, new, at) VALUES (?, ?, ?, ?, ?)",
      (accounts[5][0], accounts[5][1], "acct.5", "acct.5.new", NOW + 10))
    q("INSERT INTO handle_renames(platform, author_id, old, new, at) VALUES (?, ?, ?, ?, ?)",
      (accounts[6][0], accounts[6][1], "acct.6", "acct.6.renamed", 5))
    for k, name in enumerate(TAGS):
        q("INSERT INTO tags(id, name, created_at) VALUES (?, ?, ?)", (k + 1, name, NOW))
    for k in range(3):
        q("INSERT INTO collections(id, name, created_at, position) VALUES (?, ?, ?, ?)", (k + 1, f"Coll {k}", NOW, k))
    q("INSERT INTO seen_at(id, at) VALUES (1, ?)", (NOW - 1000,))
    q("INSERT INTO seen_marks(platform, author_id, at) VALUES (?, ?, ?)", (accounts[2][0], accounts[2][1], NOW - 500))
    q("INSERT INTO seen_marks(platform, author_id, at) VALUES (?, ?, ?)", (accounts[7][0], accounts[7][1], NOW - 3000))
    folder = str(media / "acct.1")
    q("INSERT INTO notifications(id, at, kind, text, folder, seen_from, seen_to) VALUES (1, ?, 'sync', 'x', ?, ?, ?)",
      (NOW, folder, NOW - 900, NOW + 900))
    q("INSERT INTO notifications(id, at, kind, text) VALUES (2, ?, 'other', 'y')", (NOW,))
    q("INSERT INTO unmatched(path, size, mtime, reason) VALUES ('/u/a', 1, 2.5, 'x')")
    mid = 0
    for n in range(1, 321):
        if rng.random() < 0.08:
            platform, aid, handle, name = rng.choice(PLATFORMS), None, None, None
        else:
            platform, aid, handle, name = rng.choice(accounts)
            if rng.random() < 0.2:
                handle, name = handle + rng.choice(("", ".old", "X")), rng.choice((name, "Renamed", None))
            if (platform, aid) == accounts[0][:2] and rng.random() < 0.4:
                aid, handle = "acct.0", "Acct.0"                     # the folder alias
            elif (platform, aid) == accounts[1][:2] and rng.random() < 0.3:
                aid = "Old.Name"
        post_id = f"{n:05d}{rng.choice(('', 'abc'))}"
        pid = f"{platform}:{post_id}"
        sub = media / (handle or "none")
        sub.mkdir(exist_ok=True)
        meta = str(sub / f"{post_id}{rng.choice(('.json', '.json.xz', '.jpg'))}")
        if rng.random() < 0.6:
            with open(meta, "w") as f:
                f.write("{}" * rng.randint(1, 50))
        sides = rng.choice(([], [str(sub / f"{post_id}.extra.json")], [meta]))
        for s in sides:
            if rng.random() < 0.5:
                with open(s, "w") as f:
                    f.write("side")
        if meta.endswith(".json") and rng.random() < 0.5:
            with open(meta[:-5] + ".txt", "w") as f:
                f.write("caption")
        text = " ".join(rng.choice(WORDS) for _ in range(rng.randint(0, 6))) + rng.choice(("", " 🌿", " \"q\" \\ \n"))
        first_seen = NOW + rng.randint(-2000, 1000)
        tool = "instaloader (filenames)" if aid == "acct.0" else rng.choice(("instaloader", "gallery-dl", "yt-dlp"))
        posted = None if rng.random() < 0.05 else NOW - rng.randint(0, 10**7)
        q("INSERT INTO posts(n, id, platform, post_id, url, kind, author_id, author_handle, author_name, posted_at, "
          "saved_at, text, likes, comments, views, location, album, hashtags, tool, tool_version, meta_path, "
          "missing, indexed_at, side_files, first_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
          "?, ?, ?, ?, ?, ?, ?)",
          (n, pid, platform, post_id, rng.choice((None, f"https://example.com/{n}")), rng.choice(KINDS), aid, handle,
           name, posted, NOW - rng.randint(0, 10**6) if rng.random() < 0.9 else NOW - 77, text,
           rng.choice((None, 0, 5, 10**12)), rng.choice((None, 3)), rng.choice((None, 7)),
           rng.choice((None, "Lisboa", "Zürich")), rng.choice((None, "Highlights")),
           _json.dumps(rng.sample(["#a", "#é", "#b"], rng.randint(0, 3))), tool, rng.choice((None, "4.10")),
           meta, int(rng.random() < 0.05), NOW, _json.dumps(sides), first_seen))
        q("INSERT INTO posts_fts(rowid, id, text, author_handle, author_name, album) VALUES (?, ?, ?, ?, ?, ?)",
          (n, pid, text, handle, name, None))
        for idx in range(rng.choice((0, 1, 1, 1, 2, 3))):
            mid += 1
            kind = rng.choice(("image", "video"))
            path = str(sub / f"{post_id}_{idx}.{'mp4' if kind == 'video' else 'jpg'}")
            size = rng.choice((None, rng.randint(0, 5000)))
            if rng.random() < 0.7:
                with open(path, "wb") as f:
                    f.write(b"x" * (size or 3))
            poster = None
            if kind == "video" and rng.random() < 0.5:
                poster = path + ".jpg"
                with open(poster, "wb") as f:
                    f.write(b"p")
            q("INSERT INTO media(id, post_id, idx, kind, path, poster_path, size, missing) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
              (mid, pid, idx if rng.random() < 0.95 else 0, kind, path, poster or rng.choice((None, "")), size,
               int(rng.random() < 0.1)))
            if rng.random() < 0.7:
                q("INSERT OR REPLACE INTO media_hash(path, size, mtime_ns, width, height, hashed_at, duration) "
                  "VALUES (?, 1, 1, ?, ?, 1, ?)",
                  (path, rng.choice((None, 0, 1080, 640)), rng.choice((None, 0, 1920, 480)),
                   rng.choice((None, 0, 0.0, 12.5, 3, 61.04))))
        if rng.random() < 0.3:
            q("INSERT INTO decisions(post_id, decision, at) VALUES (?, 'keep', ?)", (pid, NOW))
        for tag in rng.sample(range(1, len(TAGS) + 1), rng.choice((0, 0, 1, 2))):
            q("INSERT INTO post_tags(post_id, tag_id, at) VALUES (?, ?, ?)", (pid, tag, NOW))
        if rng.random() < 0.15:
            q("INSERT INTO collection_posts(collection_id, post_id, position, at) VALUES (?, ?, ?, ?)",
              (rng.randint(1, 3), pid, n, NOW))
    _fill_people(conn, accounts)
    conn.commit()
    return accounts, aliases


def _fill_people(conn, accounts):
    """What /api/people, /api/tags and /api/collections read beyond the
    posts: labels, aliases, ratings, genders and countries, a picture, a
    person set to Don't sync, a linked account with no post indexed (and
    one of those set to Don't sync), tag colours and unused tags, and
    collections with a chosen cover (in it, gone from it), or empty."""
    q = conn.execute
    for pid, gender, country, avatar, rating, notes in (
            (1, "Female", "FR", "a1.jpg", 7, "notes ✓"), (2, "", "", "", None, ""),
            (3, "Nonbinary", "JP", "", 10, ""), (4, "Male", "", "", 1, "x")):
        q("UPDATE people SET gender = ?, country = ?, avatar = ?, rating = ?, notes = ? WHERE id = ?",
          (gender, country, avatar, rating, notes, pid))
    for pid, label in ((1, "Potter"), (1, "ceramics"), (1, "Étude"), (2, "potter"), (4, "日本"), (4, "zeta")):
        q("INSERT INTO person_labels(person_id, label, at) VALUES (?, ?, ?)", (pid, label, NOW))
    for pid, alias in ((1, "Ali"), (1, "al ice"), (2, "Zoe"), (5, "Nobody Else")):
        q("INSERT INTO person_aliases(person_id, alias, at) VALUES (?, ?, ?)", (pid, alias, NOW))
    q("INSERT INTO no_sync_people(person_id, at) VALUES (2, ?)", (NOW,))
    q("INSERT INTO person_accounts(person_id, platform, author_id, at) VALUES (5, 'instagram', 'not.scanned', ?)",
      (NOW,))
    q("INSERT INTO person_accounts(person_id, platform, author_id, at) VALUES (5, 'twitter', '42', ?)", (NOW,))
    q("INSERT INTO no_sync_accounts(platform, author_id, at) VALUES ('twitter', '42', ?)", (NOW,))
    # The alias of an account linked too: shown once.
    q("INSERT OR IGNORE INTO person_accounts(person_id, platform, author_id, at) VALUES (1, ?, 'acct.0', ?)",
      (accounts[0][0], NOW))
    q("UPDATE tags SET color = '#aa00ff' WHERE id IN (1, 4)")
    q("INSERT INTO tags(id, name, created_at) VALUES (90, 'never used', ?)", (NOW,))
    q("INSERT INTO tags(id, name, created_at) VALUES (91, 'only trashed', ?)", (NOW,))
    q("INSERT INTO post_tags(post_id, tag_id, at) VALUES ('instagram:gone', 91, ?)", (NOW,))
    first = q("SELECT post_id FROM collection_posts WHERE collection_id = 2 ORDER BY position LIMIT 1 OFFSET 1"
              ).fetchone()
    q("UPDATE collections SET cover_post = ? WHERE id = 2", (first[0] if first else None,))
    q("UPDATE collections SET cover_post = 'instagram:not-in-it' WHERE id = 3")
    q("INSERT INTO collections(id, name, created_at, position) VALUES (4, 'Empty', ?, 9)", (NOW,))
    q("INSERT INTO collections(id, name, created_at, position) VALUES (5, 'Gone posts', ?, 9)", (NOW,))
    q("INSERT INTO collection_posts(collection_id, post_id, position, at) VALUES (5, 'x:gone', 1, ?)", (NOW,))


def _serve(env, monkeypatch, tool_guard):
    exe = native.path(native.FRONT)
    tool_guard.allow(exe, "FeedVlt's own front server (native/), built from this repo")
    monkeypatch.setenv("FEEDVLT_FRONT_TRACE", "1")
    monkeypatch.setattr(config, "_library_listeners", [])
    server = make_server("127.0.0.1", 0, app_module.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    public = app_module._listen(0)
    stopped = []
    handle = native.start_front(public, server.server_port, stopped.append)
    public_port = public.getsockname()[1]
    public.close()
    has_library(public_port)
    return {"front": public_port, "flask": server.server_port, "handle": handle, "stopped": stopped,
            "env": env, "server": server}


@pytest.fixture(params=[False, True], ids=["no-ffmpeg", "ffmpeg"])
def api_front(request, env, monkeypatch, tool_guard):
    """A generated library behind Flask and the front: {front, flask, posts,
    accounts, aliases}. With and without an ffmpeg (a video's cover URL
    depends on it)."""
    if request.param:
        request.getfixturevalue("ffmpeg")
    conn = db.connect()
    accounts, aliases = _fill(conn, env["media"], random.Random(309))
    f = _serve(env, monkeypatch, tool_guard)
    f["posts"] = [tuple(r) for r in conn.execute("SELECT platform, post_id FROM posts ORDER BY n")]
    f["accounts"], f["aliases"] = accounts, aliases
    yield f
    f["handle"].stop()
    f["server"].shutdown()


API = {"X-FeedVlt": "1"}
GZ = {"X-FeedVlt": "1", "Accept-Encoding": "gzip"}


def native_same(f, path, headers=API, side="native"):
    status, h, body, got = same(f, "GET", path, headers)
    assert got == side, (path, headers, got)
    return status, h, body


def _queries(f, rng):
    """/api/posts parameter sets: every filter and sort alone, their edges,
    and random mixes of them."""
    plat, aid = f["accounts"][0][:2]
    one = [
        "", "sort=saved", "sort=bogus", "order=asc", "sort=saved&order=asc", "order=ASC",
        "offset=0&limit=1", "offset=7&limit=13", "offset=315&limit=60", "offset=320", "offset=999999999999",
        "offset=-3", "offset=abc", "offset=", "limit=0", "limit=200", "limit=500", "limit=-1", "limit=%2B5",
        "limit=007", "limit=-", "offset=99999999999999999999999",
        f"platform={plat}", "platform=nowhere", "platform=", f"author={aid}", "author=acct.0", "author=Old.Name",
        f"platform={plat}&author=acct.0", "author=gone.folder", "author=", "kind=video", "kind=text", "kind=",
        "review=unreviewed", "review=kept", "review=bogus",
        "tag=ceramics", "tag=CERAMICS", "tag=ceramics&tag=plants", "tag=two%20%20words", "tag=+two+words+",
        "tag=%C3%A9t%C3%A9", "tag=%C3%89T%C3%89", "tag=nothing", "tag=%20", "tag=tag:odd", "tag=a%22quote",
        "tag=ceramics&tag=Ceramics",
        "untagged=1", "untagged=1&review=kept", "untagged=1&review=unreviewed", "untagged=1&tag=ceramics",
        "untagged=1&collection=2", f"untagged=1&platform={plat}", "untagged=0", "untagged=1&new=1",
        "person=1", "person=2", "person=3", "person=99", "person=abc", "person=", "person=0001",
        "person=12345678901234567", "new=1", f"new=1&author={aid}", "new=1&person=3", "new=1&person=2", "new=0",
        "collection=1", "collection=3", "collection=x", "notification=1", "notification=2", "notification=9",
        "q=plants", "q=pla", "q=Caf", "q=night%20sea", "q=tag:ceramics", "q=tag:%22two%20words%22%20rain",
        "q=tag:%22open", "q=is:new", "q=IS:NEW%20tea", "q=is:newer", "q=---", "q=%20%20", "q=x_y",
        "q=tag:ceramics%20tag:plants&tag=ceramics", "q=atag:x", "q=tag:", "q=plants&untagged=1",
        "q=plants&sort=saved&order=asc&limit=5", "q=%22quoted%22", "q=a*b",
    ] + [f"q={quote(t)}" for t in UNICODE_SEARCHES] + [
        f"tag={quote(t)}" for t in ("été", "ÉTÉ", "\u00a0été\u3000", "two\u2003words", "two\x1cwords")]
    mixes = []
    pieces = ["sort=saved", "order=asc", f"platform={plat}", "kind=image", "kind=video", "review=kept",
              "review=unreviewed", "tag=plants", "tag=ceramics", "untagged=1", "person=1", "person=2", "new=1",
              "collection=1", f"author={aid}", "q=tea", "q=is:new", "offset=3", "limit=7"]
    for _ in range(60):
        mixes.append("&".join(rng.sample(pieces, rng.randint(2, 5))))
    return one + mixes


# Search text beyond ASCII: accents (any case, with or without them),
# other scripts, emoji, Python's own whitespace and its re.IGNORECASE
# (İ and ı for i, ſ for s, K for k is not one of them).
UNICODE_SEARCHES = (
    "café", "CAFÉ", "cafe", "Caf", "über", "UBER", "ÜBER night", "émoji", "Émo", "naive", "NAÏVE", "naïv",
    "李小龙", "李", "東京", "タワー", "東京タワー", "ΣΟΦΙΑ", "σοφία", "σοφ", "straße", "STRASSE", "strasse",
    "Ⅻ", "x²", "²", "école", "ÉCOLE", "ångström", "angstrom", "İstanbul", "istanbul", "ı", "🌿", "🌿 tea",
    "tea🌿", "plants\u00a0night", "\u3000sea\u3000", "sea\u2003rain", "\x1cglaze\x1f", "kiln\x00",
    "tag:été", "TAG:\"été\"\u00a0rain", "tag:ÉTÉ", "\u00a0tag:plants", "x\u3000tag:plants",
    "İS:NEW", "ıs:new tea", "iſ:new", "is:new\u00a0sea", "is:new\u200bsea", "\u2028is:new",
    "Kiln", "\u212ailn", "ß", "Ꮳ", "ǅ", "ﬁ", "ｆｕｌｌ", "٣", "a\u0301", "\u0301",
)


def test_the_native_routes_are_flasks_on_every_filter(api_front):
    f = api_front
    rng = random.Random(7)
    for qs in _queries(f, rng):
        for headers in (API, GZ):
            status, _, body = native_same(f, f"/api/posts?{qs}", headers)
            assert status == 200, qs
            status, _, _ = native_same(f, f"/api/posts/summary?{qs}", headers)
            assert status == 200, qs
    for person in ("", "1", "3", "99", "abc", "0007"):
        assert native_same(f, f"/api/stats?person={person}")[0] == 200
    assert native_same(f, "/api/stats")[0] == 200
    for path in ("/api/authors", "/api/new"):
        for headers in (API, GZ):
            status, h, body = native_same(f, path, headers)
            assert status == 200 and h.get("content-encoding") == ("gzip" if headers is GZ else None)


def test_every_post_page_is_flasks(api_front):
    f = api_front
    for platform, post_id in f["posts"]:
        status, _, body = native_same(f, f"/api/posts/{platform}/{post_id}", GZ)
        assert status == 200
    for path in ("/api/posts/nowhere/1", "/api/posts/instagram/none", "/api/posts/summary/x",
                 "/api/posts/%69nstagram/00001"):
        status, _, _ = native_same(f, path)
        assert status in (200, 404), path


def test_validators_and_what_goes_to_the_backend(api_front):
    f = api_front
    for path in NATIVE_API + ("/api/posts?person=1&limit=3",):
        status, h, body = native_same(f, path)
        etag = h["etag"]
        assert etag.startswith('W/"') and h["cache-control"] == "no-cache"
        for inm in (etag, etag[2:], f'"x", {etag}', "*"):
            status, h2, body2 = native_same(f, path, {**GZ, "If-None-Match": inm})
            assert status == 304 and body2 == b""
        assert native_same(f, path, {**API, "If-None-Match": '"other"'})[0] == 200
        # What the front leaves to the backend: answered there, the same way.
        for headers in ({}, {"X-FeedVlt": ""}, {**API, "Host": "evil.example"},
                        {**API, "Origin": "https://elsewhere.example"}, {**API, "Sec-Fetch-Site": "cross-site"},
                        {**API, "If-Modified-Since": "Thu, 01 Jan 1970 00:00:00 GMT"}, {**API, "Range": "bytes=0-1"},
                        {**API, "Accept-Encoding": "gzip;level=9"}, {**API, "If-Match": "*"}):
            native_same(f, path, headers, side="proxy")
    for qs in ("limit=%205", "limit=+5", "limit=1_0", "q=%FF", "offset=%"):
        native_same(f, f"/api/posts?{qs}", side="proxy")
    for path in ("/api/people?q=%C3%A9", "/api/people?q=a%09b", "/api/people?q=" + "x" * 201,
                 "/api/collections/%D9%A3", "/api/collections/-1", "/api/collections/99999999999999999999",
                 "/api/collections/1/", "/api/collections/1?offset=%205", "/api/people/1", "/api/tags?x=%FF"):
        assert same(f, "GET", path, API)[3] == "proxy", path
    for method in ("HEAD", "POST"):
        assert same(f, method, "/api/stats", API)[3] == "proxy"
    for path in ("/api/posts/", "/api/posts/a/b/c", "/api/posts/a%2Fb/c", "/api/stats/", "/api/authors?x=%FF"):
        assert same(f, "GET", path, API)[3] == "proxy", path


def test_a_write_shows_in_the_next_answer(api_front):
    """Nothing the front keeps outlives a write through the backend: each
    route read (and cached), then a write, then read again."""
    f = api_front
    paths = ("/api/stats", "/api/stats?person=1", "/api/authors", "/api/new", "/api/posts?review=kept",
             "/api/posts/summary?review=kept", "/api/posts?untagged=1", "/api/posts?tag=ceramics",
             "/api/people", "/api/people?q=ali", "/api/tags", "/api/collections", "/api/collections/1",
             "/api/collections/3?limit=5", "/api/posts?q=%C3%A9t%C3%A9")
    plat, post_id = f["posts"][5]
    pid = f"{plat}:{post_id}"
    conn = http.client.HTTPConnection("127.0.0.1", f["flask"], timeout=10)

    def post(path, body):
        conn.request("POST", path, body=_json.dumps(body), headers={
            "Host": f"localhost:{f['flask']}", "Content-Type": "application/json", **API})
        r = conn.getresponse()
        r.read()
        assert r.status == 200, (path, r.status)

    writes = [
        ("/api/review", {"posts": [pid], "decision": "keep"}),
        ("/api/review", {"posts": [pid], "decision": None}),
        ("/api/tags/apply", {"posts": [pid], "add": ["ceramics", "brand new"], "remove": []}),
        ("/api/new/mute", {"person": 1, "muted": True}),
        ("/api/new/seen", {}),
        ("/api/people/1", {"labels": ["New label"], "rating": 3, "gender": "Male", "country": "DE",
                           "aliases": ["Ally"]}),
        ("/api/people", {"name": "Brand New", "accounts": [{"platform": f["accounts"][7][0],
                                                            "id": f["accounts"][7][1]}]}),
        ("/api/tags/color", {"name": "plants", "color": "#00ff00"}),
        ("/api/collections/1/add", {"posts": [pid]}),
        ("/api/collections/3/add", {"posts": [pid]}),
        ("/api/collections/3/cover", {"post": pid}),
        ("/api/collections", {"name": "Another one"}),
    ]
    for write in writes:
        before = {p: native_same(f, p)[2] for p in paths}
        native_same(f, f"/api/posts/{plat}/{post_id}")
        post(*write)
        after = {p: native_same(f, p)[2] for p in paths}   # each one Flask's, just after the write
        native_same(f, f"/api/posts/{plat}/{post_id}")
        assert before != after, write
    conn.close()


def test_a_write_from_outside_the_backend_shows_too(api_front):
    """Any commit to the file counts (SQLite's data_version), whichever
    connection or process made it."""
    f = api_front
    first = native_same(f, "/api/stats")[2]
    other = __import__("sqlite3").connect(db._path)
    other.execute("DELETE FROM unmatched")
    other.commit()
    other.close()
    assert native_same(f, "/api/stats")[2] != first


PEOPLE_SEARCHES = ("", "ali", "ALI", "  al  ice ", "acct", "acct.0", "zo", "female", "fr", "potter", "1000",
                   "old.name", "renamed", "nobody", "not.scanned", "zzz", "a b c", "e", "x" * 200)


def test_people_tags_and_collections_are_flasks(api_front):
    f = api_front
    for headers in (API, GZ):
        for q in PEOPLE_SEARCHES:
            assert native_same(f, f"/api/people?q={quote(q)}", headers)[0] == 200, q
        assert native_same(f, "/api/people", headers)[0] == 200
        assert native_same(f, "/api/tags", headers)[0] == 200
        assert native_same(f, "/api/collections", headers)[0] == 200
        for cid in ("1", "2", "3", "4", "5", "007", "0", "99", "123456789012345"):
            for qs in ("", "?offset=3&limit=4", "?limit=0", "?limit=500", "?offset=-1", "?offset=x", "?offset=1000"):
                status = native_same(f, f"/api/collections/{cid}{qs}", headers)[0]
                assert status == (200 if cid in ("1", "2", "3", "4", "5") else 404), (cid, qs)
    people = _json.loads(native_same(f, "/api/people")[2])
    by_id = {p["id"]: p for p in people}
    # What the data above is meant to show, so the comparison is not of nothing.
    assert by_id[1]["labels"] and by_id[1]["aliases"] and by_id[1]["rating"] == 7 and by_id[2]["no_sync"]
    assert [a["count"] for a in by_id[5]["accounts"]] == [0, 0] and by_id[5]["accounts"][1]["no_sync"]
    tags = _json.loads(native_same(f, "/api/tags")[2])
    assert {t["name"]: t["unused"] for t in tags}["never used"] is True
    assert {t["name"]: (t["count"], t["unused"]) for t in tags}["only trashed"] == (0, False)


def test_unicode_search_is_answered_natively(api_front):
    """Search text beyond ASCII is read here (Python's str.isalnum, its
    whitespace and re.IGNORECASE), and matches what Flask finds."""
    f = api_front
    found = 0
    for t in UNICODE_SEARCHES:
        for headers in (API, GZ):
            status, _, body = native_same(f, f"/api/posts?q={quote(t)}", headers)
            assert status == 200
            if headers is API:
                found += _json.loads(body)["total"] > 0
        native_same(f, f"/api/posts/summary?q={quote(t)}")
    assert found > 20


def test_unicode_search_waits_for_the_same_unicode_database(api_front):
    """A backend whose Python reads Unicode from another database than the
    front's table is answered by the backend, for any text beyond ASCII."""
    f = api_front
    state = {**native.library_state(), "unicode": "0.0.0"}
    f["handle"].publish(state)
    deadline = time.time() + 10
    while same(f, "GET", "/api/posts?q=caf%C3%A9", API)[3] != "proxy":
        assert time.time() < deadline
        time.sleep(0.05)
    for t in ("café", "李", "tea sea", "is:new　tea"):
        native_same(f, f"/api/posts?q={quote(t)}", side="proxy")
    native_same(f, "/api/posts?q=caf")
    native_same(f, "/api/posts?tag=%C3%A9t%C3%A9")
    native_same(f, "/api/posts?tag=two%E2%80%83words", side="proxy")
    f["handle"].publish(native.library_state())
    while same(f, "GET", "/api/posts?q=caf%C3%A9", API)[3] != "native":
        assert time.time() < deadline
        time.sleep(0.05)


def test_the_front_reads_unicode_as_this_python(api_front):
    """pyuni.rs is scripts/gen_pyunicode.py's output for this Python."""
    import importlib.util
    path = os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "gen_pyunicode.py")
    spec = importlib.util.spec_from_file_location("gen_pyunicode", path)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    with open(gen.OUT, encoding="utf-8") as fh:
        assert fh.read() == gen.render(), "run scripts/gen_pyunicode.py"


def test_an_empty_library_is_flasks(env, monkeypatch, tool_guard):
    f = _serve(env, monkeypatch, tool_guard)
    try:
        for path in ("/api/people", "/api/people?q=x", "/api/tags", "/api/collections", "/api/collections/1",
                     "/api/posts?q=%C3%A9t%C3%A9", "/api/authors"):
            status, _, body = native_same(f, path)
            assert status in (200, 404), path
    finally:
        f["handle"].stop()
        f["server"].shutdown()


def test_the_front_follows_ffmpeg_found_while_running(env, monkeypatch, tool_guard, ffmpeg):
    """An ffmpeg installed (or removed) while FeedVlt runs: a video's
    cover URL changes on the front as in the backend, without a restart.
    The fake ffmpeg is never run: only its presence is read."""
    import thumbs
    monkeypatch.setattr(native, "FFMPEG_POLL", 0.05)
    monkeypatch.setattr(thumbs, "ffmpeg_path", lambda: None)
    _fill(db.connect(), env["media"], random.Random(309))
    f = _serve(env, monkeypatch, tool_guard)
    try:
        path = "/api/posts?kind=video&limit=200"
        seen = []
        for found in (None, ffmpeg, None):
            monkeypatch.setattr(thumbs, "ffmpeg_path", lambda found=found: found)
            deadline = time.time() + 10
            while ask(f["front"], "GET", path, API)[2] != ask(f["flask"], "GET", path, API)[2]:
                assert time.time() < deadline, found
                time.sleep(0.05)
            status, _, body = native_same(f, path)
            assert status == 200
            seen.append(body)
        assert seen[0] != seen[1] and seen[0] == seen[2]
    finally:
        f["handle"].stop()
        f["server"].shutdown()


def test_a_write_to_one_table_drops_what_read_it(api_front):
    """The front keeps a value until a table it read is written to (the
    backend's table_versions, #310): a write from outside to each table
    these routes read shows in the next answer, and one to a table they do
    not read leaves them as they were."""
    f = api_front
    plat, aid = f["accounts"][3][:2]
    writes = [
        ("/api/people", "INSERT INTO person_labels(person_id, label, at) VALUES (2, 'from outside', 1)"),
        ("/api/people", "INSERT INTO person_aliases(person_id, alias, at) VALUES (3, 'outside', 1)"),
        ("/api/people", "UPDATE people SET rating = 4 WHERE id = 5"),
        ("/api/people", "INSERT INTO no_sync_people(person_id, at) VALUES (4, 1)"),
        ("/api/people", f"INSERT INTO account_files(path, platform, author_id, handle, at) "
                        f"VALUES ('/y/id', '{plat}', '{aid}', 'from.outside', {NOW + 99})"),
        ("/api/authors", f"INSERT INTO handle_renames(platform, author_id, old, new, at) "
                         f"VALUES ('{plat}', '{aid}', 'a', 'b.outside', {NOW + 999})"),
        ("/api/tags", "UPDATE tags SET color = '#123456' WHERE id = 2"),
        ("/api/tags", "DELETE FROM post_tags WHERE tag_id = 1"),
        ("/api/collections", "UPDATE collections SET name = 'Renamed outside' WHERE id = 1"),
        ("/api/collections", "DELETE FROM media WHERE post_id IN (SELECT post_id FROM collection_posts "
                             "WHERE collection_id = 1)"),
        ("/api/posts?q=outside", "UPDATE posts_fts SET text = 'outside' WHERE rowid = 3"),
        # The account summaries' triggers (account_names, account_bytes):
        # a post under another handle, a media file grown, and every post
        # of an account an alias stands for gone (the alias its own again).
        ("/api/authors", "UPDATE posts SET author_handle = 'moved.outside', posted_at = 7 "
                         "WHERE n = (SELECT MIN(n) FROM posts WHERE author_id IS NOT NULL)"),
        ("/api/people", "UPDATE media SET size = size + 1000 WHERE id = (SELECT m.id FROM media m "
                        "JOIN posts p ON p.id = m.post_id JOIN person_accounts pa ON pa.platform = p.platform "
                        "AND pa.author_id = p.author_id WHERE m.missing = 0 AND m.size IS NOT NULL LIMIT 1)"),
        ("/api/authors", f"DELETE FROM posts WHERE platform = '{f['aliases'][1][0]}' "
                         f"AND author_id = '{f['aliases'][1][2]}'"),
    ]
    sqlite3 = __import__("sqlite3")
    for path, sql in writes:
        first = native_same(f, path)[2]
        other = sqlite3.connect(db._path)
        other.execute(sql)
        other.commit()
        other.close()
        assert native_same(f, path)[2] != first, sql
    before = {p: native_same(f, p)[2] for p in ("/api/people", "/api/tags", "/api/collections", "/api/authors")}
    other = sqlite3.connect(db._path)
    other.execute("DELETE FROM unmatched")
    other.commit()
    other.close()
    assert {p: native_same(f, p)[2] for p in before} == before


# ---------------------------------------------------------------------------
# /api/storage (api_storage.rs): the sizes from the database, the trash total
# as the backend last said it, while the manifests it read are unchanged.
# ---------------------------------------------------------------------------

def storage_native(f, path, headers=API):
    """``path`` through the front, Flask's own, once the front answers it:
    it has the trash total once the backend told it (with an answer of its
    own, a moment before), so the first one may be the backend's."""
    for _ in range(200):
        status, h, body, side = same(f, "GET", path, headers)
        if side == "native":
            return status, h, body
        time.sleep(0.005)
    raise AssertionError(f"{path}: never answered by the front")


def _storage_paths():
    people = [r[0] for r in db.connect().execute("SELECT id FROM people ORDER BY id")]
    return (["/api/storage"] + [f"/api/storage?person={p}" for p in people]
            + ["/api/storage?person=", "/api/storage?person=x", "/api/storage?person=0001",
               "/api/storage?person=99", "/api/storage?person=-1", "/api/storage?person=1&person=2",
               "/api/storage?other=1&person=2", "/api/storage?person=" + "9" * 20])


def test_storage_is_flasks(api_front):
    f = api_front
    for headers in (API, GZ):
        for path in _storage_paths():
            status, _, body = storage_native(f, path, headers)
            assert status == 200, path
    s = _json.loads(storage_native(f, "/api/storage")[2])
    assert s["by_author"] and s["largest"] and s["by_year"][-1]["year"] is None
    status, h, _ = native_same(f, "/api/storage")
    for inm in (h["etag"], f'"x", {h["etag"]}', "*"):
        assert native_same(f, "/api/storage", {**GZ, "If-None-Match": inm})[0] == 304
    # What the front leaves to the backend.
    for headers in ({}, {**API, "Host": "evil.example"}, {**API, "Range": "bytes=0-1"}):
        native_same(f, "/api/storage", headers, side="proxy")
    for path in ("/api/storage?person=%FF", "/api/storage/"):
        assert same(f, "GET", path, API)[3] == "proxy", path
    assert same(f, "HEAD", "/api/storage", API)[3] == "proxy"


def test_storage_follows_every_write(api_front):
    """Decisions, a person linked, and writes from outside to the posts and
    their media: the next answer is Flask's, still the front's own."""
    f = api_front
    paths = _storage_paths()[:7]
    for path in paths:
        storage_native(f, path)
    (plat, post_id), (plat2, post_id2) = f["posts"][5], f["posts"][40]
    conn = http.client.HTTPConnection("127.0.0.1", f["flask"], timeout=10)

    def post(path, body):
        conn.request("POST", path, body=_json.dumps(body), headers={
            "Host": f"localhost:{f['flask']}", "Content-Type": "application/json", **API})
        r = conn.getresponse()
        r.read()
        assert r.status == 200, (path, r.status)

    sqlite3 = __import__("sqlite3")

    def outside(sql):
        other = sqlite3.connect(db._path)
        other.execute(sql)
        other.commit()
        other.close()

    acct = f["accounts"][9]
    steps = [
        lambda: post("/api/review", {"posts": [f"{plat}:{post_id}", f"{plat2}:{post_id2}"], "decision": "keep"}),
        lambda: post("/api/review", {"posts": [f"{plat}:{post_id}"], "decision": None}),
        lambda: post("/api/people", {"name": "Linked", "accounts": [{"platform": acct[0], "id": acct[1]}]}),
        lambda: outside(f"UPDATE posts SET posted_at = COALESCE(posted_at, {NOW}) - 400 * 86400 "
                        f"WHERE id = '{plat2}:{post_id2}'"),
        lambda: outside(f"UPDATE posts SET kind = 'text', author_id = NULL WHERE id = '{plat}:{post_id}'"),
        lambda: outside("UPDATE media SET missing = 1 WHERE id IN (SELECT id FROM media ORDER BY size DESC LIMIT 3)"),
        lambda: outside("UPDATE media SET size = COALESCE(size, 0) + 100000, missing = 0 WHERE id = 7"),
        lambda: outside(f"INSERT INTO account_aliases(platform, alias_id, author_id) "
                        f"VALUES ('{f['accounts'][4][0]}', '{f['accounts'][9][1]}', '{f['accounts'][4][1]}')"),
        lambda: outside(f"DELETE FROM posts WHERE platform = '{acct[0]}' AND author_id = '{acct[1]}'"),
    ]
    for k, step in enumerate(steps):
        before = {p: native_same(f, p)[2] for p in paths}
        step()
        after = {p: native_same(f, p)[2] for p in paths + ["/api/storage?person=6"]}
        assert {p: after[p] for p in paths} != before, k
    # One that changes nothing here: the same answers, still the front's.
    before = {p: native_same(f, p)[2] for p in paths}
    post("/api/new/mute", {"person": 1, "muted": True})
    assert {p: native_same(f, p)[2] for p in paths} == before
    conn.close()


def test_storage_follows_the_trash(front):
    """The trash total: right after a delete, a restore, a file gone from the
    trash by hand (seen by the Trash page) and an empty, the front's answer
    is Flask's."""
    f = front
    conn = http.client.HTTPConnection("127.0.0.1", f["flask"], timeout=10)

    def call(method, path, body=None, port=None):
        c = http.client.HTTPConnection("127.0.0.1", port or f["flask"], timeout=10)
        c.request(method, path, body=_json.dumps(body) if body is not None else None, headers={
            "Host": f"localhost:{port or f['flask']}", "Content-Type": "application/json", **API})
        r = c.getresponse()
        data = r.read()
        c.close()
        assert r.status == 200, (path, r.status, data[:200])
        return _json.loads(data)

    def trash_of():
        return _json.loads(same(f, "GET", "/api/storage", API)[2])["trash"]

    storage_native(f, "/api/storage")
    posts = [r[0] for r in db.connect().execute("SELECT id FROM posts ORDER BY id")]
    call("POST", "/api/delete", {"posts": posts[:2]})
    after_delete = trash_of()                      # either side: the front's only if told already
    assert after_delete["files"] > 0
    storage_native(f, "/api/storage")
    # A file taken out of the trash by hand: the Trash page measures it, and
    # the next Storage counts it without, through the front too.
    os.remove(__import__("trash")._load(f["env"]["roots"][0])[0][0]["to"])
    assert trash_of() == after_delete              # not measured yet: as the manifest recorded it
    call("GET", "/api/trash/items", port=f["front"])
    assert trash_of()["files"] == after_delete["files"] - 1
    storage_native(f, "/api/storage")
    os.remove(__import__("trash")._load(f["env"]["roots"][0])[0][1]["to"])
    call("POST", "/api/trash/check", {}, port=f["front"])
    assert trash_of()["files"] == after_delete["files"] - 2
    storage_native(f, "/api/storage")
    keys = [e["key"] for e in call("GET", "/api/trash/items")["entries"]]
    call("POST", "/api/trash/restore", {"keys": keys[-1:]})
    trash_of()
    storage_native(f, "/api/storage")
    call("POST", "/api/trash/empty", {})
    assert trash_of() == {"files": 0, "bytes": 0}
    assert _json.loads(storage_native(f, "/api/storage")[2])["trash"] == {"files": 0, "bytes": 0}
    conn.close()
