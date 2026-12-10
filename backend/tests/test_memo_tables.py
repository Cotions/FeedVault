"""db._memo drops a cached value only when a table it read is written to
(table_versions, counted by triggers since migration 38): a review decision
no longer costs the account list (some 200 ms on 40k posts), yet a new post,
a handle rename, an alias or a person link shows on the next ask. Counted in
statements, not timed."""
import sqlite3

import pytest

import db
from test_perf import Statements, index, write_posts

H = {"X-FeedVault": "1"}
HISTORY = "FROM account_names ORDER BY 1, 2, 3, 4"  # db._history's query
BYTES = "FROM account_bytes"                   # db._account_bytes'
SIZES = "COUNT(*) AS posts, COALESCE(SUM(pm.media)"   # db._storage's (sizes, no decisions)


def run(client, url, method="get", **kw):
    with Statements() as s:
        r = getattr(client, method)(url, headers=H, **kw)
    assert r.status_code == 200, (url, r.status_code, r.data[:200])
    return " ;; ".join(" ".join(x.split()) for x in s.sql)


def authors(client):
    return {a["id"]: a for a in client.get("/api/authors", headers=H).get_json()}


@pytest.fixture
def library(env, client):
    write_posts(env["media"], 0, 12)
    index(env)
    for url in ("/api/authors", "/api/people", "/api/people/suggestions", "/api/storage"):
        client.get(url, headers=H)
    return env


def review(client):
    pid = client.get("/api/posts?limit=1", headers=H).get_json()["posts"][0]["id"]
    assert client.post("/api/review", json={"posts": [pid], "decision": "keep"}, headers=H).status_code == 200


def test_a_review_decision_keeps_the_account_list(library, client):
    review(client)
    for url in ("/api/authors", "/api/people", "/api/people/suggestions"):
        sql = run(client, url)
        assert HISTORY not in sql and BYTES not in sql, url


def test_storage_after_a_decision_reads_the_decided_posts_only(library, client):
    before = client.get("/api/storage", headers=H).get_json()
    review(client)
    sql = run(client, "/api/storage")
    assert "FROM decisions d JOIN posts p" in sql
    assert SIZES not in sql and HISTORY not in sql
    after = client.get("/api/storage", headers=H).get_json()
    kept = lambda s: sum(a["kept_bytes"] for a in s["by_author"])  # noqa: E731
    unrev = lambda s: sum(a["unreviewed_bytes"] for a in s["by_author"])  # noqa: E731
    assert kept(after) > kept(before) and unrev(after) < unrev(before)
    assert kept(after) + unrev(after) == kept(before) + unrev(before)
    assert after["totals"] == before["totals"]


def test_a_new_post_shows_right_away(library, client):
    n = len(authors(client))
    conn = db.connect()
    with conn:
        conn.execute("UPDATE posts SET author_id = 'someone_new', author_handle = 'someone.new' "
                     "WHERE id = (SELECT id FROM posts LIMIT 1)")
    got = authors(client)
    assert len(got) == n + 1 and got["someone_new"]["handle"] == "someone.new"


def test_a_write_from_another_process_shows_right_away(library, client):
    """The Rust front or a second process: only the database file is shared."""
    aid = next(iter(authors(client)))
    other = sqlite3.connect(db._path)
    with other:
        other.execute("UPDATE posts SET author_name = 'Renamed Elsewhere' WHERE author_id = ?", (aid,))
    other.close()
    assert authors(client)[aid]["name"] == "Renamed Elsewhere"


def test_a_rename_an_alias_and_a_person_link_show_right_away(library, client):
    a, b = list(authors(client))[:2]
    conn = db.connect()
    with conn:
        conn.execute("INSERT INTO handle_renames(platform, author_id, old, new, at) "
                     "VALUES ('instagram', ?, 'old.name', 'brand.new', 4102444800)", (a,))
    assert authors(client)[a]["handle"] == "brand.new"
    with conn:
        conn.execute("INSERT INTO account_aliases VALUES ('instagram', ?, ?)", (b, a))
    got = authors(client)
    assert b not in got and b in got[a]["aliases"]
    with conn:
        conn.execute("INSERT INTO people(name, created_at) VALUES ('Linked Person', 1)")
        pid = conn.execute("SELECT id FROM people WHERE name = 'Linked Person'").fetchone()[0]
        conn.execute("INSERT INTO person_accounts(person_id, platform, author_id, at) "
                     "VALUES (?, 'instagram', ?, 1)", (pid, a))
    assert authors(client)[a]["person"] == {"id": pid, "name": "Linked Person"}


def test_the_tables_read_are_recorded_for_a_statement_prepared_earlier(library):
    """SQLite asks the authorizer only while preparing a statement: one in
    the connection's statement cache from before must be prepared again (and
    seen), or a value would miss a table it read."""
    conn = db.connect()
    sql = "SELECT COUNT(*) FROM decisions"
    conn.execute(sql).fetchone()                  # cached by the sqlite3 module, prepared without an authorizer
    db._cache.clear()
    db._memo(conn, ("test-count",), lambda c: c.execute(sql).fetchone()[0])
    tables, label, _ = db._cache[(db._path, ("test-count",))]
    assert tables == {"decisions"} and label != ("any",)


def test_a_value_reading_a_table_not_counted_is_dropped_by_any_write(library):
    """meta has no counter: any commit drops what read it, as before."""
    conn = db.connect()
    calls = []

    def compute(c):
        calls.append(1)
        return c.execute("SELECT COUNT(*) FROM meta").fetchone()[0]

    db._memo(conn, ("test-tags",), compute)
    db._memo(conn, ("test-tags",), compute)
    assert len(calls) == 1
    with conn:
        conn.execute("INSERT INTO decisions(post_id, decision, at) SELECT id, 'keep', 1 FROM posts LIMIT 1")
    db._memo(conn, ("test-tags",), compute)
    assert len(calls) == 2


def test_a_nested_value_hands_its_tables_to_the_outer_one(library):
    conn = db.connect()
    db._cache.clear()
    db.aliases(conn)                              # cached on its own first: reused below, not computed
    db._memo(conn, ("test-outer",), lambda c: (db.aliases(c), c.execute("SELECT 1 FROM tags").fetchall()))
    tables = db._cache[(db._path, ("test-outer",))][0]
    assert {"account_aliases", "account_names", "tags"} <= tables
    with conn:
        conn.execute("INSERT INTO account_aliases VALUES ('instagram', 'nobody', 'nobody2')")
    calls = []
    db._memo(conn, ("test-outer",), lambda c: calls.append(1))
    assert calls == [1]


def test_tag_counts_are_not_changed_by_the_counters(library, client):
    """organize.py counts the tags it adds and removes by rowcount: the
    counters' trigger writes would add to total_changes."""
    ids = [p["id"] for p in client.get("/api/posts?limit=3", headers=H).get_json()["posts"]]
    r = client.post("/api/tags/apply", json={"posts": ids, "add": ["x1"]}, headers=H)
    assert r.get_json()["added"] == 3, r.get_json()
    r = client.post("/api/tags/apply", json={"posts": ids, "remove": ["x1"]}, headers=H)
    assert r.get_json()["removed"] == 3, r.get_json()


def test_migration_38_counters_and_index(env):
    conn = db.connect()
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert "posts_account_names" in names and "posts_author" not in names
    counted = {r[0] for r in conn.execute("SELECT name FROM table_versions")}
    assert {"posts", "media", "decisions", "account_aliases", "person_accounts", "people",
            "handle_renames", "account_files", "no_sync_accounts", "profiles"} <= counted
    assert "meta" not in counted
    triggers = {r[0] for r in conn.execute("SELECT tbl_name FROM sqlite_master WHERE type = 'trigger' "
                                           "AND name LIKE 'tv_%'")}
    assert triggers == counted
