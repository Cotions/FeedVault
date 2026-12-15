"""Deleting posts and media, through a trash folder.

Nothing is destroyed on delete. Files move to ``<root>/.feedvault-trash/`` under
the same relative path, which is a rename on the same disk and so instant even
for large videos. The scanner skips dot-folders, so trashed files never come
back as posts or show up as unmatched. Emptying the trash is the only step that
removes files for good.

Each move is logged in the trash folder's ``.manifest.jsonl`` (original path,
trash path, post id, time, and what the Trash page shows about the post, which
is gone from the index by then). Restore and purge work from those lines.

A post trashed again (an instaloader sync brought back a copy of a trashed
post, which goes straight back) keeps one entry: the copy's is purged when
the entry it was deleted with is still whole (merge_again).

Trashing a gallery-dl or yt-dlp post also adds it to those tools' download
archives (archives.py), so no sync brings it back; the entries it added are
kept on its manifest lines, and restoring it takes them out again.
Emptying the trash leaves them: a post deleted for good stays gone.
"""
import functools
import hashlib
import json
import os
import shutil
import threading
import time
import uuid

import archives
import config
import db
import hashing
import organize
import scanner
import sources
import thumbs
import trash_history
from parsers import IMAGE_EXT, VIDEO_EXT, ext_of

TRASH_NAME = scanner.TRASH_NAME
MANIFEST = ".manifest.jsonl"
# On a line a restore is moving back: where the file goes. Written before
# the file moves, so a restore cut short is finished by finish_restores.
RESTORING = "restoring"
# instaloader side files that live next to a post's metadata JSON.
_SIDE_SUFFIXES = (".txt", "_location.txt", "_comments.json")


class TrashError(Exception):
    pass


def trash_dir(root):
    return os.path.join(root, TRASH_NAME)


# While a delete or a restore runs, on its thread: {folder: its realpath}.
_real = threading.local()


def _resolving(fn):
    """Run ``fn`` with _realpath resolving each folder once: a delete or a
    restore checks every file it moves (os.path.realpath: an lstat per
    component of the path, a round trip each on a FUSE mount), and moves
    many files out of a few folders."""
    @functools.wraps(fn)
    def run(*args, **kwargs):
        if getattr(_real, "cache", None) is not None:
            return fn(*args, **kwargs)         # an outer call's cache
        _real.cache = {}
        try:
            return fn(*args, **kwargs)
        finally:
            _real.cache = None
    return run


def _realpath(path):
    """os.path.realpath(path), its folder resolved once per delete or
    restore (_resolving): the folder's real path, then the last component,
    followed when it is a symlink. The same path: what realpath gives for
    the folder, joined with a name that is not a link, is resolved already."""
    cache = getattr(_real, "cache", None)
    head, tail = os.path.split(path)
    if cache is None or not head or tail in ("", ".", ".."):
        return os.path.realpath(path)
    real_head = cache.get(head)
    if real_head is None:
        real_head = cache[head] = os.path.realpath(head)
    full = os.path.join(real_head, tail)
    return os.path.realpath(full) if os.path.islink(full) else full


def _root_for(path, roots):
    """The media root holding ``path``. Refuses anything outside, or already trashed."""
    real = _realpath(path)
    for root in roots:
        r = _realpath(root)
        if real.startswith(r.rstrip(os.sep) + os.sep):
            if real.startswith(os.path.join(r, TRASH_NAME) + os.sep):
                raise TrashError("already in the trash")
            return r, os.path.relpath(real, r)
    raise TrashError("outside the media roots")


def _free_name(dest):
    if not os.path.lexists(dest):
        return dest
    stem, ext = os.path.splitext(dest)
    n = 1
    while os.path.lexists(f"{stem} ({n}){ext}"):
        n += 1
    return f"{stem} ({n}){ext}"


def _move(path, roots, line, manifests=None):
    """Move one file to its root's trash and log it. Returns its manifest line.

    ``manifests`` ({trash folder: _Appending}): the manifests a delete
    already opened, kept open for its other files (closed by
    _close_manifests); one write per line either way, so each line is on
    disk as its file moves."""
    root, rel = _root_for(path, roots)
    size = os.lstat(path).st_size
    dest = _free_name(os.path.join(trash_dir(root), rel))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    try:
        os.rename(path, dest)
    except OSError as e:
        raise TrashError(f"could not move to the trash: {e.strerror or e}") from e
    scanner.touched([os.path.dirname(path)])   # a scan under way reads the folder again
    now = time.time()
    line = {"from": path, "to": dest, **line, "at": int(now), "at_ms": _next_stamp(roots, now), "size": size}
    data = (json.dumps(line) + "\n").encode("utf-8")
    folder = trash_dir(root)
    out = manifests.get(folder) if manifests is not None else None
    if out is None:
        # The root as set: the cache is keyed by it (_load), _root_for gives it resolved.
        out = _Appending(next((r for r in roots if _realpath(r) == root), root))
        if manifests is not None:
            manifests[folder] = out
    try:
        out.write(data)
    finally:
        if manifests is None:
            out.close()
    return line


class _Appending:
    """A root's manifest open for a delete's lines: once closed, the cache
    takes them as written (_appended), the file not read again."""

    def __init__(self, root):
        self.root, self.written = root, []
        self.fd = os.open(_manifest_path(root), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC, 0o666)
        try:
            st = os.fstat(self.fd)
            self.before = (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            self.before = None

    def write(self, data):
        os.write(self.fd, data)
        self.written.append(data)

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            return
        if self.written:
            _appended(self.root, self.before, b"".join(self.written))


def _close_manifests(manifests):
    for out in manifests.values():
        out.close()
    manifests.clear()


def _post_info(post, items, partial):
    """What a manifest line keeps about the post, for the Trash page."""
    return {"platform": post["platform"],
            "author": {"id": post["author_id"], "handle": post["author_handle"]}
            if post["author_id"] or post["author_handle"] else None,
            "kind": post["kind"], "posted_at": post["posted_at"], "items": items, "partial": partial}


def _media_files(m):
    """A media row's files, each with its manifest fields."""
    out = [(m["path"], {"role": "media", "idx": m["idx"], "media_kind": m["kind"]})]
    if m["poster_path"]:
        out.append((m["poster_path"], {"role": "poster", "idx": m["idx"], "media_kind": "image"}))
    return out


def _post_files(conn, post):
    """Every file that belongs to a post: media, posters, metadata, side files,
    as (path, manifest fields)."""
    return _files(conn.execute("SELECT * FROM media WHERE post_id = ? ORDER BY idx", (post["id"],)),
                  post["meta_path"], json.loads(post["side_files"]))


def post_size(conn, post_id):
    """What deleting a post would move to the trash, as delete counts it:
    {"files", "bytes"} of its media, posters, metadata and side files that
    exist now. None for a post not in the index."""
    post = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
    if post is None:
        return None
    files = size = 0
    for path, _ in _post_files(conn, post):
        try:
            size += os.lstat(path).st_size
        except OSError:
            continue                            # gone: delete skips it too
        files += 1
    return {"files": files, "bytes": size}


def _files(media, meta, sides=()):
    files = []
    for m in media:
        files.extend(_media_files(m))
    files.append((meta, {"role": "meta"}))
    # The parser's side files (gallery-dl's other per-file JSONs, music):
    # left behind, they would bring the post back on the next scan.
    files.extend((p, {"role": "side"}) for p in sides)
    for ext in (".json.xz", ".json"):
        if meta.endswith(ext):
            base = meta[: -len(ext)]
            files.extend((base + s, {"role": "side"}) for s in _SIDE_SUFFIXES)
            break
    # Filename-only posts use their first media file as the metadata path:
    # the first mention wins.
    out = {}
    for path, fields in files:
        out.setdefault(path, fields)
    return list(out.items())


def _move_all(files, roots, post_id, info, report, data_dir):
    """Move every existing file; all-or-nothing is not possible across renames,
    so report per file and tell the caller whether everything went."""
    ok = True
    for path, fields in files:
        if not os.path.lexists(path):
            continue                            # already gone: nothing to move
        try:
            line = _move(path, roots, {"post": post_id, "batch": report["batch"], **info, **fields},
                         report["manifests"])
            report["bytes"] += line["size"]
            report["files"] += 1
            report["lines"].append(line)
            if fields.get("role") == "media":   # thumbnails are keyed by the media file
                thumbs.move(data_dir, path, line["to"])   # the Trash page shows it from there
        except (TrashError, OSError) as e:
            ok = False
            report["errors"].append({"path": path, "error": str(e)})
    return ok


@_resolving
def delete(post_ids, media_ids, roots, data_dir, copy_ids=(), pick=None, source=None, history=True, keys=False):
    """Move posts, media items and extra copies (db.save_copies) to the trash.

    ``pick(conn)``, when given, runs under the write lock before anything
    moves and returns the (post ids, copy ids) to delete instead, or (post
    ids, copy ids, media ids), so a caller can check the index and the files
    in the same lock as the move.

    Each trash entry it makes is a "deleted" event of the history
    (trash_history), ``source`` its ``from``; none with ``history`` False.
    ``keys``: the report lists those entries' keys too (what restore takes),
    for an Undo that puts back exactly what this call moved."""
    report = {"ok": True, "posts": [], "media": [], "copies": [], "files": 0, "bytes": 0, "errors": [],
              "batch": uuid.uuid4().hex, "lines": []}
    if not db.write_lock.acquire(timeout=30):
        report.pop("batch")
        report.pop("lines")
        return {**report, "ok": False, "error": "a scan is running; try again in a moment"}
    # Kept for the whole call, so a delete of many posts writes each archive
    # once and opens each manifest once (never_again_each, _move):
    # "manifests" its open manifests, "back" the archive entries of
    # deletions that moved nothing, taken out once at the end.
    report["manifests"], report["back"] = {}, {}
    try:
        conn = db.connect()
        if pick is not None:
            post_ids, copy_ids, *rest = pick(conn)
            media_ids = rest[0] if rest else media_ids
        for cid in dict.fromkeys(copy_ids):
            copy = db.copy_row(conn, cid)
            if copy is not None:
                _delete_copy(conn, copy, roots, data_dir, report)

        posts = [post for post in (conn.execute("SELECT * FROM posts WHERE id = ?", (pid,)).fetchone()
                                   for pid in dict.fromkeys(post_ids)) if post is not None]
        # Every post's archive entries at once, before any of its files move.
        added = archives.never_again_each([archives.post_entries(p) for p in posts], data_dir) \
            if posts and data_dir else [{}] * len(posts)
        for post, archive in zip(posts, added):
            _delete_post(conn, post, roots, data_dir, report, archive)

        for mid in dict.fromkeys(media_ids):
            m = conn.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
            if m is None:
                continue
            post = conn.execute("SELECT * FROM posts WHERE id = ?", (m["post_id"],)).fetchone()
            others = conn.execute("SELECT path FROM media WHERE post_id = ? AND id != ? ORDER BY idx",
                                  (m["post_id"], mid)).fetchall()
            if not others:                      # the last item: the post goes with it
                _delete_post(conn, post, roots, data_dir, report)
                if post["id"] in report["posts"]:
                    report["media"].append(mid)
                continue
            files = _media_files(m)
            info = _never_again(_post_info(post, len(others) + 1, True), archives.media_entries(post, m), data_dir)
            moved = report["files"]
            if not _move_all(files, roots, post["id"], info, report, data_dir):
                _not_moved(info, report["files"] == moved, report)
                continue
            for f, _ in files:
                thumbs.forget(data_dir, f)
            conn.execute("DELETE FROM media WHERE id = ?", (mid,))
            # Filename-only posts use their first media file as the metadata path.
            if post["meta_path"] == m["path"]:
                conn.execute("UPDATE posts SET meta_path = ? WHERE id = ?", (others[0]["path"], post["id"]))
            report["media"].append(mid)
        conn.commit()
    finally:
        try:
            _close_manifests(report.pop("manifests"))
            back = report.pop("back")
            if back:
                archives.take_back(back, data_dir)
            if history:                         # what moved is in the trash, whatever came after
                _log(data_dir, "deleted", source, _entries_of(roots, report["lines"]))
        finally:
            db.write_lock.release()
    if keys:
        report["keys"] = [g["key"] for g in _entries_of(roots, report["lines"])]
    report.pop("batch")
    report.pop("lines")
    return report


def _never_again(info, entries, data_dir):
    """Add a post's (or an item's) archive entries before its files move;
    the manifest lines keep the ones added, for restore. Copies add none:
    their post stays."""
    added = archives.never_again(entries, data_dir) if entries and data_dir else {}
    return {**info, "archive": added} if added else info


def _not_moved(info, nothing, report):
    """A deletion that failed: when no file moved, no manifest line keeps
    the archive entries it added, so they are taken out again (the post
    stays, and can still be synced), once for the whole delete (report's
    "back", which delete takes out as it ends). When some did, their lines
    keep them."""
    if nothing and info.get("archive"):
        for tool, es in info["archive"].items():
            report["back"].setdefault(tool, []).extend(es)


def _delete_post(conn, post, roots, data_dir, report, archive=None):
    """``archive``: the entries delete already added for it
    (never_again_each); None: added here."""
    files = _post_files(conn, post)
    items = conn.execute("SELECT COUNT(*) FROM media WHERE post_id = ?", (post["id"],)).fetchone()[0]
    info = _post_info(post, items, False)
    if archive is None:
        info = _never_again(info, archives.post_entries(post), data_dir)
    elif archive:
        info = {**info, "archive": archive}
    # Its review decision leaves the index with it (db.remove_post); the
    # lines keep it, so a restore brings the post back as it was. None when
    # it had none: lines without the key are from before decisions were
    # kept, and a restore says it cannot tell (restore's decision_unknown).
    decision = conn.execute("SELECT decision, at FROM decisions WHERE post_id = ?", (post["id"],)).fetchone()
    if decision is not None:
        info = {**info, "decision": decision[0], "decided_at": decision[1]}
    else:
        info = {**info, "decision": None}
    moved = report["files"]
    if not _move_all(files, roots, post["id"], info, report, data_dir):
        _not_moved(info, report["files"] == moved, report)
        conn.commit()                           # keep the index in step with what did move
        return
    for f, _ in files:
        thumbs.forget(data_dir, f)
    db.remove_post(conn, post["id"])
    report["posts"].append(post["id"])


def _delete_copy(conn, copy, roots, data_dir, report):
    """An extra copy of a post: its files go like a post's, with the copy's
    metadata path on each manifest line so the Trash page keeps it apart."""
    post = conn.execute("SELECT * FROM posts WHERE id = ?", (copy["post_id"],)).fetchone()
    platform, _, _ = copy["post_id"].partition(":")
    info = _post_info(post, len(copy["media"]), False) if post else \
        {"platform": platform, "author": None, "kind": None, "posted_at": None,
         "items": len(copy["media"]), "partial": False}
    files = _files(copy["media"], copy["meta_path"], copy["side_files"])
    if not _move_all(files, roots, copy["post_id"], {**info, "copy": copy["meta_path"]}, report, data_dir):
        conn.commit()
        return
    for f, _ in files:
        thumbs.forget(data_dir, f)
    conn.execute("DELETE FROM copies WHERE id = ?", (copy["id"],))
    conn.execute("DELETE FROM unmatched WHERE path = ?", (copy["meta_path"],))
    report["copies"].append(copy["id"])


def usage(roots):
    """What the trash folders hold, per root, as the Trash list counts it:
    each entry as last measured, or as its manifest lines recorded it (see
    MEASURE_TTL), so no trashed file is looked at (#54). "Check for missing
    files" (check) measures every one.

    With a front listening (on_usage), the totals go to it too, with the
    manifests they were read from (see _publish)."""
    global _measures_changed
    with _usage_lock:
        _measures_changed = False              # a measure taken from now on is seen by the next call
        now = time.monotonic()
        out = {"files": 0, "bytes": 0, "roots": []}
        manifests = []
        for root in roots:
            files = size = 0
            sig, _, entries, _ = _load_sig(root)
            manifests.append([_manifest_path(root), list(sig) if sig else None])
            ahead = _measure_ahead(entries, False, now)
            for g in entries:
                b, n, _ = _measured_now(g, False, now, ahead=ahead)
                files += n
                size += b
            out["roots"].append({"root": root, "path": trash_dir(root), "files": files, "bytes": size})
            out["files"] += files
            out["bytes"] += size
        listener = _listener
        if listener is not None:
            _publish(listener, roots, manifests, out)
        return out


# The front (native.py) answers GET /api/storage itself (api_storage.rs), the
# trash total included: it is told what usage() last found, with the
# signature (mtime_ns, size, inode) of each manifest it read, which is all
# _load reads them by. It answers only while every manifest is unchanged on
# disk and its roots are these, and hands the request to the backend
# otherwise. What else changes a total, a measure (_measured_now), is taken
# by a Trash request: republish() sends usage() again before that request is
# answered, and the front forgets what it was told once that answer comes.
_listener = None                # called with {roots, manifests, files, bytes}, or None
_usage_lock = threading.Lock()  # one usage() at a time: what the front is told last is the newest
_published = None               # (roots, manifests) last sent
_measures_changed = False       # a measure changed what usage() would count since it last ran


def on_usage(listener, was=None):
    """Tell ``listener`` usage()'s totals from now on (None: nobody). With
    ``was``, only if that is the one listening (a front stopping)."""
    global _listener, _published
    with _usage_lock:
        if was is None or _listener is was:
            _listener, _published = listener, None


def _publish(listener, roots, manifests, out):
    global _published
    _published = (list(roots), manifests)
    try:
        listener({"roots": list(roots), "manifests": manifests, "files": out["files"], "bytes": out["bytes"]})
    except Exception as e:                     # the front then asks the backend: nothing is wrong here
        print(f"[trash] could not tell the front: {type(e).__name__}: {e}")


def _stat_sig(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_mtime_ns, st.st_size, st.st_ino]


def republish(get_roots):
    """After a request that may have changed a manifest or a measure: tell
    the front usage() again when it changed, before the request is answered.
    ``get_roots()``: the media roots (read only with a front listening)."""
    if _listener is None:
        return
    roots = get_roots()
    published = _published
    if not _measures_changed and published is not None and published[0] == list(roots) \
            and all(sig == _stat_sig(path) for path, sig in published[1]):
        return
    usage(roots)


def warm(roots, data_dir=None):
    """At startup: read the manifests in the background, so the first
    Storage or Trash page does not wait for a big one to be parsed (about a
    second for 50,000 lines), and the trash history (``data_dir``'s), which
    the first delete appends to: neither waits for them either. Returns the
    thread started."""
    def read():
        try:
            _all_entries(roots)
            trash_history.events(data_dir)
        except Exception as e:                 # the first page reads them instead
            print(f"[trash] could not read the manifests: {type(e).__name__}: {e}")
    t = threading.Thread(target=read, daemon=True, name="trash-manifests")
    t.start()
    return t


def _on_disk(roots):
    """usage() walked on disk, every file in the trash folders: what Empty
    trash is about to delete for good."""
    out = {"files": 0, "bytes": 0, "roots": []}
    for root in roots:
        path = trash_dir(root)
        files = size = 0
        for dirpath, _, names in os.walk(path):
            for n in names:
                if dirpath == path and n == MANIFEST:
                    continue
                try:
                    size += os.lstat(os.path.join(dirpath, n)).st_size
                    files += 1
                except OSError:
                    pass
        out["roots"].append({"root": root, "path": path, "files": files, "bytes": size})
        out["files"] += files
        out["bytes"] += size
    return out


def empty(roots, data_dir=None):
    """Permanently delete every trash folder under the media roots. The
    history gets one "emptied" event that counts them, however many."""
    with db.write_lock:
        changed = finish_restores(roots, data_dir)     # their files are back: not in the trash
        before = _on_disk(roots)
        entries = len(_all_entries(roots))
        gone = set()
        for r in before["roots"]:
            for line in _read_manifest(r["root"]):
                gone.add(line.get("post"))
                if data_dir and isinstance(line.get("to"), str):
                    thumbs.forget(data_dir, line["to"])
            if os.path.isdir(r["path"]) and os.path.basename(r["path"]) == TRASH_NAME:
                shutil.rmtree(r["path"])
        forgotten = _forget_gone(roots, gone)
        if entries or before["files"]:
            trash_history.add(data_dir, [{"action": "emptied", "from": None, "entries": entries,
                                          "files": before["files"], "bytes": before["bytes"]}])
    scanner._changed(changed)
    return {"ok": True, "files": before["files"], "bytes": before["bytes"], "forgotten": forgotten}


def _forget_gone(roots, gone):
    """Forget the tags and the like of the posts in ``gone`` (whose trash
    entries were just deleted for good) that are now neither in the index nor
    in any manifest. Only these: a post whose trash sits on a root that is
    offline right now is never a candidate. Returns the user data tables that
    changed."""
    trashed = {line.get("post") for root in roots for line in _read_manifest(root)}
    return organize.forget_gone(db.connect(), [p for p in gone if isinstance(p, str) and p not in trashed])


# ---------------------------------------------------------------------------
# The manifest
#
# One JSON line per trashed file. Delete appends, restore and purge rewrite it;
# all three hold db.write_lock. A restore rewrites it twice: its lines marked
# (RESTORING) before any file moves, then without them once the files are
# back, indexed and their decisions put back. Reads do not: an append in progress at worst
# leaves a half line, which is skipped and read whole next time (the file's
# size changed, so the cache misses).
# ---------------------------------------------------------------------------

_cache = {}                     # manifest path -> ((mtime_ns, size, inode), lines, entries, entries by key,
#                                  bytes read up to, their sha1 (a hashlib object, to go on from),
#                                  each line's text in the file or None, each line's _line_key)
_cache_lock = threading.Lock()


_last_stamp = None              # the highest at_ms written or read; None until a manifest is read
_stamp_lock = threading.Lock()  # readers raise _last_stamp too: never let one lower it


def _stamp(line):
    """A line's at_ms, or its whole second for lines written before it."""
    ms = line.get("at_ms")
    if isinstance(ms, int) and not isinstance(ms, bool):
        return ms
    at = line.get("at")
    return at * 1000 if isinstance(at, int) and not isinstance(at, bool) else 0


def _next_stamp(roots, now):
    """at_ms for a new line: the time in milliseconds, but always above every
    stamp written or read before (under db.write_lock, as every move is), so
    a list's ``upto`` never covers a deletion made after it was taken."""
    global _last_stamp
    if _last_stamp is None:
        for root in roots:
            _load(root)                        # sets _last_stamp from what is there
    with _stamp_lock:
        _last_stamp = max(int(now * 1000), (_last_stamp or 0) + 1)
        return _last_stamp


def _manifest_path(root):
    return os.path.join(trash_dir(root), MANIFEST)


def _parse(data):
    """The manifest lines in ``data`` (bytes of whole lines), and each one's
    text as read (None unless ASCII, as json.dumps writes them)."""
    lines, texts = [], []
    for raw in data.splitlines():
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if isinstance(line, dict) and isinstance(line.get("to"), str) \
                and isinstance(line.get("from"), str):
            lines.append(line)
            texts.append(raw.decode("ascii") if raw.isascii() else None)
    return lines, texts


def _texts(lines, parsed, texts):
    """The text of each of ``lines`` (_rebased of ``parsed``) as read: None
    for a line _rebased changed."""
    return [t if line is p else None for line, p, t in zip(lines, parsed, texts)]


_MARK = os.sep + TRASH_NAME + os.sep


def _rebased(lines, root):
    """``root``'s manifest lines, those written before the root moved
    (renamed, or its disk mounted elsewhere, and the root set to its new
    place) with their trash path, and their original path when it was under
    the same old place, put under ``root``, where the files are now.
    Without this nothing in that trash could be restored, and a purge only
    dropped the lines. Restore still checks both paths, as for any line."""
    base = root.rstrip(os.sep)
    real = None
    out = []
    for line in lines:
        to = line["to"]
        i = to.find(_MARK)
        if i > 0 and to[:i] != base:
            old = to[:i]                       # the root it was written in, as resolved then
            if real is None:
                real = os.path.realpath(root)  # a root that is a symlink: the lines have its target
            if old != real:
                line = {**line, "to": base + to[i:]}
                if line["from"].startswith(old + os.sep):
                    line["from"] = base + line["from"][len(old):]
                back = line.get(RESTORING)
                if isinstance(back, str) and back.startswith(old + os.sep):
                    line[RESTORING] = base + back[len(old):]
        out.append(line)
    return out


def _load(root):
    """(lines, entries, entries by key) of one root's manifest, parsed once per
    version of the file. Shared between callers: never mutate them."""
    return _load_sig(root)[1:]


def _load_sig(root):
    """_load, and first the signature (mtime_ns, size, inode) of the
    manifest it read, or None for none.

    A manifest that only grew (a delete appends to it: same file, the bytes
    read before unchanged) is read from where the last read stopped, and
    only the entries its new lines belong to are grouped again: a big trash
    is not parsed whole after every delete (and not read at all after one
    of this process's: _appended)."""
    path = _manifest_path(root)
    with _cache_lock:
        hit = _cache.get(path)
    try:
        st = os.stat(path)
    except OSError:
        return None, [], [], {}
    if hit and hit[0] == (st.st_mtime_ns, st.st_size, st.st_ino):
        return hit[0:4]                        # unchanged: not even read
    try:
        with open(path, "rb") as f:
            data = f.read()
            st = os.fstat(f.fileno())
    except OSError:
        return None, [], [], {}
    end = data.rfind(b"\n") + 1                # a line being appended is read next time
    sig = (st.st_mtime_ns, len(data), st.st_ino)
    if hit and hit[0] == sig:
        return hit[0:4]
    view = memoryview(data)
    h = hashlib.sha1(view[:hit[4]] if hit and hit[4] <= end else b"")
    if hit and hit[0][2] == st.st_ino and hit[4] <= end and h.digest() == hit[5].digest():
        return _extend(root, path, hit, sig, data[hit[4]:end])
    parsed, texts = _parse(data[:end])
    lines = _rebased(parsed, root)
    texts = _texts(lines, parsed, texts)
    keys = [_line_key(root, line) for line in lines]
    entries = _group(root, lines, keys=keys)
    return _cached(path, (sig, lines, entries, {g["key"]: g for g in entries}, end, hashlib.sha1(view[:end]),
                          texts, keys))


def _extend(root, path, hit, sig, data):
    """The cache ``hit`` of the manifest at ``path`` with the lines in
    ``data`` (bytes of whole lines) after the ones it has: the manifest
    whose signature is ``sig`` now. Only the entries they belong to are
    grouped again. Returns what _load_sig does."""
    parsed, texts = _parse(data)
    new = _rebased(parsed, root)
    lines = hit[1] + new
    texts = hit[6] + _texts(new, parsed, texts)
    keys = hit[7] + [_line_key(root, line) for line in new]
    entries = _group(root, lines, prior=hit[3], start=len(hit[1]), keys=keys)
    h = hit[5].copy()
    h.update(data)
    return _cached(path, (sig, lines, entries, {g["key"]: g for g in entries}, hit[4] + len(data), h, texts, keys))


def _cached(path, hit):
    """Keep ``hit`` as the cache of the manifest at ``path``. Returns what
    _load_sig does."""
    global _last_stamp
    with _stamp_lock:
        _last_stamp = max(_last_stamp or 0, max((g["stamp"] for g in hit[2]), default=0))
    with _cache_lock:
        _cache[path] = hit
    return hit[0:4]


def _appended(root, before, data):
    """After a delete appended ``data`` (whole lines) to ``root``'s manifest,
    whose signature was ``before`` when it was opened: when the cache was
    that manifest, and the file is it with ``data`` after (its size grew by
    that much, the same file), the cache takes the new lines too, so the
    next read (the Trash page, the Storage page's total) neither reads nor
    hashes the whole manifest again. Otherwise it is read next time, as
    any change. Under db.write_lock, as every write to it."""
    path = _manifest_path(root)
    with _cache_lock:
        hit = _cache.get(path)
    if hit is None or before is None or hit[0] != before or hit[4] != before[1]:
        return
    try:
        st = os.stat(path)
    except OSError:
        return
    if st.st_ino != before[2] or st.st_size != before[1] + len(data):
        return
    sig = (st.st_mtime_ns, st.st_size, st.st_ino)
    with _cache_lock:
        if _cache.get(path) is not hit:        # read meanwhile: that read stands
            return
    _extend(root, path, hit, sig, data)


def _read_manifest(root):
    return _load(root)[0]


def in_trash(roots, wanted):
    """Those of ``wanted`` ({(post id, original path)}) that a deletion of
    that post (not of an extra copy) moved to a trash, where the file still
    is: the scanner drops a post whose metadata file is there
    (scanner._mark_missing)."""
    out = set()
    for root in roots:
        for line in _read_manifest(root):
            pair = (line.get("post"), line["from"])
            if isinstance(pair[0], str) and pair in wanted and not isinstance(line.get("copy"), str) \
                    and os.path.lexists(line["to"]) and _inside_trash(line["to"], root):
                out.add(pair)
    return out


def _write_manifest(root, lines):
    """config.write_private: a temp file of a unique name, never through a
    symlink left in the trash folder, fsynced, renamed over the manifest
    (private=False: the trash is in a media root, its mode stays as it was).

    Under db.write_lock, with lines _load returned: one read and left as it
    was is written as it was read, not encoded again, and the cache becomes
    what was written, only the entries a line was added to, changed in or
    dropped from grouped again. Restoring one post from a trash of 50,000
    lines neither encodes them all twice nor parses them all for the next list."""
    path = _manifest_path(root)
    with _cache_lock:
        hit = _cache.get(path)
    # Each line's place in the cache, by identity: the cache keeps its lines
    # alive, so no other object has their id.
    if hit:
        pos = {id(line): i for i, line in enumerate(hit[1])}
        was = [pos.get(id(line)) for line in lines]
    else:
        was = [None] * len(lines)
    texts = [hit[6][i] if i is not None and hit[6][i] else json.dumps(line) for line, i in zip(lines, was)]
    data = "".join(t + "\n" for t in texts)
    config.write_private(path, lambda f: f.write(data), private=False)
    try:
        st = os.stat(path)
    except OSError:
        return
    if not all(isinstance(line.get("to"), str) and isinstance(line.get("from"), str)
               for line, i in zip(lines, was) if i is None):
        with _cache_lock:
            _cache.pop(path, None)               # what _parse would skip: read again
        return
    keys = [hit[7][i] if i is not None else _line_key(root, line) for line, i in zip(lines, was)]
    entries = _regroup(root, lines, keys, was, hit)
    raw = data.encode("utf-8")
    with _cache_lock:
        _cache[path] = ((st.st_mtime_ns, st.st_size, st.st_ino), lines, entries, {g["key"]: g for g in entries},
                        len(raw), hashlib.sha1(raw), texts, keys)


def _regroup(root, lines, keys, was, hit):
    """_group(root, lines), from ``hit`` (the cache _write_manifest wrote
    over; ``was``: each line's place there, or None): an entry none of
    whose lines was added, changed or dropped is kept, only its place in
    the file (seq) brought up to date."""
    if not hit:
        return _group(root, lines, keys=keys)
    touched = {k for k, i in zip(keys, was) if i is None}
    kept = set(was)
    touched.update(k for i, k in enumerate(hit[7]) if i not in kept)
    seq, again, again_keys = {}, [], []
    for i, k in enumerate(keys):
        seq[k] = i
        if k in touched:
            again.append(lines[i])
            again_keys.append(k)
    out = []
    for g in _group(root, again, keys=again_keys):
        g["seq"] = seq[g["key"]]
        out.append(g)
    for g in hit[2]:
        k = g["key"]
        if k in seq and k not in touched:
            out.append(g if g["seq"] == seq[k] else {**g, "seq": seq[k]})
    return out


def entry_key(root, post, batch):
    # Opaque on purpose: the URL of a trash thumbnail must never carry a path.
    return hashlib.sha1(f"{root}\0{post}\0{batch}".encode("utf-8", "surrogateescape")).hexdigest()[:20]


def _line_key(root, line):
    batch = line.get("batch")
    if isinstance(line.get("copy"), str):     # an extra copy: its own entry, even in the post's batch
        batch = f"{batch}\0copy\0{line['copy']}"
    return entry_key(root, line.get("post"), batch)


# ---------------------------------------------------------------------------
# Entries: one per (trash folder, post, batch)
# ---------------------------------------------------------------------------

def _media_kind(line):
    if line.get("media_kind") in ("image", "video"):
        return line["media_kind"]
    ext = ext_of(line["to"])
    return "video" if ext in VIDEO_EXT else "image" if ext in IMAGE_EXT else None


def _roles(lines):
    """Each line's role. Lines written before roles were recorded: a video's
    image with the same stem is its poster (instaloader's layout)."""
    if all(line.get("role") for line in lines):
        return [line["role"] for line in lines]
    stems = {os.path.splitext(line["to"])[0] for line in lines if _media_kind(line) == "video"}
    out = []
    for line in lines:
        if line.get("role"):
            out.append(line["role"])
            continue
        kind = _media_kind(line)
        if kind == "image" and os.path.splitext(line["to"])[0] in stems:
            out.append("poster")
        elif kind:
            out.append("media")
        elif line["to"].endswith((".json", ".json.xz")):
            out.append("meta")
        else:
            out.append("side")
    return out


def _group(root, lines, prior=None, start=0, keys=None):
    """Entries of ``lines``. With ``prior`` (entries by key of
    ``lines[:start]``), only the lines from ``start`` on are grouped: the
    entries they belong to are made anew, the others kept as they were.
    ``keys``: each line's _line_key, worked out already."""
    groups = {}
    for seq in range(start, len(lines)):
        line = lines[seq]
        key = keys[seq] if keys is not None else _line_key(root, line)
        g = groups.get(key)
        if g is None:
            old = prior.get(key) if prior else None
            g = groups[key] = {"key": key, "root": root, "lines": list(old["lines"]) if old else []}
        g["lines"].append(line)
        g["seq"] = seq                           # later in the file: deleted later, within one second
    for g in groups.values():
        ls = g["lines"]
        roles = _roles(ls)
        g["roles"] = roles
        g["at"] = max((line.get("at") or 0) for line in ls)
        g["stamp"] = max(_stamp(line) for line in ls)
        g["paths"] = tuple(line["to"] for line in ls)
        # What the lines recorded, for an entry not measured yet (_measured_now).
        g["recorded"] = (sum(line["size"] for line in ls), len(ls), False) \
            if all(isinstance(line.get("size"), int) for line in ls) else None
        media = sorted((i for i, r in enumerate(roles) if r == "media"),
                       key=lambda i: (ls[i].get("idx") or 0, ls[i]["to"]))
        g["media"] = [ls[i] for i in media]
        first = ls[0]
        post = first.get("post") or ""
        platform, _, post_id = post.partition(":") if ":" in post else (None, "", post)
        author = first.get("author") if isinstance(first.get("author"), dict) else None
        kinds = [_media_kind(m) for m in g["media"]]
        g["public"] = {
            "key": g["key"], "post": first.get("post"),
            "platform": first.get("platform") or platform or None, "post_id": post_id or None,
            "batch": first.get("batch"), "at": g["at"],
            "author": {"id": author.get("id"), "handle": author.get("handle")} if author else None,
            "kind": first.get("kind") or ("carousel" if len(kinds) > 1 else kinds[0] if kinds else None),
            "posted_at": first.get("posted_at"),
            "items": len(g["media"]),
            "of": max((line["items"] for line in ls if isinstance(line.get("items"), int)), default=None),
            # Items deleted one by one, then the last one taking the post
            # with it, in the same call: the whole post is gone, not partial.
            "partial": any(line.get("partial") is True for line in ls)
            and not any(line.get("partial") is False for line in ls),
            "copy": isinstance(first.get("copy"), str),
        }
    if prior:
        return [g for key, g in prior.items() if key not in groups] + list(groups.values())
    return list(groups.values())


_sorted = (None, [])            # (the roots' entry lists it was made from, all of them sorted)


def _all_entries(roots):
    global _sorted
    lists = [_load(root)[1] for root in roots]
    made_from, out = _sorted
    if made_from is not None and len(made_from) == len(lists) and all(a is b for a, b in zip(made_from, lists)):
        return out                             # no manifest changed: sorted already
    out = [g for entries in lists for g in entries]
    out.sort(key=lambda g: (-g["at"], -g["seq"], g["key"]))
    _sorted = (lists, out)
    return out


def _author_key(a):
    return (a or {}).get("id") or (a or {}).get("handle")


# Measuring every entry on every list would be one lstat per trashed file
# per request (tens of thousands after a big sort, on a spinning disk). An
# entry is measured when it is on the page asked for (again once its last
# measure is MEASURE_TTL old), or by check(); every other entry counts as
# its last measure, or as its lines recorded it (every file there) if it was
# never measured, so the totals stay close without touching the disk.
MEASURE_TTL = 30
_measured = {}                  # entry key -> (its files, time measured, (bytes, files, missing))


def _measure(g):
    """(bytes, files, missing) of an entry, from the files still in the trash.
    A file moved out by hand is only noticed this way."""
    return _measure_many([g])[g["key"]]


def _measure_many(gs):
    """{entry key: _measure} of each of ``gs``, looking at each folder once.

    A folder holding two or more of their files is listed (os.scandir, only
    until all of them are seen) instead of an lstat per file: a page of the
    Trash list, or a check of the whole trash, costs a listing per folder,
    not a round trip per trashed file on a FUSE mount. A file seen there
    counts as its line's recorded size. One not seen (gone, or a listing
    that spells names otherwise), one whose line recorded no size (old
    lines), and any file alone in its folder are lstat'ed as before, so the
    answer is what an lstat per file gives."""
    want = {}                                    # folder -> names to look for there
    sizes = {}                                   # root -> its folders' file counts (_folder_files)
    for g in gs:
        if g["root"] not in sizes:
            sizes[g["root"]] = _folder_files(g["root"])
        for line in g["lines"]:
            folder, name = os.path.split(line["to"])
            want.setdefault(folder, [set(), 0])[0].add(name)
            want[folder][1] = max(want[folder][1], sizes[g["root"]].get(folder, 0))
    seen = {}                                    # folder -> the names of ``want`` listed there
    for folder, (names, held) in want.items():
        # A listing reads the whole folder at worst, NAMES_PER_READ names a
        # round trip (a FUSE readdir is a page): two names in a folder of
        # thousands of trashed files are cheaper lstat'ed.
        if len(names) < 2 or held > len(names) * NAMES_PER_READ:
            continue
        found = set()
        try:
            with os.scandir(folder) as it:
                for e in it:
                    if e.name in names:
                        found.add(e.name)
                        if len(found) == len(names):
                            break
        except OSError:
            continue                             # each of its files lstat'ed
        seen[folder] = found
    out = {}
    for g in gs:
        size = files = 0
        missing = False
        for line in g["lines"]:
            recorded = line["size"] if isinstance(line.get("size"), int) else None
            folder, name = os.path.split(line["to"])
            if recorded is not None and name in seen.get(folder, ()):
                files += 1
                size += recorded
                continue
            try:
                st = os.lstat(line["to"])
            except OSError:
                missing = True
                continue
            files += 1
            size += st.st_size if recorded is None else recorded
        out[g["key"]] = (size, files, missing)
    return out


NAMES_PER_READ = 64
_folders = {}                   # root -> (the manifest lines counted, {folder: lines with a file there})


def _folder_files(root):
    """How many of ``root``'s manifest lines (as last read: no file is
    looked at) have their file in each folder: about how many names a
    listing of that folder reads."""
    with _cache_lock:
        hit = _cache.get(_manifest_path(root))
    if hit is None:
        return {}
    lines = hit[1]
    known = _folders.get(root)
    if known is None or known[0] is not lines:
        counts = {}
        for line in lines:
            folder = os.path.dirname(line["to"])
            counts[folder] = counts.get(folder, 0) + 1
        _folders[root] = known = (lines, counts)
    return known[1]


def _stale(g, fresh, now):
    """Whether _measured_now(g, fresh, now) measures ``g`` again."""
    hit = _measured.get(g["key"])
    if hit and hit[0] == g["paths"] and (not fresh or now - hit[1] < MEASURE_TTL):
        return False
    return bool(fresh or hit is not None or not g["recorded"])


def _measure_ahead(gs, fresh, now):
    """_measure_many of those of ``gs`` that _measured_now would measure
    (``fresh``: a bool for all, or a list of one per entry): what it takes
    as ``ahead``."""
    flags = fresh if isinstance(fresh, list) else [fresh] * len(gs)
    todo = [g for g, f in zip(gs, flags) if _stale(g, f, now)]
    return _measure_many(todo) if todo else {}


def _measured_now(g, fresh, now, force=False, ahead=None):
    """_measure, from _measured when that is still good: for ``fresh``, one
    younger than MEASURE_TTL, else any as long as the entry lists the same
    files (``force``: none). Never measured and not ``fresh``: as its lines
    say, when each recorded its size (old lines did not: measured once then).
    ``ahead``: measures taken for this call already (_measure_ahead)."""
    global _measures_changed
    paths = g["paths"]
    hit = None if force else _measured.get(g["key"])
    if hit and hit[0] == paths and (not fresh or now - hit[1] < MEASURE_TTL):
        return hit[2]
    if not fresh and hit is None and g["recorded"]:
        return g["recorded"]
    m = ahead[g["key"]] if ahead and g["key"] in ahead else _measure(g)
    _measured[g["key"]] = (paths, now, m)
    if m[:2] != (hit[2][:2] if hit and hit[0] == paths else g["recorded"][:2] if g["recorded"] else None):
        _measures_changed = True               # usage() counts it differently now (republish)
    return m


def _forget_measures(entries):
    """Drop the measures of entries no longer in the trash."""
    if len(_measured) > len(entries) + 1000:
        alive = {g["key"] for g in entries}
        for key in [k for k in list(_measured) if k not in alive]:   # list(): others add meanwhile
            _measured.pop(key, None)


def check(roots):
    """Measure every entry now ("Check for missing files"): {entries, files,
    bytes, missing: entries with a file gone}."""
    entries = _all_entries(roots)
    now = time.monotonic()
    out = {"entries": len(entries), "files": 0, "bytes": 0, "missing": 0}
    ahead = _measure_many(entries)             # a listing per folder, not an lstat per file
    for g in entries:
        size, files, missing = _measured_now(g, True, now, force=True, ahead=ahead)
        out["files"] += files
        out["bytes"] += size
        out["missing"] += missing
    _forget_measures(entries)
    return out


def _matches(g, author=None, since=None, before=None, platform=None, accounts=None, upto=None):
    """``accounts``: a person's {(platform, author id)} (people.account_set).
    ``upto``: a list's ``upto``, nothing deleted after it was taken."""
    if upto is not None and g["stamp"] > upto:
        return False
    p = g["public"]
    # Author ids and handles are only unique within a platform.
    if platform is not None and p["platform"] != platform:
        return False
    if author is not None and _author_key(p["author"]) != author:
        return False
    if accounts is not None and (p["platform"], _author_key(p["author"])) not in accounts:
        return False
    if since is not None and p["at"] < since:
        return False
    if before is not None and p["at"] >= before:
        return False
    return True


def items(roots, author=None, since=None, before=None, platform=None, offset=0, limit=60, accounts=None,
          upto=None):
    entries = _all_entries(roots)
    ffmpeg = thumbs.have_ffmpeg()
    newest = max((g["stamp"] for g in entries), default=0)
    out = {"total": 0, "files": 0, "bytes": 0, "upto": newest if upto is None else min(upto, newest),
           "trash": {"entries": len(entries), "files": 0, "bytes": 0}, "authors": [], "entries": []}
    authors = {}
    now = time.monotonic()
    # Only the page shown is measured again (see MEASURE_TTL): all of it at
    # once, each of its folders looked at once (_measure_many).
    matches, shown, seen = [], [], 0
    for g in entries:
        match = _matches(g, author, since, before, platform, accounts, upto)
        matches.append(match)
        shown.append(match and offset <= seen < offset + limit)
        seen += match
    ahead = _measure_ahead(entries, shown, now)
    for g, match, fresh in zip(entries, matches, shown):
        size, files, missing = _measured_now(g, fresh, now, ahead=ahead)
        p = g["public"]
        out["trash"]["files"] += files
        out["trash"]["bytes"] += size
        ak = _author_key(p["author"])
        if ak is not None:
            a = authors.setdefault((p["platform"], ak), {
                "platform": p["platform"], "id": p["author"].get("id"), "handle": p["author"].get("handle"),
                "entries": 0, "bytes": 0})
            a["entries"] += 1
            a["bytes"] += size
        if not match:
            continue
        out["total"] += 1
        out["files"] += files
        out["bytes"] += size
        if offset < out["total"] <= offset + limit:
            out["entries"].append({**p, "files": files, "bytes": size, "missing": missing,
                                   "thumb_url": f"/trash/{g['key']}/thumb" if _thumb_source(g, ffmpeg) else None})
    out["authors"] = sorted(authors.values(), key=lambda a: (-a["bytes"], a["handle"] or ""))
    _forget_measures(entries)
    return out


def _find(roots, key):
    for root in roots:
        g = _load(root)[2].get(key)
        if g is not None:
            return g
    return None


# ---------------------------------------------------------------------------
# Serving thumbnails of trashed files
# ---------------------------------------------------------------------------

def _inside_trash(path, root):
    """Whether ``path`` (symlinks followed) is a file inside ``root``'s trash folder.

    A path written under the trash folder, none of whose components below
    it is a symlink (or "." or ".."), is: its real path is the trash
    folder's, wherever that is, with the same names after. That takes an
    lstat per component below the trash folder (a manifest line's path, as
    written); resolving both paths whole took one per component of each,
    the root's included, on every thumbnail of the Trash page. Any other
    path is resolved whole, as before."""
    base = trash_dir(root)
    if path.startswith(base + os.sep):
        parts = path[len(base) + 1:].split(os.sep)
        if parts != [MANIFEST] and not any(p in ("", ".", "..") for p in parts):
            here = base
            for p in parts:
                here = os.path.join(here, p)
                if os.path.islink(here):
                    break
            else:
                return True
    base = os.path.realpath(base)
    real = os.path.realpath(path)
    return real.startswith(base + os.sep) and real != os.path.join(base, MANIFEST)


def _removable(path, root):
    """Whether purge may unlink ``path``: its folder (symlinks followed) is the
    trash folder or inside it, and it is not the manifest. The last component
    is not followed, since os.remove on a symlink removes only the link; a
    trashed symlink to a file outside can then still be purged on its own."""
    base = _realpath(trash_dir(root))
    parent = _realpath(os.path.dirname(path))
    if parent != base and not parent.startswith(base + os.sep):
        return False
    return not (parent == base and os.path.basename(path) == MANIFEST)


def _thumb_source(g, ffmpeg=None):
    """(media line, poster path or None) to make the entry's thumbnail from."""
    if not g["media"]:
        return None
    m = g["media"][0]
    if _media_kind(m) == "image":
        return m, None
    for line, role in zip(g["lines"], g["roles"]):
        if role == "poster" and (line.get("idx") == m.get("idx") if "idx" in m
                                 else os.path.splitext(line["to"])[0] == os.path.splitext(m["to"])[0]):
            return m, line["to"]
    return (m, None) if (thumbs.have_ffmpeg() if ffmpeg is None else ffmpeg) else None


def thumb(roots, key, data_dir):
    """Path of a thumbnail to send for an entry (or of the trashed image itself
    when none can be made), or None.

    Only files listed in a manifest, and only those that resolve inside that
    root's trash folder, are ever read."""
    g = _find(roots, key)
    src = g and _thumb_source(g)
    if not src:
        return None
    m, poster = src
    if not _inside_trash(m["to"], g["root"]) or (poster and not _inside_trash(poster, g["root"])):
        return None
    row = {"path": m["to"], "kind": _media_kind(m), "poster_path": poster}
    out = thumbs.thumb_for(data_dir, row)
    if out:
        return out
    return m["to"] if row["kind"] == "image" else None


# ---------------------------------------------------------------------------
# Restore and purge
# ---------------------------------------------------------------------------

@_resolving
def restore(post_ids, roots, data_dir=None, keys=None, source=None):
    """Put files back, then re-index them: each post's most recent deletion
    (``post_ids``), or exactly the entries named by ``keys``. What each
    entry got back is a "restored" event of the history, ``source`` its
    ``from``.

    A file goes back where it was, never over another one. When its folder
    is gone (the account's folder renamed since it was deleted) it goes to
    the folder the account's other posts are in, when they are all in one
    folder of the same root (``moved``), else its folder is made again
    (``recreated``): see _home.

    The lines are marked with where each file goes (RESTORING) before any
    file moves, and dropped only once the files are back, indexed again and
    their decisions put back, so a restore cut short (FeedVault killed) is
    finished by the next one, or by the next scan (finish_restores).

    ``decision_unknown``: posts back without a decision whose lines are from
    before deletions kept it (#155): it may have been a Keep.

    A scan holds db.write_lock while it indexes a folder: after 30 seconds
    of waiting for it, nothing is restored (``error``), as for delete."""
    report = {"ok": True, "posts": [], "files": 0, "errors": [], "moved": [], "recreated": [],
              "decision_unknown": []}
    wanted = set(post_ids or ())
    wanted_keys = set(keys or ())
    if not db.write_lock.acquire(timeout=30):
        return {**report, "ok": False, "error": "a scan is running; try again in a moment"}
    restored = []
    try:
        changed = finish_restores(roots, data_dir)
        plans = []                               # (root, lines, {line index: destination}, homes)
        for root in roots:
            lines, _, by_key = _load(root)
            if not lines:
                continue
            latest = {}                          # post -> batch of its latest deletion
            for e in lines:
                if e.get("post") in wanted:
                    latest[e["post"]] = e.get("batch")
            # The lines of the entries asked for, by identity: no key worked out per line.
            named = {id(e) for k in wanted_keys if k in by_key for e in by_key[k]["lines"]}
            homes = {}                           # (post, folder) -> (where its files go, how), see _home
            chosen = {}
            for i, e in enumerate(lines):
                pid = e.get("post")
                if not (pid in latest and e.get("batch") == latest[pid]) and id(e) not in named:
                    continue
                src, orig = e.get("to"), e.get("from")
                try:
                    # Read back, never trusted: out of this root's trash, into this root.
                    if not (isinstance(src, str) and isinstance(orig, str) and "\0" not in src + orig
                            and _removable(src, root)) or os.path.isdir(src) and not os.path.islink(src):
                        raise TrashError("not a file in this root's trash")
                    _root_for(orig, [root])
                    folder = os.path.dirname(orig)
                    if (pid, folder) not in homes:
                        homes[(pid, folder)] = _home(root, e, folder)
                    dest = os.path.join(homes[(pid, folder)][0], os.path.basename(orig))
                    _root_for(dest, [root])
                    _free_for(dest, orig)
                    if not os.path.lexists(src):
                        raise TrashError("no longer in the trash")
                    chosen[i] = dest
                except (TrashError, OSError) as err:
                    report["errors"].append({"path": orig if isinstance(orig, str) else None, "error": str(err)})
            if chosen:
                _write_manifest(root, [{**e, RESTORING: chosen[i]} if i in chosen else e
                                       for i, e in enumerate(lines)])
                plans.append((root, lines, chosen, homes))

        done = []
        for root, lines, chosen, homes in plans:
            moved = set()
            for i, dest in chosen.items():
                e = lines[i]
                try:
                    _free_for(dest, e["from"])
                    if not os.path.lexists(e["to"]):
                        raise TrashError("no longer in the trash")
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    os.rename(e["to"], dest)
                except (TrashError, OSError) as err:
                    report["errors"].append({"path": e["from"], "error": str(err)})
                    continue
                moved.add(i)
                restored.append((e, dest))
                report["files"] += 1
                pid = e.get("post")
                if pid not in report["posts"]:
                    report["posts"].append(pid)
            done.append(moved)
            for (pid, folder), (home, how) in sorted(homes.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
                if how and any(lines[i].get("post") == pid and os.path.dirname(lines[i]["from"]) == folder
                               for i in moved):
                    rel = lambda p: os.path.relpath(p, root)    # noqa: E731
                    if how == "moved":
                        report["moved"].append({"post": pid, "from": rel(folder), "to": rel(home)})
                    else:
                        report["recreated"].append({"post": pid, "folder": rel(folder)})
        more, unknown = _put_back(restored, roots, data_dir)
        changed += more
        report["decision_unknown"] = unknown
        for (root, lines, chosen, homes), moved in zip(plans, done):
            # The lines of the files that did not move lose their mark.
            _write_manifest(root, [e for i, e in enumerate(lines) if i not in moved])
        _log(data_dir, "restored", source,
             [g for (root, lines, _, _), moved in zip(plans, done) for g in _group(root, [lines[i] for i in sorted(moved)])])
    finally:
        db.write_lock.release()
    scanner._changed(dict.fromkeys(changed))
    if restored:
        hashing.kick()                           # files back from the trash may need hashing again
    return report


def _free_for(dest, orig):
    """Refuse ``dest`` when something is there: a restore never replaces a file."""
    if os.path.lexists(dest):
        raise TrashError("a file is already back at the original place" if dest == orig
                         else f"a file of that name is already in {os.path.dirname(dest)}")


def _home(root, line, folder):
    """(where the files of ``line``'s post that were in ``folder`` go back,
    how): ``folder`` itself while it is there (how None). Gone (the account's
    folder renamed or moved since), the one folder the account's posts are
    in now, in this root, that is not in the trash ("moved"); when they are
    in none or in several, ``folder``, made again ("recreated").

    Never a home: a folder in ``_saved`` (sources.in_saved, #163: a source's
    post does not go among saved posts), in the trash, or outside this root;
    each symlinks followed, as _root_for and the scan do."""
    if os.path.isdir(folder):
        return folder, None
    author = line.get("author") if isinstance(line.get("author"), dict) else {}
    platform = line.get("platform")
    aid, handle = author.get("id"), author.get("handle")
    if isinstance(platform, str) and (isinstance(aid, str) and aid or isinstance(handle, str) and handle):
        column, value = ("author_id", aid) if isinstance(aid, str) and aid else ("author_handle", handle)
        homes = set()
        for (meta,) in db.connect().execute(
                f"SELECT meta_path FROM posts WHERE platform = ? AND {column} = ? AND missing = 0",
                (platform, value)):
            homes.add(os.path.dirname(meta))
            if len(homes) > 1:
                break
        if len(homes) == 1:
            home = homes.pop()
            if home != folder and _good_home(home, root):
                return home, "moved"
    return folder, "recreated"


def _good_home(home, root):
    """Whether ``home`` (symlinks followed) is a folder of ``root``, out of
    its trash and out of its ``_saved``: see _home."""
    if not os.path.isdir(home):
        return False
    real = os.path.realpath(home)
    r = os.path.realpath(root)
    if not (real == r or real.startswith(r.rstrip(os.sep) + os.sep)):
        return False
    trash = os.path.realpath(trash_dir(root))
    if real == trash or real.startswith(trash.rstrip(os.sep) + os.sep):
        return False
    return not sources.in_saved(home, [root])


def _put_back(restored, roots, data_dir):
    """After a restore moved files back (``restored``: [(line, where its file
    went)]), under db.write_lock: their thumbnails follow them, the archive
    entries their deletion added are taken out, their folders are indexed
    again and their posts' Keep put back. Returns (the user tables changed,
    the posts back without a decision whose lines did not say)."""
    archived, decided, unknown, dirs = {}, {}, set(), set()
    for e, dest in restored:
        dirs.add(os.path.dirname(dest))
        if data_dir:
            thumbs.move(data_dir, e["to"], dest)
        if isinstance(e.get("archive"), dict):
            for tool, entries in e["archive"].items():
                if isinstance(entries, list):
                    archived.setdefault(tool, set()).update(x for x in entries if isinstance(x, str))
        pid = e.get("post")
        if not isinstance(pid, str):
            continue
        if e.get("decision") == "keep":
            at = e.get("decided_at")
            decided[pid] = ("keep", at if isinstance(at, int) and not isinstance(at, bool) else 0)
        elif "decision" not in e and e.get("partial") is not True and not isinstance(e.get("copy"), str):
            unknown.add(pid)                     # a line from before decisions were kept
    if archived and data_dir:
        archives.take_back({t: sorted(es) for t, es in archived.items()}, data_dir)
    changed = []
    if dirs:
        # Only the posts of the files put back are read: the rest of their
        # folders stays as indexed (a restore into a folder of thousands).
        _, changed = scanner.index_dirs_locked(roots, dirs, files=[dest for _, dest in restored])
    if _decide_again(decided):
        changed.append("decisions")
    conn = db.connect()
    unknown = [pid for pid in sorted(unknown) if pid not in decided
               and conn.execute("SELECT 1 FROM posts WHERE id = ?", (pid,)).fetchone()
               and not conn.execute("SELECT 1 FROM decisions WHERE post_id = ?", (pid,)).fetchone()]
    return changed, unknown


def finish_restores(roots, data_dir=None):
    """Finish the restores cut short (FeedVault killed between moving files
    back and dropping their lines), under db.write_lock: a line marked
    RESTORING whose file is at its destination and no longer in the trash
    is done, as the restore would have (_put_back), and dropped; any other
    loses its mark (its file did not move). Called before a restore, a
    purge, emptying the trash, and by each scan (one at startup). Returns
    the user tables changed, for scanner._changed once the lock is free.
    What it finds back is a "restored" event of the history, from "scan"."""
    rewrites, restored, entries = [], [], []
    for root in roots:
        lines = _read_manifest(root)
        if not any(RESTORING in e for e in lines):
            continue
        back_here = len(restored)
        keep = []
        for e in lines:
            if RESTORING not in e:
                keep.append(e)
                continue
            dest = e[RESTORING]
            line = {k: v for k, v in e.items() if k != RESTORING}
            try:
                back = isinstance(dest, str) and "\0" not in dest and os.path.lexists(dest) \
                    and not os.path.lexists(line["to"]) and _root_for(dest, [root]) is not None
            except (TrashError, OSError):
                back = False
            if back:
                restored.append((line, dest))
            else:
                keep.append(line)
        rewrites.append((root, keep))
        entries += _group(root, [line for line, _ in restored[back_here:]])
    if not rewrites:
        return []
    changed, _ = _put_back(restored, roots, data_dir)
    for root, keep in rewrites:
        _write_manifest(root, keep)
    if restored:
        print(f"[trash] finished a restore cut short: {len(restored)} files were back, their lines dropped")
        _log(data_dir, "restored", "scan", entries)
    return changed


def _decide_again(decided):
    """Put back the decisions of restored posts that are indexed again (a
    post decided on since, a sync's copy of it say, keeps that). Returns
    how many were put back."""
    if not decided:
        return 0
    conn = db.connect()
    with conn:
        return sum(conn.execute("INSERT OR IGNORE INTO decisions(post_id, decision, at) "
                                "SELECT ?, ?, ? WHERE EXISTS (SELECT 1 FROM posts WHERE id = ?)",
                                (pid, d, at, pid)).rowcount for pid, (d, at) in decided.items())


def _prune_dirs(path, root):
    """Remove folders left empty by a purge, up to (not including) the trash folder."""
    top = os.path.realpath(trash_dir(root))
    d = os.path.dirname(path)
    while os.path.realpath(d).startswith(top + os.sep):
        try:
            os.rmdir(d)
        except OSError:
            return
        d = os.path.dirname(d)


def purge(roots, keys, data_dir, match=None):
    """Permanently delete the files of the given entries and drop their lines.
    ``match`` (_matches arguments) picks the entries instead of ``keys``.
    Each entry deleted is a "purged" event of the history; more than
    trash_history.PURGE_EACH of them, one event that counts them."""
    with db.write_lock:
        changed = finish_restores(roots, data_dir)     # their files are back: not in the trash
        if match is not None:
            keys = [g["key"] for g in _all_entries(roots) if _matches(g, **match)]
        # As they were, for the history: their lines and files are gone after.
        was = {k: g for root in roots for k, g in _load(root)[2].items()}
        now = time.monotonic()
        sizes = {k: _measured_now(was[k], False, now)[:2] for k in set(keys) if k in was}
        report = _purge(roots, keys, data_dir)
        _log_purged(data_dir, [was[k] for k in report["keys"] if k in was], sizes, report)
    scanner._changed(changed)
    return report


def _purge(roots, keys, data_dir):
    """purge, under db.write_lock."""
    report = {"ok": True, "entries": 0, "keys": [], "files": 0, "bytes": 0, "dropped": 0, "errors": []}
    wanted = set(keys)
    gone = set()
    for root in roots:
        lines, _, by_key = _load(root)
        # The lines of the entries asked for, by identity: no key worked out per line.
        mine = {id(e): k for k in wanted if k in by_key for e in by_key[k]["lines"]}
        if not mine:
            continue
        keep, failed, done, posts = [], set(), set(), {}
        # A stale line (its file put back by hand, or by a restore cut short
        # before the manifest was rewritten) can name the same trash path as
        # a later deletion: that file is the later entry's, never removed here.
        claimed = {e.get("to") for e in lines if id(e) not in mine}
        for e in lines:
            key = mine.get(id(e))
            if key is None:
                keep.append(e)
                continue
            posts[key] = e.get("post")
            path = e["to"]
            try:
                if path in claimed or not os.path.lexists(path):
                    report["dropped"] += 1
                    done.add(key)
                    continue
                if not _removable(path, root):
                    raise TrashError("outside the trash folder")
                if os.path.isdir(path) and not os.path.islink(path):
                    raise TrashError("not a file")
                size = os.lstat(path).st_size
                os.remove(path)
                report["files"] += 1
                report["bytes"] += size
                done.add(key)
                thumbs.forget(data_dir, path)
                _prune_dirs(path, root)
            except (TrashError, OSError) as err:
                report["errors"].append({"path": path, "error": str(err)})
                failed.add(key)
                keep.append(e)
        gone.update(posts[k] for k in done - failed)
        report["keys"].extend(sorted(done - failed))
        report["entries"] += len(done - failed)
        _write_manifest(root, keep)
    report["forgotten"] = _forget_gone(roots, gone) if gone else []
    return report


# ---------------------------------------------------------------------------
# A post trashed again
# ---------------------------------------------------------------------------

def _whole(g):
    """Whether an entry is a whole post (not one item, not an extra copy)
    with every file it lists still in the trash, inside the trash folder."""
    p = g["public"]
    return not p["partial"] and not p["copy"] and all(
        os.path.lexists(line["to"]) and _inside_trash(line["to"], g["root"]) for line in g["lines"])


def merge_again(roots, post_ids, data_dir):
    """One trash entry for a post trashed again: a sync (sync.retrash)
    brought back a copy of a post that was in the trash, and that copy was
    just trashed too. Its entry (the post's newest) is purged when an older
    entry of the same post, in the same trash folder, is whole (every file
    still there) and has as many media items: the post keeps the entry it
    was deleted with, and the files it had then. Otherwise both stay. Only
    a copy that added no archive entries (instaloader's) is dropped.
    Returns the post ids merged."""
    wanted, merged = set(post_ids), []
    with db.write_lock:
        drop = []
        for root in roots:
            by_post = {}
            for g in _load(root)[1]:
                if g["public"]["post"] in wanted and not g["public"]["copy"]:
                    by_post.setdefault(g["public"]["post"], []).append(g)
            for pid, gs in sorted(by_post.items()):
                if len(gs) < 2:
                    continue
                gs.sort(key=lambda g: (g["at"], g["seq"]))
                new = gs[-1]
                if not _whole(new) or any(isinstance(line.get("archive"), dict) for line in new["lines"]):
                    continue
                # Not sharing a file: one taken out of the trash by hand frees
                # its trash path for the copy's file of the same name.
                files = {line["to"] for line in new["lines"]}
                if any(_whole(g) and g["public"]["items"] == new["public"]["items"]
                       and not files & {line["to"] for line in g["lines"]} for g in gs[:-1]):
                    drop.append(new["key"])
                    merged.append(pid)
        report = _purge(roots, drop, data_dir) if drop else None
    if report and report["errors"]:
        left = {g["public"]["post"] for g in _all_entries(roots) if g["key"] in set(drop) - set(report["keys"])}
        merged = [pid for pid in merged if pid not in left]
    return merged


# ---------------------------------------------------------------------------
# The history (trash_history): what was deleted, restored, deleted for good
# ---------------------------------------------------------------------------

def _entries_of(roots, lines):
    """The entries of lines _move just wrote (their trash path under their
    root as resolved), keyed as _load keys them: by the root as set."""
    tops = {}
    for root in roots:
        tops.setdefault(os.path.realpath(root), root)
    by_root = {}
    for line in lines:
        i = line["to"].find(_MARK)
        root = tops.get(line["to"][:i]) if i > 0 else None
        if root is not None:
            by_root.setdefault(root, []).append(line)
    return [g for root, ls in by_root.items() for g in _group(root, ls)]


# What an event keeps of its entry: never a path.
_EVENT = ("key", "post", "platform", "post_id", "batch", "author", "kind", "posted_at", "items", "of",
          "partial", "copy")


def _log(data_dir, action, source, entries, sizes=None):
    """One event per entry (_group's) in the history: its files and bytes
    from ``sizes`` ({key: (bytes, files)}), else as its lines recorded."""
    events = []
    for g in entries:
        if sizes and g["key"] in sizes:
            size, files = sizes[g["key"]]
        else:
            size = sum(line["size"] for line in g["lines"] if isinstance(line.get("size"), int))
            files = len(g["lines"])
        events.append({"action": action, "from": source, **{k: g["public"][k] for k in _EVENT},
                       "files": files, "bytes": size})
    trash_history.add(data_dir, events)


def _log_purged(data_dir, entries, sizes, report):
    """A purge's events: one per entry, or, past PURGE_EACH, one that
    counts them (their keys kept, for history's states)."""
    if len(entries) > trash_history.PURGE_EACH:
        trash_history.add(data_dir, [{"action": "purged", "from": None, "entries": len(entries),
                                      "files": report["files"], "bytes": report["bytes"],
                                      "keys": [g["key"] for g in entries]}])
    elif entries:
        _log(data_dir, "purged", None, entries, sizes)


# What a History row shows of its event (not the keys a purge kept).
_SHOWN = ("at", "at_ms", "action", "from", "post", "platform", "post_id", "author", "kind", "posted_at",
          "items", "of", "partial", "copy", "files", "bytes", "entries")


def history(roots, data_dir, offset=0, limit=60, post=None, upto=None):
    """The Trash page's History: trash_history's events newest first
    (``post``: one post's; ``upto``: none logged after a first page's
    ``upto``), each with where its post or items are now (``state``):

        in_trash    its entry is still in the trash; for a whole post, the
                    post's newest deletion is (deleted again since).
                    ``restore_key``: the entry a restore takes back
        restored    back: a restore of its entry was logged, or the post
                    (a whole one) is in the index again
        gone        deleted for good (a purge, Empty trash), or nowhere

    A purge or an Empty trash is gone. ``open``: the post is in the index
    now. ``thumb_url``: the trash entry's thumbnail while in the trash, the
    post's cover once back (none for a video without a poster when ffmpeg
    is missing). Only the log, the manifests and the index are read: no
    path is ever sent, no file looked at."""
    log, restored = trash_history.events(data_dir)
    rows = [e for e in reversed(log) if (post is None or e["post"] == post) and (upto is None or e["at_ms"] <= upto)]
    newest_ms = log[-1]["at_ms"] if log else 0
    out = {"total": len(rows), "upto": newest_ms if upto is None else min(upto, newest_ms), "events": []}
    page = rows[offset:offset + limit]
    if not page:
        return out
    trashed, newest = {}, {}                    # key -> entry; post -> its newest whole entry
    for root in roots:
        for g in _load(root)[1]:
            trashed[g["key"]] = g
            p = g["public"]
            if p["post"] and not p["partial"] and not p["copy"]:
                n = newest.get(p["post"])
                if n is None or (g["stamp"], g["seq"]) > (n["stamp"], n["seq"]):
                    newest[p["post"]] = g
    gone, emptied = set(), 0                    # keys deleted for good; the last Empty trash
    for e in log:
        if e["action"] == "purged":
            gone.update(e["keys"] or ([e["key"]] if e["key"] else []))
        elif e["action"] == "emptied":
            emptied = e["at_ms"]
    here = db.covers(db.connect(), [e["post"] for e in page if e["post"]])
    ffmpeg = thumbs.have_ffmpeg()
    for e in page:
        state, back = _state(e, trashed, newest, restored, gone, emptied, here)
        row = {**{k: e[k] for k in _SHOWN}, "state": state, "restore_key": back, "open": e["post"] in here,
               "thumb_url": None}
        if back is not None:
            row["thumb_url"] = f"/trash/{back}/thumb" if _thumb_source(trashed[back], ffmpeg) else None
        elif state == "restored" and here.get(e["post"]):
            cover = here[e["post"]]
            row["thumb_url"] = cover["url"] if cover["kind"] == "image" or cover["poster"] else None
        out["events"].append(row)
    return out


def _state(e, trashed, newest, restored, gone, emptied, here):
    """(state, the key of the entry a restore takes back) of an event: see
    history. ``here``: the posts in the index."""
    if e["action"] not in ("deleted", "restored"):
        return "gone", None
    key = e["key"]
    if key in trashed:
        return "in_trash", key
    if key in gone or e["at_ms"] < emptied and key not in restored:
        return "gone", None
    if not e["partial"] and not e["copy"]:     # a whole post: where the post is now
        if e["post"] in newest:
            return "in_trash", newest[e["post"]]["key"]
        return ("restored" if e["post"] in here else "gone"), None
    return ("restored" if key in restored else "gone"), None
