"""Past MAX_SHARED, posts sharing a file or a picture are still grouped when
they are all one account's: a creator who reposts the same videos many
times. Across accounts the cap stays (a placeholder, a watermark card)."""
import shutil

from conftest import H
from fakes import owner, write_post
from test_similar import photo, set_dhash

import db
import duplicates
import hashing
import scanner

ALICE = owner("alice.example", 111, "Alice Example")
BOB = owner("bob", 222, "Bob")
TS = 1717243200
BASE = 0x0F0F_3C3C_5A5A_6969
FAR = BASE ^ 0xFFFF_FFFF_0000_0000                 # 32 bits from BASE


def scan_and_hash(env):
    scanner.scan(env["roots"])
    hashing.run_pass(db.connect())


def posts(env, who, owner_, n, start=0, size=(64, 80)):
    """``n`` posts by one account, each with its own small picture."""
    out = []
    for i in range(start, start + n):
        base = write_post(env["media"] / who, f"{who}{i}", TS + i * 60, owner_, "image")
        photo(base + ".jpg", 1000 * len(who) + i, size=size)
        out.append(base + ".jpg")
    return out


def test_one_account_sharing_a_file_past_the_cap_is_one_group(env):
    n = duplicates.MAX_SHARED + 5
    paths = posts(env, "alice", ALICE, n)
    for p in paths[1:]:
        shutil.copyfile(paths[0], p)
    scan_and_hash(env)
    [g] = duplicates.all_groups(db.connect(), "content")
    assert len(g["members"]) == n and g["repost"] is False and g["identical"] is True


def test_two_accounts_sharing_a_file_past_the_cap_stay_left_out(env):
    paths = posts(env, "alice", ALICE, duplicates.MAX_SHARED) + posts(env, "bob", BOB, 3)
    for p in paths[1:]:
        shutil.copyfile(paths[0], p)
    scan_and_hash(env)
    assert duplicates.all_groups(db.connect(), "content") == []


def test_an_unknown_account_is_not_one_account(env):
    paths = posts(env, "anon", owner("anon", 0), duplicates.MAX_SHARED + 2)
    for p in paths[1:]:
        shutil.copyfile(paths[0], p)
    scan_and_hash(env)
    conn = db.connect()
    conn.execute("UPDATE posts SET author_id = NULL")
    conn.commit()
    assert duplicates.all_groups(db.connect(), "content") == []


def test_one_account_near_one_picture_past_the_cap_is_one_group(env):
    """Re-encoded reposts: every file differs, the dHashes are the same or a
    bit or two apart. One group around a centre, not a chain of small ones."""
    n = duplicates.MAX_SHARED + 40
    paths = posts(env, "alice", ALICE, n)
    scan_and_hash(env)
    for i, p in enumerate(paths):
        set_dhash(p, BASE ^ (i % 3))                   # 0, 1 or 2 bits off: at most 2 apart
    [g] = duplicates.all_groups(db.connect(), "similar")
    assert len(g["members"]) == n and g["distance"] <= 2 and g["repost"] is False


def test_two_accounts_near_one_picture_past_the_cap_stay_left_out(env):
    paths = posts(env, "alice", ALICE, duplicates.MAX_SHARED) + posts(env, "bob", BOB, 3)
    scan_and_hash(env)
    for p in paths:
        set_dhash(p, BASE)
    assert duplicates.all_groups(db.connect(), "similar") == []


def test_one_creators_videos_past_the_cap_get_measured(env, monkeypatch):
    """videos_to_measure follows the same rule: the keeper rule needs their
    resolution."""
    paths = posts(env, "alice", ALICE, duplicates.MAX_SHARED + 2)
    scan_and_hash(env)
    for p in paths:
        set_dhash(p, BASE)
    conn = db.connect()
    conn.execute("UPDATE media SET kind = 'video'")
    conn.execute("UPDATE media_hash SET width = NULL, height = NULL")
    conn.commit()
    assert duplicates.videos_to_measure(db.connect()) == sorted(paths)


def test_creator_keep_one_with_big_groups(env, client):
    """#287's Keep one in every group, scoped to the creator, on two similar
    groups of 60 posts each: every group keeps its suggested post, the other
    118 go to the trash in one call, and one Undo puts them back."""
    n = 60
    first = posts(env, "alice", ALICE, n)
    second = posts(env, "alice", ALICE, n, start=n)
    scan_and_hash(env)
    for p in first:
        set_dhash(p, BASE)
    for i, p in enumerate(second):
        set_dhash(p, FAR ^ (i % 2))
    acc = next(a for a in client.get("/api/authors", headers=H).get_json() if a["handle"] == "alice.example")
    scope = f"platform={acc['platform']}&author={acc['id']}"
    r = client.get(f"/api/duplicates?kind=similar&threshold=6&{scope}&limit=500", headers=H).get_json()
    assert r["total"] == 2 and sorted(len(g["members"]) for g in r["groups"]) == [n, n]
    choices = [{"group": g["id"], "keep": g["suggested"]} for g in r["groups"]]
    done = client.post("/api/duplicates/resolve", json={"groups": choices, "threshold": 6}, headers=H).get_json()
    assert done["ok"] and done["skipped"] == [] and sorted(done["resolved"]) == sorted(c["group"] for c in choices)
    assert len(done["posts"]) == 2 * (n - 1)
    assert set(done["posts"]).isdisjoint(c["keep"] for c in choices)
    after = client.get(f"/api/duplicates?kind=similar&threshold=6&{scope}", headers=H).get_json()
    assert after["total"] == 0
    back = client.post("/api/trash/restore", json={"keys": done["keys"], "from": "undo"}, headers=H).get_json()
    assert back["errors"] == []
    again = client.get(f"/api/duplicates?kind=similar&threshold=6&{scope}", headers=H).get_json()
    assert again["total"] == 2
