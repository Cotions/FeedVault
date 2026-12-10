"""Storage's sums kept by triggers on posts, media and decisions (migration
40: storage_sums, storage_decided) always hold what a GROUP BY over every
post gives, whatever writes them; /api/storage reads them and gives what
the pass over every post gave; and a write that changes no sum (a rescan)
or a review decision reads no more than it must. Counted in statements and
compared with the old queries, never timed."""
import random

import pytest

import db
from test_account_summary import insert_post, random_post
from test_memo_tables import H, library, run  # noqa: F401  (library: a fixture)

# What each summary stands for: the queries db._storage and
# db._storage_decided ran over every post before migration 40.
SUMS = """SELECT p.platform, p.author_id, p.kind, CAST(strftime('%Y', p.posted_at, 'unixepoch') AS INTEGER),
                 COUNT(*), COALESCE(SUM(pm.media), 0), COALESCE(SUM(pm.bytes), 0)
          FROM posts p
          LEFT JOIN (SELECT post_id, COUNT(*) AS media, SUM(size) AS bytes FROM media
                     WHERE missing = 0 GROUP BY post_id) pm ON pm.post_id = p.id
          GROUP BY 1, 2, 3, 4"""
DECIDED = """SELECT p.platform, p.author_id, d.decision, COUNT(*),
                    COALESCE(SUM((SELECT SUM(size) FROM media m WHERE m.post_id = p.id AND m.missing = 0)), 0)
             FROM decisions d JOIN posts p ON p.id = d.post_id
             WHERE p.author_id IS NOT NULL GROUP BY 1, 2, 3"""


def same(conn):
    """Each summary equals its GROUP BY, row for row, in the GROUP BY's order."""
    for table, query, order in [
            ("storage_sums", SUMS, "SELECT platform, author_id, kind, year, posts, media, bytes FROM storage_sums "
                                   "ORDER BY platform, author_id, kind, year"),
            ("storage_decided", DECIDED, "SELECT platform, author_id, decision, posts, bytes FROM storage_decided")]:
        want = [tuple(r) for r in conn.execute(query)]
        got = [tuple(r) for r in conn.execute(order)]
        assert got == want, table


KINDS = ("image", "video", "carousel")
# Years apart (2001, 2004, 2017), NULL, and two in the same year.
TIMES = (None, 1_000_000_000, 1_100_000_000, 1_500_000_000, 1_500_000_100)


def post(rnd, n):
    p = random_post(rnd, n)
    p.update(kind=rnd.choice(KINDS), posted_at=rnd.choice(TIMES))
    return p


@pytest.mark.parametrize("seed", range(6))
def test_the_sums_follow_every_kind_of_write(env, seed):
    """Random inserts, upserts (changed or not: author, kind, date, platform,
    id), deletes (the foreign key's cascade, or db.remove_post) of posts;
    inserts, updates and deletes of media; and decisions set, cleared,
    upserted, inserted before their post or left after it. Checked against
    the GROUP BY after every step."""
    rnd = random.Random(seed)
    conn = db.connect()
    n = 0
    for step in range(400):
        ids = [r[0] for r in conn.execute("SELECT id FROM posts")]
        media = [r[0] for r in conn.execute("SELECT id FROM media")]
        op = rnd.random()
        with conn:
            if op < 0.25 or not ids:
                n += 1
                insert_post(conn, post(rnd, n))
            elif op < 0.32:
                conn.execute("DELETE FROM posts WHERE id = ?", (rnd.choice(ids),))
            elif op < 0.37:
                db.remove_post(conn, rnd.choice(ids))
            elif op < 0.5:                  # an upsert: a rescan (same values) or the post changed
                pid = rnd.choice(ids)
                row = dict(conn.execute("SELECT id, platform, post_id, kind, author_id, author_handle, author_name, "
                                        "posted_at, saved_at, tool, meta_path, indexed_at FROM posts WHERE id = ?",
                                        (pid,)).fetchone())
                if rnd.random() < 0.6:
                    col = rnd.choice(["author_id", "kind", "posted_at", "platform"])
                    row[col] = post(rnd, int(pid[1:]))[col]
                row["indexed_at"] += 1
                insert_post(conn, row)
            elif op < 0.53:                 # a post's id changes (one without media): its decision stays behind
                bare = [r[0] for r in conn.execute("SELECT id FROM posts WHERE id NOT IN (SELECT post_id FROM media)")]
                if bare:
                    n += 1
                    conn.execute("UPDATE posts SET id = ? WHERE id = ?", (f"p{n}", rnd.choice(bare)))
            elif op < 0.65:
                conn.execute("INSERT INTO media(post_id, idx, kind, path, size, missing) "
                             "VALUES (?, 0, 'image', ?, ?, ?)",
                             (rnd.choice(ids), f"/f/{step}", rnd.choice([None, 10, 1000, 7]), rnd.choice([0, 0, 1])))
            elif op < 0.75 and media:
                col, value = rnd.choice([("size", rnd.choice([None, 5, 50])), ("missing", rnd.choice([0, 1])),
                                         ("post_id", rnd.choice(ids)), ("idx", 3)])
                conn.execute(f"UPDATE media SET {col} = ? WHERE id = ?", (value, rnd.choice(media)))
            elif op < 0.8 and media:
                conn.execute("DELETE FROM media WHERE id = ?", (rnd.choice(media),))
            elif op < 0.88:
                db.set_decision(conn, rnd.sample(ids, min(3, len(ids))), rnd.choice(["keep", None]), step)
            elif op < 0.92:                 # a decision of a post not indexed (yet), or kept as it was
                conn.execute("INSERT OR IGNORE INTO decisions(post_id, decision, at) VALUES (?, 'keep', 1)",
                             (rnd.choice([rnd.choice(ids), f"p{n + 1}"]),))
            elif op < 0.95:
                conn.execute("UPDATE decisions SET decision = ? WHERE post_id = ?",
                             (rnd.choice(["keep", "other"]), rnd.choice(ids)))
            else:
                conn.execute("DELETE FROM decisions WHERE post_id = ?", (rnd.choice(ids),))
        same(conn)
    assert n > 50 and conn.execute("SELECT COUNT(*) FROM storage_decided").fetchone()[0]


def test_migration_40_sums_the_posts_already_there(env):
    rnd = random.Random(1)
    conn = db.connect()
    with conn:
        for n in range(60):
            insert_post(conn, post(rnd, n))
            conn.execute("INSERT INTO media(post_id, idx, kind, path, size, missing) VALUES (?, 0, 'image', ?, ?, ?)",
                         (f"p{n}", f"/f/{n}", rnd.choice([None, 10, 1000]), rnd.choice([0, 1])))
        db.set_decision(conn, [f"p{n}" for n in range(0, 60, 3)], "keep", 1)
        for name in [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' "
                                                "AND name LIKE 'storage\\_%' ESCAPE '\\'")]:
            conn.execute(f"DROP TRIGGER {name}")
        for t in ("storage_sums", "storage_decided"):
            conn.execute(f"DROP TABLE {t}")              # its tv_ counter triggers with it
        db._migrate_40(conn)
    same(conn)
    assert conn.execute("SELECT COUNT(*) FROM storage_decided").fetchone()[0]
    with conn:
        insert_post(conn, post(rnd, 99))
        db.set_decision(conn, ["p99"], "keep", 2)
    same(conn)
    counted = {r[0] for r in conn.execute("SELECT name FROM table_versions")}
    assert {"storage_sums", "storage_decided"} <= counted


def test_keeping_a_kept_post_again_counts_it_once(env):
    """set_decision upserts: an INSERT OR REPLACE would delete the old row
    without a trigger and count the post twice."""
    rnd = random.Random(2)
    conn = db.connect()
    with conn:
        insert_post(conn, dict(post(rnd, 1), author_id="111"))
    for _ in range(3):
        db.set_decision(conn, ["p1"], "keep", 5)
    assert [tuple(r) for r in conn.execute("SELECT posts FROM storage_decided")] == [(1,)]
    same(conn)


# ---------------------------------------------------------------------------
# What reads them: /api/storage
# ---------------------------------------------------------------------------

def old_storage(conn, person=None):
    """db.storage() as it was before migration 40: one pass over every
    post (or the person's), and the decided posts'."""
    clause, args = db.post_filter(person=person)
    names, alias = db._accounts(conn, sizes=False), db.aliases(conn)
    canon = lambda key: (key[0], alias[key]) if key in alias and (key[0], alias[key]) in names else key  # noqa: E731
    decided = {}
    for platform, aid, decision, size in conn.execute(f"""
            SELECT p.platform, p.author_id, d.decision,
                   SUM((SELECT SUM(size) FROM media m WHERE m.post_id = p.id AND m.missing = 0))
            FROM decisions d JOIN posts p ON p.id = d.post_id
            WHERE p.author_id IS NOT NULL {clause.replace("WHERE", "AND", 1)}
            GROUP BY 1, 2, 3""", args):
        by = decided.setdefault(canon((platform, aid)), {})
        by[decision] = by.get(decision, 0) + (size or 0)
    rows = conn.execute(f"""
        SELECT p.platform, p.author_id, p.kind,
               CAST(strftime('%Y', p.posted_at, 'unixepoch') AS INTEGER) AS year,
               COUNT(*) AS posts, COALESCE(SUM(pm.media), 0) AS media, COALESCE(SUM(pm.bytes), 0) AS bytes
        FROM posts p
        LEFT JOIN (SELECT post_id, COUNT(*) AS media, SUM(size) AS bytes FROM media
                   WHERE missing = 0 GROUP BY post_id) pm ON pm.post_id = p.id
        {clause}
        GROUP BY 1, 2, 3, 4""", args).fetchall()

    def bucket(table, key, **extra):
        if key not in table:
            table[key] = {**extra, "posts": 0, "media": 0, "bytes": 0}
        return table[key]

    totals, by_author, by_kind, by_year = {"posts": 0, "media": 0, "bytes": 0}, {}, {}, {}
    for r in rows:
        targets = [totals, bucket(by_kind, r["kind"], kind=r["kind"]), bucket(by_year, r["year"], year=r["year"])]
        if r["author_id"] is not None:
            key = canon((r["platform"], r["author_id"]))
            a = names[key]
            targets.append(bucket(by_author, key, platform=key[0], id=key[1], handle=a["handle"], name=a["name"],
                                  aliases=a["aliases"], person=a["person"]))
        for t in targets:
            for k in ("posts", "media", "bytes"):
                t[k] += r[k]
    by_size = lambda t: sorted(t.values(), key=lambda r: -r["bytes"])  # noqa: E731
    authors = []
    for row in by_size(by_author):
        d = decided.get((row["platform"], row["id"]), {})
        authors.append(dict(row, kept_bytes=d.get("keep", 0), unreviewed_bytes=row["bytes"] - sum(d.values())))
    return {"totals": totals, "by_author": authors, "by_kind": by_size(by_kind),
            "by_year": sorted(by_year.values(), key=lambda r: (r["year"] is None, r["year"] or 0))}


def check_storage(client, people=()):
    """/api/storage, overall and per person, equals the old pass; and
    db.storage()'s rows have their keys in the same order."""
    conn = db.connect()
    for person in (None, *people):
        url = "/api/storage" + (f"?person={person}" if person is not None else "")
        got = client.get(url, headers=H).get_json()
        want = old_storage(conn, person)
        for key in want:
            assert got[key] == want[key], (url, key)
        direct = db.storage(conn, person)
        assert list(direct)[:4] == list(want) and list(direct["totals"]) == list(want["totals"])
        for key in ("by_author", "by_kind", "by_year"):
            assert [list(r) for r in direct[key]] == [list(r) for r in want[key]], (url, key)


def test_storage_gives_what_the_pass_over_every_post_gave(library, client):
    """Through the writes the pages make: a review decision, a trash and a
    restore, a person link, an alias, a post moved to another account and
    year, media gone missing, an account removed."""
    conn = db.connect()
    pid = client.post("/api/people", json={"name": "Somebody"}, headers=H).get_json()["person"]["id"]
    accounts = [(r[0], r[1]) for r in conn.execute(
        "SELECT platform, author_id FROM posts WHERE author_id IS NOT NULL GROUP BY 1, 2 ORDER BY 1, 2")]
    assert len(accounts) >= 3
    check_storage(client, [pid])
    ids = [r[0] for r in conn.execute("SELECT id FROM posts WHERE author_id IS NOT NULL ORDER BY id")]
    assert client.post("/api/review", json={"posts": ids[:4], "decision": "keep"}, headers=H).status_code == 200
    check_storage(client, [pid])
    assert client.post("/api/delete", json={"posts": ids[:2]}, headers=H).status_code == 200
    check_storage(client, [pid])
    r = client.post(f"/api/people/{pid}/accounts", json={"add": [{"platform": p, "id": a} for p, a in accounts[:2]]},
                    headers=H)
    assert r.status_code == 200, r.get_json()
    check_storage(client, [pid])
    with conn:
        conn.execute("INSERT INTO account_aliases(platform, alias_id, author_id) VALUES (?, ?, ?)",
                     (accounts[2][0], accounts[2][1], accounts[0][1]))
    check_storage(client, [pid])
    assert client.post("/api/trash/restore", json={"posts": ids[:2]}, headers=H).status_code == 200
    check_storage(client, [pid])
    with conn:
        conn.execute("UPDATE posts SET author_id = ?, platform = ?, posted_at = 1000000000, kind = 'video' "
                     "WHERE id = ?", (accounts[1][1], accounts[1][0], ids[3]))
        conn.execute("UPDATE media SET missing = 1 WHERE post_id = ?", (ids[2],))
    check_storage(client, [pid])
    with conn:
        conn.execute("DELETE FROM posts WHERE platform = ? AND author_id = ?", accounts[0])
    check_storage(client, [pid])
    same(conn)


FULL = ("COALESCE(SUM(pm.media)", "FROM decisions d JOIN posts p")   # the old passes over the posts


def touch_post(column_value):
    conn = db.connect()
    with conn:
        conn.execute(f"UPDATE posts SET {column_value} WHERE id = (SELECT id FROM posts ORDER BY id LIMIT 1)")


def test_after_a_posts_write_storage_reads_the_summaries(library, client):
    pid = client.post("/api/people", json={"name": "Somebody"}, headers=H).get_json()["person"]["id"]
    for url in ("/api/storage", f"/api/storage?person={pid}"):
        client.get(url, headers=H)
    touch_post("posted_at = posted_at + 400 * 86400")
    for url in ("/api/storage", f"/api/storage?person={pid}"):
        sql = run(client, url)
        assert "FROM storage_sums" in sql and "FROM storage_decided" in sql, url
        assert not any(f in sql for f in FULL), url


def test_a_rescan_keeps_the_storage_sums(library, client):
    """A write that moves no post between groups: only the largest files
    are read again (a walk down an index)."""
    client.get("/api/storage", headers=H)
    touch_post("indexed_at = indexed_at + 1, meta_mtime = 5")
    sql = run(client, "/api/storage")
    assert "storage_sums" not in sql and "storage_decided" not in sql and "account_names" not in sql
    assert "ORDER BY m.size DESC" in sql


def test_a_decision_reads_the_decided_sums_only(library, client):
    client.get("/api/storage", headers=H)
    pid = client.get("/api/posts?limit=1", headers=H).get_json()["posts"][0]["id"]
    assert client.post("/api/review", json={"posts": [pid], "decision": "keep"}, headers=H).status_code == 200
    sql = run(client, "/api/storage")
    assert "FROM storage_decided" in sql
    assert "storage_sums" not in sql and "ORDER BY m.size DESC" not in sql and "account_names" not in sql

