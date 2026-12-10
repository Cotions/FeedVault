"""What the trash holds, told to the front (trash.on_usage, republish): the
front answers /api/storage with the last total it was told, while the
manifests it was read from are unchanged on disk (api_storage.rs). Each
change the backend makes to a total reaches it before the request that made
it is answered; nothing is sent when nothing changed."""
import os

from conftest import H
from fakes import owner, write_post

import config
import scanner
import trash

ALICE = owner("alice.example", 111, "Alice Example")


def listen(monkeypatch):
    told = []
    monkeypatch.setattr(trash, "_listener", None)          # put back after the test
    trash.on_usage(told.append)
    return told


def test_usage_tells_the_total_and_the_manifests_read(env, client, monkeypatch):
    for i in range(3):
        write_post(env["media"] / "alice", f"P{i}", 1717243200 + i, ALICE, "image")
    scanner.scan(env["roots"])
    told = listen(monkeypatch)
    manifest = os.path.join(env["roots"][0], ".feedvault-trash", ".manifest.jsonl")
    assert client.get("/api/storage", headers=H).get_json()["trash"] == {"files": 0, "bytes": 0}
    assert told[-1] == {"roots": env["roots"], "manifests": [[manifest, None]], "files": 0, "bytes": 0}

    # A delete: told before it is answered, with the manifest as it is now.
    n = len(told)
    client.post("/api/delete", json={"posts": ["instagram:P0", "instagram:P1"]}, headers=H)
    assert len(told) == n + 1
    st = os.stat(manifest)
    assert told[-1]["manifests"] == [[manifest, [st.st_mtime_ns, st.st_size, st.st_ino]]]
    usage = trash.usage(env["roots"])
    assert (told[-1]["files"], told[-1]["bytes"]) == (usage["files"], usage["bytes"]) and usage["files"] > 0

    # Nothing changed: a write elsewhere, or a Trash page that measures what
    # the lines recorded, sends nothing.
    n = len(told)
    client.post("/api/review", json={"posts": ["instagram:P2"], "decision": "keep"}, headers=H)
    client.get("/api/trash/items", headers=H)
    assert len(told) == n

    # A file taken out of the trash by hand: the Trash page measures it, and
    # the new total is told before that page is answered.
    gone = next(line["to"] for line in trash._load(env["roots"][0])[0] if line["role"] == "media")
    os.remove(gone)
    trash._measured.clear()                    # as MEASURE_TTL later: the page measures them again
    client.get("/api/trash/items", headers=H)
    assert len(told) == n + 1 and told[-1]["files"] == usage["files"] - 1
    assert told[-1]["files"] == trash.usage(env["roots"])["files"]

    # Restored: the manifest rewritten, told again.
    keys = [e["key"] for e in client.get("/api/trash/items", headers=H).get_json()["entries"]]
    n = len(told)
    client.post("/api/trash/restore", json={"keys": keys[:1]}, headers=H)
    assert len(told) == n + 1
    st = os.stat(manifest)
    assert told[-1]["manifests"] == [[manifest, [st.st_mtime_ns, st.st_size, st.st_ino]]]


def test_no_front_no_work(env, client, monkeypatch):
    """Without a front, a write reads no config and no manifest for it."""
    monkeypatch.setattr(trash, "_listener", None)
    monkeypatch.setattr(config, "load", lambda: (_ for _ in ()).throw(AssertionError("read")))
    trash.republish(lambda: (_ for _ in ()).throw(AssertionError("asked")))


def test_a_stopping_front_stops_only_its_own_listener(monkeypatch):
    monkeypatch.setattr(trash, "_listener", None)
    mine, other = [].append, [].append
    trash.on_usage(mine)
    trash.on_usage(None, other)
    assert trash._listener is mine
    trash.on_usage(None, mine)
    assert trash._listener is None
