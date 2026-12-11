"""Save one Instagram post: the userscript's Save button, as a job.

The request names a shortcode and nothing else (checked against SHORTCODE_RE);
the argument list is built here, the shortcode last, after ``--``, as
instaloader's one-post target ``-<shortcode>``.

Whose post it is is only known once instaloader has fetched it, so it
downloads into a folder of its own in the data directory (``saving/<shortcode>``,
files named ``{shortcode}``). When it exits, the post's JSON names its owner,
and the files move to the owner's folder (owner_folder), named the way that
folder's files are (sync.detect_pattern), never over a file already there.
The folder's metadata mode (sync.folder_metadata) says what goes with them:
slim, its JSON is slimmed there (slim.py); none, only the media move, named
as sync.DATED (the parser reads the post from its names), the JSON and
caption left in staging. That folder is then indexed.

A post whose owner had no folder goes to ``<first root>/_saved``; once the
owner gets an instaloader source, its next sync first moves it into the
source's folder (gather). Wherever it went, the post is noted in
``saved_posts`` (remember), so it never seeds a sync's stamp.

Same lock group and pause as instaloader syncs: one instaloader at a time.

Several posts picked on a page are one job (BATCH, kind
``instaloader-posts``): one instaloader run with every shortcode as a
target, each post in a folder of its own under one saving folder
(``saving/batch.<hash>/<shortcode>``), then placed, indexed and noted as a
single save is. A post that fails does not stop the others.
"""
import hashlib
import json
import lzma
import os
import re
import shutil
import threading
import time
from datetime import datetime, timezone

import config
import db
import health
import jobs
import people
import scanner
import slim
import sources
import sync
import userdata
from parsers import instaloader as parser

KIND = "instaloader-post"
SHORTCODE_RE = re.compile(r"[A-Za-z0-9_-]{5,40}", re.ASCII)
SAVED = sources.SAVED                          # under the first media root: posts of owners with no folder
QUEUE_MAX_DEFAULT = 20                         # Save jobs queued or running at once (config save_queue_max)
QUEUE_MAX_LIMIT = 500
BATCH = "instaloader-posts"                    # several posts, one run
BATCH_MAX = 50                                 # posts one request (and one batch job) saves at most
KINDS = {KIND, BATCH}                          # every Save kind (save_tools adds gallery-dl's and yt-dlp's)


def valid_shortcode(value):
    return isinstance(value, str) and SHORTCODE_RE.fullmatch(value) is not None


def _shortcode(params):
    code = params["shortcode"]
    if not valid_shortcode(code):
        raise jobs.BadRequest("shortcode must be 5 to 40 letters, digits, _ or -")
    return code


def staging(code, cfg=None):
    return os.path.join((cfg or config.load())["data_directory"], "instaloader", "saving", code)


def _build(params):
    code = _shortcode(params)
    cfg = config.load()
    if not cfg["media_roots"]:
        raise jobs.BadRequest("add a media root in Settings first")
    stage = staging(code, cfg)
    return {"tool": "instaloader", "args": [
        "--dirname-pattern", sync._escape(stage),
        "--filename-pattern", "{shortcode}",
        *sync.session_flags(sync.settings(cfg)["session"]),
        "--", "-" + code,
    ]}


def _clear(stage):
    """Remove the saving folder: FeedVault's own, in the data directory."""
    shutil.rmtree(stage, ignore_errors=True)


def _start(params, note, argv=None):
    """Right before instaloader starts: an empty saving folder (a cancelled
    run may have left files)."""
    stage = staging(_shortcode(params))
    _clear(stage)
    config.make_private_dir(stage)


# ---------------------------------------------------------------------------
# Where the files go
# ---------------------------------------------------------------------------

def owner_folder(conn, roots, author_id, handle):
    """The folder a post of this owner goes to: the folder of the owner's
    instaloader source, else the folder holding most of the owner's posts
    (sources.account_folder), else ``<first root>/instagram/<handle>`` (a new
    source's) or ``<first root>/<handle>`` (older libraries), the first that
    exists, else ``<first root>/_saved``. Always inside a media root."""
    handle = handle.lower() if isinstance(handle, str) and sources._HANDLE_RE.fullmatch(handle) else None
    keys = [people.canonical(conn, "instagram", a) for a in (author_id, handle) if a]
    for key in keys:
        row = conn.execute("SELECT folder FROM sources WHERE tool = 'instaloader' AND platform = ? AND author_id = ? "
                           "ORDER BY id LIMIT 1", key).fetchone()
        if row and sources.inside_root(row[0], roots):
            return row[0]
    if handle:
        row = conn.execute("SELECT folder FROM sources WHERE tool = 'instaloader' AND target = ?", (handle,)).fetchone()
        if row and sources.inside_root(row[0], roots):
            return row[0]
    accounts = db.accounts(conn)
    for key in keys:
        if key in accounts:
            found = sources.account_folder(conn, *key, roots)
            if found:
                return found
    if handle and handle.strip("."):
        new = sources.default_folder("instaloader", "instagram", handle, roots)
        for folder in (new, os.path.join(roots[0], handle)):
            # Never the platform's folder, for a profile named as it is.
            if os.path.isdir(folder) and folder != os.path.dirname(new):
                return folder
    return os.path.join(roots[0], SAVED)


class _Stamp(datetime):
    """Formats like instaloader's dates: 2024-06-01_12-00-00 without a spec."""

    def __format__(self, spec):
        return super().__format__(spec or "%Y-%m-%d_%H-%M-%S")


def base_name(pattern, handle, code, posted):
    """A post's file name without suffix, as a sync with ``pattern`` names it
    (the owner's handle as its target)."""
    date = _Stamp.fromtimestamp(posted or 0, timezone.utc).replace(tzinfo=None)
    if pattern != sync.STAMPED and not handle:
        pattern = sync.STAMPED                 # the other layouts need a handle
    name = pattern.format(target=handle, profile=handle, shortcode=code, date_utc=date)
    return name.replace("/", "∕")         # as instaloader sanitizes


def _place(code, stage, roots, note):
    """Move the saved files to the owner's folder. Returns (folder, account
    key or None), or (None, None) when instaloader saved no post."""
    # Compressed, as instaloader writes it; plain from one that was told not to.
    meta = next((p for p in (os.path.join(stage, code + s) for s in (".json.xz", ".json")) if os.path.exists(p)),
                os.path.join(stage, code + ".json.xz"))
    try:
        data = parser._load(meta)
        post = parser._post_from(data["node"], "Post", None, meta, [])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, lzma.LZMAError, EOFError):
        return None, None
    if post is None:
        return None, None
    conn = db.connect()
    folder = owner_folder(conn, roots, post.author_id, post.author_handle)
    os.makedirs(folder, exist_ok=True)
    pattern, _ = sync.detect_pattern(folder)
    handle = post.author_handle if isinstance(post.author_handle, str) \
        and sources._HANDLE_RE.fullmatch(post.author_handle) else None
    mode = sync.folder_metadata(conn, "instaloader", folder)
    if mode == "none" and (handle is None or sources.in_saved(folder, roots)):
        # Read from its names alone, a post is the folder's account's: in
        # _saved it would be nobody's, and gather moves only what has metadata.
        note("metadata kept: the post's owner has no folder yet" if handle else
             "metadata kept: no handle to name its files after")
        mode = "full"
    bare = mode == "none"
    base = base_name(sync.DATED if bare else pattern, handle, code, post.posted_at)
    moved = kept = 0
    metas = []
    for name in sorted(os.listdir(stage)):
        if not name.startswith(code):
            continue
        if bare and (parser._meta_base(name) is not None or name[len(code):] in parser._SIDE_SUFFIXES):
            continue                           # left in staging, removed with it
        src, dst = os.path.join(stage, name), os.path.join(folder, base + name[len(code):])
        if os.path.lexists(dst):
            kept += 1                          # never over a file already there
            continue
        shutil.move(src, dst)
        moved += 1
        if parser._meta_base(name) is not None:
            metas.append(dst)
    slim.files(metas, roots, note, on=mode == "slim")
    note(f"{moved} file{'' if moved == 1 else 's'} moved to {folder}"
         + (f"; {kept} already there, kept as they were" if kept else ""))
    key = people.canonical(conn, "instagram", post.author_id) if post.author_id else None
    return folder, key


def remember(conn, pid):
    """Note a post Save added (table saved_posts, user data): saved one by
    one, not synced, it must never seed a sync's stamp, whichever folder it
    went to (sync.trusted_newest)."""
    with conn:
        conn.execute("INSERT OR IGNORE INTO saved_posts(post_id, saved_at) VALUES (?, ?)", (pid, int(time.time())))
    userdata.changed("saved_posts")


def saved_posts(conn):
    """Ids of the posts Save added that may still seed a stamp."""
    return {r[0] for r in conn.execute("SELECT post_id FROM saved_posts")}


def forget_synced(conn, platform, author_id, stamp):
    """Drop the saved_posts entries of an account's posts not newer than
    ``stamp`` (its instaloader stamp, a time): a sync has walked past them,
    so they can no longer seed one. Returns how many."""
    clause, args = db.post_filter(platform=platform, author=author_id)
    with conn:
        n = conn.execute(f"DELETE FROM saved_posts WHERE post_id IN (SELECT p.id {db._FROM} {clause} "
                         f"AND p.posted_at <= ?)", [*args, stamp]).rowcount
    if n:
        userdata.changed("saved_posts")
    return n


# ---------------------------------------------------------------------------
# Out of _saved, once the owner has a source
# ---------------------------------------------------------------------------

def _files(conn, post, base):
    """Every file of an indexed post that exists: its metadata, side files
    (those indexed, and instaloader's caption, location and comments beside
    the metadata: ``base`` + suffix) and media."""
    out = [post["meta_path"], *json.loads(post["side_files"] or "[]"),
           *(os.path.join(os.path.dirname(post["meta_path"]), base + s) for s in parser._SIDE_SUFFIXES)]
    for path, poster in conn.execute("SELECT path, poster_path FROM media WHERE post_id = ?", (post["id"],)):
        out += [p for p in (path, poster) if p]
    return [p for p in dict.fromkeys(out) if os.path.lexists(p)]


def _old_base(meta_path):
    name = os.path.basename(meta_path)
    for suffix in (".json.xz", ".json"):
        if name.endswith(suffix):
            return name[:-len(suffix)]
    return None


def gather(conn, src, roots, note):
    """Move the posts of an instaloader source's account out of
    ``<root>/_saved`` into the source's folder, renamed as that folder's
    files are (base_name, with the source's target, as its sync names them)
    so the sync finds them and does not download them again. A post moves
    whole or not at all: never over a file already there (it stays in
    _saved), and back where it was when a move fails. Both folders are then
    indexed: the posts keep their ids, so their first_seen and user data
    (tags, decisions, collections) stay with them. Returns the ids moved.

    The account: the source's, else the one indexed account whose handle
    (any it had) is the target."""
    if src["tool"] != "instaloader":
        return []
    folder = sources.inside_root(src["folder"], roots)
    if src["author_id"] is not None:
        key = people.canonical(conn, src["platform"], src["author_id"])
    else:
        key = sources._handle_account(conn, src["platform"], src["target"])
    saved = {os.path.normpath(os.path.join(r, SAVED)) for r in roots}
    if folder is None or key is None or sources.in_saved(folder, roots):
        return []
    clause, args = db.post_filter(platform=key[0], author=key[1])
    rows = [r for r in conn.execute(f"SELECT p.id, p.post_id, p.posted_at, p.meta_path, p.side_files, p.missing "
                                    f"{db._FROM} {clause}", args)
            if os.path.dirname(r["meta_path"]) in saved and not r["missing"]]
    if not rows:
        return []
    os.makedirs(folder, exist_ok=True)
    pattern, _ = sync.detect_pattern(folder)
    moved, kept, touched = [], 0, set()
    for r in rows:
        here, old = os.path.dirname(r["meta_path"]), _old_base(r["meta_path"])
        files = _files(conn, r, old) if old else []
        if old is None or any(os.path.dirname(f) != here or not os.path.basename(f).startswith(old) for f in files):
            note(f"{r['id']} left in {here}: its files are not named after its metadata file")
            continue
        new = base_name(pattern, src["target"], r["post_id"], r["posted_at"])
        plan = [(f, os.path.join(folder, new + os.path.basename(f)[len(old):])) for f in files]
        if any(os.path.lexists(dst) for _, dst in plan):
            kept += 1                          # never over a file already there
            continue
        done = []
        try:
            for f, dst in plan:
                if os.path.lexists(dst):
                    raise FileExistsError(dst)
                shutil.move(f, dst)
                done.append((f, dst))
        except OSError as e:
            for f, dst in reversed(done):      # the post whole, or where it was
                try:
                    shutil.move(dst, f)
                except OSError as back:
                    note(f"could not move {dst} back to {f}: {back.strerror or back}")
            note(f"{r['id']} left in {here}: {e.strerror or e}")
            continue
        moved.append(r["id"])
        touched.add(here)
    if moved:
        scanner.index_dirs(roots, [*touched, folder])
        note(f"{len(moved)} saved post{'' if len(moved) == 1 else 's'} moved from {SAVED} into {folder}")
    if kept:
        note(f"{kept} saved post{'' if kept == 1 else 's'} left in {SAVED}: "
             f"{'its' if kept == 1 else 'their'} files are already in {folder}")
    return moved


# ---------------------------------------------------------------------------
# How it went
# ---------------------------------------------------------------------------

FAILURES = [(error, re.compile(words, re.I)) for error, words in [
    *[(e, w.pattern) for e, w in sync.FAILURES if e != "not_found"],
    ("not_found", r"fetching post metadata failed|post .* does not exist|\b404\b|\bnot found\b"),
]]
MESSAGES = {
    "rate_limited": "Instagram is limiting requests: wait a while before saving again",
    "not_found": "Post not found: removed, or only visible to a logged-in session",
    "private": "Private post: the session in use does not follow its account",
    "login_required": "Instagram wants a logged-in session for this post; see Settings → Tools",
    "generic": "instaloader failed",
}
# A private post when the save used no login (mode "none", #124).
NO_SESSION = "Private post and no login in use: set one that follows its account in Settings → Tools"


def _why(lines):
    """(error, its line scrubbed, the message for people): what the output
    of a failed run says went wrong."""
    error, line = sync.classify(lines, FAILURES)
    line = health.scrub(line)
    message = MESSAGES[error]
    if error == "private" and sync.settings()["session"]["mode"] == "none":
        message = NO_SESSION                   # the setting _build read: a save has no session of its own
    lacks = sync._setup("instaloader", lines) if error == "generic" else None
    if lacks:                                  # its install's doing (browser_cookie3), not the post's
        error, line, message = "setup", health.scrub(lacks[0]), lacks[1]
    if error == "generic" and line:
        message = f"{message}: {line[:200]}"
    return error, line, message


def _outcome(params, code, lines, index, note=None):
    shortcode = _shortcode(params)
    stage = staging(shortcode)
    cfg = config.load()
    roots = cfg["media_roots"]
    result = {"post": None, "folder": None, "added": 0, "updated": 0, "error": None, "line": None,
              "account": None, "person": None}
    notes = []
    pid = f"instagram:{shortcode}"
    had = bool(db.saved_ids(db.connect(), [pid]))      # before its files move in: a scan may index them
    try:
        folder, key = _place(shortcode, stage, roots, notes.append) if roots else (None, None)
    except OSError as e:                       # a folder that cannot be made or written
        folder, key = None, None
        result["error"], result["line"] = "generic", None
        notes.append(f"could not move the files: {e.strerror or e}")
    for text in notes:
        print(f"[save] {shortcode}: {text}")
    _clear(stage)
    if folder:
        report = scanner.index_dirs(roots, [folder], new=True)
        result.update(folder=folder, added=report["added"], updated=report["updated"])
        conn = db.connect()
        if db.saved_ids(conn, [pid]):
            result["post"] = pid
            if not had:                        # not one a sync got in the meantime
                remember(conn, pid)
        if key:
            result["account"] = {"platform": key[0], "id": key[1]}
            a = db.accounts(conn).get(key)
            result["person"] = a["person"]["id"] if a and a["person"] else None
    if result["error"]:
        return "failed", result, f"Downloaded, but {notes[-1]}"
    if code == 0 and result["post"]:
        return "done", result, f"Saved in {os.path.basename(folder)}"
    if code == 0:
        result["error"] = "generic"
        return "failed", result, "instaloader saved no post"
    result["error"], result["line"], message = _why(lines)
    return "failed", result, message


def _ended(job):
    """What a run left in its saving folder (cancelled, interrupted, or failed
    before its outcome). Still listed as active here, so no new Save of the
    shortcode can have started; one cancelled while queued never made one."""
    if job["started_at"] is not None and valid_shortcode(job["params"].get("shortcode")):
        _clear(staging(job["params"]["shortcode"]))


jobs.register(KIND, label="Save a post", params={"shortcode": {"type": "text", "max": 40}},
              build=_build, group=sync.GROUP, start=_start, outcome=_outcome, ended=_ended,
              pause=lambda params: sync.settings()["pause"],
              describe=lambda params, argv: f"Save post {params.get('shortcode')}")


# ---------------------------------------------------------------------------
# Several posts, one run
# ---------------------------------------------------------------------------

def codes_of(params):
    """A batch job's shortcodes: its ``shortcodes`` param, comma separated,
    each checked, none twice."""
    text = params.get("shortcodes")
    codes = text.split(",") if isinstance(text, str) else []
    if not 1 <= len(codes) <= BATCH_MAX or len(set(codes)) != len(codes) or not all(map(valid_shortcode, codes)):
        raise jobs.BadRequest(f"shortcodes must be 1 to {BATCH_MAX} different shortcodes, comma separated")
    return codes


def batch_staging(codes, cfg=None):
    """A batch's saving folder, named after its shortcodes (a ``.`` in its
    name: never a single save's folder, which is a shortcode)."""
    name = "batch." + hashlib.sha256(",".join(codes).encode()).hexdigest()[:16]
    return os.path.join((cfg or config.load())["data_directory"], "instaloader", "saving", name)


def _build_batch(params):
    codes = codes_of(params)
    cfg = config.load()
    if not cfg["media_roots"]:
        raise jobs.BadRequest("add a media root in Settings first")
    # Each post in its own folder: instaloader formats the pattern per post.
    return {"tool": "instaloader", "args": [
        "--dirname-pattern", os.path.join(sync._escape(batch_staging(codes, cfg)), "{shortcode}"),
        "--filename-pattern", "{shortcode}",
        *sync.session_flags(sync.settings(cfg)["session"]),
        "--", *("-" + c for c in codes),
    ]}


def _start_batch(params, note, argv=None):
    stage = batch_staging(codes_of(params))
    _clear(stage)
    config.make_private_dir(stage)


def _about(code, lines):
    """The output lines (as a job keeps them: number and text) that name a
    post's target (``-<shortcode>``)."""
    target = re.compile(r"(?<![\w-])-" + re.escape(code) + r"(?![\w-])", re.ASCII)
    return [line for line in lines if target.search(line[1])]


def _outcome_batch(params, code, lines, index, note=None):
    codes = codes_of(params)
    cfg = config.load()
    stage, roots = batch_staging(codes, cfg), cfg["media_roots"]
    result = {"posts": [], "failed": {}, "folders": [], "added": 0, "updated": 0, "error": None, "line": None}
    pids = {c: f"instagram:{c}" for c in codes}
    had = set(db.saved_ids(db.connect(), list(pids.values())))     # before their files move in

    def say(c, text):
        print(f"[save] {c}: {text}")
        if note:
            note(f"{c}: {text}")
    placed, broken = {}, {}
    for c in codes:
        sub = os.path.join(stage, c)
        if not roots or not os.path.isdir(sub):
            continue
        try:
            folder, _ = _place(c, sub, roots, lambda text, c=c: say(c, text))
        except OSError as e:                   # a folder that cannot be made or written
            broken[c] = f"Downloaded, but could not move the files: {e.strerror or e}"
            say(c, broken[c])
            continue
        if folder:
            placed[c] = folder
    _clear(stage)
    conn = db.connect()
    if placed:
        folders = list(dict.fromkeys(placed.values()))
        report = scanner.index_dirs(roots, folders, new=True)
        result.update(folders=folders, added=report["added"], updated=report["updated"])
        now = set(db.saved_ids(conn, [pids[c] for c in placed]))
        for c in placed:
            if pids[c] in now:
                result["posts"].append(pids[c])
                if pids[c] not in had:         # not one a sync got in the meantime
                    remember(conn, pids[c])
    whole = _why(lines) if code != 0 else ("generic", None, "instaloader saved no post")
    for c in codes:
        if pids[c] in result["posts"]:
            continue
        if c in broken:
            error, message = "generic", broken[c]
        else:
            mine = _about(c, lines) if code != 0 else []
            error, _, message = _why(mine) if mine else whole
        result["failed"][pids[c]] = {"error": error, "message": message}
    n, saved = len(codes), len(result["posts"])
    if saved == n:
        return "done", result, f"Saved {n} post{'' if n == 1 else 's'}"
    if saved:
        return "done", result, f"Saved {saved} of {n} posts; {n - saved} not saved"
    result["error"], result["line"], message = whole
    first = next(iter(result["failed"].values()))
    if all(f == first for f in result["failed"].values()):   # one reason for all: say that one
        result["error"], message = first["error"], first["message"]
    return "failed", result, message


def _ended_batch(job):
    """As _ended, for a batch's saving folder."""
    try:
        codes = codes_of(job["params"])
    except jobs.BadRequest:
        return
    if job["started_at"] is not None:
        _clear(batch_staging(codes))


def _count(params):
    text = params.get("shortcodes")
    return len(text.split(",")) if isinstance(text, str) else 0


jobs.register(BATCH, label="Save posts", params={"shortcodes": {"type": "text", "max": BATCH_MAX * 41}},
              build=_build_batch, group=sync.GROUP, start=_start_batch, outcome=_outcome_batch, ended=_ended_batch,
              pause=lambda params: sync.settings()["pause"],
              describe=lambda params, argv: f"Save {_count(params)} post{'' if _count(params) == 1 else 's'}")


# ---------------------------------------------------------------------------
# Starting one
# ---------------------------------------------------------------------------

def have(conn, shortcode):
    """{id, path} of the post when FeedVault has it, else None."""
    return have_id(conn, f"instagram:{shortcode}")


def have_id(conn, pid):
    """have() for a FeedVault post id (``<platform>:<id>``)."""
    if not db.saved_ids(conn, [pid]):
        return None
    platform, _, code = pid.partition(":")
    return {"id": pid, "path": f"/p/{platform}/{code}"}


class Full(Exception):
    """Too many Save jobs are queued or running already."""


def queue_max(cfg=None):
    v = (cfg or config.load()).get("save_queue_max")
    ok = isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= QUEUE_MAX_LIMIT
    return v if ok else QUEUE_MAX_DEFAULT


_submitting = threading.Lock()                 # "already queued?", the count and queueing, as one step


def submit(shortcode):
    """Queue a save: (the job's public dict, whether it was already queued
    or running). A shortcode with a Save job active gets that job back; one
    more than queue_max() active Save jobs raises Full."""
    return queue(KIND, {"shortcode": shortcode}, ("shortcode",), lambda active: _holding(active, shortcode))


def _holding(active, shortcode):
    """The active Save job that saves an Instagram post: its own, or the
    batch it is in."""
    for j in active:
        if j["kind"] == KIND and j["params"].get("shortcode") == shortcode:
            return j
        if j["kind"] == BATCH and shortcode in str(j["params"].get("shortcodes", "")).split(","):
            return j
    return None


def _full(limit):
    return Full(f"{limit} post{'' if limit == 1 else 's'} {'is' if limit == 1 else 'are'} already "
                "waiting to be saved; try again once some are done")


def queue(kind, params, same, held=None):
    """submit() for any Save kind (KINDS): the job of that kind whose params
    ``same`` (their names) match is returned instead of a new one, or the
    one ``held`` finds among the active Save jobs; the limit counts Save
    jobs of every kind (a batch is one)."""
    with _submitting:
        active = [j for j in jobs.active() if j["kind"] in KINDS]
        match = next((j for j in active if j["kind"] == kind
                      and all(j["params"].get(k) == params.get(k) for k in same)), None)
        if match is None and held is not None:
            match = held(active)
        if match is not None:
            return match, True
        limit = queue_max()
        if len(active) >= limit:
            raise _full(limit)
        return jobs.submit(kind, params), False


def submit_batch(shortcodes):
    """Queue several Instagram posts as one job: {shortcode: (the job's
    public dict, whether it was already queued or running)}. A shortcode a
    Save job already holds gets that job; the others share one new job (a
    lone one, a single save's), or each the Full that refused it."""
    out = {}
    with _submitting:
        active = [j for j in jobs.active() if j["kind"] in KINDS]
        fresh = []
        for code in dict.fromkeys(shortcodes):
            job = _holding(active, code)
            if job is not None:
                out[code] = (job, True)
            else:
                fresh.append(code)
        if not fresh:
            return out
        limit = queue_max()
        if len(active) >= limit:
            return {**out, **dict.fromkeys(fresh, _full(limit))}
        job = jobs.submit(KIND, {"shortcode": fresh[0]}) if len(fresh) == 1 \
            else jobs.submit(BATCH, {"shortcodes": ",".join(fresh)})
        return {**out, **dict.fromkeys(fresh, (job, False))}
