"""A video's length (media_hash.duration, migration 36), read by the same
ffprobe call as its size: stored by the hashing worker, kept while the file
does not change, and the keeper rule's first preference after the decision.
ffprobe is never run: hashing.video_probe is replaced."""
from fakes import owner, write_post
from test_similar import photo

import db
import duplicates
import hashing
import scanner
import thumbs

ALICE = owner("alice.example", 111, "Alice Example")
BOB = owner("bob", 222, "Bob")
TS = 1717243200


def test_migration_adds_the_duration_column(env):
    cols = {r[1]: r[2] for r in db.connect().execute("PRAGMA table_info(media_hash)")}
    assert cols["duration"] == "REAL"
    assert db.connect().execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) >= 36


def two_videos(env, monkeypatch, lengths):
    """Alice posts a video, Bob reposts it an hour later (the same poster:
    one similar group); ``lengths``: what the fake ffprobe says of each."""
    a = write_post(env["media"] / "alice", "V1", TS, ALICE, "video")
    b = write_post(env["media"] / "bob", "V2", TS + 3600, BOB, "video")
    for base in (a, b):
        photo(base + ".jpg", 1)
    with open(b + ".mp4", "ab") as f:
        f.write(b"x")                                              # not byte-identical
    probe = {a + ".mp4": (720, 1280, lengths[0]), b + ".mp4": (720, 1280, lengths[1])}
    calls = []
    monkeypatch.setattr(hashing, "video_probe", lambda p, ffprobe=None: calls.append(p) or probe.get(p))
    monkeypatch.setattr(thumbs, "ffprobe_path", lambda: "/usr/bin/ffprobe")
    scanner.scan(env["roots"])
    hashing.run_pass(db.connect())
    return a, b, calls


def durations():
    return {r[0]: r[1] for r in db.connect().execute("SELECT path, duration FROM media_hash")}


def test_the_probe_stores_the_length_and_keeps_it(env, monkeypatch):
    a, b, calls = two_videos(env, monkeypatch, (42.0, 15.5))
    assert durations()[a + ".mp4"] == 42.0 and durations()[b + ".mp4"] == 15.5
    hashing.run_pass(db.connect())                                 # nothing changed: not probed again
    assert len(calls) == 2 and durations()[a + ".mp4"] == 42.0
    [g] = duplicates.all_groups(db.connect(), "similar")
    assert [m["items"][0]["duration"] for m in g["members"]] == [42.0, 15.5]


def test_a_video_probed_before_its_length_was_kept_is_probed_again(env, monkeypatch):
    a, b, calls = two_videos(env, monkeypatch, (42.0, 15.5))
    conn = db.connect()
    conn.execute("UPDATE media_hash SET duration = NULL WHERE path = ?", (b + ".mp4",))   # as before migration 36
    conn.commit()
    hashing.run_pass(db.connect())
    assert calls[2:] == [b + ".mp4"] and durations()[b + ".mp4"] == 15.5


def test_the_longer_video_is_suggested_over_the_earlier_one(env, monkeypatch):
    a, b, _ = two_videos(env, monkeypatch, (15.0, 42.0))
    [g] = duplicates.all_groups(db.connect(), "similar")
    assert g["suggested"] == "instagram:V2"                       # posted later, but longer


def test_lengths_close_together_fall_back_to_the_earliest_posted(env, monkeypatch):
    a, b, _ = two_videos(env, monkeypatch, (42.0, 42.3))
    [g] = duplicates.all_groups(db.connect(), "similar")
    assert g["suggested"] == "instagram:V1"


def member(id, posted_at, kind="video", duration=None, kept=False):
    item = {"idx": 1, "kind": kind, "size": 100, "width": None, "height": None, "duration": duration}
    return {"id": id, "kept": kept, "posted_at": posted_at, "match": 1, "items": [item], "meta_path": f"/m/{id}.json"}


def test_keeper_rule_for_lengths():
    pick = lambda *ms: duplicates.suggest_original(list(ms))["id"]      # noqa: E731
    # kept first, then the longest, then the earliest posted
    assert pick(member("a", 5, duration=10), member("b", 9, duration=30)) == "b"
    assert pick(member("a", 5, duration=10, kept=True), member("b", 9, duration=30)) == "a"
    assert pick(member("a", 5, duration=30), member("b", 9, duration=30.4)) == "a"     # under the slack
    assert pick(member("a", 5, duration=10), member("b", 9, duration=20), member("c", 7, duration=15)) == "b"
    # the length counts only when every member's is known, and for videos only
    assert pick(member("a", 5, duration=10), member("b", 9)) == "a"
    assert pick(member("a", 5, kind="image"), member("b", 9, duration=30)) == "a"
