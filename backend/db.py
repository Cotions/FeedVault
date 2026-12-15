"""The SQLite index.

Everything here is derived from the media folders and can be rebuilt by a
rescan, except the user's own tables (review decisions, tags,
collections, people, sources, links). Those are mirrored to JSON files by
userdata.py so a rebuild can restore them.
"""
import glob
import json
import os
import re
import sqlite3
import string
import threading
import time

import config
import links
import thumbs

# Version 1: the schema as first released. Its CREATE statements are kept as
# they were; every later change is a new function in MIGRATIONS below.
SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS posts (
    n             INTEGER PRIMARY KEY,       -- stable rowid, shared with posts_fts
    id            TEXT NOT NULL UNIQUE,      -- platform:post_id
    platform      TEXT NOT NULL,
    post_id       TEXT NOT NULL,
    url           TEXT,
    kind          TEXT NOT NULL,
    author_id     TEXT,
    author_handle TEXT,
    author_name   TEXT,
    posted_at     INTEGER,
    saved_at      INTEGER NOT NULL,          -- first time a scan saw it
    text          TEXT NOT NULL DEFAULT '',
    likes         INTEGER,
    comments      INTEGER,
    views         INTEGER,
    location      TEXT,
    album         TEXT,                      -- highlight title, collection
    hashtags      TEXT NOT NULL DEFAULT '[]',
    tool          TEXT NOT NULL,
    tool_version  TEXT,
    meta_path     TEXT NOT NULL UNIQUE,
    meta_mtime    REAL,
    meta_size     INTEGER,
    missing       INTEGER NOT NULL DEFAULT 0,
    indexed_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS posts_posted ON posts(posted_at DESC);
CREATE INDEX IF NOT EXISTS posts_saved  ON posts(saved_at DESC);
CREATE INDEX IF NOT EXISTS posts_author ON posts(platform, author_id);

CREATE TABLE IF NOT EXISTS media (
    id          INTEGER PRIMARY KEY,
    post_id     TEXT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    idx         INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    path        TEXT NOT NULL UNIQUE,
    poster_path TEXT,
    size        INTEGER,
    missing     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS media_post ON media(post_id, idx);

CREATE TABLE IF NOT EXISTS unmatched (
    path   TEXT PRIMARY KEY,
    size   INTEGER,
    mtime  REAL,
    reason TEXT NOT NULL
);

-- Review decisions are the user's own data, not derived from disk: rescans
-- never touch this table, and it is mirrored to decisions.json.
CREATE TABLE IF NOT EXISTS decisions (
    post_id  TEXT PRIMARY KEY,
    decision TEXT NOT NULL,                  -- "keep"
    at       INTEGER NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS posts_fts USING fts5(
    id UNINDEXED, text, author_handle, author_name, album,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""


class SchemaTooNew(RuntimeError):
    """The database was written by a newer FeedVlt than this one."""


def _statements(sql):
    """Split a script into statements. executescript() would commit halfway
    through a migration, so migrations run statement by statement."""
    out, buf = [], ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out


def _migrate_1(conn):
    for stmt in _statements(SCHEMA_V1):
        conn.execute(stmt)


def _migrate_2(conn):
    """Storage view: size sums per post read from the index alone, and an
    index for the largest files. media_post is widened rather than joined by
    a second index on post_id, which slowed a first scan by another 10%."""
    conn.execute("DROP INDEX IF EXISTS media_post")
    conn.execute("CREATE INDEX IF NOT EXISTS media_post_size ON media(post_id, idx, missing, size)")
    # Not partial (WHERE missing = 0): the planner then picked it for every
    # missing = 0 filter, ten times slower than media_post_size.
    conn.execute("CREATE INDEX IF NOT EXISTS media_size ON media(size)")


def _migrate_3(conn):
    """Duplicates: the same post downloaded again into another folder. Only
    the first copy becomes a post; every other one is recorded here, with its
    files, so it can be compared and trashed. Derived from disk like posts:
    a rescan drops a copy whose metadata file is gone."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS copies (
            id         INTEGER PRIMARY KEY,
            post_id    TEXT NOT NULL,              -- the indexed post it is another copy of
            meta_path  TEXT NOT NULL UNIQUE,
            meta_mtime REAL,
            media      TEXT NOT NULL DEFAULT '[]', -- JSON [{idx, kind, path, poster_path, size}]
            first_seen INTEGER NOT NULL
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS copies_post ON copies(post_id)")


def _migrate_4(conn):
    """Exact duplicates by content. media_hash is a cache filled by the
    background worker in hashing.py, valid while a file's size and mtime are
    unchanged. dismissed_duplicates is user data ("not a duplicate"), never
    touched by scans and mirrored to JSON by userdata.py."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS media_hash (
            path      TEXT PRIMARY KEY,
            size      INTEGER NOT NULL,
            mtime_ns  INTEGER NOT NULL,
            partial   TEXT NOT NULL,                -- sha1 of the first and last MiB
            full      TEXT,                         -- sha1 of the whole file, when needed
            width     INTEGER,                      -- images: read from the header while hashing
            height    INTEGER,
            hashed_at INTEGER NOT NULL
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS dismissed_duplicates (
            key  TEXT PRIMARY KEY,                  -- JSON list, sorted: the group's members
            kind TEXT NOT NULL,                     -- copies | content
            at   INTEGER NOT NULL
        )""")


def _migrate_5(conn):
    """Visually similar media: a 64-bit dHash per image and video, in the
    same cache row as the content hashes (valid while size and mtime are
    unchanged). Every image and video gets a row now, not only files with a
    twin, so ``partial`` becomes optional: SQLite cannot drop NOT NULL in
    place, so the table is rebuilt, keeping what was hashed."""
    conn.execute("""
        CREATE TABLE media_hash_v5 (
            path      TEXT PRIMARY KEY,
            size      INTEGER NOT NULL,
            mtime_ns  INTEGER NOT NULL,
            partial   TEXT,                         -- sha1 of the first and last MiB, files that may have a twin
            full      TEXT,                         -- sha1 of the whole file, when needed
            width     INTEGER,                      -- images: header; videos: ffprobe, 0 when it failed
            height    INTEGER,
            hashed_at INTEGER NOT NULL,
            dhash     INTEGER,                      -- 64-bit difference hash (signed), NULL if unreadable
            dhash_at  INTEGER                       -- when the dHash was attempted; NULL: not yet
        )""")
    conn.execute("""
        INSERT INTO media_hash_v5(path, size, mtime_ns, partial, full, width, height, hashed_at)
        SELECT path, size, mtime_ns, partial, full, width, height, hashed_at FROM media_hash""")
    conn.execute("DROP TABLE media_hash")
    conn.execute("ALTER TABLE media_hash_v5 RENAME TO media_hash")


def _migrate_6(conn):
    """Tags: user data, never touched by scans and mirrored to JSON by
    userdata.py. Keyed by post id, not removed with the post, so a post
    restored from the trash finds its tags again (organize.py)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tags (
            id         INTEGER PRIMARY KEY,
            name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
            color      TEXT,
            created_at INTEGER NOT NULL
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS post_tags (
            post_id TEXT NOT NULL,
            tag_id  INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
            at      INTEGER NOT NULL,
            PRIMARY KEY (post_id, tag_id)
        ) WITHOUT ROWID""")
    conn.execute("CREATE INDEX IF NOT EXISTS post_tags_tag ON post_tags(tag_id, post_id)")


def _migrate_7(conn):
    """Collections: named, ordered sets of posts. User data with the same
    rules as tags (organize.py)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS collections (
            id         INTEGER PRIMARY KEY,
            name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
            cover_post TEXT,                        -- a post id, or NULL: the first post
            created_at INTEGER NOT NULL,
            position   INTEGER NOT NULL
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS collection_posts (
            collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
            post_id       TEXT NOT NULL,
            position      INTEGER NOT NULL,
            at            INTEGER NOT NULL,
            PRIMARY KEY (collection_id, post_id)
        ) WITHOUT ROWID""")
    conn.execute("CREATE INDEX IF NOT EXISTS collection_posts_order ON collection_posts(collection_id, position)")
    conn.execute("CREATE INDEX IF NOT EXISTS collection_posts_post ON collection_posts(post_id)")


def _migrate_8(conn):
    """Side files: files a post owns besides its media, posters and metadata
    path (gallery-dl's other per-file JSONs, music, subtitles), as a JSON list
    of paths, so the trash can move them with the post."""
    conn.execute("ALTER TABLE posts ADD COLUMN side_files TEXT NOT NULL DEFAULT '[]'")
    conn.execute("ALTER TABLE copies ADD COLUMN side_files TEXT NOT NULL DEFAULT '[]'")


def _migrate_9(conn):
    """Jobs (jobs.py): the queue and the last HISTORY_KEPT jobs, each with
    the last lines of its output once it has ended. Operational data, not
    the user's: not mirrored by userdata.py, and losing it loses nothing."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            kind       TEXT NOT NULL,
            params     TEXT NOT NULL,              -- JSON object, as checked by the kind
            argv       TEXT NOT NULL,              -- JSON list, for display: the tool's name, not its path
            cwd        TEXT NOT NULL,
            lock_group TEXT NOT NULL,
            state      TEXT NOT NULL,              -- queued running done failed cancelled interrupted
            created_at INTEGER NOT NULL,
            started_at INTEGER,
            ended_at   INTEGER,
            exit_code  INTEGER,
            rescan     TEXT,                       -- folder indexed when it exits 0, or NULL
            full_scan  INTEGER NOT NULL DEFAULT 0,
            result     TEXT,                       -- JSON object, or NULL
            message    TEXT,
            tail       TEXT NOT NULL DEFAULT '[]'  -- JSON [[n, text]], once ended
        )""")


def _migrate_10(conn):
    """People (people.py): accounts, a platform and an author id as indexed,
    linked into one person. people and person_accounts are user data, never
    touched by scans and mirrored to JSON by userdata.py; an account belongs
    to one person at most. account_aliases is derived on every scan: a
    folder-name author id (posts rebuilt from file names) that is the same
    account as a numeric id found in the same folder's metadata."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS people (
            id         INTEGER PRIMARY KEY,
            name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
            notes      TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS person_accounts (
            person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
            platform  TEXT NOT NULL,
            author_id TEXT NOT NULL,
            at        INTEGER NOT NULL,
            PRIMARY KEY (platform, author_id)
        ) WITHOUT ROWID""")
    conn.execute("CREATE INDEX IF NOT EXISTS person_accounts_person ON person_accounts(person_id)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS account_aliases (
            platform  TEXT NOT NULL,
            alias_id  TEXT NOT NULL,                -- the folder name, as filename-only posts carry it
            author_id TEXT NOT NULL,                -- the account's id from metadata
            PRIMARY KEY (platform, alias_id)
        ) WITHOUT ROWID""")


def _migrate_11(conn):
    """Link suggestions (people.suggestions). profiles is derived on every
    scan: an account's bio and links as its metadata has them (instaloader's
    Profile file, gallery-dl's author dict). dismissed_suggestions is user
    data, mirrored to JSON by userdata.py."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS profiles (
            platform  TEXT NOT NULL,
            author_id TEXT NOT NULL,
            handle    TEXT,
            bio       TEXT NOT NULL DEFAULT '',
            urls      TEXT NOT NULL DEFAULT '[]',   -- JSON list
            at        INTEGER,                      -- how recent (newest wins)
            source    TEXT NOT NULL,                -- the metadata file
            PRIMARY KEY (platform, author_id)
        ) WITHOUT ROWID""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS dismissed_suggestions (
            key TEXT PRIMARY KEY,                   -- JSON list, sorted: the accounts, "platform:id"
            at  INTEGER NOT NULL
        )""")


def _migrate_12(conn):
    """Sources (sources.py): where a person's or an account's posts are
    downloaded from, a tool and its target, and the folder it writes to. User
    data, mirrored to JSON by userdata.py; one source per tool and target.
    person_id is set for a source added to a person before any of its posts
    is indexed; once the source has an account, the account's person wins
    (see sources.owner)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sources (
            id           INTEGER PRIMARY KEY,
            person_id    INTEGER REFERENCES people(id) ON DELETE SET NULL,
            platform     TEXT NOT NULL,
            author_id    TEXT,                         -- the account, as indexed, or NULL before its first post
            tool         TEXT NOT NULL,
            target       TEXT NOT NULL,                -- what the tool is given: a handle, a URL
            folder       TEXT NOT NULL,                -- absolute, inside a media root
            options      TEXT NOT NULL DEFAULT '{}',   -- JSON object, see sources.clean_options
            created_at   INTEGER NOT NULL,
            last_sync_at INTEGER,                      -- when the last sync ended
            last_job_id  INTEGER,
            last_result  TEXT,                         -- JSON {state, error, message, added}, or NULL
            UNIQUE (tool, target)
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS sources_person ON sources(person_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS sources_account ON sources(platform, author_id)")


def _migrate_13(conn):
    """A running job's process (jobs.py): pid, start time in clock ticks since
    boot (field 22 of /proc/<pid>/stat) and executable, so the next start
    can stop a process a killed FeedVlt left behind, and nothing else."""
    for column in ("pid INTEGER", "pid_start INTEGER", "pid_exe TEXT"):
        conn.execute(f"ALTER TABLE jobs ADD COLUMN {column}")


def _migrate_14(conn):
    """New posts (news.py). posts.first_seen: when the index first had the
    post, set on insert only (0: known before this, or found by the scan
    that built the index). seen_at: the user's one high-water mark, user
    data mirrored by userdata.py; a post is new when first_seen is after it.
    A database already in use starts with it at now, so its whole archive
    is not new; a new one starts without, for userdata.py to restore it."""
    conn.execute("ALTER TABLE posts ADD COLUMN first_seen INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS posts_first_seen ON posts(first_seen)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS seen_at (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            at INTEGER NOT NULL
        )""")
    conn.execute("INSERT INTO seen_at(id, at) SELECT 1, ? WHERE EXISTS (SELECT 1 FROM posts)", (int(time.time()),))


def _migrate_15(conn):
    """Posts the Save button added (save.py), user data mirrored by
    userdata.py. Saved one by one, not synced, so they never seed an
    instaloader stamp (sync.trusted_newest), whatever folder they are in;
    an entry goes once a stamp later than its post exists. Filled from the
    Save jobs kept, for the saves made before."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS saved_posts (
            post_id  TEXT PRIMARY KEY,
            saved_at INTEGER NOT NULL
        )""")
    # Saves made before: the Save jobs still kept (the last 100 jobs) that added their post.
    for result, at in conn.execute("SELECT result, COALESCE(ended_at, created_at) FROM jobs "
                                   "WHERE kind = 'instaloader-post' AND state = 'done'").fetchall():
        try:
            r = json.loads(result or "null")
        except ValueError:
            continue
        if isinstance(r, dict) and isinstance(r.get("post"), str) and isinstance(r.get("added"), int) \
                and r["added"] > 0:
            conn.execute("INSERT OR IGNORE INTO saved_posts(post_id, saved_at) VALUES (?, ?)", (r["post"], at))


def _migrate_16(conn):
    """Stable account ids (people.refresh_aliases). account_files is derived
    on every scan: instaloader's id files (parsers.AccountFile), whose
    folder is which account, under the handle it had then."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS account_files (
            path      TEXT PRIMARY KEY,             -- the id file
            platform  TEXT NOT NULL,
            author_id TEXT NOT NULL,
            handle    TEXT NOT NULL,                -- lowercase, as instaloader names folders
            at        INTEGER                       -- the file's mtime
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS account_files_account ON account_files(platform, author_id)")


def _migrate_17(conn):
    """Handle history (db._accounts). handle_renames is user data, mirrored
    by userdata.py: a new handle the user accepted for a source
    (sources.rename), the account's old and new handle and when."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS handle_renames (
            platform  TEXT NOT NULL,
            author_id TEXT NOT NULL,
            old       TEXT NOT NULL,
            new       TEXT NOT NULL,
            at        INTEGER NOT NULL,
            PRIMARY KEY (platform, author_id, old, new)
        ) WITHOUT ROWID""")


def _migrate_18(conn):
    """New posts per person and per account (news.py). seen_marks: the
    "Mark seen" of a person or of an account, one row for each account it
    covered (folder-name aliases too), user data mirrored by userdata.py. A
    post is new when its first_seen is after the global mark (seen_at) and
    after its account's own mark here."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS seen_marks (
            platform  TEXT NOT NULL,
            author_id TEXT NOT NULL,
            at        INTEGER NOT NULL,
            PRIMARY KEY (platform, author_id)
        ) WITHOUT ROWID""")


def _migrate_19(conn):
    """The notifications list (notify.py): one entry for a sync that brought
    new posts or failed. Operational, like jobs: not user data, pruned to
    the newest notify.KEPT. ``text`` is scrubbed tool output and handles,
    shown as text. A "new" entry opens the posts its sync indexed: those of
    ``folder`` first seen from ``seen_from`` to ``seen_to``."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            at        INTEGER NOT NULL,
            kind      TEXT NOT NULL,
            text      TEXT NOT NULL,
            job_id    INTEGER,
            source_id INTEGER,
            person_id INTEGER,
            platform  TEXT,
            author_id TEXT,
            state     TEXT,
            count     INTEGER NOT NULL DEFAULT 0,
            folder    TEXT,
            seen_from INTEGER,
            seen_to   INTEGER,
            scheduled INTEGER NOT NULL DEFAULT 0,
            read      INTEGER NOT NULL DEFAULT 0
        )""")


def _migrate_20(conn):
    """Mute (news.py): a muted person or account makes no notification and no
    toast, and its new posts are left out of the global count. User data,
    mirrored by userdata.py: muted_people by person (exported by name, as
    person_accounts), muted_accounts by platform and account id."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS muted_people (
            person_id INTEGER PRIMARY KEY REFERENCES people(id) ON DELETE CASCADE,
            at        INTEGER NOT NULL
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS muted_accounts (
            platform  TEXT NOT NULL,
            author_id TEXT NOT NULL,
            at        INTEGER NOT NULL,
            PRIMARY KEY (platform, author_id)
        ) WITHOUT ROWID""")


def _migrate_21(conn):
    """Links (links.py): any web address, tied to a person or to no one. User
    data, mirrored by userdata.py by URL, the person by name; the URL is
    stored cleaned (links.clean_url) and saved once. ``position`` orders a
    person's links (NULL for a link of no one). Its kind (social or other)
    is read from the host, never stored."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS links (
            id         INTEGER PRIMARY KEY,
            url        TEXT NOT NULL UNIQUE,
            title      TEXT NOT NULL DEFAULT '',
            notes      TEXT NOT NULL DEFAULT '',
            person_id  INTEGER REFERENCES people(id) ON DELETE SET NULL,
            position   INTEGER,
            created_at INTEGER NOT NULL
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS links_person ON links(person_id)")


def _migrate_22(conn):
    """Content duplicates (duplicates._content_components) read the files
    that share a size and full sha1: by this index, the few rows with a twin
    instead of grouping every hashed file, on each listing."""
    conn.execute("CREATE INDEX IF NOT EXISTS media_hash_full ON media_hash(full, size) WHERE full IS NOT NULL")


def _migrate_23(conn):
    """When a link was last given to its person (links.recent_people: the
    quick-add's "recent" people): set as it is created with one, or moved to
    another; NULL for a link of no one. A link already tied counts from
    when it was saved."""
    conn.execute("ALTER TABLE links ADD COLUMN tied_at INTEGER")
    conn.execute("UPDATE links SET tied_at = created_at WHERE person_id IS NOT NULL")


def _migrate_24(conn):
    """A person's gender, country and labels (people.py). User data, like
    the rest of a person: gender and country are columns of people ('' for
    unset; country an ISO 3166-1 alpha-2 code, uppercase), exported with it
    in people.json. Labels are free-form, many per person, unique per person
    without regard to case, and apart from post tags; person_labels is
    mirrored by userdata.py, the person by name."""
    conn.execute("ALTER TABLE people ADD COLUMN gender TEXT NOT NULL DEFAULT ''")
    conn.execute("ALTER TABLE people ADD COLUMN country TEXT NOT NULL DEFAULT ''")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS person_labels (
            person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
            label     TEXT NOT NULL COLLATE NOCASE,
            at        INTEGER NOT NULL,
            PRIMARY KEY (person_id, label)
        ) WITHOUT ROWID""")
    conn.execute("CREATE INDEX IF NOT EXISTS person_labels_label ON person_labels(label)")


def _migrate_25(conn):
    """A person's profile picture (avatars.py): the name of its files under
    ``<data_dir>/avatars/`` ('' for none), a hash of the picture, so two
    people with the same one share it. User data, exported with the person
    in people.json; the files themselves are never in the media folders."""
    conn.execute("ALTER TABLE people ADD COLUMN avatar TEXT NOT NULL DEFAULT ''")


# What every option of a source was before download defaults (version 26):
# a frozen copy of sources.BUILTIN as it was then.
_OPTIONS_25 = {"full_history": False, "session": None, "content": None, "media": "all", "since": None,
               "first_posts": None, "script": None, "schedule": "off"}


def _migrate_26(conn):
    """A source stores only the options it sets itself, as {"v": 2, option:
    value}; any other follows its platform's download defaults
    (sources.py). Options stored before had every key: those equal to what
    they were by default then become inherited, the rest stay as set. So
    nothing changes until a default is set in Settings."""
    for sid, text in conn.execute("SELECT id, options FROM sources").fetchall():
        try:
            stored = json.loads(text or "{}")
        except ValueError:
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        if stored.get("v") == 2:
            continue
        kept = {k: v for k, v in stored.items() if k in _OPTIONS_25 and v != _OPTIONS_25[k]}
        conn.execute("UPDATE sources SET options = ? WHERE id = ?", (json.dumps({"v": 2, **kept}), sid))


def _migrate_27(conn):
    """Don't sync (nosync.py): a person or an account whose sources never
    sync (no Sync, no Sync all, no schedule) and get no source suggestion;
    their posts stay as they are. User data, mirrored by userdata.py as the
    mutes are: no_sync_people by person (exported by name), no_sync_accounts
    by platform and account id. CREATE IF NOT EXISTS: a file that has them
    already is left as it is."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS no_sync_people (
            person_id INTEGER PRIMARY KEY REFERENCES people(id) ON DELETE CASCADE,
            at        INTEGER NOT NULL
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS no_sync_accounts (
            platform  TEXT NOT NULL,
            author_id TEXT NOT NULL,
            at        INTEGER NOT NULL,
            PRIMARY KEY (platform, author_id)
        ) WITHOUT ROWID""")


def _migrate_28(conn):
    """Saved links lose their tracking parameters (links.clean_url: utm_*,
    TikTok's _r and _t, igsh, si…), as a link saved from now on does. Links
    whose URLs become one (a URL is saved once) are merged into the oldest
    by _merge_links_28; one it cannot take (another person's, or notes too
    long joined) is kept apart, so no link loses its notes, title or
    person. Then links.json is written again at the next start
    (userdata.restore_all, by the mark in meta), so a rebuilt index does
    not bring back what went.
    The cleaning is links.clean_url's, whatever it is when this runs: a
    later change to what it drops needs a migration of its own for the
    links saved by then."""
    groups = {}
    for lid, url in conn.execute("SELECT id, url FROM links ORDER BY created_at, id").fetchall():
        groups.setdefault(links.clean_url(url) or url, []).append((lid, url))
    cleaned = merged = apart = 0
    for clean, group in groups.items():
        (keep, keep_url), held = group[0], set()
        for lid, url in group[1:]:
            if _merge_links_28(conn, keep, lid):
                merged += 1
            else:
                held.add(url)
                apart += 1
        if keep_url != clean and clean not in held:
            conn.execute("UPDATE links SET url = ? WHERE id = ?", (clean, keep))
            cleaned += 1
    if cleaned or merged:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('userdata_stale', 'links')")
        print(f"[db] Links: tracking parameters dropped from {cleaned}, {merged} merged into an older link "
              f"with the same address, {apart} kept apart (another person's, or notes too long joined)")


def _merge_links_28(conn, keep, other):
    """Migration 28: the link ``other`` into ``keep``, then ``other``
    deleted; whether it was. ``keep`` keeps its title, or takes other's when
    it has none; other's notes go below its own when they are not there
    already; it takes other's person (its place and tied_at too) when it has
    none. Not merged: two links of two people (the links table at version
    28 has one person per link), or notes that would be longer than
    links.MAX_NOTES (a restore would skip the row). The one place two
    links become one: a link tied to several people would union them here."""
    k = conn.execute("SELECT title, notes, person_id FROM links WHERE id = ?", (keep,)).fetchone()
    o = conn.execute("SELECT title, notes, person_id, position, tied_at FROM links WHERE id = ?", (other,)).fetchone()
    if k[2] is not None and o[2] is not None and k[2] != o[2]:
        return False
    notes = k[1] if not o[1] or o[1] in k[1].split("\n\n") else f"{k[1]}\n\n{o[1]}" if k[1] else o[1]
    if len(notes) > links.MAX_NOTES:
        return False
    conn.execute("DELETE FROM links WHERE id = ?", (other,))
    conn.execute("UPDATE links SET title = ?, notes = ? WHERE id = ?", (k[0] or o[0], notes, keep))
    if k[2] is None and o[2] is not None:
        conn.execute("UPDATE links SET person_id = ?, position = ?, tied_at = ? WHERE id = ?",
                     (o[2], o[3], o[4], keep))
    return True


def _migrate_29(conn):
    """A person's rating (people.py): 1 to 10, the half stars of five (7 is
    three and a half), NULL for not rated; everyone starts unrated. User
    data, exported with the person in people.json."""
    conn.execute("ALTER TABLE people ADD COLUMN rating INTEGER CHECK (rating BETWEEN 1 AND 10)")


def _migrate_30(conn):
    """A link may be tied to several people (a band's account is the band's
    and each member's): ``link_people`` holds the ties, one row per link and
    person, each with the link's place among that person's links and when
    it was given to them. A link with no row is a link of no one (the Links
    page's Unsorted). Every tie of links.person_id moves there with its
    position and tied_at (one with none counts from when the link was
    saved), and links loses those three columns (rebuilt: a column with a
    foreign key cannot be dropped). Deleting a link or a person drops its
    ties.

    Then the links migration 28 kept apart only because they were two
    people's (links.clean_url makes their URLs one) become one, by
    _merge_links_30, and links.json is written again at the next start."""
    conn.execute("ALTER TABLE links RENAME TO links_28")
    conn.execute("DROP INDEX IF EXISTS links_person")
    conn.execute("""
        CREATE TABLE links (
            id         INTEGER PRIMARY KEY,
            url        TEXT NOT NULL UNIQUE,
            title      TEXT NOT NULL DEFAULT '',
            notes      TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL
        )""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS link_people (
            link_id   INTEGER NOT NULL REFERENCES links(id) ON DELETE CASCADE,
            person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
            position  INTEGER,
            tied_at   INTEGER NOT NULL,
            PRIMARY KEY (link_id, person_id)
        ) WITHOUT ROWID""")
    conn.execute("CREATE INDEX IF NOT EXISTS link_people_person ON link_people(person_id, position)")
    conn.execute("INSERT INTO links(id, url, title, notes, created_at) "
                 "SELECT id, url, title, notes, created_at FROM links_28")
    conn.execute("INSERT INTO link_people(link_id, person_id, position, tied_at) "
                 "SELECT id, person_id, position, COALESCE(tied_at, created_at) FROM links_28 "
                 "WHERE person_id IN (SELECT id FROM people)")
    conn.execute("DROP TABLE links_28")

    groups = {}
    for lid, url in conn.execute("SELECT id, url FROM links ORDER BY created_at, id").fetchall():
        groups.setdefault(links.clean_url(url) or url, []).append((lid, url))
    cleaned = merged = apart = 0
    for clean, group in groups.items():
        if len(group) < 2:
            continue
        (keep, keep_url), held = group[0], set()
        for lid, url in group[1:]:
            if _merge_links_30(conn, keep, lid):
                merged += 1
            else:
                held.add(url)
                apart += 1
        if keep_url != clean and clean not in held:
            conn.execute("UPDATE links SET url = ? WHERE id = ?", (clean, keep))
            cleaned += 1
    if cleaned or merged:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('userdata_stale', 'links')")
        print(f"[db] Links: {merged} merged into an older link with the same address, with their people, "
              f"{cleaned} of them given the clean address, {apart} kept apart (notes too long joined)")


def _merge_links_30(conn, keep, other):
    """Migration 30: the link ``other`` into ``keep`` as _merge_links_28
    does (the title kept, else other's; other's notes below its own when not
    there already), then ``other`` deleted; whether it was. ``keep`` gets
    each of other's people it does not have, with other's place among their
    links and its tied_at: every person keeps the link where they had it.
    A person both had keeps the tie given first (its place and tied_at).
    Not merged: notes that would be longer than links.MAX_NOTES."""
    k = conn.execute("SELECT title, notes FROM links WHERE id = ?", (keep,)).fetchone()
    o = conn.execute("SELECT title, notes FROM links WHERE id = ?", (other,)).fetchone()
    notes = k[1] if not o[1] or o[1] in k[1].split("\n\n") else f"{k[1]}\n\n{o[1]}" if k[1] else o[1]
    if len(notes) > links.MAX_NOTES:
        return False
    # A person both had (K and O theirs, then D too): the tie given first,
    # with its place, so neither link's earlier tie is lost.
    for pid, position, tied_at in conn.execute(
            "SELECT o.person_id, o.position, o.tied_at FROM link_people o JOIN link_people k "
            "ON k.link_id = ? AND k.person_id = o.person_id WHERE o.link_id = ? AND o.tied_at < k.tied_at",
            (keep, other)).fetchall():
        conn.execute("UPDATE link_people SET position = ?, tied_at = ? WHERE link_id = ? AND person_id = ?",
                     (position, tied_at, keep, pid))
    conn.execute("UPDATE OR IGNORE link_people SET link_id = ? WHERE link_id = ?", (keep, other))
    conn.execute("DELETE FROM link_people WHERE link_id = ?", (other,))   # the ties keep had already
    conn.execute("DELETE FROM links WHERE id = ?", (other,))
    conn.execute("UPDATE links SET title = ?, notes = ? WHERE id = ?", (k[0] or o[0], notes, keep))
    return True


def _migrate_31(conn):
    """A profile that is an account or a source of a person is no longer
    also in their Links (#217): each person's links that are one of their
    profiles (biofetch.own_links, by platform and handle through the
    routing table in use) are untied from them only; their other people
    keep them, and one left with no one is deleted. Then links.json
    is written again at the next start. The matching is biofetch's,
    whatever it is when this runs."""
    import biofetch                            # here: it imports db
    import sources
    table = sources.routes(config.load())
    untied, persons = 0, 0
    for (pid,) in conn.execute("SELECT id FROM people ORDER BY id").fetchall():
        ids = biofetch.own_links(conn, pid, table)
        for lid in ids:
            links._drop(conn, lid, pid)
        untied += len(ids)
        persons += bool(ids)
    if untied:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('userdata_stale', 'links')")
        print(f"[db] Links: {untied} taken out of the Links of {persons} people, as they are their accounts "
              "or sources already")


def _migrate_32(conn):
    """A link may be marked "to download" (links.py: the Links page's To
    download tab, filled while the Unsorted queue is sorted out):
    ``download_at``, when it was marked, NULL for not marked. FeedVlt never
    downloads from a link (another app does): the mark is only the user's
    note of it, apart from its people. Every link starts unmarked. User
    data, exported with the link in links.json."""
    conn.execute("ALTER TABLE links ADD COLUMN download_at INTEGER")


def _migrate_33(conn):
    """A person's aliases (people.py): the other names they go by, which the
    searches and pickers find them by too. Many per person, unique per
    person without regard to case, same rules as a person's name. User data:
    person_aliases is mirrored by userdata.py, the person by name."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS person_aliases (
            person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
            alias     TEXT NOT NULL COLLATE NOCASE,
            at        INTEGER NOT NULL,
            PRIMARY KEY (person_id, alias)
        ) WITHOUT ROWID""")


def _migrate_34(conn):
    """A download link has two states (links.py): to download, and
    downloaded, "so we know what was downloaded". ``downloaded_at``: when the
    user said it was, NULL for not yet (and on a link that is not a
    download: ``download_at`` NULL). Every link marked to download so far
    stays to do. FeedVlt still never downloads from a link. User data,
    exported with the link in links.json."""
    conn.execute("ALTER TABLE links ADD COLUMN downloaded_at INTEGER")


def _migrate_35(conn):
    """gallery-dl posts with an author handle and no author id (a site that
    gives a user name only) now take the handle as the id (parsers/gallery_dl.py):
    their metadata is read again at the next scan (no size: changed), so they
    get an account, and their source and person."""
    conn.execute("UPDATE posts SET meta_size = NULL WHERE tool = 'gallery-dl' "
                 "AND author_id IS NULL AND author_handle IS NOT NULL")


def _migrate_36(conn):
    """A video's length in seconds (media_hash.duration), read by the same
    ffprobe call as its width and height (hashing.video_probe): NULL until
    probed, 0 when probed and unknown. The hashing worker fills it in for
    every video, those in a duplicates group first; the keeper rule prefers
    the longer of two copies of a video."""
    conn.execute("ALTER TABLE media_hash ADD COLUMN duration REAL")


def _migrate_37(conn):
    """The Feed's two orders (list_posts: posted or saved, then the other
    date, then id) read from an index instead of sorting every post in a
    temporary b-tree for each page (60 ms a page on 40k posts, 350 ms at
    offset 30,000). They replace posts_posted and posts_saved, whose single
    column they start with."""
    conn.execute("CREATE INDEX IF NOT EXISTS posts_posted_order ON posts(posted_at, saved_at, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS posts_saved_order ON posts(saved_at, posted_at, id)")
    conn.execute("DROP INDEX IF EXISTS posts_posted")
    conn.execute("DROP INDEX IF EXISTS posts_saved")


# Tables whose writes are counted (table_versions, bumped by triggers), so a
# cached value (_memo) that read only counted tables outlives a write to
# any other: a review decision no longer drops the account list. Left out:
# the FTS index (a virtual table takes no trigger), meta and the internal
# tables. A value that read any table not counted is dropped by any write,
# as before. The triggers' writes add to conn.total_changes: count a
# statement's own changes with cursor.rowcount instead.
_VERSIONED_38 = ("posts", "media", "decisions", "people", "person_accounts", "person_aliases",
                 "person_labels", "account_aliases", "account_files", "handle_renames",
                 "no_sync_accounts", "no_sync_people", "muted_accounts", "muted_people", "profiles",
                 "dismissed_suggestions", "dismissed_duplicates", "sources", "links", "link_people",
                 "seen_at", "seen_marks", "notifications", "unmatched", "copies", "tags", "collections",
                 "saved_posts", "media_hash", "jobs", "post_tags", "collection_posts")


def _migrate_38(conn):
    """A write counter per table (see _VERSIONED_38), for _memo. And the
    account list's per-handle history (_history) read from an index alone,
    in its GROUP BY order (44 ms to 15 ms on 40k posts); it replaces
    posts_author, the two columns it starts with."""
    conn.execute("CREATE INDEX IF NOT EXISTS posts_account_names "
                 "ON posts(platform, author_id, author_handle, author_name, posted_at, tool)")
    conn.execute("DROP INDEX IF EXISTS posts_author")
    conn.execute("CREATE TABLE IF NOT EXISTS table_versions (name TEXT PRIMARY KEY, v INTEGER NOT NULL)")
    for t in _VERSIONED_38:
        conn.execute("INSERT OR IGNORE INTO table_versions(name, v) VALUES (?, 0)", (t,))
        for op in ("INSERT", "UPDATE", "DELETE"):
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS tv_{t}_{op.lower()} AFTER {op} ON {t} BEGIN "
                         f"UPDATE table_versions SET v = v + 1 WHERE name = '{t}'; END")


# Per-account sums of the posts, kept by triggers on posts and media (any
# writer, the Rust front included), so the account list and the sources'
# folder suggestions read a few thousand rows instead of every post after a
# scan, a sync or a trash. Each holds exactly what a GROUP BY over posts
# (author_id not NULL) would give:
#   account_names    per (platform, author_id, author_handle, author_name):
#                    posts, MIN/MAX(posted_at), SUM(tool LIKE '% (filenames)')
#                    (_history; the NULL handle or name is kept as NULL)
#   account_bytes    per (platform, author_id): SUM(media.size) of its media
#                    not missing (_account_bytes); 0 rather than NULL
#   account_folders  per (platform, author_id, folder): posts, and how many
#                    instaloader's; the folder is meta_path up to its last "/"
#                    (sources._BY_FOLDER)
# No OR IGNORE nor ON CONFLICT in the trigger bodies: an upsert's DO UPDATE
# (db.upsert_post) imposes its own conflict policy (ABORT) on every
# statement its triggers run, so a row is added only WHERE NOT EXISTS.
# A row goes when its account (or group) has no post left. A post's move
# between groups (an UPDATE of its author, handle, name, date, tool or
# path) takes it out of the old one and adds it to the new. MIN/MAX after a
# removal are read again from posts_account_names, one index seek each.
_SUMMARY_39 = """
CREATE TABLE account_names (
    platform  TEXT NOT NULL,
    author_id TEXT NOT NULL,
    handle    TEXT,
    name      TEXT,
    n         INTEGER NOT NULL,
    first     INTEGER,
    last      INTEGER,
    named     INTEGER NOT NULL
);
CREATE INDEX account_names_key ON account_names(platform, author_id, handle, name);
CREATE TABLE account_bytes (
    platform  TEXT NOT NULL,
    author_id TEXT NOT NULL,
    bytes     INTEGER NOT NULL,
    PRIMARY KEY (platform, author_id)
) WITHOUT ROWID;
CREATE TABLE account_folders (
    platform  TEXT NOT NULL,
    author_id TEXT NOT NULL,
    folder    TEXT NOT NULL,
    n         INTEGER NOT NULL,
    ni        INTEGER NOT NULL,
    PRIMARY KEY (platform, author_id, folder)
) WITHOUT ROWID;
"""

_FOLDER_OF = "rtrim({0}.meta_path, replace({0}.meta_path, '/', ''))"
_NAMES_KEY = ("platform = {0}.platform AND author_id = {0}.author_id "
              "AND handle IS {0}.author_handle AND name IS {0}.author_name")


def _summary_add(r):
    """Trigger statements adding post ``r`` (new) to the summaries."""
    key = _NAMES_KEY.format(r)
    folder = _FOLDER_OF.format(r)
    return f"""
        INSERT INTO account_names(platform, author_id, handle, name, n, first, last, named)
            SELECT {r}.platform, {r}.author_id, {r}.author_handle, {r}.author_name, 0, NULL, NULL, 0
            WHERE {r}.author_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM account_names WHERE {key});
        UPDATE account_names SET n = n + 1, named = named + ({r}.tool LIKE '% (filenames)'),
            first = CASE WHEN {r}.posted_at IS NULL OR (first IS NOT NULL AND first <= {r}.posted_at)
                         THEN first ELSE {r}.posted_at END,
            last = CASE WHEN {r}.posted_at IS NULL OR (last IS NOT NULL AND last >= {r}.posted_at)
                        THEN last ELSE {r}.posted_at END
            WHERE {r}.author_id IS NOT NULL AND {key};
        INSERT INTO account_bytes(platform, author_id, bytes)
            SELECT {r}.platform, {r}.author_id, 0 WHERE {r}.author_id IS NOT NULL AND NOT EXISTS
                (SELECT 1 FROM account_bytes WHERE platform = {r}.platform AND author_id = {r}.author_id);
        UPDATE account_bytes SET bytes = bytes + (SELECT COALESCE(SUM(size), 0) FROM media
                                                  WHERE post_id = {r}.id AND missing = 0)
            WHERE {r}.author_id IS NOT NULL AND platform = {r}.platform AND author_id = {r}.author_id;
        INSERT INTO account_folders(platform, author_id, folder, n, ni)
            SELECT {r}.platform, {r}.author_id, {folder}, 0, 0 WHERE {r}.author_id IS NOT NULL AND NOT EXISTS
                (SELECT 1 FROM account_folders WHERE platform = {r}.platform AND author_id = {r}.author_id
                 AND folder = {folder});
        UPDATE account_folders SET n = n + 1, ni = ni + ({r}.tool LIKE 'instaloader%')
            WHERE {r}.author_id IS NOT NULL AND platform = {r}.platform AND author_id = {r}.author_id
            AND folder = {folder};"""


def _summary_bytes_off(r):
    """Trigger statement taking post ``r``'s media off its account's bytes.
    On a delete it runs BEFORE: the foreign key's cascade deletes the media
    before an AFTER trigger would see them, and media deleted after their
    post (or with it) find no post to take their size from."""
    return f"""
        UPDATE account_bytes SET bytes = bytes - (SELECT COALESCE(SUM(size), 0) FROM media
                                                  WHERE post_id = {r}.id AND missing = 0)
            WHERE {r}.author_id IS NOT NULL AND platform = {r}.platform AND author_id = {r}.author_id;"""


def _summary_remove(r):
    """Trigger statements taking post ``r`` (old, no longer in posts as it
    was) out of the summaries, its bytes taken off already
    (_summary_bytes_off)."""
    key = _NAMES_KEY.format(r)
    same = (f"platform = {r}.platform AND author_id = {r}.author_id "
            f"AND author_handle IS {r}.author_handle AND author_name IS {r}.author_name")
    return f"""
        UPDATE account_names SET n = n - 1, named = named - ({r}.tool LIKE '% (filenames)'),
            first = (SELECT MIN(posted_at) FROM posts WHERE {same}),
            last = (SELECT MAX(posted_at) FROM posts WHERE {same})
            WHERE {r}.author_id IS NOT NULL AND {key};
        DELETE FROM account_names WHERE {r}.author_id IS NOT NULL AND {key} AND n <= 0;
        DELETE FROM account_bytes WHERE {r}.author_id IS NOT NULL
            AND platform = {r}.platform AND author_id = {r}.author_id
            AND NOT EXISTS (SELECT 1 FROM account_names
                            WHERE platform = {r}.platform AND author_id = {r}.author_id);
        UPDATE account_folders SET n = n - 1, ni = ni - ({r}.tool LIKE 'instaloader%')
            WHERE {r}.author_id IS NOT NULL AND platform = {r}.platform AND author_id = {r}.author_id
            AND folder = {_FOLDER_OF.format(r)};
        DELETE FROM account_folders WHERE {r}.author_id IS NOT NULL AND platform = {r}.platform
            AND author_id = {r}.author_id AND folder = {_FOLDER_OF.format(r)} AND n <= 0;"""


def _media_bytes(r, sign):
    """Trigger statement adding (sign "+") or taking off ("-") media row
    ``r``'s size from its post's account, when it counts (not missing)."""
    return f"""
        UPDATE account_bytes SET bytes = bytes {sign} {r}.size
            WHERE {r}.missing = 0 AND {r}.size IS NOT NULL
            AND (platform, author_id) = (SELECT platform, author_id FROM posts
                                         WHERE id = {r}.post_id AND author_id IS NOT NULL);"""


_POST_GROUP_COLUMNS = ("platform", "author_id", "author_handle", "author_name", "posted_at", "tool", "meta_path")


def _migrate_39(conn):
    """Per-account summaries of the posts, kept by triggers (_SUMMARY_39)."""
    for stmt in _SUMMARY_39.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    conn.execute("""
        INSERT INTO account_names(platform, author_id, handle, name, n, first, last, named)
        SELECT platform, author_id, author_handle, author_name, COUNT(*), MIN(posted_at), MAX(posted_at),
               SUM(tool LIKE '% (filenames)')
        FROM posts WHERE author_id IS NOT NULL GROUP BY 1, 2, 3, 4""")
    conn.execute("""
        INSERT INTO account_bytes(platform, author_id, bytes)
        SELECT platform, author_id,
               (SELECT COALESCE(SUM(m.size), 0) FROM posts p2 JOIN media m ON m.post_id = p2.id AND m.missing = 0
                WHERE p2.platform = p.platform AND p2.author_id = p.author_id)
        FROM posts p WHERE author_id IS NOT NULL GROUP BY 1, 2""")
    conn.execute(f"""
        INSERT INTO account_folders(platform, author_id, folder, n, ni)
        SELECT platform, author_id, {_FOLDER_OF.format('posts')}, COUNT(*), SUM(tool LIKE 'instaloader%')
        FROM posts WHERE author_id IS NOT NULL GROUP BY 1, 2, 3""")
    changed = " OR ".join(f"old.{c} IS NOT new.{c}" for c in _POST_GROUP_COLUMNS)
    triggers = {
        "sum_posts_insert": f"AFTER INSERT ON posts BEGIN {_summary_add('new')} END",
        "sum_posts_delete_bytes": f"BEFORE DELETE ON posts BEGIN {_summary_bytes_off('old')} END",
        "sum_posts_delete": f"AFTER DELETE ON posts BEGIN {_summary_remove('old')} END",
        "sum_posts_update": (f"AFTER UPDATE OF {', '.join(_POST_GROUP_COLUMNS)} ON posts WHEN {changed} "
                             f"BEGIN {_summary_bytes_off('old')} {_summary_remove('old')} {_summary_add('new')} END"),
        "sum_media_insert": f"AFTER INSERT ON media BEGIN {_media_bytes('new', '+')} END",
        "sum_media_delete": f"AFTER DELETE ON media BEGIN {_media_bytes('old', '-')} END",
        "sum_media_update": ("AFTER UPDATE OF post_id, size, missing ON media WHEN old.post_id IS NOT new.post_id "
                             "OR old.size IS NOT new.size OR old.missing IS NOT new.missing "
                             f"BEGIN {_media_bytes('old', '-')} {_media_bytes('new', '+')} END"),
    }
    for name, body in triggers.items():
        conn.execute(f"CREATE TRIGGER {name} {body}")
    # Counted for _memo like the tables they sum (_migrate_38).
    for t in ("account_names", "account_bytes", "account_folders"):
        conn.execute("INSERT OR IGNORE INTO table_versions(name, v) VALUES (?, 0)", (t,))
        for op in ("INSERT", "UPDATE", "DELETE"):
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS tv_{t}_{op.lower()} AFTER {op} ON {t} BEGIN "
                         f"UPDATE table_versions SET v = v + 1 WHERE name = '{t}'; END")


# Storage's sums, kept by triggers like the summaries above, so the Storage
# page reads a few thousand rows instead of every post and its media after
# a scan, a sync, a trash or a review decision; a write that moves no post
# between groups (a rescan) changes nothing here.
#   storage_sums     per (platform, author_id, kind, year of posted_at): the
#                    posts, and the count and bytes of their media not
#                    missing (db._storage). The author and the year may be
#                    NULL (matched with IS).
#   storage_decided  per (platform, author_id, decision), of the posts with
#                    an author and a decision: how many, and the bytes of
#                    their media not missing (db._storage_decided).
# A row goes when its last post does. A decision is written with an upsert
# (set_decision) or INSERT OR IGNORE, never INSERT OR REPLACE: the row a
# REPLACE deletes fires no trigger, so its post would count twice.
_STORAGE_40 = """
CREATE TABLE storage_sums (
    platform  TEXT NOT NULL,
    author_id TEXT,
    kind      TEXT NOT NULL,
    year      INTEGER,
    posts     INTEGER NOT NULL,
    media     INTEGER NOT NULL,
    bytes     INTEGER NOT NULL
);
CREATE INDEX storage_sums_key ON storage_sums(platform, author_id, kind, year);
CREATE TABLE storage_decided (
    platform  TEXT NOT NULL,
    author_id TEXT NOT NULL,
    decision  TEXT NOT NULL,
    posts     INTEGER NOT NULL,
    bytes     INTEGER NOT NULL,
    PRIMARY KEY (platform, author_id, decision)
) WITHOUT ROWID
"""

_YEAR_OF = "CAST(strftime('%Y', {0}.posted_at, 'unixepoch') AS INTEGER)"
_STORAGE_KEY = "platform = {0}.platform AND author_id IS {0}.author_id AND kind = {0}.kind AND year IS {1}"


def _storage_post(r, sign):
    """Trigger statements adding (sign "+") post ``r`` and its media not
    missing to its storage_sums row, or taking them off ("-"). A row is
    added (WHERE NOT EXISTS: see _SUMMARY_39 on conflict clauses) or
    dropped once empty."""
    year = _YEAR_OF.format(r)
    key = _STORAGE_KEY.format(r, year)
    add = ""
    if sign == "+":
        add = f"""
        INSERT INTO storage_sums(platform, author_id, kind, year, posts, media, bytes)
            SELECT {r}.platform, {r}.author_id, {r}.kind, {year}, 0, 0, 0
            WHERE NOT EXISTS (SELECT 1 FROM storage_sums WHERE {key});"""
    return f"""{add}
        UPDATE storage_sums SET posts = posts {sign} 1,
            media = media {sign} (SELECT COUNT(*) FROM media WHERE post_id = {r}.id AND missing = 0),
            bytes = bytes {sign} (SELECT COALESCE(SUM(size), 0) FROM media WHERE post_id = {r}.id AND missing = 0)
            WHERE {key};
        DELETE FROM storage_sums WHERE {key} AND posts <= 0;"""


def _storage_media(r, sign):
    """Trigger statement adding or taking off media row ``r`` (when not
    missing) on its post's storage_sums row. Media deleted with their post
    (the foreign key's cascade) find no post: the post's delete took them
    off already."""
    return f"""
        UPDATE storage_sums SET media = media {sign} 1, bytes = bytes {sign} COALESCE({r}.size, 0)
            WHERE {r}.missing = 0 AND rowid = (
                SELECT s.rowid FROM posts p JOIN storage_sums s ON s.platform = p.platform
                    AND s.author_id IS p.author_id AND s.kind = p.kind AND s.year IS {_YEAR_OF.format('p')}
                WHERE p.id = {r}.post_id);"""


_POST_STORAGE_COLUMNS = ("id", "platform", "author_id", "kind", "posted_at")

_POST_BYTES = "(SELECT COALESCE(SUM(size), 0) FROM media WHERE post_id = {0} AND missing = 0)"


def _decided(platform, author, decision, post, sign):
    """Trigger statements adding (sign "+") a decided post to its
    storage_decided row, or taking it off ("-"). ``platform``, ``author``
    and ``decision`` are SQL expressions for its group, NULL when it has
    none (no post, no author or no decision): then nothing changes."""
    key = f"platform = {platform} AND author_id = {author} AND decision = {decision}"
    add = ""
    if sign == "+":
        add = f"""
        INSERT INTO storage_decided(platform, author_id, decision, posts, bytes)
            SELECT {platform}, {author}, {decision}, 0, 0
            WHERE {author} IS NOT NULL AND {decision} IS NOT NULL AND {platform} IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM storage_decided WHERE {key});"""
    return f"""{add}
        UPDATE storage_decided SET posts = posts {sign} 1, bytes = bytes {sign} {_POST_BYTES.format(post)}
            WHERE {key};
        DELETE FROM storage_decided WHERE {key} AND posts <= 0;"""


def _decided_post(r, sign):
    """_decided for post ``r``, its decision looked up."""
    return _decided(f"{r}.platform", f"{r}.author_id", f"(SELECT decision FROM decisions WHERE post_id = {r}.id)",
                    f"{r}.id", sign)


def _decided_decision(r, sign):
    """_decided for decision row ``r``, its post looked up."""
    return _decided(f"(SELECT platform FROM posts WHERE id = {r}.post_id)",
                    f"(SELECT author_id FROM posts WHERE id = {r}.post_id)", f"{r}.decision", f"{r}.post_id", sign)


def _decided_media(r, sign):
    """Trigger statement adding or taking off media row ``r`` (when not
    missing) on its post's storage_decided row, when the post has one."""
    return f"""
        UPDATE storage_decided SET bytes = bytes {sign} COALESCE({r}.size, 0)
            WHERE {r}.missing = 0 AND (platform, author_id, decision) = (
                SELECT p.platform, p.author_id, d.decision FROM posts p JOIN decisions d ON d.post_id = p.id
                WHERE p.id = {r}.post_id);"""


def _migrate_40(conn):
    """Storage's sums per account, kind and year, kept by triggers
    (_STORAGE_40)."""
    for stmt in _STORAGE_40.split(";"):
        if stmt.strip():
            conn.execute(stmt)
    conn.execute(f"""
        INSERT INTO storage_sums(platform, author_id, kind, year, posts, media, bytes)
        SELECT p.platform, p.author_id, p.kind, {_YEAR_OF.format('p')},
               COUNT(*), COALESCE(SUM(pm.media), 0), COALESCE(SUM(pm.bytes), 0)
        FROM posts p
        LEFT JOIN (SELECT post_id, COUNT(*) AS media, SUM(size) AS bytes FROM media
                   WHERE missing = 0 GROUP BY post_id) pm ON pm.post_id = p.id
        GROUP BY 1, 2, 3, 4""")
    conn.execute(f"""
        INSERT INTO storage_decided(platform, author_id, decision, posts, bytes)
        SELECT p.platform, p.author_id, d.decision, COUNT(*), COALESCE(SUM({_POST_BYTES.format('p.id')}), 0)
        FROM decisions d JOIN posts p ON p.id = d.post_id
        WHERE p.author_id IS NOT NULL GROUP BY 1, 2, 3""")
    changed = " OR ".join(f"old.{c} IS NOT new.{c}" for c in _POST_STORAGE_COLUMNS)
    media_changed = ("WHEN old.post_id IS NOT new.post_id OR old.size IS NOT new.size "
                     "OR old.missing IS NOT new.missing")
    triggers = {
        "storage_posts_insert": (f"AFTER INSERT ON posts "
                                 f"BEGIN {_storage_post('new', '+')} {_decided_post('new', '+')} END"),
        # BEFORE: the foreign key's cascade deletes the media before an AFTER trigger runs.
        "storage_posts_delete": (f"BEFORE DELETE ON posts "
                                 f"BEGIN {_storage_post('old', '-')} {_decided_post('old', '-')} END"),
        "storage_posts_update": (f"AFTER UPDATE OF {', '.join(_POST_STORAGE_COLUMNS)} ON posts WHEN {changed} "
                                 f"BEGIN {_storage_post('old', '-')} {_decided_post('old', '-')} "
                                 f"{_storage_post('new', '+')} {_decided_post('new', '+')} END"),
        "storage_media_insert": (f"AFTER INSERT ON media BEGIN {_storage_media('new', '+')} "
                                 f"{_decided_media('new', '+')} END"),
        "storage_media_delete": (f"AFTER DELETE ON media BEGIN {_storage_media('old', '-')} "
                                 f"{_decided_media('old', '-')} END"),
        "storage_media_update": (f"AFTER UPDATE OF post_id, size, missing ON media {media_changed} "
                                 f"BEGIN {_storage_media('old', '-')} {_decided_media('old', '-')} "
                                 f"{_storage_media('new', '+')} {_decided_media('new', '+')} END"),
        "storage_decisions_insert": f"AFTER INSERT ON decisions BEGIN {_decided_decision('new', '+')} END",
        "storage_decisions_delete": f"AFTER DELETE ON decisions BEGIN {_decided_decision('old', '-')} END",
        "storage_decisions_update": ("AFTER UPDATE OF post_id, decision ON decisions "
                                     "WHEN old.post_id IS NOT new.post_id OR old.decision IS NOT new.decision "
                                     f"BEGIN {_decided_decision('old', '-')} {_decided_decision('new', '+')} END"),
    }
    for name, body in triggers.items():
        conn.execute(f"CREATE TRIGGER {name} {body}")
    # Counted for _memo like the tables they sum (_migrate_38).
    for t in ("storage_sums", "storage_decided"):
        conn.execute("INSERT OR IGNORE INTO table_versions(name, v) VALUES (?, 0)", (t,))
        for op in ("INSERT", "UPDATE", "DELETE"):
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS tv_{t}_{op.lower()} AFTER {op} ON {t} BEGIN "
                         f"UPDATE table_versions SET v = v + 1 WHERE name = '{t}'; END")



def _migrate_41(conn):
    """What each post's metadata said about its author when it was read
    (parsers.Profile, as JSON without its source; NULL: nothing), so a
    rescan that does not read an unchanged post's metadata file again
    (scanner._reusable) still has it for the profiles table. A post with
    no row here was indexed before this: its file is read once more."""
    conn.execute("CREATE TABLE IF NOT EXISTS post_profiles ("
                 "post_id TEXT PRIMARY KEY REFERENCES posts(id) ON DELETE CASCADE, profile TEXT)")


def _migrate_42(conn):
    """The metadata files a parse skipped on purpose (a long video:
    parsers' DirResult.skipped_meta), with their size and mtime when read,
    so a rescan does not read one again while it is unchanged
    (scanner._skips): the names it claimed, the path shown and the reason
    on the Unmatched page, and the rule it was skipped by. Only a cache:
    an empty table (any DB before 42) costs one read of each such file."""
    conn.execute("CREATE TABLE IF NOT EXISTS skipped_meta ("
                 "dir TEXT NOT NULL, name TEXT NOT NULL, size INTEGER, mtime REAL, rule TEXT, "
                 "names TEXT NOT NULL, shown TEXT NOT NULL, reason TEXT NOT NULL, "
                 "PRIMARY KEY (dir, name)) WITHOUT ROWID")


# Ordered: MIGRATIONS[i] takes a database from version i to version i + 1.
# Append only; never edit one that has shipped.
MIGRATIONS = [_migrate_1, _migrate_2, _migrate_3, _migrate_4, _migrate_5, _migrate_6, _migrate_7, _migrate_8,
              _migrate_9, _migrate_10, _migrate_11, _migrate_12,
              _migrate_13, _migrate_14, _migrate_15, _migrate_16, _migrate_17, _migrate_18,
              _migrate_19, _migrate_20, _migrate_21, _migrate_22, _migrate_23, _migrate_24, _migrate_25,
              _migrate_26, _migrate_27, _migrate_28, _migrate_29, _migrate_30, _migrate_31,
              _migrate_32, _migrate_33, _migrate_34, _migrate_35, _migrate_36,
              _migrate_37, _migrate_38, _migrate_39, _migrate_40, _migrate_41, _migrate_42]

BACKUPS_KEPT = 3

_local = threading.local()
# (path, key) -> (tables read, their versions or the data_version, value); see _memo.
_cache = {}
_cache_lock = threading.Lock()
CACHE_MAX = 128
_watch = None                                 # (path, connection) that only reads data_version
_watch_lock = threading.Lock()
_versions = None                              # (path, data_version, {table: write count}) last read
UNVERSIONED = "\0any"                         # read by a value: any write drops it (see _memo)
class _WriteLock:
    """A threading.Lock that counts who waits for it: a holder that lets go
    between steps (a scan, between folders) lets them in first (let_in),
    instead of taking it back before they are woken."""

    def __init__(self):
        self._lock = threading.Lock()
        self._count = threading.Lock()
        self._waiting = 0

    def acquire(self, blocking=True, timeout=-1):
        if self._lock.acquire(False):
            return True
        if not blocking:
            return False
        with self._count:
            self._waiting += 1
        try:
            return self._lock.acquire(True, timeout)
        finally:
            with self._count:
                self._waiting -= 1

    def release(self):
        self._lock.release()

    def locked(self):
        return self._lock.locked()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()

    def let_in(self, limit=10.0):
        """Not holding the lock: wait (up to ``limit`` seconds) until those
        waiting for it have taken it."""
        end = time.monotonic() + limit
        while self._waiting and time.monotonic() < end:
            time.sleep(0.001)


# Held by deletions, restores and purges, and by a scan for each folder it
# reads (and for its end), so a scan never re-adds a post that is halfway
# through being deleted (scanner.scan).
write_lock = _WriteLock()
# Set for a scan's whole run: it lets go of write_lock between folders, but
# the background work that steps aside for the lock steps aside for the scan.
scanning = threading.Event()


def writes_busy():
    """Whether a scan runs or anything holds write_lock (hashing steps aside)."""
    return write_lock.locked() or scanning.is_set()
_path = None


def init(path):
    """Open (and create or migrate) the database at ``path`` for this process."""
    global _path
    config.make_private_dir(os.path.dirname(path))
    migrate(path)
    _path = path
    _detach()
    _local.__dict__.clear()
    with _cache_lock:
        _cache.clear()
    _forget_watch()
    connect()
    config.library_changed()


def _data_version():
    """Changes whenever any other connection commits to the database. Read
    on a connection of its own that never writes, since request threads come
    and go and each opens its own."""
    global _watch
    with _watch_lock:
        if _watch is None or _watch[0] != _path:
            if _watch:
                _watch[1].close()
            _watch = (_path, sqlite3.connect(_path, check_same_thread=False))
        return _watch[1].execute("PRAGMA data_version").fetchone()[0]


def _forget_watch():
    """Open the watch connection again on next use: the file at the same
    path may be a new one (a lost database rebuilt), which the old
    connection, holding the old file, would never see change."""
    global _watch, _versions
    with _watch_lock:
        if _watch:
            _watch[1].close()
        _watch = _versions = None


def _snapshot():
    """(data_version, {table: write count}), the counts read again only when
    the data_version moved. Read in that order: a commit in between makes
    the counts newer than their label, never older."""
    global _versions
    gen = _data_version()
    with _watch_lock:
        if _watch is None:                            # closed meanwhile (db.init): count nothing
            return gen, {}
        if _versions is None or _versions[:2] != (_path, gen):
            try:
                counts = dict(_watch[1].execute("SELECT name, v FROM table_versions"))
            except sqlite3.OperationalError:          # not migrated (a test's bare file)
                counts = {}
            _versions = (_path, gen, counts)
        return gen, _versions[2]


def schema_version(conn):
    """PRAGMA user_version, except for databases made before migrations
    existed: those say 0 there and keep their version in the meta table."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 0 and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'").fetchone():
        row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        # A meta table without a version row reads as 0, so migrate() treats
        # the file as new: no backup, and MIGRATIONS[0] runs on it. That is
        # safe only because _migrate_1 is all CREATE IF NOT EXISTS; keep it so.
        version = int(row[0]) if row and str(row[0]).isdigit() else 0
    return version


def migrate(path):
    """Bring the file at ``path`` up to len(MIGRATIONS), one transaction per step.

    An existing database is copied to ``<path>.bak-v<old>`` first. A failed
    step rolls back, so the file stays at the last version that succeeded.
    """
    target = len(MIGRATIONS)
    # Autocommit mode: transactions below are opened and closed explicitly.
    # foreign_keys stays off here, as SQLite recommends for table rebuilds.
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    try:
        current = schema_version(conn)
        if current > target:
            raise SchemaTooNew(
                f"{path} is at schema version {current}, but this FeedVlt only knows "
                f"up to {target}. It was opened by a newer FeedVlt; update this one, "
                f"or restore a backup ({os.path.basename(path)}.bak-v*).")
        if current == 1 and conn.execute("PRAGMA user_version").fetchone()[0] == 0:
            # Made before migrations. Older builds re-ran the v1 script on
            # every start, so re-run it once (it only adds what is missing,
            # e.g. the decisions table on a very early file), then stamp it.
            _step(conn, _migrate_1, 1)
        if current == target:
            return
        if current > 0:
            backup(conn, f"{path}.bak-v{current}")
        for version in range(current, target):
            _step(conn, MIGRATIONS[version], version + 1)
            print(f"[db] Schema migrated to version {version + 1}")
    finally:
        conn.close()


def _step(conn, fn, version):
    """Run one migration and record ``version``, all in one transaction."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        fn(conn)
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                     (str(version),))
        conn.execute(f"PRAGMA user_version = {version}")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:                # some errors already rolled back
            conn.execute("ROLLBACK")
        raise


def backup(conn, dest):
    """Consistent copy through SQLite's backup API (safe with a WAL file
    alongside), then prune all but the newest BACKUPS_KEPT copies."""
    out = sqlite3.connect(dest)
    try:
        conn.backup(out)
    finally:
        out.close()
    print(f"[db] Backup before migrating → {dest}")
    base = dest.rsplit(".bak-v", 1)[0]
    old = sorted(glob.glob(glob.escape(base) + ".bak-v*"), key=os.path.getmtime, reverse=True)
    for stale in old[BACKUPS_KEPT:]:
        os.remove(stale)


class _ClosedWithThread:
    """Closes a thread's connection when the thread ends. A sqlite3
    connection is part of a reference cycle (its statement cache refers back
    to it), so the end of its thread does not free it: only the garbage
    collector does, whenever it gets to it. Each request runs in a thread of
    its own, so a backend left open (a jobs poll every few seconds, a video
    on loop) piled up two open files per request, the database and its WAL,
    towards the process's limit. This holder has no cycle: dropped with the
    thread's locals, it closes the connection there and then."""

    __slots__ = ("conn",)

    def __init__(self, conn):
        self.conn = conn

    def __del__(self):
        conn, self.conn = self.conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:                  # one that cannot close: nothing more to do
                pass


def connect():
    """One connection per thread, reused; closed when the thread ends."""
    conn = getattr(_local, "conn", None)
    if conn is None or getattr(_local, "path", None) != _path:
        conn = sqlite3.connect(_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _detach()
        _local.conn = conn
        _local.path = _path
        _local.closer = _ClosedWithThread(conn)
    return conn


def _detach():
    """Let go of this thread's connection without closing it: code that
    still holds it (a profile switch's caller) may finish with it, and the
    garbage collector closes it as before."""
    closer = getattr(_local, "closer", None)
    if closer is not None:
        closer.conn = None


# ---------------------------------------------------------------------------
# Writes (used by the scanner)
# ---------------------------------------------------------------------------

def upsert_post(conn, p, meta_mtime, meta_size, now, first_seen=None):
    """Insert or refresh one parsed post and its media. Returns "added" or
    "updated". ``first_seen`` (default ``now``) is kept on insert only: a
    post the index already has never becomes new again."""
    row = conn.execute("SELECT saved_at FROM posts WHERE id = ?", (p.id,)).fetchone()
    saved_at = min(row["saved_at"], int(meta_mtime)) if row else int(meta_mtime or now)
    values = dict(
        id=p.id, platform=p.platform, post_id=p.post_id, url=p.url, kind=p.kind,
        author_id=p.author_id, author_handle=p.author_handle, author_name=p.author_name,
        posted_at=p.posted_at, saved_at=saved_at, text=p.text or "",
        likes=p.likes, comments=p.comments, views=p.views, location=p.location, album=p.album,
        hashtags=json.dumps(p.hashtags), tool=p.tool, tool_version=p.tool_version,
        side_files=json.dumps(p.side_files),
        meta_path=p.meta_path, meta_mtime=meta_mtime, meta_size=meta_size,
        missing=0, indexed_at=now, first_seen=now if first_seen is None else first_seen,
    )
    cols = ", ".join(values)
    marks = ", ".join(f":{k}" for k in values)
    updates = ", ".join(f"{k} = excluded.{k}" for k in values if k not in ("id", "first_seen"))
    conn.execute(f"INSERT INTO posts ({cols}) VALUES ({marks}) "
                 f"ON CONFLICT(id) DO UPDATE SET {updates}", values)

    # FTS rows share the post's rowid; looking them up by the UNINDEXED id
    # column would scan the whole table for every post.
    rowid = conn.execute("SELECT n FROM posts WHERE id = ?", (p.id,)).fetchone()[0]
    conn.execute("DELETE FROM posts_fts WHERE rowid = ?", (rowid,))
    conn.execute("INSERT INTO posts_fts(rowid, id, text, author_handle, author_name, album) "
                 "VALUES (?, ?, ?, ?, ?, ?)",
                 (rowid, p.id, p.text or "", p.author_handle or "", p.author_name or "", p.album or ""))

    # Upsert media by path so ids (and the URLs built from them) stay stable
    # across rescans; drop rows for files the post no longer lists.
    keep = []
    for m in p.media:
        try:
            size = os.path.getsize(m.path)
        except OSError:
            size = None
        conn.execute(
            "INSERT INTO media(post_id, idx, kind, path, poster_path, size, missing) "
            "VALUES (?, ?, ?, ?, ?, ?, 0) "
            "ON CONFLICT(path) DO UPDATE SET post_id = excluded.post_id, idx = excluded.idx, "
            "kind = excluded.kind, poster_path = excluded.poster_path, size = excluded.size, missing = 0",
            (p.id, m.idx, m.kind, m.path, m.poster_path, size),
        )
        keep.append(m.path)
    marks = ", ".join("?" for _ in keep)
    conn.execute(f"DELETE FROM media WHERE post_id = ? AND path NOT IN ({marks or 'NULL'})",
                 (p.id, *keep))
    save_post_profile(conn, p)
    return "updated" if row else "added"


def save_post_profile(conn, p):
    """Keep what ``p``'s metadata said about its author (post_profiles)."""
    conn.execute("INSERT OR REPLACE INTO post_profiles(post_id, profile) VALUES (?, ?)",
                 (p.id, profile_json(p.profile)))


def profile_json(profile):
    """A parsers.Profile as post_profiles keeps it (no source: the post's
    metadata file, which can move), or None."""
    if profile is None:
        return None
    return json.dumps([profile.platform, profile.author_id, profile.handle, profile.bio, profile.urls, profile.at])


def profile_of(text, source):
    """profile_json's Profile back, read from ``source``; None for none."""
    if not text:
        return None
    import parsers
    platform, author_id, handle, bio, urls, at = json.loads(text)
    return parsers.Profile(platform, author_id, handle, bio, urls, at, source)


def save_copies(conn, found, now, prune):
    """Record extra copies of indexed posts: ``found`` is [(parsed post,
    meta mtime)]. Rows are keyed by metadata path, so ids and first-seen
    times survive rescans. ``prune`` (a full scan) drops every copy not found
    this time: its files are gone, or it became the indexed post."""
    paths = []
    for p, mtime in found:
        media = []
        for m in p.media:
            try:
                size = os.path.getsize(m.path)
            except OSError:
                size = None
            media.append({"idx": m.idx, "kind": m.kind, "path": m.path,
                          "poster_path": m.poster_path, "size": size})
        conn.execute(
            "INSERT INTO copies(post_id, meta_path, meta_mtime, media, side_files, first_seen) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(meta_path) DO UPDATE SET post_id = excluded.post_id, "
            "meta_mtime = excluded.meta_mtime, media = excluded.media, side_files = excluded.side_files",
            (p.id, p.meta_path, mtime, json.dumps(media), json.dumps(p.side_files), now))
        paths.append(p.meta_path)
    if prune:
        keep = set(paths)
        gone = [(r[0],) for r in conn.execute("SELECT meta_path FROM copies") if r[0] not in keep]
        conn.executemany("DELETE FROM copies WHERE meta_path = ?", gone)


def skipped_meta_in(conn, dirpath):
    """The skipped_meta rows of the files in ``dirpath`` (scanner._skips)."""
    return conn.execute("SELECT name, size, mtime, rule, names, shown, reason FROM skipped_meta WHERE dir = ?",
                        (dirpath,)).fetchall()


def save_skipped_meta(conn, rows, looked=None):
    """Record the metadata files a parse skipped: ``rows`` is [(dir, name,
    size, mtime, rule, names (a list), shown, reason)]. ``looked`` (a
    folder's re-index): {dir: the names looked at, None for all}, whose
    rows are replaced by those of ``rows``; without it (a full scan),
    ``rows`` is all there is."""
    rows = [(*r[:5], json.dumps(r[5]), *r[6:]) for r in rows]
    if looked is None:
        # Written apart from what changed: a rescan of an unchanged library
        # rewrites nothing.
        want = {r[:2]: r for r in rows}
        have = {tuple(r[:2]): tuple(r) for r in conn.execute(
            "SELECT dir, name, size, mtime, rule, names, shown, reason FROM skipped_meta")}
        conn.executemany("DELETE FROM skipped_meta WHERE dir = ? AND name = ?", [k for k in have if k not in want])
        rows = [r for k, r in want.items() if have.get(k) != r]
    else:
        for d, names in looked.items():
            if names is None:
                conn.execute("DELETE FROM skipped_meta WHERE dir = ?", (d,))
            else:
                conn.executemany("DELETE FROM skipped_meta WHERE dir = ? AND name = ?", [(d, n) for n in names])
    conn.executemany("INSERT OR REPLACE INTO skipped_meta(dir, name, size, mtime, rule, names, shown, reason) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)


def save_profiles(conn, found, prune):
    """Record what metadata says about accounts (parsers.Profile), the most
    recent per account. ``prune`` (a full scan): ``found`` is all there is."""
    best = {}
    for p in found:
        key = (p.platform, p.author_id)
        if key not in best or (p.at or 0) >= (best[key].at or 0):
            best[key] = p
    rows = {k: (p.platform, p.author_id, p.handle, p.bio or "", json.dumps(p.urls), p.at, p.source)
            for k, p in best.items()}
    if prune:
        have = {(r[0], r[1]): tuple(r) for r in conn.execute(
            "SELECT platform, author_id, handle, bio, urls, at, source FROM profiles")}
        if have == rows:
            return                             # unchanged: keep the caches
        conn.execute("DELETE FROM profiles")
    else:
        # A rescanned folder: keep a more recent profile seen elsewhere.
        rows = {k: r for k, r in rows.items() if not conn.execute(
            "SELECT 1 FROM profiles WHERE platform = ? AND author_id = ? AND COALESCE(at, 0) > ?",
            (r[0], r[1], r[5] or 0)).fetchone()}
    conn.executemany("INSERT OR REPLACE INTO profiles(platform, author_id, handle, bio, urls, at, source) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)", list(rows.values()))


def save_account_files(conn, found, prune, dirs=()):
    """Record the id files found (parsers.AccountFile). ``prune`` (a full
    scan): the media roots read, and ``found`` is all there is under them
    (a root not found keeps its files, as its posts stay); else ``dirs``
    were read again, and an id file no longer in them is gone."""
    rows = {a.path: (a.path, a.platform, a.author_id, a.handle, a.at) for a in found}
    have = {r[0]: tuple(r) for r in conn.execute("SELECT path, platform, author_id, handle, at FROM account_files")}
    if prune:
        under = tuple(r.rstrip(os.sep) + os.sep for r in prune)
        gone = [p for p in have if p not in rows and p.startswith(under)]
    else:
        gone = [p for p in have if os.path.dirname(p) in dirs and p not in rows]
    rows = [r for p, r in rows.items() if have.get(p) != r]
    if gone or rows:                           # an unchanged index stays unchanged (and cached)
        conn.executemany("DELETE FROM account_files WHERE path = ?", [(p,) for p in gone])
        conn.executemany("INSERT OR REPLACE INTO account_files(path, platform, author_id, handle, at) "
                         "VALUES (?, ?, ?, ?, ?)", rows)


def copy_row(conn, copy_id):
    """A copy with its media list decoded, or None."""
    row = conn.execute("SELECT * FROM copies WHERE id = ?", (copy_id,)).fetchone()
    return {**dict(row), "media": json.loads(row["media"]),
            "side_files": json.loads(row["side_files"])} if row else None


# ---------------------------------------------------------------------------
# Reads (used by the API)
# ---------------------------------------------------------------------------

def _cover(conn, post_id):
    """Grid cover: a thumbnail of the first media item.

    A video with no poster file only gets a thumbnail if ffmpeg can make one;
    otherwise the cover is the video itself and ``poster`` is False.
    """
    m = conn.execute("SELECT m.id, m.kind, m.poster_path, h.width, h.height, h.duration FROM media m "
                     "LEFT JOIN media_hash h ON h.path = m.path WHERE m.post_id = ? "
                     "ORDER BY m.idx LIMIT 1", (post_id,)).fetchone()
    return _cover_of(m)


def _cover_of(m):
    """_cover() of the first media row (id, kind, poster_path, width,
    height, duration), or None. ``width`` and ``height``: the media's pixel
    size as the hashing worker read it (media_hash), None when not known
    yet, so the grid can reserve the cover's box before the thumbnail loads.
    ``duration``: a video's length in seconds (_duration)."""
    if m is None:
        return None
    w, h = m["width"], m["height"]
    size = {"width": w, "height": h} if w and h and w > 0 and h > 0 else {"width": None, "height": None}
    size["duration"] = _duration(m["kind"], m["duration"])
    if m["kind"] == "video":
        if m["poster_path"] or thumbs.have_ffmpeg():
            return {"kind": "video", "url": f"/media/{m['id']}/thumb", "poster": True, **size}
        return {"kind": "video", "url": f"/media/{m['id']}", "poster": False, **size}
    return {"kind": "image", "url": f"/media/{m['id']}/thumb", **size}


def _duration(kind, seconds):
    """A video's length in seconds (media_hash.duration), None for an image
    or while not known (not probed yet: NULL; probed and unknown: 0)."""
    return float(seconds) if kind == "video" and seconds and seconds > 0 else None


_MEDIA_COUNT = ("SELECT COUNT(*), COALESCE(SUM(CASE WHEN missing = 0 THEN size END), 0) FROM media "
          "WHERE post_id = ?")


def summary(conn, row, tags=None, media=None):
    """A post as the grids show it. ``media``: ((count, bytes), first media
    row or None), read for many posts at once (summaries); else read here."""
    if media is None:
        media = conn.execute(_MEDIA_COUNT, (row["id"],)).fetchone(), _FIRST
    (count, size), first = media
    return {
        "id": row["id"],
        "platform": row["platform"],
        "post_id": row["post_id"],
        "url": row["url"],
        "kind": row["kind"],
        "author": {"id": row["author_id"], "handle": row["author_handle"], "name": row["author_name"]},
        "posted_at": row["posted_at"],
        "saved_at": row["saved_at"],
        "text": row["text"],
        "stats": {"likes": row["likes"], "comments": row["comments"], "views": row["views"]},
        "media_count": count,
        "bytes": size,
        "cover": _cover(conn, row["id"]) if first is _FIRST else _cover_of(first),
        "missing": bool(row["missing"]),
        "decision": row["decision"] if "decision" in row.keys() else None,
        "tags": post_tags(conn, row["id"]) if tags is None else tags,
    }


_FIRST = object()                              # summary(): the cover is not read yet


def summaries(conn, rows):
    """summary() of each row, in a fixed number of queries whatever the
    page size: the tags, the media counts and sizes and the covers of all
    of them read at once (one query per post each was most of a page's
    queries)."""
    tags, counts, firsts = {}, {}, {}
    ids = [r["id"] for r in rows]
    if ids:
        marks = ", ".join("?" for _ in ids)
        for pid, name in conn.execute(
                "SELECT pt.post_id, t.name FROM post_tags pt JOIN tags t ON t.id = pt.tag_id "
                f"WHERE pt.post_id IN ({marks}) ORDER BY t.name COLLATE NOCASE", ids):
            tags.setdefault(pid, []).append(name)
        for pid, count, size in conn.execute(
                "SELECT post_id, COUNT(*), COALESCE(SUM(CASE WHEN missing = 0 THEN size END), 0) FROM media "
                f"WHERE post_id IN ({marks}) GROUP BY post_id", ids):
            counts[pid] = (count, size)
        firsts = _firsts(conn, ids)
    return [summary(conn, r, tags.get(r["id"], []), (counts.get(r["id"], (0, 0)), firsts.get(r["id"])))
            for r in rows]


def _firsts(conn, ids):
    """{post id: its first media row (post_id, id, kind, poster_path, width,
    height, duration)} of ``ids``, as _cover() picks it: by idx, ties in
    media_post_size's order. The size is media_hash's, joined in the same
    query (NULL when the file is not hashed yet)."""
    marks = ", ".join("?" for _ in ids)
    return {m["post_id"]: m for m in conn.execute(
        "SELECT f.post_id, f.id, f.kind, f.poster_path, h.width, h.height, h.duration FROM ("
        "SELECT post_id, id, kind, poster_path, path, "
        "ROW_NUMBER() OVER (PARTITION BY post_id ORDER BY idx, missing, size, id) AS n "
        f"FROM media WHERE post_id IN ({marks})) f "
        "LEFT JOIN media_hash h ON h.path = f.path WHERE f.n = 1", ids)} if ids else {}


def covers(conn, ids):
    """{post id: its cover (_cover_of), or None} of those of ``ids`` that
    are in the index (the Trash page's History: the posts back from the
    trash), in two queries."""
    ids = list(dict.fromkeys(ids))[:1000]
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    here = [r[0] for r in conn.execute(f"SELECT id FROM posts WHERE id IN ({marks})", ids)]
    firsts = _firsts(conn, here)
    return {pid: _cover_of(firsts.get(pid)) for pid in here}


def post_tags(conn, post_id):
    return [r[0] for r in conn.execute(
        "SELECT t.name FROM post_tags pt JOIN tags t ON t.id = pt.tag_id "
        "WHERE pt.post_id = ? ORDER BY t.name COLLATE NOCASE", (post_id,))]


def full(conn, row):
    out = summary(conn, row)
    out["media"] = [
        {
            "id": m["id"], "idx": m["idx"], "kind": m["kind"],
            "url": f"/media/{m['id']}",
            "poster_url": f"/media/{m['id']}/poster" if m["poster_path"] else None,
            "thumb_url": f"/media/{m['id']}/thumb",
            "size": m["size"], "missing": bool(m["missing"]),
            "duration": _duration(m["kind"], m["duration"]),
        }
        for m in conn.execute("SELECT m.*, h.duration AS duration FROM media m "
                              "LEFT JOIN media_hash h ON h.path = m.path "
                              "WHERE m.post_id = ? ORDER BY m.idx", (row["id"],))
    ]
    out["location"] = row["location"]
    out["album"] = row["album"]
    out["hashtags"] = json.loads(row["hashtags"] or "[]")
    out["collections"] = [{"id": r[0], "name": r[1]} for r in conn.execute(
        "SELECT c.id, c.name FROM collection_posts cp JOIN collections c ON c.id = cp.collection_id "
        "WHERE cp.post_id = ? ORDER BY c.name COLLATE NOCASE", (row["id"],))]
    out["source"] = {"tool": row["tool"], "version": row["tool_version"], "meta_path": row["meta_path"]}
    return out


def fts_query(q):
    """Turn free text into a safe FTS5 query: every word must match, the last
    one as a prefix so results update while typing."""
    words = [w for w in "".join(c if c.isalnum() or c in "_" else " " for c in q).split() if w]
    if not words:
        return None
    terms = [f'"{w}"' for w in words]
    terms[-1] += "*"
    return " AND ".join(terms)


# tag:name or tag:"two words"; an unclosed quote runs to the end (still typing).
_ASCII_FOLD = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)   # what NOCASE folds
_TAG_TERM = re.compile(r'(?<!\S)tag:(?:"([^"]*)"?|(\S*))', re.IGNORECASE)
_IS_NEW = re.compile(r'(?<!\S)is:new(?!\S)', re.IGNORECASE)


def parse_search(q):
    """Split the search box text into (the words left, [tag names])."""
    tags = []

    def take(m):
        name = m.group(1) if m.group(1) is not None else m.group(2)
        name = " ".join(name.split())
        if name:
            tags.append(name)
        return " "

    return _TAG_TERM.sub(take, q).strip(), tags


_FROM = "FROM posts p LEFT JOIN decisions d ON d.post_id = p.id"
_SELECT = f"SELECT p.*, d.decision AS decision {_FROM}"


def _memo(conn, key, compute):
    """``compute(conn)``, cached until a table it read is written to (a scan,
    a delete, a restore, a decision), whichever code path or process wrote
    it. The tables are those SQLite reports while compute's statements are
    prepared (an authorizer, see _Reads), its nested memos' included. When
    one of them is not counted (table_versions, see _VERSIONED_38), any
    commit to the database drops the value instead.

    The versions are read before the read transaction starts, so a commit
    landing in between can only make the cached value newer than its label,
    never older. Callers must not modify the result.
    """
    key = (_path, key)
    outer = getattr(_local, "memo", None)
    # Inside another _memo's compute, on its read transaction: that one's
    # versions stand for this one too (aliases() under accounts(), canonical()
    # in a loop), so the value is cached and reused instead of computed again
    # on every call (aliases() ran once per account and folder in
    # /api/sources: 8,600 times, 3.4 s, on a library of 200 sources).
    nested = outer is not None and outer[0] is conn
    own = not conn.in_transaction
    gen, counts = (outer[1], outer[2]) if nested else _snapshot()
    with _cache_lock:
        hit = _cache.get(key)
    if (own or nested) and hit and hit[1] == _label(hit[0], gen, counts):
        if nested:
            outer[3].add_all(hit[0])
        return hit[2]
    if own:
        conn.execute("BEGIN")
        reads = _Reads(conn)
        _local.memo = (conn, gen, counts, reads)
    elif nested:
        reads = outer[3]
        reads.push()
    tables = None
    try:
        value = compute(conn)
    finally:
        if own:
            _local.memo = outer
            reads.stop()
            tables = frozenset(reads.tables)
            conn.commit()
        elif nested:
            tables = frozenset(reads.pop())
    if own or nested:                         # never cache what an open write may still roll back
        with _cache_lock:
            _cache.pop(key, None)
            while len(_cache) >= CACHE_MAX:     # the oldest goes, not every one (accounts() among them)
                _cache.pop(next(iter(_cache)))
            _cache[key] = (tables, _label(tables, gen, counts), value)
    return value


def _label(tables, gen, counts):
    """What a value read from ``tables`` is valid for: their write counts,
    or the data_version when one is not counted."""
    if all(t in counts for t in tables):
        return tuple(counts[t] for t in sorted(tables))
    return ("any", gen)


class _Reads:
    """The tables the statements prepared on ``conn`` read, while _memo
    computes, one set per memo (nested ones on a stack; each adds its own
    to the one around it). An authorizer only sees a statement prepared:
    setting one expires those prepared already (sqlite3_set_authorizer), so
    a statement in the connection's cache is prepared again and seen."""

    def __init__(self, conn):
        self.conn = conn
        self.stack = [set()]
        conn.set_authorizer(self._authorize)

    @property
    def tables(self):
        return self.stack[-1]

    def _authorize(self, action, arg1, arg2, dbname, source):
        if action == sqlite3.SQLITE_READ and arg1:
            # No database name: a table read only in a join's ON clause (seen
            # with _flagged). Only the main database's tables are counted.
            self.stack[-1].add(arg1 if dbname in ("main", None) else UNVERSIONED)
        return sqlite3.SQLITE_OK

    def add_all(self, tables):
        self.stack[-1].update(tables)

    def push(self):
        self.stack.append(set())

    def pop(self):
        done = self.stack.pop()
        self.stack[-1].update(done)
        return done

    def stop(self):
        self.conn.set_authorizer(None)


# The accounts of a person (by id, three times): those linked, and their
# aliases either way (see account_aliases), so posts rebuilt from file names
# follow the account they belong to.
PERSON_ACCOUNTS = """
    SELECT platform, author_id FROM person_accounts WHERE person_id = ?
    UNION SELECT a.platform, a.alias_id FROM account_aliases a JOIN person_accounts pa
      ON pa.platform = a.platform AND pa.author_id = a.author_id WHERE pa.person_id = ?
    UNION SELECT a.platform, a.author_id FROM account_aliases a JOIN person_accounts pa
      ON pa.platform = a.platform AND pa.author_id = a.alias_id WHERE pa.person_id = ?"""


# Posts first indexed after the user last marked everything seen, and after
# the mark of their account when it has one (its person's or its own "Mark
# seen", news.py); none while there is no global mark. An account's own mark
# is after the global one, except a muted account's, which a "Mark all
# seen" leaves (news.py): it then stands instead of the global one. The
# first test is a range on posts_first_seen, so only posts after the lowest
# mark are looked at. A post with a review decision (Keep) has been seen,
# whatever the marks say (#220); clearing the decision makes it new again.
NEW = ("p.first_seen > COALESCE((SELECT MIN(at) FROM (SELECT at FROM seen_at WHERE id = 1 "
       "UNION ALL SELECT at FROM seen_marks WHERE at < (SELECT at FROM seen_at WHERE id = 1))), "
       "9223372036854775807) "
       "AND p.first_seen > COALESCE((SELECT s.at FROM seen_marks s "
       "WHERE s.platform = p.platform AND s.author_id = p.author_id), "
       "(SELECT at FROM seen_at WHERE id = 1), 9223372036854775807) "
       "AND NOT EXISTS (SELECT 1 FROM decisions sd WHERE sd.post_id = p.id)")


def _flagged(people_table, accounts_table):
    """(platform, author id) of every account flagged in ``accounts_table``
    or through its person in ``people_table``, folder-name aliases both ways."""
    return f"""
    SELECT platform, author_id FROM {accounts_table}
    UNION SELECT a.platform, a.alias_id FROM account_aliases a JOIN {accounts_table} m
      ON m.platform = a.platform AND m.author_id = a.author_id
    UNION SELECT a.platform, a.author_id FROM account_aliases a JOIN {accounts_table} m
      ON m.platform = a.platform AND m.author_id = a.alias_id
    UNION SELECT pa.platform, pa.author_id FROM person_accounts pa JOIN {people_table} m ON m.person_id = pa.person_id
    UNION SELECT a.platform, a.alias_id FROM account_aliases a JOIN person_accounts pa
      ON pa.platform = a.platform AND pa.author_id = a.author_id JOIN {people_table} m ON m.person_id = pa.person_id
    UNION SELECT a.platform, a.author_id FROM account_aliases a JOIN person_accounts pa
      ON pa.platform = a.platform AND pa.author_id = a.alias_id JOIN {people_table} m ON m.person_id = pa.person_id"""


# (platform, author id) of every muted account (news.py): those muted on
# their own and those of a muted person, folder-name aliases both ways.
MUTED = _flagged("muted_people", "muted_accounts")
# (platform, author id) of every account set to Don't sync (nosync.py), the
# same way: on its own, or through its person.
NO_SYNC = _flagged("no_sync_people", "no_sync_accounts")

# New and not muted: the sidebar's count, the Feed's "New since last visit".
# A muted one's new posts show on its own (a person's, an account's filter).
NEW_UNMUTED = f"{NEW} AND (p.author_id IS NULL OR (p.platform, p.author_id) NOT IN ({MUTED}))"


# A notification's posts: first seen in its range (posts_first_seen), under
# its folder. substr, not LIKE: a folder name may hold % or _.
NOTIFIED = ("p.first_seen BETWEEN (SELECT seen_from FROM notifications WHERE id = ?) "
            "AND (SELECT seen_to FROM notifications WHERE id = ?) "
            "AND substr(p.meta_path, 1, length((SELECT folder FROM notifications WHERE id = ?)) + 1) "
            "= (SELECT folder FROM notifications WHERE id = ?) || '/'")


def post_filter(q=None, platform=None, author=None, kind=None, review=None, tags=(), untagged=False,
                person=None, new=False, collection=None, notification=None):
    """WHERE clause and arguments for the /api/posts filters, over _FROM.
    None when the search text can match nothing. Shared by list_posts,
    post_summary and storage so a count and its size can never disagree.

    ``tags``: the post must have every one; ``tag:`` terms in ``q`` add to them.
    ``author`` is the whole account: an id takes in its folder-name aliases,
    an alias its id (and the id's other aliases). ``person`` (an id) every
    account linked to that person. ``new``: only new posts; ``is:new`` in
    ``q`` too, those of muted accounts only with ``author`` or ``person``.
    ``collection`` (an id): only the posts in it."""
    where, args = [], []
    tags = list(tags or ())
    if q:
        q, more = parse_search(q)
        tags += more
        # After the tags: an is:new inside tag:"…" is part of a tag name.
        new = new or bool(_IS_NEW.search(q))
        q = _IS_NEW.sub(" ", q).strip()
    if q:
        match = fts_query(q)
        if match is None:
            return None
        where.append("p.n IN (SELECT rowid FROM posts_fts WHERE posts_fts MATCH ?)")
        args.append(match)
    # With search text the matches drive the query and tags only filter them
    # (+ keeps SQLite from probing the index for every tag x match pair).
    col = "+p.id" if q else "p.id"
    for name in {t.translate(_ASCII_FOLD): t for t in tags}.values():
        # tags.name is COLLATE NOCASE, so = ignores case, of ASCII letters only (like UNIQUE).
        where.append(f"{col} IN (SELECT pt.post_id FROM post_tags pt JOIN tags t ON t.id = pt.tag_id "
                     "WHERE t.name = ?)")
        args.append(name)
    if untagged:
        where.append("NOT EXISTS (SELECT 1 FROM post_tags pt WHERE pt.post_id = p.id)")
    if collection is not None:
        where.append(f"{col} IN (SELECT post_id FROM collection_posts WHERE collection_id = ?)")
        args.append(collection)
    if new:
        where.append(NEW if author or person is not None else NEW_UNMUTED)
    if notification is not None:
        where.append(NOTIFIED)
        args += [notification] * 4
    if platform:
        where.append("p.platform = ?")
        args.append(platform)
    if author:
        where.append("(p.author_id = ? OR (p.platform, p.author_id) IN ("
                     "SELECT platform, alias_id FROM account_aliases WHERE author_id = ? "
                     "UNION SELECT platform, author_id FROM account_aliases WHERE alias_id = ? "
                     "UNION SELECT s.platform, s.alias_id FROM account_aliases s JOIN account_aliases t "
                     "ON t.platform = s.platform AND t.author_id = s.author_id WHERE t.alias_id = ?))")
        args += [author] * 4
    if person is not None:
        # The person's posts found through posts_account_names, account by account:
        # "(p.platform, p.author_id) IN (...)" read every post instead.
        where.append(f"p.n IN (SELECT pp.n FROM ({PERSON_ACCOUNTS}) pa "
                     "JOIN posts pp ON pp.platform = pa.platform AND pp.author_id = pa.author_id)")
        args += [person] * 3
    if kind:
        where.append("p.kind = ?")
        args.append(kind)
    if review == "unreviewed":
        where.append("d.post_id IS NULL")
    elif review == "kept":
        where.append("d.decision = 'keep'")
    return ("WHERE " + " AND ".join(where)) if where else "", args


def list_posts(conn, q=None, platform=None, author=None, kind=None, sort="posted",
               offset=0, limit=60, review=None, order="desc", tags=(), untagged=False, person=None, new=False,
               collection=None, notification=None):
    f = post_filter(q, platform, author, kind, review, tags, untagged, person, new, collection, notification)
    if f is None:
        return 0, []
    clause, args = f
    direction = "ASC" if order == "asc" else "DESC"
    first, second = ("saved_at", "posted_at") if sort == "saved" else ("posted_at", "saved_at")
    # New posts and a notification's are a range of posts_first_seen, a few
    # rows: sorting those beats walking the order index (migration 37) past
    # every older post to find them. Anything else reads the order index.
    plus = "+" if "p.first_seen" in clause else ""
    order_by = f"{plus}p.{first} {direction}, p.{second} {direction}, p.id {direction}"
    if untagged and not (q or platform or author or kind or person is not None or new or notification is not None):
        total = _memo(conn, ("untagged-count", review, tuple(tags), collection),
                      lambda c: _untagged_count(c, review, tags, collection))
    else:
        # Cached: every page of an infinite scroll asks the same count.
        frm = _FROM if review else _POSTS
        total = _memo(conn, ("count", frm, clause, tuple(args)),
                      lambda c: c.execute(f"SELECT COUNT(*) {frm} {clause}", args).fetchone()[0])
    rows = conn.execute(f"{_SELECT} {clause} ORDER BY {order_by} LIMIT ? OFFSET ?",
                        (*args, limit, offset)).fetchall()
    return total, summaries(conn, rows)


# Only review filters read the decisions join; a count without it is a
# count of the posts table's index (instant without other filters).
_POSTS = "FROM posts p"
# The tagged posts, read from post_tags (the few, not every post).
_TAGGED = ("FROM (SELECT DISTINCT post_id FROM post_tags) t CROSS JOIN posts p ON p.id = t.post_id "
           "LEFT JOIN decisions d ON d.post_id = p.id")


def _untagged_count(conn, review, tags, collection):
    """How many posts untagged=1 matches, with filters that read nothing but
    the post's id and decision: all of them less the tagged ones. Checking
    every post for a tag (NOT EXISTS) took most of the request's time."""
    clause, args = post_filter(review=review, tags=tags, collection=collection)
    every = conn.execute(f"SELECT COUNT(*) {_FROM if review else _POSTS} {clause}", args).fetchone()[0]
    return every - conn.execute(f"SELECT COUNT(*) {_TAGGED} {clause}", args).fetchone()[0]


def post_summary(conn, q=None, platform=None, author=None, kind=None, review=None, tags=(), untagged=False,
                 person=None, new=False, collection=None, notification=None):
    """Posts, media and bytes matched by the /api/posts filters, all pages."""
    f = post_filter(q, platform, author, kind, review, tags, untagged, person, new, collection, notification)
    if f is None:
        return {"posts": 0, "media": 0, "bytes": 0}
    clause, args = f

    def compute(conn):
        posts = conn.execute(f"SELECT COUNT(*) {_FROM} {clause}", args).fetchone()[0]
        media, size = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM media WHERE missing = 0 "
            f"AND post_id IN (SELECT p.id {_FROM} {clause})", args).fetchone()
        return {"posts": posts, "media": media, "bytes": size}

    return _memo(conn, ("summary", clause, tuple(args)), compute)


def get_post(conn, platform, post_id):
    row = conn.execute(f"{_SELECT} WHERE p.platform = ? AND p.post_id = ?",
                       (platform, post_id)).fetchone()
    return full(conn, row) if row else None


def set_decision(conn, post_ids, decision, now):
    """Mark posts kept, or clear their decision. Returns the ids that exist."""
    if not post_ids:
        return []
    ids = [r[0] for r in conn.execute(
        f"SELECT id FROM posts WHERE id IN ({', '.join('?' for _ in post_ids)})", post_ids)]
    if decision is None:
        conn.executemany("DELETE FROM decisions WHERE post_id = ?", [(i,) for i in ids])
    else:
        # An upsert, not INSERT OR REPLACE: storage_decided's triggers (_migrate_40).
        conn.executemany("INSERT INTO decisions(post_id, decision, at) VALUES (?, ?, ?) "
                         "ON CONFLICT(post_id) DO UPDATE SET decision = excluded.decision, at = excluded.at",
                         [(i, decision, now) for i in ids])
    conn.commit()
    return ids


# ---------------------------------------------------------------------------
# Accounts
#
# An account is a platform and an author id, as indexed. Posts rebuilt from
# file names carry their folder's name as author id; when the same folder's
# metadata names the account's own id, the folder name is an alias of it
# (account_aliases, see people.refresh_aliases) and both read as one account.
# ---------------------------------------------------------------------------

PROFILE_URLS = {
    "instagram": "https://www.instagram.com/{}/",
    "twitter": "https://x.com/{}",
    "tiktok": "https://www.tiktok.com/@{}",
    "youtube": "https://www.youtube.com/@{}",
}


def profile_url(platform, handle):
    return PROFILE_URLS[platform].format(handle) if handle and platform in PROFILE_URLS else None


def _alias_map(conn):
    """{(platform, alias id): author id}, for ids still in the index: once
    every post of the id is gone (trashed), the folder name is its own
    account again."""
    return {(r[0], r[1]): r[2] for r in conn.execute("""
        SELECT platform, alias_id, author_id FROM account_aliases a
        WHERE EXISTS (SELECT 1 FROM account_names p WHERE p.platform = a.platform AND p.author_id = a.author_id)""")}


def aliases(conn):
    return _memo(conn, ("aliases",), _alias_map)


def _seen(table, value, first, last):
    if value is None:
        return
    span = table.setdefault(value, [first, last])
    if first is not None and (span[0] is None or first < span[0]):
        span[0] = first
    if last is not None and (span[1] is None or last > span[1]):
        span[1] = last


FILENAMES = "% (filenames)"                    # tool of posts rebuilt from file names


def _history(conn):
    """Per account as indexed (aliases not merged), in one pass: post count,
    newest post time, the handle and name of the newest post (handles
    change), and every handle and display name seen with the first and last
    post time under it.

    An account of posts rebuilt from file names only, its id a profile
    folder's name (some file in it is named so), reads as that folder's
    handle (#99): a file name holds the target it was downloaded for, which
    may be another account's or an older name, and the folder is the
    account (parsers.instaloader). Its posts keep their own handles, listed
    among the account's. A folder no file is named after ("saved", or a
    profile renamed since) keeps its newest post's handle: its name may be
    nobody's handle."""
    out = {}
    # account_names: the GROUP BY over posts (by platform, author_id, handle
    # and name), kept by triggers (_migrate_39), in that GROUP BY's order.
    for platform, aid, handle, name, n, first, last, named in conn.execute("""
            SELECT platform, author_id, handle, name, n, first, last, named
            FROM account_names ORDER BY 1, 2, 3, 4"""):
        a = out.setdefault((platform, aid), {"count": 0, "newest": None, "handle": None, "name": None,
                                            "handles": {}, "names": {}, "top": None, "named": 0})
        a["count"] += n
        a["named"] += named
        top = (last is not None, last or 0)
        if a["top"] is None or top > a["top"]:
            a["top"], a["newest"], a["handle"], a["name"] = top, last, handle, name
        _seen(a["handles"], handle, first, last)
        _seen(a["names"], name, first, last)
    for (_, aid), a in out.items():
        same = [h for h in a["handles"] if h.lower() == aid]
        if same and a["named"] == a["count"]:
            # As a post wrote it (its case), the newest such.
            a["handle"] = max(same, key=lambda h: (a["handles"][h][1] or 0, h))
    return out


def _spans(table, key):
    """[{key, first, last}], the most recent first."""
    items = table.items()
    if len(table) > 1:                         # most accounts had one handle and one name: nothing to sort
        items = sorted(items, key=lambda kv: (kv[1][1] is None, -(kv[1][1] or 0), kv[0]))
    return [{key: v, "first": s[0], "last": s[1]} for v, s in items]


def _accounts(conn, sizes=True):
    """{(platform, id): account row}, aliases merged into the account they
    stand for. ``sizes``: add up the bytes of every account's media too.

    Two cached parts (_memo), each dropped only by writes to what it read:
    the rows (_account_rows) and the bytes (_account_bytes, half the cost),
    so Storage, which needs no bytes, shares the rows with the other pages."""
    rows = _memo(conn, ("account-rows",), _account_rows)
    if not sizes:
        return rows
    size = _memo(conn, ("account-bytes",), _account_bytes)
    return {key: dict(a, bytes=(size.get(key) or 0) + sum(size.get((key[0], x)) or 0 for x in a["aliases"]))
            for key, a in rows.items()}


def _account_bytes(conn):
    """{(platform, id as indexed): bytes of its media not missing}, kept by
    triggers (account_bytes, _migrate_39)."""
    return {(r[0], r[1]): r[2] for r in conn.execute("SELECT platform, author_id, bytes FROM account_bytes")}


def _account_rows(conn):
    """_accounts() without the bytes ("bytes" is left at 0: never shown)."""
    hist, alias = _history(conn), aliases(conn)
    people = {(r[0], r[1]): {"id": r[2], "name": r[3]} for r in conn.execute(
        "SELECT pa.platform, pa.author_id, p.id, p.name FROM person_accounts pa JOIN people p ON p.id = pa.person_id")}
    out = {}
    # Own ids first, so a merged row takes its handle from the account's own posts.
    for key in sorted(hist, key=lambda k: k in alias):
        h = hist[key]
        canon = (key[0], alias[key]) if key in alias and (key[0], alias[key]) in hist else key
        a = out.get(canon)
        if a is None and key == canon:
            # Most accounts have no alias: the row takes its history's tables
            # as they are (_history's, made for this call only) instead of
            # adding them one by one, the same as _seen into empty tables.
            out[canon] = {"platform": canon[0], "id": canon[1], "handle": h["handle"], "name": h["name"],
                          "count": h["count"], "bytes": 0, "newest": h["newest"], "aliases": [],
                          "person": people.get(key), "handles": h["handles"], "names": h["names"]}
            continue
        if a is None:
            a = out[canon] = {"platform": canon[0], "id": canon[1], "handle": h["handle"], "name": h["name"],
                              "count": 0, "bytes": 0, "newest": None, "aliases": [], "person": None,
                              "handles": {}, "names": {}}
        if key != canon:
            a["aliases"].append(key[1])
        a["count"] += h["count"]
        if h["newest"] is not None and (a["newest"] is None or h["newest"] > a["newest"]):
            a["newest"] = h["newest"]
        a["person"] = a["person"] or people.get(key)
        for table in ("handles", "names"):
            for v, (first, last) in h[table].items():
                _seen(a[table], v, first, last)
    # Handles known besides the posts': instaloader's id files (the folder's
    # name when written) and renames the user accepted (old, then new: the
    # handle now, unless a post was seen under another one since).
    renamed = {}
    for platform, aid, handle, first, last, new in conn.execute("""
            SELECT platform, author_id, handle, at, at, 0 FROM account_files
            UNION ALL SELECT platform, author_id, old, NULL, at, 0 FROM handle_renames
            UNION ALL SELECT platform, author_id, new, at, at, 1 FROM handle_renames ORDER BY 4"""):
        a = out.get((platform, alias.get((platform, aid), aid)))
        if a is None:
            continue
        handle = next((h for h in a["handles"] if h.lower() == handle.lower()), handle)
        _seen(a["handles"], handle, first, last)
        if new:
            renamed[id(a)] = (a, handle, first)
    for a, handle, at in renamed.values():
        if at >= (a["handles"].get(a["handle"], [None, None])[1] or 0):
            a["handle"] = handle
    # Don't sync set on the account itself (nosync.py), stored by the id it
    # stood for then: an alias of it since reads as the account.
    for platform, aid in conn.execute("SELECT platform, author_id FROM no_sync_accounts"):
        a = out.get((platform, alias.get((platform, aid), aid))) or out.get((platform, aid))
        if a is not None:
            a["no_sync"] = True
    for a in out.values():
        a.setdefault("no_sync", False)
        a["handle"] = a["handle"] or next(iter(a["handles"]), None)
        a["url"] = profile_url(a["platform"], a["handle"])
        a["handles"] = _spans(a["handles"], "handle")
        a["names"] = _spans(a["names"], "name")
    return out


def accounts(conn):
    """_accounts(), cached. Rows are shared: callers must not modify them."""
    return _memo(conn, ("accounts",), _accounts)


def authors(conn):
    """accounts(), most posts first. Cached (and shared) like it."""
    return _memo(conn, ("authors",),
                 lambda c: sorted(accounts(c).values(), key=lambda a: (-a["count"], a["handle"] or "")))


LARGEST = 100


def storage(conn, person=None):
    """Disk use by creator, kind and year, and the largest files, of every
    post or of one person's. Media marked missing are left out. The trash
    total is added by the caller.

    Cached in three parts (_memo): the sizes, which no review decision
    changes, each creator's kept and unreviewed bytes, and the largest
    files. The first two read summaries kept by triggers (_migrate_40), so a
    write to the posts costs a few thousand rows, not every post."""
    def compute(c):
        base = _memo(c, ("storage-sizes", person), lambda c: _storage(c, person))
        decided = _memo(c, ("storage-decided", person), lambda c: _storage_decided(c, person))
        largest = _memo(c, ("storage-largest", person), lambda c: _largest(c, person))
        by_author = []
        for row in base["by_author"]:
            d = decided.get((row["platform"], row["id"]), {})
            by_author.append(dict(row, kept_bytes=d.get("keep", 0),
                                  unreviewed_bytes=row["bytes"] - sum(d.values())))
        return {**base, "by_author": by_author, "largest": largest}
    return _memo(conn, ("storage", person), compute)


def _storage_decided(conn, person=None):
    """{(platform, author id, aliases merged): {decision: bytes}}, of the
    posts that have a decision: storage_decided (_migrate_40), a person's
    the rows of their accounts (see _storage)."""
    alias, names = aliases(conn), _accounts(conn, sizes=False)
    where, args = _person_accounts(person)
    out = {}
    for platform, aid, decision, size in conn.execute(
            f"SELECT platform, author_id, decision, bytes FROM storage_decided {where}", args):
        key = (platform, aid)
        key = (platform, alias[key]) if key in alias and (platform, alias[key]) in names else key
        by = out.setdefault(key, {})
        by[decision] = by.get(decision, 0) + size
    return out


def _person_accounts(person):
    """WHERE clause and arguments keeping a summary's rows of ``person``'s
    accounts (PERSON_ACCOUNTS: the same posts as post_filter's person), or
    every row."""
    if person is None:
        return "", ()
    return f"WHERE (platform, author_id) IN ({PERSON_ACCOUNTS})", (person,) * 3


def _storage(conn, person=None):
    """storage() without the review decisions (kept_bytes, unreviewed_bytes)
    nor the largest files (_largest)."""
    # storage_sums (_migrate_40): what one pass over the posts grouped by
    # account, kind and year gave, in that GROUP BY's order. A person's are
    # their accounts' rows: the same posts as /api/posts' person filter
    # (post_filter), so a person's totals match the Feed's.
    where, args = _person_accounts(person)
    cur = conn.cursor()
    cur.row_factory = None                        # plain tuples: a third of the time on 17k rows
    rows = cur.execute(f"""
        SELECT platform, author_id, kind, year, posts, media, bytes FROM storage_sums {where}
        ORDER BY platform, author_id, kind, year""", args).fetchall()

    # Rolled up into [posts, media, bytes] per kind, year and account (aliases
    # merged), each table in the order its keys first come, as the rows did.
    totals, by_kind, by_year, by_author = [0, 0, 0], {}, {}, {}
    # Without byte sums: they would add half again to a cold load.
    names, alias = _accounts(conn, sizes=False), aliases(conn)
    last, sums = None, None
    for platform, aid, kind, year, posts, media, size in rows:
        for t in (totals, by_kind.get(kind) or by_kind.setdefault(kind, [0, 0, 0]),
                  by_year.get(year) or by_year.setdefault(year, [0, 0, 0])):
            t[0] += posts
            t[1] += media
            t[2] += size
        if aid is None:
            continue
        if (platform, aid) != last:               # the rows come account by account
            last = key = (platform, aid)
            key = (platform, alias[key]) if key in alias and (platform, alias[key]) in names else key
            sums = by_author.get(key) or by_author.setdefault(key, [0, 0, 0])
        sums[0] += posts
        sums[1] += media
        sums[2] += size

    def row(sums, **extra):
        return {**extra, "posts": sums[0], "media": sums[1], "bytes": sums[2]}

    totals = row(totals)
    by_kind = {k: row(t, kind=k) for k, t in by_kind.items()}
    by_year = {y: row(t, year=y) for y, t in by_year.items()}
    by_author = {key: row(t, platform=key[0], id=key[1], handle=names[key]["handle"], name=names[key]["name"],
                          aliases=names[key]["aliases"], person=names[key]["person"])
                 for key, t in by_author.items()}

    by_size = lambda t: sorted(t.values(), key=lambda r: -r["bytes"])  # noqa: E731
    return {
        "totals": totals,
        "by_author": by_size(by_author),
        "by_kind": by_size(by_kind),
        "by_year": sorted(by_year.values(), key=lambda r: (r["year"] is None, r["year"] or 0)),
    }


def _largest(conn, person=None):
    """The LARGEST media not missing, biggest first, of every post or of one
    person's: a walk down media_size."""
    clause, args = post_filter(person=person)
    largest = []
    for m in conn.execute(f"""
            SELECT m.id, m.post_id, m.kind, m.size, m.poster_path,
                   p.platform, p.post_id AS short_id, p.author_id, p.author_handle
            FROM media m JOIN posts p ON p.id = m.post_id
            WHERE m.missing = 0 AND m.size IS NOT NULL {clause.replace("WHERE", "AND", 1)}
            ORDER BY m.size DESC LIMIT ?""", (*args, LARGEST)):
        thumb = m["kind"] != "video" or m["poster_path"] or thumbs.have_ffmpeg()
        largest.append({
            "media_id": m["id"], "post": m["post_id"], "platform": m["platform"],
            "post_id": m["short_id"], "author": {"id": m["author_id"], "handle": m["author_handle"]},
            "kind": m["kind"], "bytes": m["size"],
            "thumb_url": f"/media/{m['id']}/thumb" if thumb else None,
        })
    return largest


def stats(conn, person=None):
    """Counts over every post, or one person's (``person``, an id: the same
    filter as /api/posts). Unmatched files belong to nobody: always all.
    Cached until the next write (_memo)."""
    return _memo(conn, ("stats", person), lambda c: _stats(c, person))


def _stats(conn, person=None):
    one = lambda sql, args=(): conn.execute(sql, args).fetchone()[0]  # noqa: E731
    if person is None:                         # the whole archive: plain counts, a third faster than the joins
        return {
            "posts": one("SELECT COUNT(*) FROM posts"),
            "media": one("SELECT COUNT(*) FROM media"),
            "authors": one("SELECT COUNT(DISTINCT platform || ':' || author_id) FROM posts "
                           "WHERE author_id IS NOT NULL"),
            "bytes": one("SELECT COALESCE(SUM(size), 0) FROM media WHERE missing = 0"),
            "missing": one("SELECT COUNT(*) FROM posts WHERE missing = 1"),
            "kept": one("SELECT COUNT(*) FROM decisions d JOIN posts p ON p.id = d.post_id "
                        "WHERE d.decision = 'keep'"),
            "unreviewed": one("SELECT COUNT(*) FROM posts p LEFT JOIN decisions d ON d.post_id = p.id "
                              "WHERE d.post_id IS NULL"),
            "unmatched": one("SELECT COUNT(*) FROM unmatched"),
            "by_platform": dict(conn.execute("SELECT platform, COUNT(*) FROM posts GROUP BY platform").fetchall()),
            "by_kind": dict(conn.execute("SELECT kind, COUNT(*) FROM posts GROUP BY kind").fetchall()),
        }
    clause, args = post_filter(person=person)
    where = clause.replace("WHERE", "AND", 1)
    posts = f"SELECT p.id {_FROM} {clause}"
    return {
        "posts": one(f"SELECT COUNT(*) {_FROM} {clause}", args),
        "media": one(f"SELECT COUNT(*) FROM media WHERE post_id IN ({posts})", args),
        "authors": one(f"SELECT COUNT(DISTINCT p.platform || ':' || p.author_id) {_FROM} "
                       f"WHERE p.author_id IS NOT NULL {where}", args),
        "bytes": one(f"SELECT COALESCE(SUM(size), 0) FROM media WHERE missing = 0 AND post_id IN ({posts})", args),
        "missing": one(f"SELECT COUNT(*) {_FROM} WHERE p.missing = 1 {where}", args),
        "kept": one(f"SELECT COUNT(*) {_FROM} WHERE d.decision = 'keep' {where}", args),
        "unreviewed": one(f"SELECT COUNT(*) {_FROM} WHERE d.post_id IS NULL {where}", args),
        "unmatched": one("SELECT COUNT(*) FROM unmatched"),
        "by_platform": dict(conn.execute(f"SELECT p.platform, COUNT(*) {_FROM} {clause} GROUP BY 1", args).fetchall()),
        "by_kind": dict(conn.execute(f"SELECT p.kind, COUNT(*) {_FROM} {clause} GROUP BY 1", args).fetchall()),
    }


def unmatched(conn):
    return [dict(r) for r in conn.execute("SELECT path, size, mtime, reason FROM unmatched ORDER BY path")]


def saved_ids(conn, ids):
    ids = [i for i in ids if isinstance(i, str)][:500]
    if not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    return [r[0] for r in conn.execute(f"SELECT id FROM posts WHERE id IN ({marks})", ids)]


def media_row(conn, media_id):
    return conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()


def remove_post(conn, post_id):
    """Drop a post, its media rows and its search entry from the index."""
    row = conn.execute("SELECT n FROM posts WHERE id = ?", (post_id,)).fetchone()
    if row is None:
        return
    conn.execute("DELETE FROM posts_fts WHERE rowid = ?", (row["n"],))
    conn.execute("DELETE FROM media WHERE post_id = ?", (post_id,))
    conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    conn.execute("DELETE FROM decisions WHERE post_id = ?", (post_id,))
