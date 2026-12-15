"""Save one post captured directly from the browser (userscript).

When the user clicks Save on a post the browser has already loaded, the
userscript can send the post's metadata and media bytes straight here instead
of invoking instaloader or gallery-dl. No outbound network requests are made
by the backend; every uploaded file is checked by magic bytes and placed into
the exact same folder, naming, metadata, archive, and indexing pipeline as
save.py / save_tools.py.

Unsupported platforms or failed browser captures fall back to POST /api/save
(instaloader / gallery-dl / yt-dlp) on the client.
"""
import json
import lzma
import os
import re
import time

import config
import db
import people
import save
import save_tools
import scanner
import sources

MAX_FILES = 20
MAX_FILE_BYTES = 250 * 1024 * 1024             # 250 MB per uploaded file
MAX_CAPTION = 10_000
MAX_TAGS = 100
CHUNK_SIZE = 64 * 1024

_AUTHOR_ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,80}", re.ASCII)
_HANDLE_RE = re.compile(r"[A-Za-z0-9._-]{1,253}", re.ASCII)


class BadCapture(ValueError):
    """Invalid capture metadata or media upload (400)."""


def sniff_media(head):
    """Return (extension, kind) from the leading bytes of a media file, or None.
    Client-supplied filenames and Content-Types are never trusted."""
    if not isinstance(head, (bytes, bytearray)) or len(head) < 12:
        return None
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg", "image"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp", "image"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif", "image"
    if head[4:8] == b"ftyp":
        return "mp4", "video"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm", "video"
    return None


def _opt_int(value, *, minimum=0):
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    n = int(value)
    return n if n >= minimum else None


def _opt_str(value, *, max_len=MAX_CAPTION):
    if not isinstance(value, str):
        return ""
    return value[:max_len]


def _opt_tags(value):
    if not isinstance(value, list):
        return []
    out = []
    for item in value[:MAX_TAGS]:
        if isinstance(item, str):
            t = item.strip().lstrip("#")[:100]
            if t:
                out.append(t)
    return out


def _clean_author(platform, value):
    if not isinstance(value, str):
        return None
    handle = value.strip().lstrip("@")
    if not handle:
        return None
    if platform == "instagram":
        return handle.lower() if sources._HANDLE_RE.fullmatch(handle) else None
    return handle if _HANDLE_RE.fullmatch(handle) else None


def _clean_author_id(value):
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        value = str(value)
    if not isinstance(value, str):
        return None
    v = value.strip()
    return v if _AUTHOR_ID_RE.fullmatch(v) else None


def parse_meta(raw):
    """Validate and normalize the JSON metadata sent alongside captured files."""
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError as e:
            raise BadCapture("meta must be valid JSON") from e
    elif isinstance(raw, dict):
        data = raw
    else:
        raise BadCapture("meta is required")
    if not isinstance(data, dict):
        raise BadCapture("meta must be a JSON object")

    platform = data.get("platform")
    if platform not in PLATFORMS:
        raise BadCapture(f"unsupported capture platform (supported: {', '.join(sorted(PLATFORMS))})")
    spec = PLATFORMS[platform]

    raw_id = data.get("id")
    if not isinstance(raw_id, str) or not spec["id_valid"](raw_id):
        raise BadCapture(f"invalid {platform} post id")
    post_id = spec["normalize_id"](raw_id)

    posted_at = _opt_int(data.get("posted_at"), minimum=1)
    if posted_at is None:
        posted_at = int(time.time())

    return {
        "platform": platform,
        "id": post_id,
        "author": _clean_author(platform, data.get("author")),
        "author_id": _clean_author_id(data.get("author_id")),
        "posted_at": posted_at,
        "caption": _opt_str(data.get("caption")),
        "tags": _opt_tags(data.get("tags")),
        "likes": _opt_int(data.get("likes")),
        "views": _opt_int(data.get("views")),
    }


def _write_upload(stream, dst):
    """Stream an uploaded file to ``dst``, checking magic bytes and size limit.
    Returns (ext, kind, size)."""
    head = stream.read(CHUNK_SIZE)
    if not head:
        raise BadCapture("empty media file")
    sniffed = sniff_media(head)
    if sniffed is None:
        raise BadCapture("unsupported media file (expected image or video)")
    ext, kind = sniffed
    final_path = f"{dst}.{ext}"
    total = 0
    try:
        with open(final_path, "wb") as f:
            chunk = head
            while chunk:
                total += len(chunk)
                if total > MAX_FILE_BYTES:
                    raise BadCapture("media file exceeds size limit")
                f.write(chunk)
                chunk = stream.read(CHUNK_SIZE)
    except Exception:
        try:
            os.remove(final_path)
        except OSError:
            pass
        raise
    return ext, kind, total


def _stage_and_place_instagram(meta, uploads, posters, cfg, roots):
    code = meta["id"]
    stage = save.staging(f"cap-{code}", cfg)
    save._clear(stage)
    config.make_private_dir(stage)
    notes = []
    pid = f"instagram:{code}"
    had = bool(db.saved_ids(db.connect(), [pid]))
    try:
        saved_items = []
        multi = len(uploads) > 1
        for idx, upload in enumerate(uploads, 1):
            stem = os.path.join(stage, f"{code}_{idx}" if multi else code)
            ext, kind, _ = _write_upload(upload.stream, stem)
            saved_items.append((idx, ext, kind))
            poster = posters.get(idx)
            if kind == "video" and poster is not None:
                p_ext, p_kind, _ = _write_upload(poster.stream, stem)
                if p_kind != "image":
                    try:
                        os.remove(f"{stem}.{p_ext}")
                    except OSError:
                        pass

        is_video = any(k == "video" for _, _, k in saved_items)
        typename = "GraphSidecar" if multi else ("GraphVideo" if is_video else "GraphImage")
        owner = {}
        if meta["author_id"]:
            owner["id"] = meta["author_id"]
        if meta["author"]:
            owner["username"] = meta["author"]
        node = {
            "__typename": typename,
            "shortcode": code,
            "id": code,
            "is_video": is_video,
            "taken_at_timestamp": meta["posted_at"],
            "owner": owner,
            "edge_media_to_caption": (
                {"edges": [{"node": {"text": meta["caption"]}}]} if meta["caption"] else {"edges": []}
            ),
        }
        payload = {"instaloader": {"node_type": "Post", "version": "capture"}, "node": node}
        with lzma.open(os.path.join(stage, f"{code}.json.xz"), "wt", encoding="utf-8") as f:
            json.dump(payload, f)

        folder, key = save._place(code, stage, roots, notes.append)
    finally:
        save._clear(stage)

    for text in notes:
        print(f"[capture] instagram:{code}: {text}")
    if not folder:
        raise BadCapture("could not place captured post")

    scanner.index_dirs(roots, [folder], new=True)
    conn = db.connect()
    post = save.have(conn, code)
    if post and not had:
        save.remember(conn, pid)
    return post


def _stage_and_place_gallery_dl(platform, meta, uploads, posters, cfg, roots, build_doc):
    pid = meta["id"]
    stage = os.path.join(cfg["data_directory"], "gallery-dl", "saving", f"cap-{platform}-{pid}")
    save._clear(stage)
    config.make_private_dir(stage)
    notes = []
    try:
        multi = len(uploads) > 1
        for idx, upload in enumerate(uploads, 1):
            stem_name = f"{pid}_{idx}" if multi else pid
            stem = os.path.join(stage, stem_name)
            ext, _, _ = _write_upload(upload.stream, stem)
            doc = build_doc(meta, stem_name, ext, idx)
            with open(os.path.join(stage, f"{stem_name}.{ext}.json"), "w", encoding="utf-8") as f:
                json.dump(doc, f)

        folder, entries, full_pid = save_tools._place({"platform": platform, "id": pid}, stage, roots, notes.append)
    finally:
        save._clear(stage)

    for text in notes:
        print(f"[capture] {platform}:{pid}: {text}")
    if not folder or not full_pid:
        raise BadCapture("could not place captured post")

    scanner.index_dirs(roots, [folder], new=True)
    conn = db.connect()
    save_tools.record(conn, full_pid, entries)
    return save.have_id(conn, full_pid)


def _redgifs_doc(meta, stem, ext, idx):
    doc = {
        "category": "redgifs",
        "subcategory": "watch",
        "id": meta["id"],
        "userName": meta["author"] or "",
        "description": meta["caption"],
        "createDate": meta["posted_at"],
        "tags": meta["tags"],
        "num": idx,
        "filename": stem,
        "extension": ext,
    }
    if meta["likes"] is not None:
        doc["likes"] = meta["likes"]
    if meta["views"] is not None:
        doc["views"] = meta["views"]
    return doc


def _reddit_doc(meta, stem, ext, idx):
    return {
        "category": "reddit",
        "subcategory": "submission",
        "id": meta["id"],
        "author": meta["author"] or "",
        "title": meta["caption"],
        "date": meta["posted_at"],
        "num": idx,
        "filename": stem,
        "extension": ext,
    }


def _twitter_doc(meta, stem, ext, idx):
    author = {}
    if meta["author_id"]:
        author["id"] = meta["author_id"]
    if meta["author"]:
        author["name"] = meta["author"]
    doc = {
        "category": "twitter",
        "subcategory": "tweet",
        "tweet_id": meta["id"],
        "author": author,
        "content": meta["caption"],
        "date": meta["posted_at"],
        "hashtags": meta["tags"],
        "num": idx,
        "filename": stem,
        "extension": ext,
    }
    if meta["likes"] is not None:
        doc["favorite_count"] = meta["likes"]
    if meta["views"] is not None:
        doc["view_count"] = meta["views"]
    return doc


def _bluesky_doc(meta, stem, ext, idx):
    author = {}
    if meta["author_id"]:
        author["did"] = meta["author_id"]
    if meta["author"]:
        author["handle"] = meta["author"]
    return {
        "category": "bluesky",
        "subcategory": "post",
        "post_id": meta["id"],
        "author": author,
        "text": meta["caption"],
        "date": meta["posted_at"],
        "num": idx,
        "filename": stem,
        "extension": ext,
    }


def _gallery_dl_spec(platform, id_re, build_doc, *, lower=True, single_only=False):
    norm = (lambda s: s.lower()) if lower else (lambda s: s)
    return {
        "id_valid": lambda s: isinstance(s, str) and id_re.fullmatch(norm(s)) is not None,
        "normalize_id": norm,
        "have": lambda conn, pid: save.have_id(conn, f"{platform}:{pid}"),
        "place": lambda meta, uploads, posters, cfg, roots: _stage_and_place_gallery_dl(
            platform, meta, uploads[:1] if single_only else uploads, posters, cfg, roots, build_doc
        ),
    }


PLATFORMS = {
    "instagram": {
        "id_valid": save.valid_shortcode,
        "normalize_id": lambda s: s,
        "have": lambda conn, pid: save.have(conn, pid),
        "place": _stage_and_place_instagram,
    },
    "redgifs": _gallery_dl_spec("redgifs", save_tools.REDGIFS_ID_RE, _redgifs_doc, single_only=True),
    "reddit": _gallery_dl_spec("reddit", save_tools.REDDIT_ID_RE, _reddit_doc),
    "twitter": _gallery_dl_spec("twitter", save_tools.ID_RE, _twitter_doc, lower=False),
    "bluesky": _gallery_dl_spec("bluesky", save_tools.BSKY_ID_RE, _bluesky_doc),
}


def ingest(raw_meta, uploads, posters=None):
    """Validate and save one browser-captured post. Returns (post, already_had)."""
    meta = parse_meta(raw_meta)
    cfg = config.load()
    roots = cfg["media_roots"]
    if not roots:
        raise BadCapture("add a media root in Settings first")

    spec = PLATFORMS[meta["platform"]]
    existing = spec["have"](db.connect(), meta["id"])
    if existing is not None:
        return existing, True

    if not uploads:
        raise BadCapture("at least one media file is required")
    if len(uploads) > MAX_FILES:
        raise BadCapture(f"at most {MAX_FILES} media files per post")

    post = spec["place"](meta, uploads, posters or {}, cfg, roots)
    if post is None:
        raise BadCapture("captured post was not indexed")
    return post, False
