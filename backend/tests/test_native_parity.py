"""The dHash near-match lookup moved to Rust (native/src/lib.rs, through
native.py): it must give exactly what the Python version gave
(dhash_reference.py), on generated data. The same pairs at every
threshold, the same pauses, the same greedy groups; and, end to end on a
generated library, the same similar groups and videos to measure: the
thresholds, FLAT_BITS, MAX_SHARED and its one-account exemption, content
groups left out."""
import random
import shutil

import pytest

import db
import dhash_reference as ref
import duplicates
import hashing
import native
import scanner
from fakes import owner, write_post


def planted(rng, n, pairs=600):
    """``n`` random hashes, then pairs and small clusters 0 to 16 bits
    apart, and some exact repeats."""
    values = [rng.getrandbits(64) for _ in range(n)]
    for k in range(0, 2 * pairs, 2):
        v = values[k]
        for bit in rng.sample(range(64), k // 2 % 17):
            v ^= 1 << bit
        values[k + 1] = v
    for k in range(2 * pairs, 2 * pairs + 300, 3):         # clusters of three, a few bits each way
        for m in (1, 2):
            values[k + m] = values[k] ^ (1 << rng.randrange(64)) ^ (1 << rng.randrange(64))
    for k in range(n - 50, n):
        values[k] = values[rng.randrange(n - 50)]
    return values


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_near_pairs_are_the_python_ones(seed):
    values = planted(random.Random(seed), 6000)
    for t in range(0, 17):
        mine, theirs = [], []
        got = native.near_pairs(values, t, pause=lambda: mine.append(1))
        want = ref.near_pairs_uncached(values, t, pause=lambda: theirs.append(1))
        assert got == want, f"threshold {t}"
        assert len(mine) == len(theirs)
    assert ref.PAUSE_EVERY == duplicates.PAUSE_EVERY


def test_near_pairs_edge_inputs():
    assert native.near_pairs([], 6) == set() == ref.near_pairs_uncached([], 6)
    assert native.near_pairs([5], 6) == set()
    extremes = [0, 2**64 - 1, 2**63, 1, 2**64 - 2, 0]
    for t in (0, 1, 6, 10, 64):
        assert native.near_pairs(extremes, t) == ref.near_pairs_uncached(extremes, t)


@pytest.mark.parametrize("seed", range(8))
def test_stars_are_the_python_ones(seed):
    rng = random.Random(seed)
    ids = [rng.randrange(1, 10**12) for _ in range(rng.choice((5, 30, 200)))]
    links = []
    for _ in range(rng.randrange(1, 800)):
        a, b = rng.sample(ids, 2)
        # Links carry pictures, (post, idx, dhash); _stars reads the posts.
        links.append(((a, rng.randrange(3), 0), (b, rng.randrange(3), 0), rng.randrange(0, 11)))
    got = duplicates._stars(links)
    want = ref._stars(links)
    assert [c for c, _ in got] == [c for c, _ in want]
    assert got == want
    assert duplicates._stars([]) == ref._stars([]) == []


# ---------------------------------------------------------------------------
# End to end, on a generated library
# ---------------------------------------------------------------------------

TS = 1717243200
BASE = 0x0F0F_3C3C_5A5A_6969
CROWD = 0x7777_1111_EEEE_2222
SOLO = owner("solo.reposts", 501, "Solo")
MIXED = [owner(f"mixed{i}", 600 + i) for i in range(3)]
OTHERS = [owner(f"acct{i}", 700 + i) for i in range(8)]


def near(rng, value, bits):
    for bit in rng.sample(range(64), bits):
        value ^= 1 << bit
    return value


def flat(rng):
    """A dHash with FLAT_BITS or fewer bits set, or unset."""
    v = 0
    for bit in rng.sample(range(64), rng.randrange(0, duplicates.FLAT_BITS + 1)):
        v |= 1 << bit
    return v if rng.random() < 0.5 else v ^ (2**64 - 1)


def library(env):
    """Posts of every kind the near-match rules treat apart, then their
    dHashes set by hand. -> nothing (the database is filled)."""
    rng = random.Random(42)
    planned = []                                   # (path, dhash)
    n = 0

    def post(who, kind="image", slides=None):
        nonlocal n
        n += 1
        base = write_post(env["media"] / who["username"], f"P{n}", TS + n * 60, who, kind, slides=slides)
        return base

    # One account past MAX_SHARED near one picture: grouped (the exemption).
    for i in range(duplicates.MAX_SHARED + 6):
        planned.append((post(SOLO) + ".jpg", near(rng, BASE, i % 3)))
    # Three accounts past MAX_SHARED near another: left out.
    for i in range(duplicates.MAX_SHARED + 4):
        planned.append((post(MIXED[i % 3]) + ".jpg", near(rng, CROWD, i % 2)))
    # Clusters of two to five posts, 0 to 12 bits from their first.
    for c in range(45):
        first = rng.getrandbits(64)
        for k in range(rng.randrange(2, 6)):
            who = rng.choice(OTHERS)
            if rng.random() < 0.15:
                base = post(who, "carousel", slides=[False, False, rng.random() < 0.5])
                planned.append((base + "_1.jpg", near(rng, first, rng.randrange(0, 13))))
                planned.append((base + "_2.jpg", rng.getrandbits(64)))
            else:
                planned.append((post(who) + ".jpg", near(rng, first, rng.randrange(0, 13))))
    # Flat pictures near each other: never linked.
    for _ in range(12):
        planned.append((post(rng.choice(OTHERS)) + ".jpg", flat(rng)))
    # Videos (their poster's dHash), some near a picture: videos_to_measure.
    for _ in range(15):
        base = post(rng.choice(OTHERS), "video")
        planned.append((base + ".mp4", near(rng, planned[rng.randrange(len(planned))][1], rng.randrange(0, 9))))
    # Unrelated pictures.
    for _ in range(60):
        planned.append((post(rng.choice(OTHERS)) + ".jpg", rng.getrandbits(64)))
    # Reposts of one file (a content group), near each other too.
    shared = [p for p, _ in planned[-6:]]
    for p in shared[1:3]:
        shutil.copyfile(shared[0], p)
    planned[-5] = (planned[-5][0], planned[-6][1])
    planned[-4] = (planned[-4][0], near(rng, planned[-6][1], 1))

    scanner.scan(env["roots"])
    hashing.run_pass(db.connect())
    conn = db.connect()
    known = {r[0] for r in conn.execute("SELECT path FROM media_hash")}
    rows = [(hashing.to_db(v), p) for p, v in planned if p in known]
    assert len(rows) > 0.9 * len(planned)
    conn.executemany("UPDATE media_hash SET dhash = ? WHERE path = ?", rows)
    conn.commit()


def with_reference(monkeypatch):
    monkeypatch.setattr(duplicates, "near_pairs_uncached", ref.near_pairs_uncached)
    monkeypatch.setattr(duplicates, "_stars", ref._stars)
    monkeypatch.setattr(duplicates, "_near", {})


def answers(conn):
    out = {}
    for t in range(0, duplicates.SIMILAR_MAX + 1):
        out[t] = duplicates.all_groups(conn, "similar", include_dismissed=True, threshold=t)
        hashes = duplicates._hashes(conn)
        out[("links", t)] = sorted(duplicates._near_links(conn, hashes, t))
    out["measure"] = duplicates.videos_to_measure(conn)
    return out


def test_similar_groups_are_the_python_ones(env, monkeypatch):
    library(env)
    conn = db.connect()
    monkeypatch.setattr(duplicates, "_near", {})
    got = answers(conn)
    with_reference(monkeypatch)
    want = answers(conn)
    assert got == want
    # The data reaches every rule: groups at the default threshold, the one
    # account's past the cap among them, the mixed crowd left out, flat
    # pictures in no link, videos to measure first.
    groups = got[duplicates.SIMILAR_DEFAULT]
    assert len(groups) >= 10
    sizes = sorted(len(g["members"]) for g in groups)
    assert sizes[-1] >= duplicates.MAX_SHARED + 1
    solo = {r[0] for r in conn.execute("SELECT id FROM posts WHERE author_handle = ?", (SOLO["username"],))}
    mixed = {r[0] for r in conn.execute("SELECT id FROM posts WHERE author_handle LIKE 'mixed%'")}
    members = {m["id"] for g in groups for m in g["members"]}
    assert len(solo & members) > duplicates.MAX_SHARED and not mixed & members
    assert got["measure"]
