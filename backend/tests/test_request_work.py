"""What the pages' requests cost, counted rather than timed: SQL statements
on the request's connection, the plans of the Feed's queries, the blocks a
file is streamed in. A large library made requests hold Python's lock for
seconds (aliases() computed again for every account inside /api/sources),
and a video streamed in 8 KiB blocks then stuttered."""
import os

from fakes import base_name, noise_png, owner, post_node, write_meta

import app as app_module
import db
from test_perf import Statements, index, write_posts

H = {"X-FeedVault": "1"}
ALIASES = "FROM account_aliases a WHERE EXISTS"     # db._alias_map's query


def run(client, url):
    """The statements ``url`` runs on the request's connection."""
    with Statements() as s:
        r = client.get(url, headers=H)
    assert r.status_code == 200, (url, r.status_code, r.data[:200])
    return s.sql


def filename_only_accounts(env, n):
    """``n`` Instagram accounts, each with a post from metadata (its numeric
    id) and its folder's name as an alias (posts rebuilt from file names),
    as people.refresh_aliases leaves them; and a source each."""
    conn = db.connect()
    for i in range(n):
        handle = f"acct{i:03d}"
        folder = env["media"] / handle
        folder.mkdir()
        ts = 1_700_000_000 + i * 60
        write_meta(str(folder / base_name(ts)), post_node(f"F{i:04d}", ts, owner(handle, 9000 + i, handle), "x"))
        noise_png(str(folder / (base_name(ts) + ".jpg")), 500 + i)
    index(env)
    with conn:
        for i in range(n):
            conn.execute("INSERT OR IGNORE INTO account_aliases VALUES ('instagram', ?, ?)", (f"acct{i:03d}", str(9000 + i)))
            conn.execute("INSERT INTO sources (platform, author_id, tool, target, folder, created_at) "
                         "VALUES ('instagram', ?, 'instaloader', ?, ?, 1700000000)",
                         (str(9000 + i), f"acct{i:03d}", str(env["media"] / f"acct{i:03d}")))


ALIAS_PAGES = ["/api/sources", "/api/people", "/api/people/suggestions", "/api/links", "/api/new",
               "/api/storage", "/api/authors"]


def test_account_aliases_are_read_once_a_request(env, client):
    """aliases() under another cached computation (accounts(), a source
    listing's folder counts, canonical() in a loop) is read once and reused,
    not computed again for every account: /api/sources ran it 8,600 times on
    a library of 200 sources (3.4 s)."""
    filename_only_accounts(env, 12)
    for url in ALIAS_PAGES:
        db._cache.clear()
        sql = run(client, url)
        assert sum(ALIASES in " ".join(s.split()) for s in sql) <= 1, url


def test_a_cached_value_is_dropped_by_a_write(env, client):
    """Reused only until the next commit, nested or not."""
    write_posts(env["media"], 0, 9)
    index(env)
    before = client.get("/api/stats", headers=H).get_json()
    authors = client.get("/api/authors", headers=H).get_json()
    pid = client.get("/api/posts?limit=1", headers=H).get_json()["posts"][0]["id"]
    assert client.post("/api/review", json={"posts": [pid], "decision": "keep"}, headers=H).status_code == 200
    after = client.get("/api/stats", headers=H).get_json()
    assert after["kept"] == before["kept"] + 1 and after["unreviewed"] == before["unreviewed"] - 1
    conn = db.connect()
    with conn:
        conn.execute("UPDATE posts SET author_name = 'Renamed' WHERE author_id = ?", (authors[0]["id"],))
    assert "Renamed" in {a["name"] for a in client.get("/api/authors", headers=H).get_json()}


def test_what_the_pages_ask_again_runs_no_query(env, client):
    """The same answer again, with nothing written since, is the cached
    one: Storage's /api/stats, the Creators page's /api/new and /api/authors,
    the Duplicates page's status (every 2 s), and the Feed's total on every
    page of its infinite scroll."""
    write_posts(env["media"], 0, 9)
    index(env)
    for url in ["/api/stats", "/api/stats?person=1", "/api/new", "/api/authors", "/api/duplicates/status"]:
        run(client, url)
        assert run(client, url) == [], url
    run(client, "/api/posts?limit=3&offset=0&platform=instagram")
    later = run(client, "/api/posts?limit=3&offset=3&platform=instagram")
    assert not any(s.startswith("SELECT COUNT(*) FROM posts") for s in later), later


def plan(sql_list, needle):
    """EXPLAIN QUERY PLAN of the statement in ``sql_list`` holding ``needle``."""
    conn = db.connect()
    found = [s for s in sql_list if needle in s]
    assert found, needle
    sql = found[0]
    # The traced text has its arguments bound: explain it as it ran.
    return " | ".join(r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + sql))


def test_feed_pages_read_the_order_index(env, client):
    """A page of the Feed, newest or oldest first, by posted or saved date,
    walks an index in that order (migration 37) and stops after the page:
    no temporary b-tree sorting every post for each page."""
    write_posts(env["media"], 0, 9)
    index(env)
    for url, index_name in [("/api/posts?limit=3&offset=3", "posts_posted_order"),
                            ("/api/posts?limit=3&sort=posted&order=asc", "posts_posted_order"),
                            ("/api/posts?limit=3&sort=saved&order=asc", "posts_saved_order"),
                            ("/api/posts?limit=3&review=unreviewed", "posts_posted_order")]:
        db._cache.clear()
        p = plan(run(client, url), "ORDER BY")
        assert index_name in p and "TEMP B-TREE" not in p, (url, p)
    # New posts are a range of first_seen: a few rows, read through that index, then sorted.
    db._cache.clear()
    client.post("/api/new/seen", json={"at": 1}, headers=H)
    p = plan(run(client, "/api/posts?limit=3&new=1"), "ORDER BY")
    assert "posts_first_seen" in p, p


def test_migration_37_replaces_the_single_date_indexes(env):
    names = {r[0] for r in db.connect().execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"posts_posted_order", "posts_saved_order"} <= names
    assert not {"posts_posted", "posts_saved"} & names


def test_media_is_streamed_in_large_blocks(env, client):
    """Each block takes Python's lock back to be read and sent: in 8 KiB
    blocks a video crawled (under 1 MB/s) while another request ran Python.
    A Range request still gets exactly its bytes."""
    write_posts(env["media"], 0, 1)
    index(env)
    m = db.connect().execute("SELECT id, path FROM media LIMIT 1").fetchone()
    data = os.urandom(3 * app_module.MEDIA_CHUNK + 1234)
    with open(m["path"], "wb") as f:
        f.write(data)
    r = client.get(f"/media/{m['id']}", headers=H, buffered=False)
    blocks = [len(b) for b in r.response]
    r.close()
    assert sum(blocks) == len(data)
    assert blocks[0] == app_module.MEDIA_CHUNK and len(blocks) == 4
    start, end = 100_000, 100_000 + 2 * app_module.MEDIA_CHUNK
    r = client.get(f"/media/{m['id']}", headers={**H, "Range": f"bytes={start}-{end}"})
    assert r.status_code == 206 and r.data == data[start:end + 1]
    assert r.headers["Content-Range"] == f"bytes {start}-{end}/{len(data)}"
