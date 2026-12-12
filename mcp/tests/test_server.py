"""The MCP server's tools against a fake FeedVault on 127.0.0.1 (a free port).

No real FeedVault, no network beyond this machine: each test sets the fake
server's answers, calls a tool, and checks the request it sent.
"""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import anyio
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

PERSON = {
    "id": 3, "name": "Some Body", "aliases": ["Somebody Else"], "notes": "", "gender": "", "country": "",
    "labels": [], "rating": None, "count": 900, "bytes": 1, "newest": 1, "no_sync": False, "avatar": None,
    "accounts": [
        {"platform": "instagram", "id": "123", "handle": "somebody", "name": "Some Body", "count": 800,
         "aliases": ["somebody"], "url": "https://www.instagram.com/somebody/", "bytes": 1, "newest": 1,
         "handles": [{"handle": "somebody", "first": 1, "last": 2}, {"handle": "some.old", "first": 0, "last": 1}],
         "names": [], "person": {"id": 3, "name": "Some Body"}, "no_sync": False},
        {"platform": "twitter", "id": "99", "handle": "sb_x", "name": "SB", "count": 100, "aliases": [],
         "url": None, "handles": [], "names": [], "person": None, "no_sync": False},
    ],
}
OTHER = {"id": 5, "name": "The Band", "aliases": [], "accounts": [], "count": 0}
LINK = {"id": 12, "url": "https://www.patreon.com/somebody", "title": "", "notes": "", "site": "patreon.com",
        "kind": "social", "label": "Patreon", "people": [], "position": None, "created_at": 1,
        "download_at": None, "downloaded_at": None}


class Fake:
    def __init__(self):
        self.requests = []
        self.answers = {}

    def answer(self, method, path, body, status=200):
        self.answers[(method, path)] = (status, body)


@pytest.fixture
def fake(monkeypatch):
    state = Fake()

    class Handler(BaseHTTPRequestHandler):
        def _serve(self):
            u = urlsplit(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            state.requests.append({
                "method": self.command, "path": u.path, "query": parse_qs(u.query),
                "headers": {k.lower(): v for k, v in self.headers.items()}, "body": json.loads(raw) if raw else None,
            })
            status, body = state.answers.get((self.command, u.path), (404, {"ok": False, "error": "not found"}))
            if callable(body):
                status, body = body(state.requests[-1])
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if 300 <= status < 400:  # back to this same server: a follow would show as a second request
                self.send_header("Location", "/api/elsewhere")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = _serve

        def log_message(self, *a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = httpd.server_address[1]
    assert port not in (3380, 3389)
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    monkeypatch.setenv("FEEDVAULT_URL", f"http://127.0.0.1:{port}")
    # A proxy in the environment must not be used.
    monkeypatch.setenv("http_proxy", "http://10.255.255.1:9")
    monkeypatch.setenv("HTTP_PROXY", "http://10.255.255.1:9")
    yield state
    httpd.shutdown()
    httpd.server_close()


def last(fake):
    return fake.requests[-1]


# --- loopback guard --------------------------------------------------------


@pytest.mark.parametrize("url, want", [
    ("", "http://127.0.0.1:3380"),
    ("http://127.0.0.1:3380", "http://127.0.0.1:3380"),
    ("http://localhost:4000/", "http://localhost:4000"),
    ("http://[::1]:3380", "http://[::1]:3380"),
    ("http://127.1.2.3:3380", "http://127.1.2.3:3380"),
])
def test_base_url_accepts_loopback(url, want):
    assert server.base_url(url) == want


@pytest.mark.parametrize("url", [
    "http://192.168.1.5:3380", "http://example.com:3380", "http://10.0.0.1", "http://0.0.0.0:3380",
    "https://127.0.0.1:3380", "ftp://127.0.0.1", "http://user:pw@127.0.0.1:3380", "http://127.0.0.1:3380/api",
    "http://localhost.example.com:3380", "http://[::ffff:8.8.8.8]:3380", "http://127.0.0.1:99999",
])
def test_base_url_refuses_others(url):
    with pytest.raises(ValueError):
        server.base_url(url)


def test_a_tool_refuses_a_remote_url(monkeypatch):
    monkeypatch.setenv("FEEDVAULT_URL", "http://203.0.113.7:3380")
    with pytest.raises(ValueError):
        server.library_stats()


def test_main_refuses_a_remote_url(monkeypatch):
    monkeypatch.setenv("FEEDVAULT_URL", "http://example.com")
    monkeypatch.setattr(server.mcp, "run", lambda *a: pytest.fail("served"))
    with pytest.raises(SystemExit, match="loopback"):
        server.main()


def test_redirects_are_not_followed(fake):
    def redirect(req):
        return 302, {"ok": False}
    fake.answer("GET", "/api/stats", redirect)
    with pytest.raises(ToolError):
        server.library_stats()
    assert len(fake.requests) == 1


def test_not_running(monkeypatch):
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    monkeypatch.setenv("FEEDVAULT_URL", f"http://127.0.0.1:{port}")
    with pytest.raises(ToolError, match="not reachable"):
        server.library_stats()


# --- every request ---------------------------------------------------------


def test_header_and_host(fake):
    fake.answer("GET", "/api/stats", {"posts": 3})
    assert server.library_stats() == {"posts": 3}
    r = last(fake)
    assert r["headers"]["x-feedvault"] == "1"
    assert r["headers"]["host"].startswith("127.0.0.1:")


def test_error_answer_is_a_tool_error(fake):
    fake.answer("GET", "/api/people/7", {"ok": False, "error": "not found"}, 404)
    with pytest.raises(ToolError, match="404: not found"):
        server.get_person(7)


# --- posts -----------------------------------------------------------------


def test_search_posts(fake):
    fake.answer("GET", "/api/people", [PERSON, OTHER])
    fake.answer("GET", "/api/posts", {"total": 1, "posts": [{
        "id": "instagram:C8x", "platform": "instagram", "post_id": "C8x", "url": "u", "kind": "image",
        "author": {"id": "123", "handle": "somebody", "name": "Some Body"}, "posted_at": 1, "saved_at": 2,
        "text": "x" * 500, "stats": {}, "media_count": 1, "bytes": 9, "cover": {}, "missing": False,
        "decision": None, "tags": ["a"]}]})
    out = server.search_posts(q="beach", person="some body", platform="instagram", limit=500)
    assert last(fake)["query"] == {"q": ["beach"], "person": ["3"], "platform": ["instagram"], "limit": ["100"]}
    p = out["posts"][0]
    assert out["total"] == 1 and p["author"] == "somebody" and len(p["text"]) == 301
    assert "cover" not in p and "bytes" not in p


def test_search_posts_by_id_only(fake):
    fake.answer("GET", "/api/posts", {"total": 0, "posts": []})
    server.search_posts(person=3)
    assert last(fake)["query"] == {"person": ["3"], "limit": ["20"]}
    assert len(fake.requests) == 1


def test_get_post(fake):
    fake.answer("GET", "/api/posts/twitter/1%3A2", {
        "id": "twitter:1:2", "platform": "twitter", "author": {"id": "1", "handle": "h", "name": "n"},
        "text": "t", "media": [{"id": 1, "idx": 1, "kind": "image", "url": "/media/1", "thumb_url": "x",
                                "size": 3, "missing": False}],
        "collections": [{"id": 3, "name": "Moodboard"}], "source": {"tool": "gallery-dl", "meta_path": "/x"}})
    # The fake server sees the path unquoted by nothing: check what was sent.
    out = server.get_post("twitter:1:2")
    assert last(fake)["path"] == "/api/posts/twitter/1%3A2"
    assert out["collections"] == ["Moodboard"] and out["tool"] == "gallery-dl"
    assert out["media"] == [{"idx": 1, "kind": "image", "url": "/media/1", "missing": False}]
    with pytest.raises(ToolError):
        server.get_post("nocolon")


# --- people ----------------------------------------------------------------


def test_list_people(fake):
    fake.answer("GET", "/api/people", [PERSON, OTHER])
    out = server.list_people()
    assert last(fake)["query"] == {}
    assert out[0] == {"id": 3, "name": "Some Body", "aliases": ["Somebody Else"], "count": 900,
                      "accounts": {"instagram": ["somebody"], "twitter": ["sb_x"]}}
    # The search is FeedVault's (GET /api/people?q=): the tool passes q on and shows what comes back.
    fake.answer("GET", "/api/people", [PERSON])
    assert [p["id"] for p in server.list_people("  SOME.OLD ")] == [3]
    assert last(fake)["query"] == {"q": ["SOME.OLD"]}
    fake.answer("GET", "/api/people", [])
    assert server.list_people("nobody") == []
    n = len(fake.requests)
    with pytest.raises(ToolError, match="at most 200"):
        server.list_people("x" * 201)
    assert len(fake.requests) == n


def test_get_person(fake):
    fake.answer("GET", "/api/people/3", {**PERSON, "links": [{**LINK, "download_at": 5, "downloaded_at": None}]})
    out = server.get_person(3)
    assert last(fake)["method"] == "GET"
    assert out["accounts"][0] == {"platform": "instagram", "id": "123", "handle": "somebody",
                                  "url": "https://www.instagram.com/somebody/", "count": 800,
                                  "old_handles": ["some.old"]}
    assert out["links"][0]["download"] == "todo"
    assert "avatar" not in out and "bytes" not in out


def test_get_person_by_name(fake):
    fake.answer("GET", "/api/people", [PERSON, OTHER])
    fake.answer("GET", "/api/people/5", {**OTHER, "links": []})
    assert server.get_person("the band")["id"] == 5
    assert fake.requests[-2]["query"] == {"q": ["the band"]}
    with pytest.raises(ToolError, match="no person"):
        server.get_person("nobody")


def test_create_person(fake):
    fake.answer("POST", "/api/people", {"ok": True, "person": {**OTHER, "id": 8, "name": "New One"}, "sources": []})
    assert server.create_person("New One")["id"] == 8
    assert last(fake)["body"] == {"name": "New One"}


@pytest.mark.parametrize("url, body", [
    ("https://x.com/somebody", {"target": "https://x.com/somebody", "person": 3}),
    ("@some.body", {"target": "@some.body", "person": 3, "tool": "instaloader"}),
    ("somebody", {"target": "somebody", "person": 3, "tool": "instaloader"}),
])
def test_add_profile(fake, url, body):
    fake.answer("POST", "/api/sources", {"ok": True, "source": {
        "id": 4, "tool": "gallery-dl", "platform": "twitter", "target": url, "url": url, "folder": "/a",
        "person": {"id": 3, "name": "Some Body"}, "options": {}, "profile_only": False}})
    out = server.add_profile(3, url)
    assert last(fake)["body"] == body
    assert out["id"] == 4 and out["person"] == {"id": 3, "name": "Some Body"} and "options" not in out


def test_sync_person(fake):
    fake.answer("POST", "/api/people/3/sync", {"ok": True, "sources": 2, "skipped": 0, "errors": [],
                                               "not_synced": 0, "profile_only": 0,
                                               "jobs": [{"id": 9, "kind": "yt-dlp-sync", "state": "queued",
                                                         "params": {"source": "4"}, "argv": ["yt-dlp"]}]})
    out = server.sync_person(3)
    assert last(fake)["method"] == "POST" and out["jobs"][0]["source"] == "4"
    assert "argv" not in out["jobs"][0]


def test_list_jobs(fake):
    fake.answer("GET", "/api/jobs", {"running": 1, "queued": 0, "new": 2, "unsorted_links": 3,
                                     "download_links": 0, "sync_all": None,
                                     "jobs": [{"id": i, "kind": "k", "state": "done", "argv": []} for i in range(30)]})
    out = server.list_jobs()
    assert len(out["jobs"]) == 20 and out["unsorted_links"] == 3 and "argv" not in out["jobs"][0]


# --- links -----------------------------------------------------------------


def test_list_links(fake):
    fake.answer("GET", "/api/links", {"links": [LINK], "sites": [], "total": 40, "matched": 7})
    out = server.list_links(person="none", q="pat", site="patreon.com", download="todo", limit=1, offset=3)
    assert last(fake)["query"] == {"person": ["none"], "q": ["pat"], "site": ["patreon.com"], "download": ["todo"],
                                   "limit": ["1"], "offset": ["3"]}
    assert out["total"] == 7 and out["links"] == [{"id": 12, "url": LINK["url"], "title": "",
                                                   "site": "patreon.com", "kind": "social", "people": []}]
    server.list_links()
    assert last(fake)["query"] == {"limit": ["200"]}
    server.list_links(person=3, limit=10**6, offset=-5)
    assert last(fake)["query"] == {"person": ["3"], "limit": ["5000"]}
    # An answer with no "matched" (an older FeedVault, which pages nothing): counted and cut here.
    fake.answer("GET", "/api/links", {"links": [LINK, {**LINK, "id": 13}], "sites": []})
    out = server.list_links(limit=1)
    assert out["total"] == 2 and [x["id"] for x in out["links"]] == [12]


def test_add_links(fake):
    def answer(req):
        url = req["body"]["url"]
        if "taken" in url:
            return 409, {"ok": False, "error": "that link is saved already", "id": 12,
                         "link": {**LINK, "people": [{"id": 5, "name": "The Band"}]}}
        if "bad" in url:
            return 400, {"ok": False, "error": "not a link"}
        return 200, {"ok": True, "link": {**LINK, "id": 20, "url": url, "people": [{"id": 3, "name": "Some Body"}]}}
    fake.answer("POST", "/api/links", answer)
    out = server.add_links(["https://a.example/new", "https://a.example/taken", "bad"], person=3, download=True)
    bodies = [r["body"] for r in fake.requests]
    assert bodies[0] == {"url": "https://a.example/new", "download": True, "person": 3}
    assert out["saved"][0]["id"] == 20
    assert out["already_saved"] == [{"url": "https://a.example/taken", "id": 12,
                                     "people": [{"id": 5, "name": "The Band"}]}]
    assert out["failed"] == [{"url": "bad", "error": "not a link"}]


def test_add_links_to_no_one(fake):
    fake.answer("POST", "/api/links", {"ok": True, "link": LINK})
    server.add_links(["https://www.patreon.com/somebody"])
    assert last(fake)["body"] == {"url": "https://www.patreon.com/somebody", "download": False}


def test_assign_links(fake):
    fake.answer("POST", "/api/links/assign", {"ok": True, "moved": 1, "skipped": [13], "links": [LINK]})
    out = server.assign_links([12, 13], person=3)
    assert last(fake)["body"] == {"ids": [12, 13], "person": 3, "if_person": None}
    assert out["moved"] == 1 and out["skipped"] == [13]
    server.assign_links([12], people=[3, 5], only_if_unsorted=False)
    assert last(fake)["body"] == {"ids": [12], "people": [3, 5]}
    with pytest.raises(ToolError):
        server.assign_links([12], person=3, people=[5])
    with pytest.raises(ToolError):
        server.assign_links([12])


# --- the MCP side ----------------------------------------------------------


def test_tools_listed():
    tools = anyio.run(server.mcp.list_tools)
    names = {t.name for t in tools}
    assert names == {"search_posts", "get_post", "list_people", "get_person", "list_links", "add_links",
                     "assign_links", "create_person", "add_profile", "sync_person", "list_jobs", "library_stats",
                     "list_profile_effects", "get_profile_effect", "save_profile_effect", "set_profile_effect",
                     "list_backgrounds", "get_background", "save_background", "set_background"}
    assert not any(n.startswith(("delete", "trash")) for n in names)


def test_call_through_mcp(fake):
    fake.answer("GET", "/api/stats", {"posts": 7})
    result = anyio.run(server.mcp.call_tool, "library_stats", {})
    assert not result.is_error
    assert json.loads(result.content[0].text) == {"posts": 7}
