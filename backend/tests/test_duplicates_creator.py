"""One creator's duplicates (#287): /api/duplicates scoped to a person or an
account, the keeper of "Keep one in every group", and similar groups
resolved together when the call names their threshold."""
import os
import shutil
import time

from conftest import H
from fakes import owner, write_post
from test_similar import photo, resized

import db
import duplicates
import hashing
import scanner

ALICE = owner("alice.example", 111, "Alice Example")
BOB = owner("bob", 222, "Bob")
TS = 1717243200


def scan_and_hash(env):
    scanner.scan(env["roots"])
    hashing.run_pass(db.connect())


def get(client, url):
    r = client.get(url, headers=H)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def ids(listing):
    return sorted(sorted(m["id"] for m in g["members"]) for g in listing["groups"])


def account(client, handle):
    return next(a for a in get(client, "/api/authors") if a["handle"] == handle)


def person_of(client, handle, name):
    a = account(client, handle)
    r = client.post("/api/people", json={"name": name, "accounts": [{"platform": a["platform"], "id": a["id"]}]},
                    headers=H)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["person"]["id"]


def mixed_archive(env):
    """Alice reposts her own picture (P1, P2), and has a second download of
    P1; Bob reposts Alice's picture (R9) and has a repost of his own (B1, B2)."""
    a = write_post(env["media"] / "alice", "P1", TS, ALICE, "image")
    a2 = write_post(env["media"] / "alice", "P2", TS + 50, ALICE, "image")
    shutil.copyfile(a + ".jpg", a2 + ".jpg")
    shutil.copytree(env["media"] / "alice", env["media"] / "alicee")
    os.remove(env["media"] / "alicee" / (os.path.basename(a2) + ".json"))
    os.remove(env["media"] / "alicee" / (os.path.basename(a2) + ".jpg"))
    b1 = write_post(env["media"] / "bob", "B1", TS + 10, BOB, "image")
    b2 = write_post(env["media"] / "bob", "B2", TS + 20, BOB, "image")
    shutil.copyfile(b1 + ".jpg", b2 + ".jpg")
    scan_and_hash(env)
    return a, a2, b1, b2


def test_scoped_to_a_person_or_an_account(env, client):
    mixed_archive(env)
    everything = get(client, "/api/duplicates?kind=content")
    assert ids(everything) == [["instagram:B1", "instagram:B2"], ["instagram:P1", "instagram:P2"]]
    alice = account(client, "alice.example")
    mine = get(client, f"/api/duplicates?kind=content&platform={alice['platform']}&author={alice['id']}")
    assert ids(mine) == [["instagram:P1", "instagram:P2"]] and mine["total"] == 1
    # an extra copy counts as its post's
    copies = get(client, f"/api/duplicates?kind=copies&platform={alice['platform']}&author={alice['id']}")
    assert copies["total"] == 1 and copies["groups"][0]["members"][0]["id"] == "instagram:P1"
    pid = person_of(client, "bob", "Bob")
    theirs = get(client, f"/api/duplicates?kind=content&person={pid}")
    assert ids(theirs) == [["instagram:B1", "instagram:B2"]]
    assert get(client, f"/api/duplicates?kind=copies&person={pid}")["total"] == 0
    assert get(client, "/api/duplicates?kind=content&person=999")["total"] == 0
    assert get(client, "/api/duplicates?kind=content&person=x")["total"] == 0
    assert client.get(f"/api/duplicates?person={pid}&platform=instagram&author=1", headers=H).status_code == 400
    assert client.get("/api/duplicates?author=111", headers=H).status_code == 400


def test_a_group_with_another_creator_is_left_out(env, client):
    a = write_post(env["media"] / "alice", "P1", TS, ALICE, "image")
    b = write_post(env["media"] / "bob", "R9", TS + 99, BOB, "image")
    shutil.copyfile(a + ".jpg", b + ".jpg")
    scan_and_hash(env)
    assert get(client, "/api/duplicates?kind=content")["total"] == 1
    for handle in ("alice.example", "bob"):
        acc = account(client, handle)
        r = get(client, f"/api/duplicates?kind=content&platform={acc['platform']}&author={acc['id']}")
        assert (r["total"], r["groups"], r["frees"]) == (0, [], 0)


def member(id, posted_at=None, bytes=100, match=None, size=None, first_seen=0):
    items = [{"idx": 1, "size": size}] if match else []
    return {"id": id, "posted_at": posted_at, "bytes": bytes, "match": match, "items": items,
            "first_seen": first_seen}


def test_oldest_keeper_rule():
    assert duplicates.oldest([member("b", 20), member("a", 10), member("c", None)])["id"] == "a"
    # same date: the largest matching file, not the largest post
    assert duplicates.oldest([member("a", 10, bytes=900, match=1, size=5),
                              member("b", 10, bytes=10, match=1, size=8)])["id"] == "b"
    # then the first indexed, then the id
    assert duplicates.oldest([member("a", 10, first_seen=5), member("b", 10, first_seen=2)])["id"] == "b"
    assert duplicates.oldest([member("b", 10), member("a", 10)])["id"] == "a"
    # a copies group: the post (it has a date) before its extra copy
    assert duplicates.oldest([member("copy:1", None, bytes=999), member("p", 10)])["id"] == "p"


def own_reposts(env, n=2):
    """Alice posts ``n`` pictures, then a smaller repost of each."""
    out = []
    for i in range(n):
        a = write_post(env["media"] / "alice", f"P{i}", TS + i, ALICE, "image")
        photo(a + ".jpg", 10 + i)
        b = write_post(env["media"] / "alice", f"R{i}", TS + 3600 + i, ALICE, "image")
        resized(a + ".jpg", b + ".jpg")
        out.append((a, b))
    t = time.time() + 60
    for a, _ in out:
        os.utime(a + ".json", (t, t))
    scan_and_hash(env)
    return out


def test_similar_groups_resolve_together_with_their_threshold(env, client):
    pairs = own_reposts(env)
    acc = account(client, "alice.example")
    r = get(client, f"/api/duplicates?kind=similar&threshold=8&platform={acc['platform']}&author={acc['id']}")
    assert r["total"] == 2
    assert all(g["oldest"] == g["suggested"] and g["oldest"].startswith("instagram:P") for g in r["groups"])
    choices = [{"group": g["id"], "keep": g["oldest"]} for g in r["groups"]]
    # without the threshold, still one at a time
    no = client.post("/api/duplicates/resolve", json={"groups": choices}, headers=H).get_json()
    assert no["ok"] is False and all("one at a time" in s["error"] for s in no["skipped"])
    assert all(os.path.exists(b + ".jpg") for _, b in pairs)
    done = client.post("/api/duplicates/resolve", json={"groups": choices, "threshold": 8}, headers=H).get_json()
    assert done["ok"] and sorted(done["resolved"]) == sorted(g["id"] for g in r["groups"]) and done["skipped"] == []
    assert sorted(done["posts"]) == ["instagram:R0", "instagram:R1"] and len(done["keys"]) == 2
    assert not any(os.path.exists(b + ".jpg") for _, b in pairs)
    assert all(os.path.exists(a + ".jpg") for a, _ in pairs)
    # one Undo: the keys put back exactly what went
    back = client.post("/api/trash/restore", json={"keys": done["keys"], "from": "undo"}, headers=H).get_json()
    assert back["errors"] == [] and all(os.path.exists(b + ".jpg") for _, b in pairs)


def test_bulk_keys_cover_copies_and_posts(env, client):
    a, a2, *_ = mixed_archive(env)
    acc = account(client, "alice.example")
    scope = f"platform={acc['platform']}&author={acc['id']}"
    cg = get(client, f"/api/duplicates?kind=copies&{scope}")["groups"][0]
    tg = get(client, f"/api/duplicates?kind=content&{scope}")["groups"][0]
    assert (cg["oldest"], tg["oldest"]) == ("instagram:P1", "instagram:P1")
    r = client.post("/api/duplicates/resolve", json={"groups": [{"group": cg["id"], "keep": cg["oldest"]}]},
                    headers=H).get_json()
    r2 = client.post("/api/duplicates/resolve", json={"groups": [{"group": tg["id"], "keep": tg["oldest"]}]},
                     headers=H).get_json()
    assert r["resolved"] == [cg["id"]] and r2["resolved"] == [tg["id"]] and r2["posts"] == ["instagram:P2"]
    keys = r["keys"] + r2["keys"]
    assert len(keys) == 2
    back = client.post("/api/trash/restore", json={"keys": keys, "from": "undo"}, headers=H).get_json()
    assert back["errors"] == [] and os.path.exists(a2 + ".jpg")
    assert os.path.exists(env["media"] / "alicee" / (os.path.basename(a) + ".jpg"))
