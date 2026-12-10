"""/api/sources' faster helpers give what the code they replaced gave:
_taken (a set lookup per separator, not a prefix test per source),
_handle_index (one index per accounts dict, not a pass over every account
per source) and _folder_counts (each folder's parents worked out once).
Each is compared with the replaced code, kept here as the reference."""
import os
import random

import db
import sources

ROOTS = ["/m/one", "/m/two/"]


def _taken_reference(folder, taken):
    return any(folder == t or folder.startswith(t + os.sep) for t in taken)


def test_taken_matches_the_prefix_test():
    rng = random.Random(7)
    names = ["a", "b", "ab", "a.b", "a b", ""]
    folders = ["/m/one/a", "/m/one/ab", "/m/one/a/b", "/m/one/a//b", "/m/one", "/m", "/", "/m/one/a b/c",
               *("/m/one/" + "/".join(rng.choice(names) for _ in range(rng.randint(1, 4))) for _ in range(300))]
    takens = [set(), {""}, {"/m/one/a"}, {"/m/one/a", "/m/one/ab/x"}, {"/m/one/a/b", "/m"}, {"/m/one/a//b"},
              *({f.rstrip(os.sep) for f in rng.sample(folders, 5)} for _ in range(50))]
    for taken in takens:
        for folder in folders:
            assert sources._taken(folder, taken) == _taken_reference(folder, taken), (folder, taken)


def _handle_reference(platform, handle, accounts):
    # A pass over every account: one using the handle now, else one that
    # used it before (its spans, as db.accounts has them), when exactly one.
    if not handle:
        return None
    handle = handle.lower()

    def now(a):
        return isinstance(a["handle"], str) and a["handle"].lower() == handle

    def before(a):
        return any(isinstance(s, dict) and isinstance(s.get("handle"), str) and s["handle"].lower() == handle
                   for s in a["handles"])

    for test in (now, before):
        found = [key for key, a in accounts.items() if key[0] == platform and test(a)]
        if found:
            return found[0] if len(found) == 1 else None
    return None


def _accounts(rng, n):
    out = {}
    pool = ["Alice", "alice", "bob", "Bob.B", "carol", "dave", "eve", None]
    for i in range(n):
        key = (rng.choice(["instagram", "twitter"]), str(rng.randint(1, n * 2)))
        handles = [rng.choice(pool) for _ in range(rng.randint(0, 3))]
        out[key] = {"handle": rng.choice(pool),
                    "handles": [{"handle": h, "first": None, "last": None} for h in handles if h]}
    return out


def test_handle_account_matches_the_scan_over_every_account(env):
    rng = random.Random(11)
    conn = db.connect()
    for _ in range(40):
        accounts = _accounts(rng, rng.randint(0, 30))
        for platform in ("instagram", "twitter", "tiktok"):
            for handle in ["alice", "ALICE", "bob", "bob.b", "carol", "dave", "eve", "zed", "", None]:
                assert sources._handle_account(conn, platform, handle, accounts) == \
                    _handle_reference(platform, handle, accounts), (platform, handle)


def test_an_old_handle_finds_its_account_unless_another_has_it_now(env):
    conn = db.connect()
    renamed = {("instagram", "1"): {"handle": "newname", "handles": [
        {"handle": "newname", "first": 5, "last": 9}, {"handle": "OldName", "first": 1, "last": 4}]}}
    assert sources._handle_account(conn, "instagram", "oldname", renamed) == ("instagram", "1")
    assert sources._handle_account(conn, "instagram", "newname", renamed) == ("instagram", "1")
    assert sources._handle_account(conn, "twitter", "oldname", renamed) is None
    took_it = {**renamed, ("instagram", "2"): {"handle": "oldname", "handles": [
        {"handle": "oldname", "first": 6, "last": 8}]}}
    assert sources._handle_account(conn, "instagram", "oldname", took_it) == ("instagram", "2")
    two_had_it = {**renamed, ("instagram", "3"): {"handle": "other", "handles": [
        {"handle": "other", "first": 6, "last": 8}, {"handle": "oldname", "first": 1, "last": 2}]}}
    assert sources._handle_account(conn, "instagram", "oldname", two_had_it) is None


def test_handle_index_follows_a_new_accounts_dict(env):
    conn = db.connect()
    one = {("instagram", "1"): {"handle": "alice", "handles": []}}
    two = {("instagram", "2"): {"handle": "alice", "handles": []}}
    assert sources._handle_account(conn, "instagram", "alice", one) == ("instagram", "1")
    assert sources._handle_account(conn, "instagram", "alice", two) == ("instagram", "2")
    both = {**one, **two}
    assert sources._handle_account(conn, "instagram", "alice", both) is None


def _folder_counts_reference(rows, roots, accounts, alias):
    direct, under, insta = {}, {}, {}

    def add(table, folder, key, n):
        if n:
            f = table.setdefault(folder, {})
            f[key] = f.get(key, 0) + n

    for platform, aid, folder, n, ni in rows:
        folder = folder.rstrip(os.sep)
        root = sources._under_root(folder, roots)
        if root is None:
            continue
        target = alias.get((platform, aid))
        key = (platform, target) if target is not None else (platform, aid)
        if key not in accounts:
            continue
        add(direct, folder, key, n)
        parts = folder[len(root) + 1:].split(os.sep)
        for i in range(1, len(parts) + 1):
            f = os.path.join(root, *parts[:i])
            add(under, f, key, n)
            add(insta, f, key, ni)
    return direct, under, insta


def test_folder_counts_match_the_reference(monkeypatch):
    rng = random.Random(39)
    alias = {("instagram", "x1"): "1", ("instagram", "x2"): "2", ("twitter", "x1"): "9"}
    monkeypatch.setattr(db, "aliases", lambda conn: alias)
    accounts = {("instagram", str(i)): {} for i in range(6)} | {("twitter", "9"): {}, ("twitter", "3"): {}}
    parts = ["a", "b", "instagram", "c d"]
    for _ in range(30):
        rows = []
        for _ in range(rng.randint(0, 200)):
            base = rng.choice(["/m/one", "/m/two", "/elsewhere", "/m/onex"])
            folder = base + "/" + "/".join(rng.choice(parts) for _ in range(rng.randint(0, 3))) + "/"
            rows.append((rng.choice(["instagram", "twitter"]), rng.choice(["1", "2", "3", "9", "x1", "x2", "77"]),
                         folder, rng.randint(0, 5), rng.randint(0, 3)))
        got = sources._folder_counts(None, rows, ROOTS, accounts)
        assert got == _folder_counts_reference(rows, ROOTS, accounts, alias)
