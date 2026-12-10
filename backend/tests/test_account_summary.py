"""The per-account summaries kept by triggers on posts and media (migration
39: account_names, account_bytes, account_folders) always hold what a
GROUP BY over every post gives, whatever writes the posts; and what reads
them (the account list, the sources' folder suggestions) no longer goes
over every post after a scan, a sync or a trash. Counted in statements and
compared with the GROUP BY, never timed."""
import random

import pytest

import db
from test_memo_tables import H, authors, library, run  # noqa: F401  (library: a fixture)

# What each summary stood for before migration 39: the same queries over posts.
NAMES = """SELECT platform, author_id, author_handle, author_name, COUNT(*), MIN(posted_at), MAX(posted_at),
                  SUM(tool LIKE '% (filenames)')
           FROM posts WHERE author_id IS NOT NULL GROUP BY 1, 2, 3, 4"""
BYTES = """SELECT platform, author_id,
                  (SELECT COALESCE(SUM(m.size), 0) FROM posts p2 JOIN media m ON m.post_id = p2.id AND m.missing = 0
                   WHERE p2.platform = p.platform AND p2.author_id = p.author_id)
           FROM posts p WHERE author_id IS NOT NULL GROUP BY 1, 2"""
FOLDERS = """SELECT platform, author_id, rtrim(meta_path, replace(meta_path, '/', '')), COUNT(*),
                    SUM(tool LIKE 'instaloader%')
             FROM posts WHERE author_id IS NOT NULL GROUP BY 1, 2, 3"""


def same(conn):
    """Each summary equals its GROUP BY, row for row and in the same order."""
    for table, query, order in [
            ("account_names", NAMES, "SELECT platform, author_id, handle, name, n, first, last, named "
                                     "FROM account_names ORDER BY 1, 2, 3, 4"),
            ("account_bytes", BYTES, "SELECT platform, author_id, bytes FROM account_bytes"),
            ("account_folders", FOLDERS, "SELECT platform, author_id, folder, n, ni FROM account_folders")]:
        want = [tuple(r) for r in conn.execute(query)]
        got = [tuple(r) for r in conn.execute(order)]
        assert got == want, table


PLATFORMS = ("instagram", "twitter")
AUTHORS = ("111", "222", "alice", None)
HANDLES = ("alice", "Alice", "bob", None)
NAMES_ = ("Alice A", "Bob", None)
TOOLS = ("instaloader", "instaloader (filenames)", "gallery-dl", "Instaloader (Filenames)")
FOLDERS_ = ("/m/alice/", "/m/alice/sub/", "/m/bob/", "/m/", "")
TIMES = (None, 100, 200, 300, 300, 50)


def random_post(rnd, n):
    return dict(id=f"p{n}", platform=rnd.choice(PLATFORMS), post_id=str(n), kind="image",
                author_id=rnd.choice(AUTHORS), author_handle=rnd.choice(HANDLES), author_name=rnd.choice(NAMES_),
                posted_at=rnd.choice(TIMES), saved_at=1, tool=rnd.choice(TOOLS),
                meta_path=f"{rnd.choice(FOLDERS_)}{n}.json", indexed_at=1)


def insert_post(conn, p):
    cols = ", ".join(p)
    conn.execute(f"INSERT INTO posts ({cols}) VALUES ({', '.join('?' for _ in p)}) "
                 f"ON CONFLICT(id) DO UPDATE SET {', '.join(f'{k} = excluded.{k}' for k in p if k != 'id')}",
                 list(p.values()))


@pytest.mark.parametrize("seed", range(6))
def test_the_summaries_follow_every_kind_of_write(env, seed):
    """Random inserts, upserts (changed or not), deletes and moves of posts
    and their media (a post deleted with its media by the foreign key's
    cascade, or after them: db.remove_post), checked against the GROUP BY
    after every step."""
    rnd = random.Random(seed)
    conn = db.connect()
    n = 0
    for step in range(400):
        ids = [r[0] for r in conn.execute("SELECT id FROM posts")]
        media = [r[0] for r in conn.execute("SELECT id FROM media")]
        op = rnd.random()
        with conn:
            if op < 0.3 or not ids:
                n += 1
                insert_post(conn, random_post(rnd, n))
            elif op < 0.4:
                conn.execute("DELETE FROM posts WHERE id = ?", (rnd.choice(ids),))
            elif op < 0.45:
                db.remove_post(conn, rnd.choice(ids))
            elif op < 0.6:                  # an upsert: a rescan (same values) or the post changed
                pid = rnd.choice(ids)
                row = dict(conn.execute("SELECT id, platform, post_id, kind, author_id, author_handle, author_name, "
                                        "posted_at, saved_at, tool, meta_path, indexed_at FROM posts WHERE id = ?",
                                        (pid,)).fetchone())
                if rnd.random() < 0.5:
                    col = rnd.choice(["author_id", "author_handle", "author_name", "posted_at", "tool",
                                      "platform", "meta_path"])
                    fresh = random_post(rnd, int(pid[1:]))
                    row[col] = fresh[col] if col != "meta_path" else f"{rnd.choice(FOLDERS_)}{pid}.x.json"
                row["indexed_at"] += 1
                if not conn.execute("SELECT 1 FROM posts WHERE meta_path = ? AND id != ?",
                                    (row["meta_path"], pid)).fetchone():   # another post's: not a write the scanner makes
                    insert_post(conn, row)          # the upsert's DO UPDATE: its conflict policy reaches the triggers
            elif op < 0.75:
                conn.execute("INSERT INTO media(post_id, idx, kind, path, size, missing) VALUES (?, 0, 'image', ?, ?, ?)",
                             (rnd.choice(ids), f"/f/{step}", rnd.choice([None, 10, 1000, 7]), rnd.choice([0, 0, 1])))
            elif op < 0.9 and media:
                col, value = rnd.choice([("size", rnd.choice([None, 5, 50])), ("missing", rnd.choice([0, 1])),
                                         ("post_id", rnd.choice(ids)), ("idx", 3)])
                conn.execute(f"UPDATE media SET {col} = ? WHERE id = ?", (value, rnd.choice(media)))
            elif media:
                conn.execute("DELETE FROM media WHERE id = ?", (rnd.choice(media),))
        same(conn)
    assert n > 50


def test_migration_39_sums_the_posts_already_there(env):
    """A library indexed before: the summaries start from its posts."""
    rnd = random.Random(1)
    conn = db.connect()
    with conn:
        for n in range(60):
            insert_post(conn, random_post(rnd, n))
            conn.execute("INSERT INTO media(post_id, idx, kind, path, size, missing) VALUES (?, 0, 'image', ?, ?, ?)",
                         (f"p{n}", f"/f/{n}", rnd.choice([None, 10, 1000]), rnd.choice([0, 1])))
        for t in ("account_names", "account_bytes", "account_folders"):
            conn.execute(f"DELETE FROM {t}")
        for t in ("sum_posts_insert", "sum_posts_delete_bytes", "sum_posts_delete", "sum_posts_update",
                  "sum_media_insert", "sum_media_delete", "sum_media_update"):
            conn.execute(f"DROP TRIGGER {t}")
        for t in ("account_names", "account_bytes", "account_folders"):
            conn.execute(f"DROP TABLE {t}")              # its tv_ counter triggers with it
        db._migrate_39(conn)
    same(conn)
    with conn:
        insert_post(conn, random_post(rnd, 99))
    same(conn)
    counted = {r[0] for r in conn.execute("SELECT name FROM table_versions")}
    assert {"account_names", "account_bytes", "account_folders"} <= counted


# ---------------------------------------------------------------------------
# What reads them
# ---------------------------------------------------------------------------

FULL = ("GROUP BY 1, 2, 3, 4", "SUM(m.size) FROM posts p2", "rtrim(meta_path")   # the old passes over every post


def test_a_rescan_of_unchanged_posts_keeps_the_account_list(library, client):
    """A scan refreshing a post (its indexed_at, its media's mtime) changes
    no account: the list stays cached."""
    for url in ("/api/authors", "/api/people", "/api/sources"):
        client.get(url, headers=H)
    conn = db.connect()
    with conn:
        conn.execute("UPDATE posts SET indexed_at = indexed_at + 1, meta_mtime = 5")
    for url in ("/api/authors", "/api/people", "/api/people/suggestions"):
        sql = run(client, url)
        assert "account_names" not in sql and "account_bytes" not in sql, url


def test_after_a_new_post_nothing_reads_every_post(library, client):
    """The account list and the sources' suggestions are rebuilt from the
    summaries, not from a pass over the posts."""
    conn = db.connect()
    with conn:
        conn.execute("UPDATE posts SET posted_at = posted_at + 1 WHERE id = (SELECT id FROM posts LIMIT 1)")
    for url in ("/api/authors", "/api/people", "/api/sources", "/api/people/suggestions"):
        sql = run(client, url)
        assert not any(f in sql for f in FULL), url


def test_the_folder_suggestions_read_the_folder_summary(library, client):
    conn = db.connect()
    with conn:
        conn.execute("UPDATE posts SET posted_at = posted_at + 1 WHERE id = (SELECT id FROM posts LIMIT 1)")
    sql = run(client, "/api/sources")
    assert "FROM account_folders" in sql and "FROM account_names ORDER BY" in sql
    sources = client.get("/api/sources", headers=H).get_json()
    assert {s["target"] for s in sources["suggestions"]} == {"alice.example", "bob.example", "carol"}


def trash(client, ids):
    r = client.post("/api/delete", json={"posts": ids}, headers=H)
    assert r.status_code == 200, r.get_json()


def test_a_trash_and_a_restore_show_right_away(library, client):
    before = authors(client)
    aid = next(a for a in before if before[a]["count"] > 1)
    ids = [r[0] for r in db.connect().execute("SELECT id FROM posts WHERE author_id = ?", (aid,))]
    trash(client, ids[:1])
    got = authors(client)
    assert got[aid]["count"] == before[aid]["count"] - 1
    assert got[aid]["bytes"] < before[aid]["bytes"]
    trash(client, ids[1:])
    assert aid not in authors(client)
    r = client.post("/api/trash/restore", json={"posts": ids}, headers=H)
    assert r.status_code == 200, r.get_json()
    after = authors(client)
    assert after[aid]["count"] == before[aid]["count"] and after[aid]["bytes"] == before[aid]["bytes"]
    assert after[aid]["newest"] == before[aid]["newest"]
    same(db.connect())


def test_a_mute_and_a_person_link_show_right_away(library, client):
    a = next(iter(authors(client)))
    r = client.post("/api/people", json={"name": "Somebody"}, headers=H)
    pid = r.get_json()["person"]["id"]
    r = client.post(f"/api/people/{pid}/accounts", json={"add": [{"platform": "instagram", "id": a}]}, headers=H)
    assert r.status_code == 200, r.get_json()
    assert authors(client)[a]["person"]["id"] == pid
    r = client.post("/api/new/mute", json={"muted": True, "person": pid}, headers=H)
    assert r.status_code == 200, r.get_json()
    assert pid in r.get_json()["muted"]["people"]
    person = client.get(f"/api/people/{pid}", headers=H).get_json()
    assert [x["id"] for x in person["accounts"]] == [a]
