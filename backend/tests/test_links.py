"""Links (links.py): any web address, optionally tied to a person, never fetched."""
import json
import socket
import sqlite3
import urllib.request

import pytest

from conftest import H

import db
import links
import userdata


def get(client, url, status=200):
    r = client.get(url, headers=H)
    assert r.status_code == status, r.get_json()
    return r.get_json()


def post(client, url, body, status=200):
    r = client.post(url, json=body, headers=H)
    assert r.status_code == status, r.get_json()
    return r.get_json()


def delete(client, url, status=200):
    r = client.delete(url, headers=H)
    assert r.status_code == status, r.get_json()
    return r.get_json()


def person(client, name):
    return post(client, "/api/people", {"name": name})["person"]["id"]


def add(client, url, status=200, **body):
    return post(client, "/api/links", {"url": url, **body}, status)


def urls(client, query=""):
    return [x["url"] for x in get(client, f"/api/links{query}")["links"]]


@pytest.fixture
def no_network(monkeypatch):
    """Any attempt to reach the network fails the test (the tool guard
    refuses it too; this says why here)."""
    def refuse(*a, **k):
        raise AssertionError("links must never be fetched")
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


# ---------------------------------------------------------------------------
# Cleaning and derived fields
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw, clean", [
    ("https://Example.COM/", "https://example.com"),
    ("  https://linktr.ee/somebody \n", "https://linktr.ee/somebody"),
    ("HTTPS://www.Patreon.com:443/Somebody?a=1#top", "https://www.patreon.com/Somebody?a=1#top"),
    ("http://example.com:80/", "http://example.com"),
    ("http://example.com:8080/", "http://example.com:8080"),
    ("https://example.com/path/", "https://example.com/path/"),           # only a bare host loses its slash
    ("https://example.com/?q=1", "https://example.com/?q=1"),
    ("http://[::1]:3000/x", "http://[::1]:3000/x"),
    ("https://example.com./a", "https://example.com/a"),
])
def test_clean_url_normalizes(raw, clean):
    assert links.clean_url(raw) == clean


@pytest.mark.parametrize("raw, clean", [
    ("https://www.tiktok.com/@smeepies?_r=1&_t=ZT-94e14uZEVsz", "https://www.tiktok.com/@smeepies"),
    ("https://vm.tiktok.com/@a/video/1?is_from_webapp=1&sender_device=pc&is_copy_url=1&lang=en&q=x",
     "https://vm.tiktok.com/@a/video/1?q=x"),
    ("https://www.instagram.com/alice.example?igsh=AbCd%3D%3D&utm_source=qr", "https://www.instagram.com/alice.example"),
    ("https://www.instagram.com/p/C8xYz/?img_index=2&hl=fr", "https://www.instagram.com/p/C8xYz/"),
    ("https://www.instagram.com/alice/?igshid=x", "https://www.instagram.com/alice/"),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&si=AbC&t=42", "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42"),
    ("https://youtube.com/playlist?list=PL1&feature=shared&pp=ygU", "https://youtube.com/playlist?list=PL1"),
    ("https://youtu.be/dQw4w9WgXcQ?si=AbC", "https://youtu.be/dQw4w9WgXcQ"),
    ("https://x.com/someone/status/1?s=20&t=AbC", "https://x.com/someone/status/1"),
    ("https://twitter.com/someone?ref_src=twsrc%5Egoogle", "https://twitter.com/someone"),
    ("https://open.spotify.com/artist/1?si=AbC&nd=1", "https://open.spotify.com/artist/1"),
    ("https://m.facebook.com/someone?mibextid=ZbWKwL&rdid=x&share_url=y", "https://m.facebook.com/someone"),
    ("https://example.com/a?utm_source=x&id=7&UTM_Medium=y&fbclid=z#top", "https://example.com/a?id=7#top"),
    ("https://example.com/?gclid=1&dclid=2&msclkid=3&mc_cid=4&mc_eid=5&_hsenc=6&_hsmi=7&ref_url=8",
     "https://example.com"),                                                # the bare host's slash goes too
    ("https://example.com/?utm_source=x#top", "https://example.com/#top"),
    ("https://example.com/a?b=2&utm_campaign=x&a=1", "https://example.com/a?b=2&a=1"),   # order kept
    ("https://example.com/a?q=%20x+y&utm_term=z", "https://example.com/a?q=%20x+y"),     # written as it was
    ("https://example.com/a?a=1&&b=2", "https://example.com/a?a=1&&b=2"),   # nothing to drop: untouched
    # What a site adds is dropped on that site only: a t, si or lang elsewhere means something.
    ("https://example.com/video?t=42&si=1&lang=en&s=2&hl=fr", "https://example.com/video?t=42&si=1&lang=en&s=2&hl=fr"),
    ("https://www.youtube.com/watch?v=abc&t=42&lang=en", "https://www.youtube.com/watch?v=abc&t=42&lang=en"),
])
def test_clean_url_drops_tracking_parameters(raw, clean):
    assert links.clean_url(raw) == clean


@pytest.mark.parametrize("raw", [
    None, 3, "", "   ", "example.com", "//example.com", "javascript:alert(1)", "JaVaScRiPt:alert(1)",
    "javascript://example.com/%0Aalert(1)", "data:text/html,<script>alert(1)</script>", "file:///etc/passwd",
    "ftp://example.com", "vbscript:msgbox(1)", "https://user:pw@example.com/", "https://user@example.com",
    "https://example.com@evil.com", "https://", "https:///path", "https://exa mple.com",
    "https://example.com/a b", "https://example.com/\x00", "https://example.com/a\tb", "http://example.com\\@evil.com",
    "https://example.com:port/", "https://%65vil.com/", "https://<script>/", "http://[not-ipv6]/",
    "https://example.com/" + "a" * links.MAX_URL, "https://example.com/\ud800",
])
def test_clean_url_refuses(raw):
    assert links.clean_url(raw) is None


@pytest.mark.parametrize("url, site, kind", [
    ("https://www.patreon.com/somebody", "patreon.com", "social"),
    ("https://linktr.ee/somebody", "linktr.ee", "social"),
    ("https://m.youtube.com/@somebody", "youtube.com", "social"),
    ("https://youtu.be/abc", "youtu.be", "social"),
    ("https://x.com/somebody", "x.com", "social"),
    ("https://bsky.app/profile/somebody", "bsky.app", "social"),
    ("https://discord.gg/abcdef", "discord.gg", "social"),
    ("https://somebody.substack.com/p/an-interview", "substack.com", "other"),
    ("https://www.bbc.co.uk/news/1", "bbc.co.uk", "other"),
    ("https://somebody.example", "somebody.example", "other"),
    ("http://192.168.1.2:8080/", "192.168.1.2", "other"),
    ("https://m.co/a", "m.co", "other"),                     # a short host keeps its name
    ("https://www.example/a", "www.example", "other"),
])
def test_site_and_kind(url, site, kind):
    assert (links.site(url), links.kind(url)) == (site, kind)


def test_kind_is_never_stored(env):
    cols = [r[1] for r in db.connect().execute("PRAGMA table_info(links)")]
    assert cols == ["id", "url", "title", "notes", "created_at", "download_at", "downloaded_at"]
    cols = [r[1] for r in db.connect().execute("PRAGMA table_info(link_people)")]
    assert cols == ["link_id", "person_id", "position", "tied_at"]


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------

def test_create_edit_delete(client, no_network):
    pid = person(client, "Alice")
    r = add(client, " https://WWW.Patreon.com/alice/ ", title="  Alice's\n Patreon ", notes="tiers", person=pid)
    link = r["link"]
    assert link["url"] == "https://www.patreon.com/alice/" and link["title"] == "Alice's Patreon"
    assert (link["site"], link["kind"], link["notes"]) == ("patreon.com", "social", "tiers")
    assert link["people"] == [{"id": pid, "name": "Alice"}] and link["position"] is None
    assert get(client, f"/api/people/{pid}")["links"][0]["position"] == 1

    r = post(client, f"/api/links/{link['id']}", {"title": "Patreon", "notes": "", "person": None})
    assert (r["link"]["title"], r["link"]["notes"], r["link"]["people"], r["link"]["position"]) == \
        ("Patreon", "", [], None)
    r = post(client, f"/api/links/{link['id']}", {"url": "https://alice.example/about"})
    assert (r["link"]["url"], r["link"]["kind"], r["link"]["title"]) == ("https://alice.example/about", "other", "Patreon")

    delete(client, f"/api/links/{link['id']}")
    assert urls(client) == []
    assert delete(client, f"/api/links/{link['id']}", 404)["error"] == "no such link"
    post(client, f"/api/links/{link['id']}", {"title": "x"}, 404)


def test_bad_bodies(client):
    pid = person(client, "Alice")
    for body in ({}, {"url": "javascript:alert(1)"}, {"url": "https://x.com/a", "title": 3},
                 {"url": "https://x.com/a", "title": "t" * (links.MAX_TITLE + 1)},
                 {"url": "https://x.com/a", "notes": "n" * (links.MAX_NOTES + 1)},
                 {"url": "https://x.com/a", "person": "1"}, {"url": "https://x.com/a", "person": True},
                 {"url": "https://x.com/a", "person": pid + 100}, {"url": "https://x.com/a", "person": 2**70},
                 {"url": "https://x.com/a", "people": pid}, {"url": "https://x.com/a", "people": [pid, "1"]},
                 {"url": "https://x.com/a", "people": [pid, pid + 100]}, {"url": "https://x.com/a", "people": None},
                 {"url": "https://x.com/a", "people": [pid], "person": pid},
                 {"url": "https://x.com/a", "people": list(range(links.MAX_PEOPLE + 1))}):
        assert post(client, "/api/links", body, 400)["ok"] is False
    lid = add(client, "https://x.com/a")["link"]["id"]
    post(client, f"/api/links/{lid}", {}, 400)
    post(client, f"/api/links/{lid}", {"url": "data:text/html,x"}, 400)
    post(client, f"/api/links/{lid}", {"person": pid + 100}, 400)
    post(client, f"/api/links/{lid}", {"people": [pid + 100]}, 400)
    post(client, f"/api/links/{lid}", {"people": [pid], "person": None}, 400)
    assert get(client, "/api/links?kind=nope", 400)["ok"] is False
    get(client, "/api/links?q=" + "q" * (links.MAX_QUERY + 1), 400)
    assert urls(client) == ["https://x.com/a"]


@pytest.mark.parametrize("raw", ["[]", '["https://x.com/a"]', '"https://x.com/a"', "3", "true", "null"])
def test_a_body_that_is_not_an_object_is_a_400(client, raw):
    pid = person(client, "Alice")
    lid = add(client, "https://x.com/a", person=pid)["link"]["id"]
    for url in ("/api/links", f"/api/links/{lid}", f"/api/people/{pid}/links/order", "/api/links/assign",
                "/api/links/delete", "/api/links/add-person", "/api/links/remove-person"):
        r = client.post(url, data=raw, headers={**H, "Content-Type": "application/json"})
        assert r.status_code == 400, (url, raw, r.status_code)
        body = r.get_json()
        assert body["ok"] is False
        if raw != "null":                      # no body to speak of: the fields' own errors
            assert body["error"] == "the body must be a JSON object"
    [link] = get(client, "/api/links")["links"]
    assert (link["url"], link["title"], link["people"][0]["id"]) == ("https://x.com/a", "", pid)


def test_duplicate_url_is_a_409_with_the_existing_id(client):
    first = add(client, "https://linktr.ee/alice")["link"]["id"]
    r = add(client, "HTTPS://LINKTR.EE/alice", 409)
    assert r == {"ok": False, "error": "that link is saved already", "id": first,
                 "link": {k: v for k, v in get(client, "/api/links")["links"][0].items() if k != "suggested"}}
    assert r["link"]["id"] == first and r["link"]["people"] == []
    other = add(client, "https://linktr.ee/bob")["link"]["id"]
    assert post(client, f"/api/links/{other}", {"url": "https://linktr.ee/alice"}, 409)["id"] == first
    post(client, f"/api/links/{first}", {"url": "https://linktr.ee/alice/"})       # its own URL, changed
    post(client, f"/api/links/{first}", {"url": "https://linktr.ee/alice/"})       # unchanged: fine


def test_a_link_saved_again_with_tracking_is_the_same_link(client):
    """Add, the quick add and an edit all clean through clean_url: the
    address shared with ?_r=…&_t=… is the link saved already."""
    lid = add(client, "https://www.tiktok.com/@smeepies?_r=1&_t=ZT-94e14uZEVsz")["link"]["id"]
    assert urls(client) == ["https://www.tiktok.com/@smeepies"]
    assert add(client, "https://www.tiktok.com/@smeepies?_t=other", 409)["id"] == lid
    other = add(client, "https://example.com/a")["link"]["id"]
    assert post(client, f"/api/links/{other}", {"url": "https://example.com/b?utm_source=x"})["link"]["url"] \
        == "https://example.com/b"


def test_duplicate_409_names_the_person_it_is_tied_to(client):
    alice = person(client, "Alice")
    first = add(client, "https://alice.example/shop", person=alice, title="Shop")["link"]
    r = add(client, "https://alice.example/shop", 409, person=None, title="again")
    assert r["link"] == first
    assert r["link"]["people"] == [{"id": alice, "name": "Alice"}]
    other = add(client, "https://bob.example")["link"]["id"]
    r = post(client, f"/api/links/{other}", {"url": "https://alice.example/shop"}, 409)
    assert (r["id"], r["link"]["people"][0]["name"]) == (first["id"], "Alice")


# ---------------------------------------------------------------------------
# Recent people (the quick-add's picker)
# ---------------------------------------------------------------------------

@pytest.fixture
def clock(monkeypatch):
    """The links routes' clock (app._link_now), moved by hand."""
    import app
    now = [1_000_000]
    monkeypatch.setattr(app, "_link_now", lambda: now[0])
    return now


def recent(client, query=""):
    return [(x["name"], x["at"]) for x in get(client, f"/api/people/recent-links{query}")["people"]]


def test_recent_people_by_when_a_link_was_given(client, clock):
    alice, bob, cleo = person(client, "Alice"), person(client, "Bob"), person(client, "Cleo")
    person(client, "Dan")                                   # no link: never listed
    assert recent(client) == []
    add(client, "https://alice.example/1", person=alice)
    clock[0] += 10
    add(client, "https://bob.example", person=bob)
    clock[0] += 10
    add(client, "https://untied.example")                   # no one: counts for no one
    loose = add(client, "https://loose.example")["link"]["id"]
    clock[0] += 10
    add(client, "https://alice.example/2", person=alice)    # Alice again: her latest counts
    assert recent(client) == [("Alice", 1_000_030), ("Bob", 1_000_010)]

    # A link given later counts from then, not from when it was saved.
    clock[0] += 10
    post(client, f"/api/links/{loose}", {"person": cleo})
    assert recent(client)[0] == ("Cleo", 1_000_040)
    # An edit that keeps its person changes nothing.
    clock[0] += 10
    post(client, f"/api/links/{loose}", {"person": cleo, "title": "renamed"})
    assert recent(client)[0] == ("Cleo", 1_000_040)
    # Untied again: Cleo has no link left, so she is gone from the list.
    post(client, f"/api/links/{loose}", {"person": None})
    assert recent(client) == [("Alice", 1_000_030), ("Bob", 1_000_010)]
    assert tied(loose) == (None, None, None)

    assert recent(client, "?limit=1") == [("Alice", 1_000_030)]
    # A limit out of range is kept in it, one that is not a number is the default.
    assert len(recent(client, "?limit=0")) == 1
    assert len(recent(client, "?limit=999")) == 2
    assert len(recent(client, "?limit=x")) == 2


def test_recent_people_default_is_ten(client, clock):
    for n in range(12):
        clock[0] += 1
        add(client, f"https://p{n}.example", person=person(client, f"P{n}"))
    assert [name for name, _ in recent(client)] == [f"P{n}" for n in range(11, 1, -1)]


def test_recent_people_forget_a_deleted_person(client, clock):
    alice, bob = person(client, "Alice"), person(client, "Bob")
    add(client, "https://alice.example", person=alice)
    clock[0] += 1
    lid = add(client, "https://bob.example", person=bob)["link"]["id"]
    delete(client, f"/api/people/{bob}")
    assert recent(client) == [("Alice", 1_000_000)]
    assert tied(lid) == (None, None, None)


def test_tied_at_survives_a_restore(env, client, clock):
    data = str(env["tmp"] / "data")
    alice, bob = person(client, "Alice"), person(client, "Bob")
    lid = add(client, "https://a.example")["link"]["id"]
    add(client, "https://b.example", person=bob)
    clock[0] += 100
    post(client, f"/api/links/{lid}", {"person": alice})
    conn = db.connect()
    for name in ("people", "links"):
        userdata.export(conn, name, data)
    with conn:
        conn.execute("DELETE FROM links")
    assert conn.execute("SELECT COUNT(*) FROM link_people").fetchone()[0] == 0     # with their links
    assert userdata.load(conn, "links", data) == 2
    assert recent(client) == [("Alice", 1_000_100), ("Bob", 1_000_000)]


def test_restore_from_a_file_without_tied_at(env, client):
    data = str(env["tmp"] / "data")
    (env["tmp"] / "data" / "userdata").mkdir(parents=True, exist_ok=True)
    with open(userdata.path(data, "links"), "w") as f:
        json.dump({"version": 1, "rows": [
            {"url": "https://a.example", "person": "Alice", "created_at": 50},
            {"url": "https://b.example", "person": "Bob", "created_at": 70, "tied_at": "soon"},
            {"url": "https://c.example", "person": None, "created_at": 90, "tied_at": 95},
        ]}, f)
    conn = db.connect()
    assert userdata.load(conn, "links", data) == 3
    assert recent(client) == [("Bob", 70), ("Alice", 50)]
    assert tied(find("https://c.example")) == (None, None, None)


def test_migration_counts_a_tied_link_from_when_it_was_saved(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "old.db"))
    for migrate in db.MIGRATIONS[:22]:
        migrate(conn)
    conn.execute("INSERT INTO people(id, name, created_at) VALUES (1, 'Alice', 0)")
    conn.execute("INSERT INTO links(url, person_id, position, created_at) VALUES ('https://a.example', 1, 1, 42)")
    conn.execute("INSERT INTO links(url, created_at) VALUES ('https://b.example', 43)")
    db.MIGRATIONS[22](conn)
    assert conn.execute("SELECT url, tied_at FROM links ORDER BY id").fetchall() == [
        ("https://a.example", 42), ("https://b.example", None)]


def test_filters(client):
    alice, bob = person(client, "Alice"), person(client, "Bob")
    add(client, "https://www.patreon.com/alice", person=alice, title="Support")
    add(client, "https://alice.example", person=alice, notes="her shop")
    add(client, "https://x.com/bob", person=bob)
    add(client, "https://news.example/an-interview-with_bob", title="Interview")
    add(client, "https://discord.gg/abc")

    assert len(urls(client)) == 5
    assert urls(client, "?kind=social") == ["https://discord.gg/abc", "https://x.com/bob", "https://www.patreon.com/alice"]
    assert urls(client, "?kind=other") == ["https://news.example/an-interview-with_bob", "https://alice.example"]
    assert urls(client, f"?person={alice}") == ["https://www.patreon.com/alice", "https://alice.example"]
    assert urls(client, f"?person={alice}&kind=other") == ["https://alice.example"]
    assert urls(client, "?person=none") == ["https://discord.gg/abc", "https://news.example/an-interview-with_bob"]
    assert urls(client, "?person=nobody") == [] and urls(client, "?person=99999") == []
    assert urls(client, "?site=patreon.com") == ["https://www.patreon.com/alice"]
    assert urls(client, "?q=SHOP") == ["https://alice.example"]                     # notes, any case
    assert urls(client, "?q=support") == ["https://www.patreon.com/alice"]          # title
    assert urls(client, "?q=interview-with_") == ["https://news.example/an-interview-with_bob"]
    assert urls(client, "?q=%25") == [] and urls(client, "?q=_") == ["https://news.example/an-interview-with_bob"]
    sites = get(client, f"/api/links?person={bob}")["sites"]                  # over every link, for the filter
    assert {s["site"]: s["count"] for s in sites} == {
        "patreon.com": 1, "alice.example": 1, "x.com": 1, "news.example": 1, "discord.gg": 1}


def test_person_shows_its_links_socials_first_then_order(client):
    alice = person(client, "Alice")
    site = add(client, "https://alice.example", person=alice)["link"]["id"]
    patreon = add(client, "https://patreon.com/alice", person=alice)["link"]["id"]
    talk = add(client, "https://talks.example/alice", person=alice)["link"]["id"]
    insta = add(client, "https://instagram.com/alice", person=alice)["link"]["id"]
    add(client, "https://nobody.example")
    got = get(client, f"/api/people/{alice}")["links"]
    assert [x["id"] for x in got] == [patreon, insta, site, talk]

    r = post(client, f"/api/people/{alice}/links/order", {"ids": [talk, site]})
    assert [x["id"] for x in r["links"]] == [patreon, insta, talk, site]
    r = post(client, f"/api/people/{alice}/links/order", {"ids": [insta, patreon, 999999]})   # unknown ids ignored
    assert [x["id"] for x in r["links"]] == [insta, patreon, talk, site]
    assert [x["id"] for x in get(client, f"/api/people/{alice}")["links"]] == [insta, patreon, talk, site]
    for body in ({}, {"ids": []}, {"ids": ["1"]}, {"ids": [True]}, {"ids": list(range(links.MAX_IDS + 1))}):
        post(client, f"/api/people/{alice}/links/order", body, 400)
    post(client, "/api/people/999999/links/order", {"ids": [site]}, 404)


def test_reorder_numbers_equal_places_first(env, client):
    alice = person(client, "Alice")
    a, b, c = (add(client, f"https://{n}.example", person=alice)["link"]["id"] for n in "abc")
    conn = db.connect()
    with conn:
        conn.execute("UPDATE link_people SET position = 1")            # as an old or hand-edited file could leave
    r = post(client, f"/api/people/{alice}/links/order", {"ids": [c, a]})
    assert [x["id"] for x in r["links"]] == [c, b, a]
    assert sorted(x["position"] for x in r["links"]) == [1, 2, 3]


def test_reorder_keeps_links_with_no_place_last(env, client):
    alice = person(client, "Alice")
    a, b, c, d = (add(client, f"https://{n}.example", person=alice)["link"]["id"] for n in "abcd")
    conn = db.connect()
    with conn:
        conn.execute("UPDATE link_people SET position = NULL WHERE link_id IN (?, ?)", (c, d))   # as a hand-edited file could leave
    assert [x["id"] for x in get(client, f"/api/people/{alice}")["links"]] == [a, b, c, d]
    r = post(client, f"/api/people/{alice}/links/order", {"ids": [d, c]})             # "move d up"
    assert [x["id"] for x in r["links"]] == [a, b, d, c]
    r = post(client, f"/api/people/{alice}/links/order", {"ids": [d, b]})
    assert [x["id"] for x in r["links"]] == [a, d, b, c]


def test_a_link_given_to_another_person_goes_last(client):
    alice, bob = person(client, "Alice"), person(client, "Bob")
    add(client, "https://b1.example", person=bob)
    lid = add(client, "https://a1.example", person=alice)["link"]["id"]
    r = post(client, f"/api/links/{lid}", {"person": bob})
    assert r["link"]["people"] == [{"id": bob, "name": "Bob"}] and tied(lid)[:2] == (bob, 2)


def test_deleting_a_person_keeps_their_links(client):
    alice = person(client, "Alice")
    lid = add(client, "https://linktr.ee/alice", person=alice)["link"]["id"]
    delete(client, f"/api/people/{alice}")
    [link] = get(client, "/api/links")["links"]
    assert (link["id"], link["people"], link["position"]) == (lid, [], None)
    assert urls(client, "?person=none") == ["https://linktr.ee/alice"]


def test_merging_people_moves_links_to_the_kept_one(client):
    alice, alt, other = person(client, "Alice"), person(client, "Alice (alt)"), person(client, "Other")
    a1 = add(client, "https://a1.example", person=alice)["link"]["id"]
    b1 = add(client, "https://b1.example", person=alt)["link"]["id"]
    b2 = add(client, "https://b2.example", person=alt)["link"]["id"]
    o1 = add(client, "https://o1.example", person=other)["link"]["id"]
    post(client, f"/api/people/{alt}/links/order", {"ids": [b2, b1]})
    post(client, "/api/people/merge", {"ids": [alice, alt]})
    got = get(client, f"/api/people/{alice}")["links"]
    assert [x["id"] for x in got] == [a1, b2, b1]
    assert [x["position"] for x in got] == [1, 2, 3]
    assert [x["id"] for x in get(client, f"/api/people/{other}")["links"]] == [o1]


# ---------------------------------------------------------------------------
# Unsorted: bulk assign and delete, the count
# ---------------------------------------------------------------------------

def tied(lid):
    """(person id, position, tied_at) of a link of one person, or (None,) * 3 for a link of no one."""
    rows = db.connect().execute("SELECT person_id, position, tied_at FROM link_people WHERE link_id = ?",
                                (lid,)).fetchall()
    assert len(rows) <= 1, rows
    return tuple(rows[0]) if rows else (None, None, None)


def ties(lid):
    """{person id: (position, tied_at)} of a link."""
    return {r[0]: (r[1], r[2]) for r in db.connect().execute(
        "SELECT person_id, position, tied_at FROM link_people WHERE link_id = ?", (lid,))}


def find(url):
    return links.find(db.connect(), url)


def test_assign_many_to_a_person(client, clock):
    alice, bob = person(client, "Alice"), person(client, "Bob")
    own = add(client, "https://a0.example", person=alice)["link"]["id"]
    a, b, c = (add(client, f"https://{n}.example")["link"]["id"] for n in "abc")
    clock[0] += 50
    r = post(client, "/api/links/assign", {"ids": [c, a, c], "person": alice})
    assert r["ok"] is True and r["moved"] == 2
    assert [(x["id"], [p["name"] for p in x["people"]]) for x in r["links"]] == [(c, ["Alice"]), (a, ["Alice"])]
    # Last in her order, in the order given, tied to her now: she is the most recent.
    assert [tied(i) for i in (own, c, a, b)] == [(alice, 1, 1_000_000), (alice, 2, 1_000_050),
                                                 (alice, 3, 1_000_050), (None, None, None)]
    assert recent(client)[0] == ("Alice", 1_000_050)
    assert urls(client, "?person=none") == ["https://b.example"]

    # One of hers already does not move (nor count); another person's does.
    clock[0] += 10
    bob_link = add(client, "https://b0.example", person=bob)["link"]["id"]
    r = post(client, "/api/links/assign", {"ids": [a, bob_link, b], "person": alice})
    assert r["moved"] == 2
    assert tied(a) == (alice, 3, 1_000_050)
    assert [tied(i) for i in (bob_link, b)] == [(alice, 4, 1_000_060), (alice, 5, 1_000_060)]


def test_assign_to_no_one_unties(client, clock):
    alice = person(client, "Alice")
    a, b = (add(client, f"https://{n}.example", person=alice)["link"]["id"] for n in "ab")
    r = post(client, "/api/links/assign", {"ids": [a, b], "person": None})
    assert r["moved"] == 2 and all(x["people"] == [] for x in r["links"])
    assert tied(a) == tied(b) == (None, None, None)
    assert recent(client) == []
    # Untied already: nothing moves, nothing to export.
    assert post(client, "/api/links/assign", {"ids": [a], "person": None})["moved"] == 0


def test_assign_is_all_or_nothing(client):
    alice = person(client, "Alice")
    a = add(client, "https://a.example")["link"]["id"]
    r = post(client, "/api/links/assign", {"ids": [a, a + 100, a + 7], "person": alice}, 404)
    assert r == {"ok": False, "error": "no such link", "missing": [a + 100, a + 7]}
    assert tied(a) == (None, None, None)


def test_assign_fails_whole_in_its_transaction(client, monkeypatch):
    """A failure partway (here, the second link's update) leaves the first untouched."""
    alice = person(client, "Alice")
    a, b = (add(client, f"https://{n}.example")["link"]["id"] for n in "ab")
    real, calls = links._next_position, []

    def failing(conn, pid):
        calls.append(pid)
        if len(calls) == 2:
            raise sqlite3.OperationalError("disk I/O error")
        return real(conn, pid)
    monkeypatch.setattr(links, "_next_position", failing)
    with pytest.raises(sqlite3.OperationalError):
        links.assign(db.connect(), [a, b], [alice], 5)
    assert tied(a) == tied(b) == (None, None, None)


def test_assign_takes_the_write_lock_before_reading(client):
    """The existence check and the next places are read under the write
    lock: while another connection is writing, the batch waits (here: gives
    up at once) instead of reading places that write is about to take."""
    alice = person(client, "Alice")
    a, b = (add(client, f"https://{n}.example")["link"]["id"] for n in "ab")
    path = db.connect().execute("PRAGMA database_list").fetchone()[2]
    other, mine = sqlite3.connect(path), sqlite3.connect(path, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        lid = other.execute("INSERT INTO links(url, title, notes, created_at) "
                            "VALUES ('https://other.example', '', '', 1)").lastrowid
        other.execute("INSERT INTO link_people(link_id, person_id, position, tied_at) VALUES (?, ?, 1, 1)",
                      (lid, alice))
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            links.assign(mine, [a, b], [alice], 5)
        assert not mine.in_transaction
        other.commit()
        assert links.assign(mine, [a, b], [alice], 5) == (2, [], [])
    finally:
        other.close()
        mine.close()
    places = [r[0] for r in db.connect().execute(
        "SELECT position FROM link_people WHERE person_id = ? ORDER BY position", (alice,))]
    assert places == [1, 2, 3]


def test_assign_if_person_is_an_undo(client, clock):
    """if_person: only the links that are still that person's move back;
    one changed since, or deleted, is passed over, and nothing is a 404."""
    alice, bob, cleo = person(client, "Alice"), person(client, "Bob"), person(client, "Cleo")
    a, b, c = (add(client, f"https://{n}.example")["link"]["id"] for n in "abc")
    post(client, "/api/links/assign", {"ids": [a, b, c], "person": alice})
    post(client, f"/api/links/{b}", {"person": cleo})           # changed since
    delete(client, f"/api/links/{c}")                           # gone since
    r = post(client, "/api/links/assign", {"ids": [a, b, c], "person": None, "if_person": alice})
    assert (r["moved"], r["skipped"], [x["id"] for x in r["links"]]) == (1, [b, c], [a, b])
    assert tied(a) == (None, None, None) and tied(b)[0] == cleo
    # Back to someone else, as it was: only if still Cleo's.
    r = post(client, "/api/links/assign", {"ids": [b], "person": bob, "if_person": cleo})
    assert r["moved"] == 1 and tied(b)[0] == bob
    for bad in ("3", True, -1, 2**53):
        post(client, "/api/links/assign", {"ids": [a], "person": None, "if_person": bad}, 400)


def test_assign_leaves_out_a_link_gone_right_after(client, monkeypatch):
    alice = person(client, "Alice")
    a, b = (add(client, f"https://{n}.example")["link"]["id"] for n in "ab")
    real = links.get
    monkeypatch.setattr(links, "get", lambda conn, lid: None if lid == b else real(conn, lid))
    r = post(client, "/api/links/assign", {"ids": [a, b], "person": alice})
    assert r["moved"] == 2 and [x["id"] for x in r["links"]] == [a]


@pytest.mark.parametrize("body", [
    {"person": None}, {"ids": [], "person": None}, {"ids": "1", "person": None}, {"ids": [1.5], "person": None},
    {"ids": [-1], "person": None}, {"ids": [True], "person": None}, {"ids": [2**53], "person": None},
    {"ids": list(range(1, links.MAX_IDS + 2)), "person": None},
    {"ids": [1]}, {"ids": [1], "person": "1"}, {"ids": [1], "person": True}, {"ids": [1], "person": 999},
])
def test_assign_bad_bodies(client, body):
    lid = add(client, "https://a.example")["link"]["id"]
    assert lid == 1
    assert post(client, "/api/links/assign", body, 400)["ok"] is False
    assert tied(lid) == (None, None, None)


def test_delete_many(client):
    a, b, c = (add(client, f"https://{n}.example")["link"]["id"] for n in "abc")
    assert post(client, "/api/links/delete", {"ids": [a, c, a, c + 50]}) == {"ok": True, "deleted": 2}
    assert urls(client) == ["https://b.example"]
    for body in ({}, {"ids": []}, {"ids": ["1"]}, {"ids": list(range(1, links.MAX_IDS + 2))}):
        post(client, "/api/links/delete", body, 400)
    assert urls(client) == ["https://b.example"]


# ---------------------------------------------------------------------------
# Keeping links found elsewhere (links.keep: the link-in-bio import)
# ---------------------------------------------------------------------------

def test_keep_adds_only_what_a_person_does_not_have(client, clock):
    alice, bob = person(client, "Alice"), person(client, "Bob")
    mine = add(client, "https://www.patreon.com/alice", person=alice, title="Mine", notes="n")["link"]
    add(client, "https://b.example", person=bob, title="Bob's")
    add(client, "https://loose.example", title="Loose")
    conn = db.connect()
    found = [("https://www.patreon.com/alice", "Theirs"), ("http://patreon.com/alice/", "Another spelling"),
             ("https://b.example", "x"), ("https://loose.example", "x"), ("https://new.example/1", "One"),
             ("https://new.example/2", ""), ("https://new.example/3", "Three")]
    assert links.keep(conn, alice, found, 1_000_077, 2) == {"saved": 2, "already": 2, "shared": 2, "over": 1}
    assert not conn.in_transaction
    got = get(client, f"/api/people/{alice}")["links"]
    assert got[0] == {**mine, "position": 1}               # its title, notes and place untouched
    # Bob's link and the loose one are hers too now, their titles kept,
    # then the new ones: each last in her order.
    assert [(x["url"], x["title"], x["position"]) for x in got[1:]] == [
        ("https://b.example", "Bob's", 2), ("https://loose.example", "Loose", 3),
        ("https://new.example/1", "One", 4), ("https://new.example/2", "", 5)]
    assert [x["created_at"] for x in got[3:]] == [1_000_077] * 2
    # Bob keeps his, where it was.
    assert [(x["title"], x["position"], [p["name"] for p in x["people"]])
            for x in get(client, f"/api/people/{bob}")["links"]] == [("Bob's", 1, ["Alice", "Bob"])]
    assert get(client, "/api/links?person=none")["links"] == []
    assert recent(client)[0] == ("Alice", 1_000_077)           # given to her then, as a link added by hand
    # Nothing new, and a person who is gone: nothing written.
    assert links.keep(conn, alice, found[:4], 78, 2) == {"saved": 0, "already": 4, "shared": 0, "over": 0}
    assert links.keep(conn, 999, found, 78, 2) is None and not conn.in_transaction
    assert len(urls(client)) == 5


def test_keep_ties_another_spelling_of_someone_elses_link(client, clock):
    """A URL saved for Bob (or for no one) in another spelling (http, www.,
    a last slash) is that link, now Alice's too: never a second link, its
    URL and title untouched. With no person, it is there already."""
    alice, bob = person(client, "Alice"), person(client, "Bob")
    band = add(client, "https://www.band.example/", person=bob, title="The band")["link"]
    loose = add(client, "https://loose.example/page", title="Loose")["link"]
    conn = db.connect()
    found = [("http://band.example", "Band"), ("https://www.loose.example/page/", "x")]
    assert links.keep(conn, alice, found, 5, 10) == {"saved": 0, "already": 0, "shared": 2, "over": 0}
    assert len(urls(client)) == 2
    assert [(x["id"], x["url"], x["title"]) for x in get(client, f"/api/people/{alice}")["links"]] == [
        (band["id"], "https://www.band.example", "The band"), (loose["id"], "https://loose.example/page", "Loose")]
    assert [p["name"] for p in links.get(conn, band["id"])["people"]] == ["Alice", "Bob"]
    # Again, and to no one: there already, nothing written.
    assert links.keep(conn, alice, found, 6, 10) == {"saved": 0, "already": 2, "shared": 0, "over": 0}
    assert links.keep(conn, None, [("http://band.example/", "")], 7, 10) == \
        {"saved": 0, "already": 1, "shared": 0, "over": 0}
    assert len(urls(client)) == 2


def test_keep_saves_all_or_none(client):
    alice = person(client, "Alice")
    conn = db.connect()
    with pytest.raises(sqlite3.IntegrityError):            # a title that is not text: the table refuses it
        links.keep(conn, alice, [("https://a.example", "A"), ("https://b.example", None)], 1, 10)
    assert not conn.in_transaction and urls(client) == []


@pytest.mark.parametrize("a, b, same", [
    ("https://www.patreon.com/alice", "http://patreon.com/alice/", True),
    ("https://shop.example", "https://www.shop.example/", True),
    ("https://shop.example/a?x=1", "https://shop.example/a?x=2", False),
    ("https://shop.example/a", "https://shop.example/A", False),
    ("https://shop.example/a#one", "https://shop.example/a#two", False),
    ("https://shop.example:8443/a", "https://shop.example/a", False),
    ("https://alice.shop.example/", "https://shop.example/", False),
])
def test_spellings_of_one_address(a, b, same):
    assert (links.spelling(links.clean_url(a)) == links.spelling(links.clean_url(b))) is same


def test_jobs_poll_counts_unsorted_links(client):
    def count():
        return get(client, "/api/jobs")["unsorted_links"]
    assert count() == 0
    alice = person(client, "Alice")
    a, b = (add(client, f"https://{n}.example")["link"]["id"] for n in "ab")
    add(client, "https://c.example", person=alice)
    assert count() == 2
    post(client, "/api/links/assign", {"ids": [a], "person": alice})
    assert count() == 1
    post(client, "/api/links/delete", {"ids": [b]})
    assert count() == 0
    delete(client, f"/api/people/{alice}")                 # her links are tied to no one again
    assert count() == 2


def test_bulk_changes_mark_links_for_export(client, monkeypatch):
    alice = person(client, "Alice")
    a = add(client, "https://a.example")["link"]["id"]
    seen = []
    monkeypatch.setattr(userdata, "changed", seen.append)
    post(client, "/api/links/assign", {"ids": [a], "person": alice})
    post(client, "/api/links/assign", {"ids": [a], "person": alice})     # nothing moved
    post(client, "/api/links/delete", {"ids": [a + 1]})                  # nothing deleted
    post(client, "/api/links/delete", {"ids": [a]})
    assert seen == ["links", "links"]


# ---------------------------------------------------------------------------
# Several people (#215: a band's account is the band's and each member's)
# ---------------------------------------------------------------------------

def names_of(link):
    return [p["name"] for p in link["people"]]


def test_one_link_on_two_people_each_in_their_own_order(client, clock):
    band, ana, bo = person(client, "The Band"), person(client, "Ana"), person(client, "Bo")
    add(client, "https://ana.example", person=ana)
    shared = add(client, "https://www.tiktok.com/@theband", people=[band, ana], title="TikTok")["link"]
    assert names_of(shared) == ["Ana", "The Band"]                     # by name
    assert ties(shared["id"]) == {band: (1, 1_000_000), ana: (2, 1_000_000)}
    # It shows on both, each at their own place.
    assert [(x["url"], x["position"]) for x in get(client, f"/api/people/{ana}")["links"]] == [
        ("https://www.tiktok.com/@theband", 2), ("https://ana.example", 1)]
    assert [(x["id"], x["position"]) for x in get(client, f"/api/people/{band}")["links"]] == [(shared["id"], 1)]
    assert urls(client, f"?person={band}") == urls(client, f"?person={ana}")[:1] == ["https://www.tiktok.com/@theband"]
    assert urls(client, "?person=none") == []
    assert get(client, "/api/jobs")["unsorted_links"] == 0

    # Also to Bo (add-person): Band and Ana keep it where it was.
    clock[0] += 10
    r = post(client, "/api/links/add-person", {"ids": [shared["id"]], "person": bo})
    assert r["added"] == [shared["id"]] and names_of(r["links"][0]) == ["Ana", "Bo", "The Band"]
    assert ties(shared["id"]) == {band: (1, 1_000_000), ana: (2, 1_000_000), bo: (1, 1_000_010)}
    assert recent(client)[0] == ("Bo", 1_000_010)
    # Again: theirs already, nothing added.
    assert post(client, "/api/links/add-person", {"ids": [shared["id"]], "person": bo})["added"] == []

    # A reorder of one person's links moves nothing of the others'.
    other = add(client, "https://bo.example", person=bo)["link"]["id"]
    post(client, f"/api/people/{bo}/links/order", {"ids": [other, shared["id"]]})
    assert ties(shared["id"]) == {band: (1, 1_000_000), ana: (2, 1_000_000), bo: (2, 1_000_010)}

    # Removing one person leaves the others.
    r = post(client, "/api/links/remove-person", {"ids": [shared["id"], 999], "person": ana})
    assert r["removed"] == [shared["id"]] and names_of(r["links"][0]) == ["Bo", "The Band"]
    assert urls(client, f"?person={ana}") == ["https://ana.example"]
    assert ties(shared["id"]) == {band: (1, 1_000_000), bo: (2, 1_000_010)}
    assert post(client, "/api/links/remove-person", {"ids": [shared["id"]], "person": ana})["removed"] == []
    # The last one taken: Unsorted.
    post(client, "/api/links/remove-person", {"ids": [shared["id"]], "person": band})
    post(client, "/api/links/remove-person", {"ids": [shared["id"]], "person": bo})
    assert urls(client, "?person=none") == ["https://www.tiktok.com/@theband"]


def test_people_in_an_edit_replace_them_keeping_each_ones_place(client, clock):
    band, ana, bo = person(client, "The Band"), person(client, "Ana"), person(client, "Bo")
    add(client, "https://ana.example", person=ana)
    lid = add(client, "https://band.example", person=band)["link"]["id"]
    clock[0] += 5
    r = post(client, f"/api/links/{lid}", {"people": [ana, band, ana]})          # each once
    assert names_of(r["link"]) == ["Ana", "The Band"]
    assert ties(lid) == {band: (1, 1_000_000), ana: (2, 1_000_005)}             # the band's place kept
    clock[0] += 5
    r = post(client, f"/api/links/{lid}", {"people": [bo, ana]})
    assert ties(lid) == {ana: (2, 1_000_005), bo: (1, 1_000_010)}
    r = post(client, f"/api/links/{lid}", {"people": []})
    assert r["link"]["people"] == [] and ties(lid) == {}
    # person (one) is "move to": every other person goes.
    post(client, f"/api/links/{lid}", {"people": [ana, bo]})
    r = post(client, f"/api/links/{lid}", {"person": bo})
    assert names_of(r["link"]) == ["Bo"] and list(ties(lid)) == [bo]


def test_assign_replaces_every_person_and_its_undo_needs_them_alone(client, clock):
    band, ana, bo = person(client, "The Band"), person(client, "Ana"), person(client, "Bo")
    a = add(client, "https://a.example", people=[band, ana])["link"]["id"]
    b = add(client, "https://b.example", person=band)["link"]["id"]
    r = post(client, "/api/links/assign", {"ids": [a, b], "person": bo})
    assert r["moved"] == 2 and [names_of(x) for x in r["links"]] == [["Bo"], ["Bo"]]
    # A link that has Bo and someone else since is not Bo's alone: the Undo passes it over.
    post(client, "/api/links/add-person", {"ids": [b], "person": ana})
    r = post(client, "/api/links/assign", {"ids": [a], "people": [band, ana], "if_person": bo})
    assert r["moved"] == 1 and names_of(r["links"][0]) == ["Ana", "The Band"]
    r = post(client, "/api/links/assign", {"ids": [b], "person": band, "if_person": bo})
    assert (r["moved"], r["skipped"]) == (0, [b]) and names_of(r["links"][0]) == ["Ana", "Bo"]
    # people in assign: a list of ids, each a person's.
    for body in ({"ids": [a], "people": [999]}, {"ids": [a], "people": "1"}, {"ids": [a], "people": [band], "person": ana}):
        post(client, "/api/links/assign", body, 400)


def test_add_and_remove_person_bodies(client):
    ana = person(client, "Ana")
    a = add(client, "https://a.example")["link"]["id"]
    r = post(client, "/api/links/add-person", {"ids": [a, a + 5], "person": ana}, 404)
    assert r == {"ok": False, "error": "no such link", "missing": [a + 5]}
    assert tied(a) == (None, None, None)                                # all or none
    for url in ("/api/links/add-person", "/api/links/remove-person"):
        for body in ({"ids": [a]}, {"ids": [a], "person": None}, {"ids": [a], "person": "1"},
                     {"ids": [a], "person": True}, {"ids": [a], "person": 999}, {"ids": [], "person": ana},
                     {"person": ana}, {"ids": [a], "person": [ana]}):
            assert post(client, url, body, 400)["ok"] is False
    assert tied(a) == (None, None, None)


def test_add_and_remove_person_mark_links_for_export(client, monkeypatch):
    ana = person(client, "Ana")
    a = add(client, "https://a.example")["link"]["id"]
    seen = []
    monkeypatch.setattr(userdata, "changed", seen.append)
    post(client, "/api/links/add-person", {"ids": [a], "person": ana})
    post(client, "/api/links/add-person", {"ids": [a], "person": ana})        # nothing added
    post(client, "/api/links/remove-person", {"ids": [a], "person": ana})
    post(client, "/api/links/remove-person", {"ids": [a], "person": ana})     # nothing removed
    assert seen == ["links", "links"]


def test_a_person_deleted_before_the_write_is_a_400_and_nothing_changes(client, monkeypatch):
    """The routes check that a person exists, then write: a person deleted
    in between (the check made to pass here) is a 400 "no such person",
    never a 409 "saved already" or a 500, and nothing is written."""
    import people
    alice, gone = person(client, "Alice"), person(client, "Gone")
    lid = add(client, "https://a.example", person=alice, title="A")["link"]["id"]
    delete(client, f"/api/people/{gone}")
    monkeypatch.setattr(people, "exists", lambda conn, pid: True)
    for url, body in [("/api/links", {"url": "https://b.example", "person": gone}),
                      ("/api/links", {"url": "https://b.example", "people": [alice, gone]}),
                      (f"/api/links/{lid}", {"title": "changed", "people": [alice, gone]}),
                      (f"/api/links/{lid}", {"person": gone}),
                      ("/api/links/assign", {"ids": [lid], "person": gone}),
                      ("/api/links/assign", {"ids": [lid], "people": [gone], "if_person": alice}),
                      ("/api/links/add-person", {"ids": [lid], "person": gone})]:
        assert "no such person" in post(client, url, body, 400)["error"], (url, body)
    assert not db.connect().in_transaction
    assert urls(client) == ["https://a.example"]
    got = get(client, f"/api/links?person={alice}")["links"]
    assert [(x["title"], [p["name"] for p in x["people"]], x["position"]) for x in got] == [("A", ["Alice"], 1)]


def test_deleting_one_person_of_a_shared_link_leaves_it_the_others(client):
    band, ana = person(client, "The Band"), person(client, "Ana")
    shared = add(client, "https://band.example", people=[band, ana])["link"]["id"]
    alone = add(client, "https://ana.example", person=ana)["link"]["id"]
    delete(client, f"/api/people/{ana}")
    assert names_of(get(client, f"/api/people/{band}")["links"][0]) == ["The Band"]
    assert list(ties(shared)) == [band]
    assert urls(client, "?person=none") == ["https://ana.example"] and ties(alone) == {}
    # And a link deleted takes its ties with it.
    delete(client, f"/api/links/{shared}")
    assert db.connect().execute("SELECT COUNT(*) FROM link_people").fetchone()[0] == 0


def test_merging_two_people_who_share_a_link(client):
    """The kept person keeps the link where they had it, once; the other's
    links that are not theirs yet come after their own."""
    ana, alt, band = person(client, "Ana"), person(client, "Ana (alt)"), person(client, "The Band")
    a1 = add(client, "https://a1.example", person=ana)["link"]["id"]
    shared = add(client, "https://band.example", people=[ana, alt, band])["link"]["id"]
    b1 = add(client, "https://b1.example", person=alt)["link"]["id"]
    post(client, "/api/people/merge", {"ids": [ana, alt]})
    got = get(client, f"/api/people/{ana}")["links"]
    assert [(x["id"], x["position"]) for x in got] == [(a1, 1), (shared, 2), (b1, 3)]
    assert names_of(got[1]) == ["Ana", "The Band"]
    assert ties(shared)[band] == (1, ties(shared)[band][1])


def test_userdata_round_trip_with_a_shared_link(env, client, clock):
    data = str(env["tmp"] / "data")
    band, ana = person(client, "The Band"), person(client, "Ana")
    add(client, "https://ana.example", person=ana)
    clock[0] += 3
    lid = add(client, "https://band.example", people=[band, ana], notes="shared")["link"]["id"]
    conn = db.connect()
    for name in ("people", "links"):
        userdata.export(conn, name, data)
    with open(userdata.path(data, "links")) as f:
        rows = {r["url"]: r for r in json.load(f)["rows"]}
    assert rows["https://band.example"]["people"] == [
        {"name": "Ana", "position": 2, "tied_at": 1_000_003}, {"name": "The Band", "position": 1, "tied_at": 1_000_003}]
    before = (get(client, f"/api/people/{band}")["links"], get(client, f"/api/people/{ana}")["links"])
    # A rebuilt index: the link, its id and both its people come back.
    with conn:
        conn.execute("DELETE FROM links")
        conn.execute("DELETE FROM people")
    assert userdata.load(conn, "people", data) == 2
    assert userdata.load(conn, "links", data) == 2
    assert (get(client, f"/api/people/{band}")["links"], get(client, f"/api/people/{ana}")["links"]) == before
    assert ties(lid) == {band: (1, 1_000_003), ana: (2, 1_000_003)}


def test_restore_puts_two_rows_of_one_url_together_with_both_people(env):
    """An older or hand-edited file with two rows that clean to one URL:
    the first is put back, with the people of both; the second's title and
    notes are not."""
    data = str(env["tmp"] / "data")
    (env["tmp"] / "data" / "userdata").mkdir(parents=True, exist_ok=True)
    with open(userdata.path(data, "links"), "w") as f:
        json.dump({"version": 1, "rows": [
            {"url": "https://band.example/?utm_source=x", "title": "Band", "person": "Ana", "position": 3,
             "created_at": 5, "tied_at": 6},
            {"url": "https://band.example", "title": "Other", "notes": "n", "person": "Bo", "position": 1,
             "created_at": 7},
            {"url": "https://c.example", "people": [{"name": "Ana", "position": "1"}, {"name": "Ana"}, {"name": ""},
                                                   "Bo", {"position": 2}, {"name": "Cy", "tied_at": True}],
             "created_at": 9},
            {"url": "https://d.example", "people": "Ana"},
        ]}, f)
    conn = db.connect()
    assert userdata.load(conn, "links", data) == 3
    named = lambda lid: {conn.execute("SELECT name FROM people WHERE id = ?", (p,)).fetchone()[0]: v  # noqa: E731
                         for p, v in ties(lid).items()}
    band = find("https://band.example")
    assert tuple(conn.execute("SELECT title, notes FROM links WHERE id = ?", (band,)).fetchone()) == ("Band", "")
    assert named(band) == {"Ana": (3, 6), "Bo": (1, 7)}
    assert named(find("https://c.example")) == {"Ana": (None, 9), "Cy": (None, 9)}
    assert named(find("https://d.example")) == {}


# ---------------------------------------------------------------------------
# User data
# ---------------------------------------------------------------------------

def test_userdata_round_trip_by_person_name(env, client):
    data = str(env["tmp"] / "data")
    alice = person(client, "Alice")
    add(client, "https://www.patreon.com/alice", person=alice, title="Patreon", notes="tiers")
    add(client, "https://alice.example", person=alice)
    add(client, "https://news.example/a", title="An article")
    post(client, f"/api/people/{alice}/links/order",
         {"ids": [x["id"] for x in reversed(get(client, f"/api/people/{alice}")["links"])]})
    conn = db.connect()
    for name in ("people", "links"):
        userdata.export(conn, name, data)
    with open(userdata.path(data, "links")) as f:
        rows = json.load(f)["rows"]
    assert rows == [
        {"url": "https://alice.example", "title": "", "notes": "",
         "people": [{"name": "Alice", "position": 1, "tied_at": rows[0]["created_at"]}],
         "created_at": rows[0]["created_at"], "download_at": None, "downloaded_at": None, "id": 2},
        {"url": "https://news.example/a", "title": "An article", "notes": "", "people": [],
         "created_at": rows[1]["created_at"], "download_at": None, "downloaded_at": None, "id": 3},
        {"url": "https://www.patreon.com/alice", "title": "Patreon", "notes": "tiers",
         "people": [{"name": "Alice", "position": 2, "tied_at": rows[2]["created_at"]}],
         "created_at": rows[2]["created_at"], "download_at": None, "downloaded_at": None, "id": 1},
    ]

    # A rebuilt index: each link gets its id back, the person is found again by name.
    with conn:
        conn.execute("DELETE FROM link_people")
        conn.execute("DELETE FROM links")
        conn.execute("DELETE FROM people")
        conn.execute("INSERT INTO people(name, created_at) VALUES ('Somebody else', 0)")
    userdata.load(conn, "people", data)                # not empty: left alone
    assert userdata.load(conn, "links", data) == 3
    [p] = [x for x in get(client, "/api/people") if x["name"] == "Alice"]   # created again from links.json
    got = get(client, f"/api/people/{p['id']}")["links"]
    assert [(x["url"], x["title"], x["position"]) for x in got] == [
        ("https://www.patreon.com/alice", "Patreon", 2), ("https://alice.example", "", 1)]
    assert urls(client, "?person=none") == ["https://news.example/a"]
    assert [tuple(r) for r in conn.execute("SELECT id, url FROM links ORDER BY id")] == [
        (1, "https://www.patreon.com/alice"), (2, "https://alice.example"), (3, "https://news.example/a")]


def test_restore_skips_a_url_that_is_not_http(env):
    data = str(env["tmp"] / "data")
    path = userdata.path(data, "links")
    (env["tmp"] / "data" / "userdata").mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump({"version": 1, "rows": [{"url": "javascript:alert(1)", "title": "x"},
                                          {"url": "https://ok.example", "person": None}]}, f)
    conn = db.connect()
    assert userdata.load(conn, "links", data) == 1
    assert [r[0] for r in conn.execute("SELECT url FROM links")] == ["https://ok.example"]


def test_restore_cleans_a_row_as_the_api_would(env):
    data = str(env["tmp"] / "data")
    (env["tmp"] / "data" / "userdata").mkdir(parents=True, exist_ok=True)
    with open(userdata.path(data, "links"), "w") as f:
        json.dump({"version": 1, "rows": [
            {"url": "HTTPS://X.COM/a", "title": "  An   x  ", "position": "2", "person": None},
            {"url": "https://user@evil.example/", "title": "credentials"},
            {"url": "https://exa mple.com", "title": "a space"},
            {"url": "https://ok.example", "title": "t" * (links.MAX_TITLE + 1)},
            {"url": "https://notes.example", "notes": ["not", "text"]},
            {"url": "https://alice.example", "person": "Alice", "position": True},
        ]}, f)
    conn = db.connect()
    assert userdata.load(conn, "links", data) == 2
    assert [tuple(r) for r in conn.execute("SELECT url, title FROM links ORDER BY url")] == [
        ("https://alice.example", ""), ("https://x.com/a", "An x")]
    assert tied(find("https://alice.example"))[:2] == (conn.execute(
        "SELECT id FROM people WHERE name = 'Alice'").fetchone()[0], None)
    assert tied(find("https://x.com/a")) == (None, None, None)


# ---------------------------------------------------------------------------
# To download (download_at: the user's mark; FeedVault never downloads)
# ---------------------------------------------------------------------------

def marked(lid):
    return db.connect().execute("SELECT download_at FROM links WHERE id = ?", (lid,)).fetchone()[0]


def downloads(client):
    return get(client, "/api/jobs")["download_links"]


def test_mark_one_link_to_download(client, clock, no_network):
    alice = person(client, "Alice")
    lid = add(client, "https://a.example")["link"]["id"]
    other = add(client, "https://b.example", person=alice)["link"]["id"]
    assert [x["download_at"] for x in get(client, "/api/links")["links"]] == [None, None]
    assert downloads(client) == 0

    clock[0] += 10
    r = post(client, f"/api/links/{lid}", {"download": True})
    assert r["link"]["download_at"] == 1_000_010 and r["link"]["people"] == []
    assert urls(client, "?download=1") == ["https://a.example"] and downloads(client) == 1
    # Marked again: when it was first marked stays.
    clock[0] += 10
    assert post(client, f"/api/links/{lid}", {"download": True})["link"]["download_at"] == 1_000_010
    # Given to someone in the same body, or later: the mark stays, and it leaves Unsorted.
    r = post(client, f"/api/links/{lid}", {"person": alice, "download": True})
    assert (r["link"]["download_at"], names_of(r["link"])) == (1_000_010, ["Alice"])
    assert urls(client, "?person=none&download=1") == [] and urls(client, f"?person={alice}&download=1") == [
        "https://a.example"]
    post(client, f"/api/links/{other}", {"download": True})
    assert urls(client, "?download=1") == ["https://b.example", "https://a.example"] and downloads(client) == 2
    assert urls(client, "?download=0") == urls(client)

    r = post(client, f"/api/links/{lid}", {"download": False})
    assert r["link"]["download_at"] is None and names_of(r["link"]) == ["Alice"]
    assert urls(client, "?download=1") == ["https://b.example"] and downloads(client) == 1
    for bad in ("yes", 1, None, []):
        assert "download must be" in post(client, f"/api/links/{other}", {"download": bad}, 400)["error"]
    assert marked(other) == 1_000_020
    assert get(client, "/api/links?download=yes", 400)["ok"] is False
    delete(client, f"/api/links/{other}")
    assert downloads(client) == 0


def test_mark_many_to_download(client, clock, monkeypatch):
    alice = person(client, "Alice")
    a, b, c = (add(client, f"https://{n}.example")["link"]["id"] for n in "abc")
    post(client, "/api/links/assign", {"ids": [b], "person": alice})
    seen = []
    monkeypatch.setattr(userdata, "changed", seen.append)
    clock[0] += 5
    r = post(client, "/api/links/to-download", {"ids": [c, a, c], "download": True})
    assert (r["ok"], r["changed"], r["missing"]) == (True, [c, a], [])
    assert [(x["id"], x["download_at"]) for x in r["links"]] == [(c, 1_000_005), (a, 1_000_005)]
    # A link marked already keeps its time and is not counted; another person's is marked, theirs still.
    clock[0] += 5
    r = post(client, "/api/links/to-download", {"ids": [a, b], "download": True})
    assert r["changed"] == [b] and [marked(i) for i in (a, b)] == [1_000_005, 1_000_010]
    assert names_of(r["links"][1]) == ["Alice"]
    assert downloads(client) == 3 and urls(client, "?person=none&download=1") == ["https://c.example", "https://a.example"]
    # All or none: an id no link has changes nothing.
    r = post(client, "/api/links/to-download", {"ids": [a, c + 50], "download": False}, 404)
    assert r == {"ok": False, "error": "no such link", "missing": [c + 50]}
    assert marked(a) == 1_000_005
    # The Undo's: ids no link has are passed over.
    r = post(client, "/api/links/to-download", {"ids": [a, c + 50, c], "download": False, "skip_missing": True})
    assert (r["changed"], r["missing"], [x["id"] for x in r["links"]]) == ([a, c], [c + 50], [a, c])
    assert downloads(client) == 1
    assert post(client, "/api/links/to-download", {"ids": [a], "download": False})["changed"] == []
    assert seen == ["links", "links", "links"]                   # only when a mark changed
    for body in ({"ids": [a]}, {"ids": [a], "download": "1"}, {"ids": [], "download": True},
                 {"ids": ["1"], "download": True}, {"ids": list(range(1, links.MAX_IDS + 2)), "download": True},
                 {"ids": [a], "download": True, "skip_missing": "yes"}):
        assert post(client, "/api/links/to-download", body, 400)["ok"] is False
    assert downloads(client) == 1


def test_assign_keeps_the_mark(client):
    alice = person(client, "Alice")
    a = add(client, "https://a.example")["link"]["id"]
    post(client, "/api/links/to-download", {"ids": [a], "download": True})
    r = post(client, "/api/links/assign", {"ids": [a], "person": alice})
    assert r["links"][0]["download_at"] is not None
    post(client, "/api/links/add-person", {"ids": [a], "person": person(client, "Bob")})
    post(client, "/api/links/assign", {"ids": [a], "person": None})
    assert urls(client, "?person=none&download=1") == ["https://a.example"]


def test_jobs_poll_counts_download_links(client):
    assert downloads(client) == 0
    alice = person(client, "Alice")
    a, b = (add(client, f"https://{n}.example")["link"]["id"] for n in "ab")
    post(client, "/api/links/to-download", {"ids": [a, b], "download": True})
    r = get(client, "/api/jobs")
    assert (r["download_links"], r["unsorted_links"]) == (2, 2)
    post(client, "/api/links/assign", {"ids": [a], "person": alice})     # sorted out, still to download
    r = get(client, "/api/jobs")
    assert (r["download_links"], r["unsorted_links"]) == (2, 1)
    post(client, "/api/links/delete", {"ids": [b]})
    assert downloads(client) == 1


def test_the_mark_survives_a_restore(env, client, clock):
    data = str(env["tmp"] / "data")
    alice = person(client, "Alice")
    a = add(client, "https://a.example", person=alice)["link"]["id"]
    add(client, "https://b.example")
    clock[0] += 7
    post(client, "/api/links/to-download", {"ids": [a], "download": True})
    conn = db.connect()
    for name in ("people", "links"):
        userdata.export(conn, name, data)
    with open(userdata.path(data, "links")) as f:
        assert {r["url"]: r["download_at"] for r in json.load(f)["rows"]} == {
            "https://a.example": 1_000_007, "https://b.example": None}
    with conn:
        conn.execute("DELETE FROM links")
    assert userdata.load(conn, "links", data) == 2
    assert [(x["url"], x["download_at"]) for x in get(client, "/api/links?download=1")["links"]] == [
        ("https://a.example", 1_000_007)]
    assert names_of(get(client, "/api/links?download=1")["links"][0]) == ["Alice"]


def test_restore_reads_a_mark_as_the_api_would(env):
    """A file from before the mark, or hand-edited: a time is a mark, anything
    else none; two rows of one URL keep the mark either had."""
    data = str(env["tmp"] / "data")
    (env["tmp"] / "data" / "userdata").mkdir(parents=True, exist_ok=True)
    with open(userdata.path(data, "links"), "w") as f:
        json.dump({"version": 1, "rows": [
            {"url": "https://old.example", "people": [], "created_at": 5},
            {"url": "https://yes.example", "people": [], "created_at": 5, "download_at": 9},
            {"url": "https://text.example", "download_at": "soon"},
            {"url": "https://bool.example", "download_at": True},
            {"url": "https://neg.example", "download_at": -1},
            {"url": "https://two.example/?utm_source=x", "created_at": 5},
            {"url": "https://two.example", "created_at": 6, "download_at": 12},
        ]}, f)
    conn = db.connect()
    assert userdata.load(conn, "links", data) == 6
    assert dict(conn.execute("SELECT url, download_at FROM links")) == {
        "https://old.example": None, "https://yes.example": 9, "https://text.example": None,
        "https://bool.example": None, "https://neg.example": None, "https://two.example": 12}


# ---------------------------------------------------------------------------
# Downloads: to download, then downloaded (migration 34: downloaded_at)
# ---------------------------------------------------------------------------

def state(lid):
    """(download_at, downloaded_at) as stored."""
    return tuple(db.connect().execute("SELECT download_at, downloaded_at FROM links WHERE id = ?", (lid,)).fetchone())


def test_migration_34_adds_downloaded_at_and_keeps_the_marks(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "old.db"))
    for migrate in db.MIGRATIONS[:33]:
        migrate(conn)
    conn.execute("INSERT INTO links(url, created_at, download_at) VALUES ('https://a.example', 1, 7)")
    conn.execute("INSERT INTO links(url, created_at) VALUES ('https://b.example', 2)")
    assert "downloaded_at" not in [r[1] for r in conn.execute("PRAGMA table_info(links)")]
    db.MIGRATIONS[33](conn)
    assert db.MIGRATIONS[33] is db._migrate_34
    # What was marked to download is still to do; nothing is downloaded yet.
    assert conn.execute("SELECT url, download_at, downloaded_at FROM links ORDER BY id").fetchall() == [
        ("https://a.example", 7, None), ("https://b.example", None, None)]


def test_a_download_is_to_do_then_downloaded(client, clock, no_network):
    lid = add(client, "https://a.example")["link"]["id"]
    assert (get(client, "/api/links")["links"][0]["downloaded_at"], state(lid)) == (None, (None, None))
    # Not a download: "to download again" changes nothing.
    assert post(client, f"/api/links/{lid}", {"downloaded": False})["link"]["download_at"] is None
    clock[0] += 10
    r = post(client, f"/api/links/{lid}", {"download": True})["link"]
    assert (r["download_at"], r["downloaded_at"]) == (1_000_010, None)
    clock[0] += 10
    r = post(client, f"/api/links/{lid}", {"downloaded": True})["link"]
    assert (r["download_at"], r["downloaded_at"]) == (1_000_010, 1_000_020)
    # Said again: when it was first said stays. Tagged again: still downloaded.
    clock[0] += 10
    post(client, f"/api/links/{lid}", {"downloaded": True})
    post(client, f"/api/links/{lid}", {"download": True})
    assert state(lid) == (1_000_010, 1_000_020)
    # To download again, then not a download at all: both go.
    assert post(client, f"/api/links/{lid}", {"downloaded": False})["link"]["downloaded_at"] is None
    assert state(lid) == (1_000_010, None)
    post(client, f"/api/links/{lid}", {"downloaded": True})
    r = post(client, f"/api/links/{lid}", {"download": False})["link"]
    assert (r["download_at"], r["downloaded_at"]) == (None, None)
    # downloaded true on a link that is not a download: it becomes one, downloaded.
    clock[0] += 10
    r = post(client, f"/api/links/{lid}", {"downloaded": True})["link"]
    assert (r["download_at"], r["downloaded_at"]) == (1_000_040, 1_000_040)
    # Both in one body: tagged and to do; the contradiction is refused, as anything but true or false.
    post(client, f"/api/links/{lid}", {"download": False})
    r = post(client, f"/api/links/{lid}", {"download": True, "downloaded": False})["link"]
    assert (r["download_at"], r["downloaded_at"]) == (1_000_040, None)
    assert "not with download false" in post(client, f"/api/links/{lid}", {"download": False, "downloaded": True},
                                             400)["error"]
    for bad in ("yes", 1, None, []):
        assert "downloaded must be" in post(client, f"/api/links/{lid}", {"downloaded": bad}, 400)["error"]
    assert state(lid) == (1_000_040, None)


def test_download_filters_and_the_count(client, clock):
    alice = person(client, "Alice")
    made = {}
    for name, who in (("plain", None), ("todo", None), ("done", None), ("hers", alice), ("hersdone", alice),
                      ("hersplain", alice)):
        clock[0] += 1
        made[name] = add(client, f"https://{name}.example", person=who)["link"]["id"]
    post(client, "/api/links/to-download", {"ids": [made["todo"], made["hers"]], "download": True})
    post(client, "/api/links/to-download", {"ids": [made["done"], made["hersdone"]], "downloaded": True})
    u = lambda *names: [f"https://{n}.example" for n in names]
    assert urls(client, "?download=todo") == urls(client, "?download=1") == u("hers", "todo")
    assert urls(client, "?download=done") == u("hersdone", "done")
    assert urls(client, "?download=all") == u("hersdone", "hers", "done", "todo")
    # Not a download: the All links tab leaves the others out.
    assert urls(client, "?download=none") == u("hersplain", "plain")
    assert urls(client, "?download=0") == urls(client) == u("hersplain", "hersdone", "hers", "done", "todo", "plain")
    # With a creator, without (Unsorted keeps its downloads), or one creator's.
    assert urls(client, "?download=all&person=any") == u("hersdone", "hers")
    assert urls(client, "?download=all&person=none") == u("done", "todo")
    assert urls(client, "?download=todo&person=none") == u("todo")
    assert urls(client, f"?download=done&person={alice}") == u("hersdone")
    assert urls(client, "?person=none") == u("done", "todo", "plain")
    assert urls(client, "?person=any") == u("hersplain", "hersdone", "hers")
    assert urls(client, "?download=none&person=any&q=hers") == u("hersplain")
    # The sites counted are those of the `download` asked for (the tab's "N of"), whatever else narrows.
    total = lambda query: sum(x["count"] for x in get(client, f"/api/links{query}")["sites"])
    assert total("") == total("?person=none") == 6
    assert total("?download=none") == total("?download=none&person=any&q=hers") == 2
    assert total("?download=todo") == total("?download=todo&person=none") == 2
    assert total("?download=all") == 4 and total("?download=done&q=nothing") == 2
    # The tab's count: what is still to do, never the downloaded ones.
    assert downloads(client) == 2
    post(client, f"/api/links/{made['todo']}", {"downloaded": True})
    assert downloads(client) == 1
    post(client, f"/api/links/{made['done']}", {"downloaded": False})
    assert downloads(client) == 2
    for bad in ("yes", "2", "TODO"):
        assert "download must be todo" in get(client, f"/api/links?download={bad}", 400)["error"]
    # A person's page gets one list, each link with both fields, in their order.
    theirs = get(client, f"/api/people/{alice}")["links"]
    assert [(x["url"], x["download_at"] is not None, x["downloaded_at"] is not None) for x in theirs] == [
        ("https://hers.example", True, False), ("https://hersdone.example", True, True),
        ("https://hersplain.example", False, False)]


def test_mark_many_downloaded(client, clock, monkeypatch):
    a, b, c = (add(client, f"https://{n}.example")["link"]["id"] for n in "abc")
    post(client, "/api/links/to-download", {"ids": [a], "download": True})
    seen = []
    monkeypatch.setattr(userdata, "changed", seen.append)
    clock[0] += 5
    # a was to do, b was not a download: both downloaded now; ``changed`` for the Undo.
    r = post(client, "/api/links/to-download", {"ids": [a, b], "downloaded": True})
    assert (r["changed"], r["missing"]) == ([a, b], [])
    assert [(x["id"], x["download_at"], x["downloaded_at"]) for x in r["links"]] == [
        (a, 1_000_000, 1_000_005), (b, 1_000_005, 1_000_005)]
    assert post(client, "/api/links/to-download", {"ids": [a, b], "downloaded": True})["changed"] == []
    # To download again: only the downloaded ones change; c is not a download and stays so.
    r = post(client, "/api/links/to-download", {"ids": [a, c], "downloaded": False})
    assert r["changed"] == [a] and state(a) == (1_000_000, None) and state(c) == (None, None)
    # Both marks in one call: tagged and downloaded, or tagged and to do.
    r = post(client, "/api/links/to-download", {"ids": [c, a], "download": True, "downloaded": True})
    assert r["changed"] == [c, a] and state(c) == (1_000_005, 1_000_005)
    # Not a download: the state goes with the tag.
    r = post(client, "/api/links/to-download", {"ids": [a, b, c], "download": False})
    assert r["changed"] == [a, b, c] and [state(i) for i in (a, b, c)] == [(None, None)] * 3
    # All or none, and the Undo's skip_missing.
    r = post(client, "/api/links/to-download", {"ids": [a, c + 50], "downloaded": True}, 404)
    assert r == {"ok": False, "error": "no such link", "missing": [c + 50]} and state(a) == (None, None)
    r = post(client, "/api/links/to-download", {"ids": [a, c + 50], "downloaded": True, "skip_missing": True})
    assert (r["changed"], r["missing"]) == ([a], [c + 50])
    assert seen == ["links"] * 5                                 # only when something changed
    for body in ({"ids": [a], "downloaded": "1"}, {"ids": [a], "download": False, "downloaded": True},
                 {"ids": [a], "skip_missing": True}, {"ids": [], "downloaded": True}):
        assert post(client, "/api/links/to-download", body, 400)["ok"] is False


def test_create_a_link_as_a_download(client, clock):
    alice = person(client, "Alice")
    clock[0] += 3
    r = add(client, "https://a.example", download=True)["link"]
    assert (r["download_at"], r["downloaded_at"], r["people"]) == (1_000_003, None, [])
    r = add(client, "https://b.example", download=True, person=alice)["link"]
    assert r["download_at"] == 1_000_003 and names_of(r) == ["Alice"]
    assert add(client, "https://c.example", download=False)["link"]["download_at"] is None
    assert add(client, "https://d.example")["link"]["download_at"] is None
    for bad in ("yes", 1, None):
        assert "download must be" in add(client, "https://e.example", 400, download=bad)["error"]
    assert urls(client, "?download=todo") == ["https://b.example", "https://a.example"] and downloads(client) == 2
    # In Unsorted too, to be given to a creator; never among a creator's plain links.
    assert "https://a.example" in urls(client, "?person=none")
    assert urls(client, f"?person={alice}&download=none") == []


def test_import_many_as_downloads(client, clock):
    add(client, "https://old.example")
    clock[0] += 9
    r = post(client, "/api/links/import-many", {"text": "https://old.example https://a.example https://b.example",
                                                "download": True})
    assert (r["saved"], r["already"]) == (2, 1)
    got = {x["url"]: (x["download_at"], x["downloaded_at"]) for x in get(client, "/api/links")["links"]}
    # Insert-only: the one saved already stays what it was.
    assert got == {"https://old.example": (None, None), "https://a.example": (1_000_009, None),
                   "https://b.example": (1_000_009, None)}
    assert downloads(client) == 2 and urls(client, "?person=none&download=todo") == ["https://b.example",
                                                                                     "https://a.example"]
    post(client, "/api/links/import-many", {"text": "https://c.example", "download": False})
    post(client, "/api/links/import-many", {"text": "https://d.example"})
    assert downloads(client) == 2
    for bad in ("yes", 1, None):
        assert post(client, "/api/links/import-many", {"text": "https://e.example", "download": bad}, 400)["ok"] is False


def test_downloaded_survives_a_restore(env, client, clock):
    data = str(env["tmp"] / "data")
    a = add(client, "https://a.example", person=person(client, "Alice"))["link"]["id"]
    b = add(client, "https://b.example", download=True)["link"]["id"]
    add(client, "https://c.example")
    clock[0] += 7
    post(client, "/api/links/to-download", {"ids": [a], "downloaded": True})
    conn = db.connect()
    for name in ("people", "links"):
        userdata.export(conn, name, data)
    with open(userdata.path(data, "links")) as f:
        assert {r["url"]: (r["download_at"], r["downloaded_at"]) for r in json.load(f)["rows"]} == {
            "https://a.example": (1_000_007, 1_000_007), "https://b.example": (1_000_000, None),
            "https://c.example": (None, None)}
    with conn:
        conn.execute("DELETE FROM links")
    assert userdata.load(conn, "links", data) == 3
    assert [state(i) for i in (a, b)] == [(1_000_007, 1_000_007), (1_000_000, None)]
    assert urls(client, "?download=done") == ["https://a.example"] and downloads(client) == 1


def test_restore_reads_downloaded_as_the_api_would(env):
    """A hand-edited file, or one from before the two states: downloaded_at
    is a time on a download, else nothing; a link that is not a download
    has no state; two rows of one URL keep the tag and state either had."""
    data = str(env["tmp"] / "data")
    (env["tmp"] / "data" / "userdata").mkdir(parents=True, exist_ok=True)
    with open(userdata.path(data, "links"), "w") as f:
        json.dump({"version": 1, "rows": [
            {"url": "https://old.example", "download_at": 9},
            {"url": "https://done.example", "download_at": 9, "downloaded_at": 11},
            {"url": "https://orphan.example", "downloaded_at": 11},
            {"url": "https://text.example", "download_at": 9, "downloaded_at": "yes"},
            {"url": "https://bool.example", "download_at": 9, "downloaded_at": True},
            {"url": "https://two.example/?utm_source=x", "created_at": 5},
            {"url": "https://two.example", "created_at": 6, "download_at": 12, "downloaded_at": 13},
        ]}, f)
    conn = db.connect()
    assert userdata.load(conn, "links", data) == 6
    assert {u: (d, done) for u, d, done in conn.execute("SELECT url, download_at, downloaded_at FROM links")} == {
        "https://old.example": (9, None), "https://done.example": (9, 11), "https://orphan.example": (None, None),
        "https://text.example": (9, None), "https://bool.example": (9, None), "https://two.example": (12, 13)}


# ---------------------------------------------------------------------------
# Sort (newest, oldest, by site)
# ---------------------------------------------------------------------------

def test_sort_orders(client, clock):
    alice = person(client, "Alice")
    for url in ("https://b.example/1", "https://www.patreon.com/x", "https://a.example/1", "https://b.example/2",
                "https://a.example/2"):
        clock[0] += 1
        add(client, url, person=alice if "patreon" in url or url.endswith("/1") else None)
    newest = ["https://a.example/2", "https://b.example/2", "https://a.example/1", "https://www.patreon.com/x",
              "https://b.example/1"]
    assert urls(client) == urls(client, "?sort=newest") == newest
    assert urls(client, "?sort=oldest") == list(reversed(newest))
    # By site, A to Z (site as the link shows it: www. dropped), the newest first in each.
    assert urls(client, "?sort=site") == ["https://a.example/2", "https://a.example/1", "https://b.example/2",
                                          "https://b.example/1", "https://www.patreon.com/x"]
    # With the other filters, and on a tab.
    assert urls(client, "?sort=site&person=none") == ["https://a.example/2", "https://b.example/2"]
    assert urls(client, "?sort=oldest&kind=other") == ["https://b.example/1", "https://a.example/1",
                                                       "https://b.example/2", "https://a.example/2"]
    # A person's links: in their order (socials first) by default, else in the order asked for.
    assert urls(client, f"?person={alice}") == ["https://www.patreon.com/x", "https://b.example/1",
                                                "https://a.example/1"]
    assert urls(client, f"?person={alice}&sort=oldest") == ["https://b.example/1", "https://www.patreon.com/x",
                                                            "https://a.example/1"]
    assert urls(client, f"?person={alice}&sort=site") == ["https://a.example/1", "https://b.example/1",
                                                          "https://www.patreon.com/x"]
    # Their own page is not sorted by any of these.
    assert [x["url"] for x in get(client, f"/api/people/{alice}")["links"]] == urls(client, f"?person={alice}")
    assert "sort must be one of newest, oldest, site" in get(client, "/api/links?sort=title", 400)["error"]


def test_sort_holds_with_links_found_by_their_label(client, clock):
    """q matching a site's label adds untitled links of it: they are sorted
    in with the others, whatever the order."""
    post(client, "/api/config", {"link_labels": {"b.example": "Fan shop"}})
    for url, title in (("https://a.example/shop", ""), ("https://b.example/1", ""), ("https://c.example/x", "shop")):
        clock[0] += 1
        add(client, url, title=title)
    assert urls(client, "?q=shop") == ["https://c.example/x", "https://b.example/1", "https://a.example/shop"]
    assert urls(client, "?q=shop&sort=oldest") == ["https://a.example/shop", "https://b.example/1",
                                                   "https://c.example/x"]
    assert urls(client, "?q=shop&sort=site") == ["https://a.example/shop", "https://b.example/1",
                                                 "https://c.example/x"]


def test_changes_mark_links_for_export(client, monkeypatch):
    seen = []
    monkeypatch.setattr(userdata, "changed", seen.append)
    alice = person(client, "Alice")
    lid = add(client, "https://alice.example", person=alice)["link"]["id"]
    post(client, f"/api/links/{lid}", {"title": "Site"})
    post(client, f"/api/people/{alice}/links/order", {"ids": [lid]})
    post(client, f"/api/people/{alice}", {"name": "Alice B"})          # exported by person name
    delete(client, f"/api/links/{lid}")
    assert seen.count("links") >= 5


# ---------------------------------------------------------------------------
# Suggested person (#261)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("url, parts", [
    ("https://linktr.ee/juniper.makes", ["juniper.makes"]),
    ("https://www.patreon.com/@junipervale/posts", ["junipervale"]),
    ("https://juniper.substack.com/p/hello", ["juniper", "hello"]),
    ("https://www.youtube.com/c/SomeOne/videos", ["SomeOne"]),
    ("https://example.org", []),
    ("https://a.example/one/two/three", ["one", "two"]),
])
def test_handles_in(url, parts):
    assert links.handles_in(url) == parts


def _p(pid, name, handles=(), aliases=(), ids=()):
    accounts = [{"platform": "instagram", "id": i, "handle": None, "handles": [], "aliases": []} for i in ids]
    if handles:
        accounts.append({"platform": "instagram", "id": "1", "handle": handles[0],
                         "handles": [{"handle": h} for h in handles], "aliases": []})
    return {"id": pid, "name": name, "aliases": list(aliases), "accounts": accounts}


def _suggested(url, persons):
    item = {"url": url, "people": []}
    links.suggest([item], persons)
    return item["suggested"]


def test_suggest_matches_handles_old_handles_aliases_and_names():
    juniper = _p(1, "Juniper Vale", handles=["juniper.makes", "juniper_old"], aliases=["JV Studio"])
    other = _p(2, "Quiet Kiln", ids=["quietkiln"])
    persons = [juniper, other]
    hit = {"id": 1, "name": "Juniper Vale"}
    assert _suggested("https://linktr.ee/juniper.makes", persons) == {**hit, "match": "@juniper.makes"}
    assert _suggested("https://ko-fi.com/JUNIPER_OLD", persons) == {**hit, "match": "@juniper_old"}
    assert _suggested("https://www.patreon.com/junipervale", persons) == {**hit, "match": "Juniper Vale"}
    assert _suggested("https://jvstudio.example.com/", persons) == {**hit, "match": "JV Studio"}
    assert _suggested("https://www.etsy.com/shop/quietkiln", persons) == {"id": 2, "name": "Quiet Kiln", "match": "@quietkiln"}
    assert _suggested("https://example.org/nobody", persons) is None


def test_suggest_skips_ambiguous_short_numeric_and_assigned():
    persons = [_p(1, "Sam", handles=["samx"]), _p(2, "Samx", ids=["12345"]), _p(3, "Ann")]
    assert _suggested("https://linktr.ee/samx", persons) is None          # two people answer to it
    assert _suggested("https://x.example/12345", persons) is None         # an id that is a number
    assert _suggested("https://x.example/an", persons) is None            # too short to tell
    item = {"url": "https://linktr.ee/ann", "people": [{"id": 9, "name": "Z"}]}
    links.suggest([item], persons)
    assert "suggested" not in item


def test_listing_suggests_from_an_account_handle_and_counts_the_total(client, env):
    from fakes import owner, write_post
    import scanner
    write_post(env["media"] / "juniper.makes", "J1", 1717243200, owner("juniper.makes", 777, "Juniper"), "image")
    scanner.scan(env["roots"])
    acc = next(a for a in get(client, "/api/authors") if a["handle"] == "juniper.makes")
    pid = post(client, "/api/people", {"name": "Juniper Vale",
                                       "accounts": [{"platform": acc["platform"], "id": acc["id"]}]})["person"]["id"]
    add(client, "https://linktr.ee/juniper.makes")
    add(client, "https://www.patreon.com/someone-else", download=True)
    add(client, "https://juniper.example/", person=pid)
    out = get(client, "/api/links?person=none")
    by_url = {x["url"]: x for x in out["links"]}
    assert by_url["https://linktr.ee/juniper.makes"]["suggested"] == {"id": pid, "name": "Juniper Vale",
                                                                     "match": "@juniper.makes"}
    assert by_url["https://www.patreon.com/someone-else"]["suggested"] is None
    assert out["total"] == 3
    assert get(client, "/api/links?download=todo")["total"] == 3
    assert "suggested" not in get(client, f"/api/links?person={pid}")["links"][0]


def test_a_page_of_links(client):
    for i in range(5):
        add(client, f"https://x.com/p{i}")
    every = urls(client)
    assert every == [f"https://x.com/p{i}" for i in range(4, -1, -1)]
    full = get(client, "/api/links")
    assert full["matched"] == 5 and full["total"] == 5
    page = get(client, "/api/links?offset=1&limit=2")
    assert [x["url"] for x in page["links"]] == every[1:3]
    assert page["matched"] == 5 and page["total"] == 5
    assert urls(client, "?limit=2") == every[:2]
    assert urls(client, "?offset=3") == every[3:]
    assert urls(client, "?offset=9&limit=2") == []
    assert get(client, "/api/links?q=p1&limit=1")["matched"] == 1
    assert urls(client, "?limit=&offset=") == every
    for bad in ("limit=0", f"limit={links.MAX_LIMIT + 1}", "limit=-1", "limit=x", "offset=-1", "offset=1.5",
                "offset=" + "9" * 20):
        assert get(client, f"/api/links?{bad}", 400)["ok"] is False
