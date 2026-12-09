"""gallery-dl output.

gallery-dl writes one metadata JSON per downloaded file, not per post. With
``--write-metadata`` it sits next to the file under the file's full name, and
the ``metadata`` postprocessor with ``"extension-format": "json"`` replaces the
file's extension instead:

    twitter/someone/1790000000000000000_1.jpg        a tweet's first photo
    twitter/someone/1790000000000000000_1.jpg.json   its metadata (default)
    twitter/someone/1790000000000000000_2.json       or this (extension-format)
    twitter/someone/1790000000000000001.json         a post-level JSON ("event": "post"),
                                                     the only trace of a text-only tweet
    tiktok/someone/7400000000000000000 title.mp4[.json]
    tiktok/someone/7400000000000000000 title [cover].jpg[.json]
    tiktok/someone/7400000000000000000_01 title [file id].jpg[.json]   slideshow photo
    tiktok/someone/7400000000000000000 title [music id].mp3[.json]     slideshow music

Every JSON carries the extractor's ``category`` and ``subcategory``, a file JSON
also ``filename`` and ``extension``; that is how they are recognized, never by
folder name. The JSONs of one post share the extractor's post id key
(``tweet_id``, ``id``, ...) and are ordered by ``num``.

Field names differ per extractor, so each site is one entry in ``SITES``.
Categories without an entry still become posts from the generic keys when an id
and a date are there; otherwise their files stay unclaimed (Unmatched).
"""
import json
import os
import re
from datetime import datetime, timezone

from . import DirResult, Media, ParsedPost, Profile, ext_of, IMAGE_EXT, VIDEO_EXT

TOOL = "gallery-dl"

_HASHTAG_RE = re.compile(r"(?<!\w)#(\w+)", re.UNICODE)


def _dig(d, path):
    """``d[a][b]...`` for a key or a tuple of keys, None when anything is missing.
    A key not there as written is looked up regardless of case, so the
    ``username`` of the generic keys also finds an extractor's ``userName``."""
    for k in (path if isinstance(path, tuple) else (path,)):
        if not isinstance(d, dict):
            return None
        if k not in d:
            k = next((x for x in d if isinstance(x, str) and x.lower() == k.lower()), None)
            if k is None:
                return None
        d = d[k]
    return d


def _tags(d, spec):
    """The tags along ``spec`` (a function of the JSON, or keys to try in
    order): a list of names or of {"name": ...} dicts, or one string of
    space-separated names, as boorus write them."""
    if callable(spec):
        tags = spec(d)
    else:
        tags = next((v for v in (_dig(d, p) for p in _paths(spec)) if v not in (None, "", [])), None)
    if isinstance(tags, str):
        tags = tags.split()
    if not isinstance(tags, list):
        return []
    tags = [t.get("name") or t.get("tag") or t.get("title") if isinstance(t, dict) else t for t in tags]
    return [t for t in tags if isinstance(t, str) and t]


def _first(d, paths):
    """The first plain value (not a dict or list) found along ``paths``."""
    for p in paths:
        v = _dig(d, p)
        if v not in (None, "") and not isinstance(v, (dict, list)):
            return v
    return None


def _int(v):
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _str(v):
    return None if v in (None, "") else str(v)


def _ts(v):
    """gallery-dl writes dates as "YYYY-MM-DD HH:MM:SS" in UTC."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    if not isinstance(v, str) or not v:
        return None
    if v.isdigit():
        return int(v)
    try:
        d = datetime.fromisoformat(v)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp())


# --- per-site table ---------------------------------------------------------

def _twitter_url(post, d):
    return f"https://x.com/{post.author_handle or 'i'}/status/{post.post_id}"


def _twitter_fixup(post, d):
    """Retweets and quotes, as gallery-dl's twitter extractor marks them.

    A retweet is saved under the retweet's own id in the retweeter's folder,
    with ``retweet_id`` the original and ``author`` its author. It becomes the
    original post (so it meets a direct download of it as a copy), with a note
    of who retweeted it. A quoted tweet, saved with ``quoted=true``, carries
    the id and handle of the tweet that quoted it.
    """
    rt = _int(d.get("retweet_id"))
    if rt:
        post.post_id = str(rt)
        post.posted_at = _ts(d.get("date_original")) or post.posted_at
        prefix = f"RT @{post.author_handle}: "
        if post.text.startswith(prefix):
            post.text = post.text[len(prefix):]
        by = _dig(d, ("user", "name"))
        if by and by != post.author_handle:
            post.album = f"Retweeted by @{by}"
    elif _int(d.get("quote_id")) and d.get("quote_by"):
        post.album = f"Quoted by @{d['quote_by']}"
    if not post.views:                         # 0 when the API did not say
        post.views = None


def _tiktok_url(post, d):
    kind = "photo" if d.get("post_type") == "image" else "video"
    return f"https://www.tiktok.com/@{post.author_handle}/{kind}/{post.post_id}"


def _tiktok_hashtags(d):
    tags = [t.get("hashtagName") for t in d.get("textExtra") or () if isinstance(t, dict)]
    tags += [c.get("title") for c in d.get("challenges") or () if isinstance(c, dict)]
    return [t for t in tags if isinstance(t, str) and t]


# One entry per gallery-dl category. Values are a key, a tuple of keys into
# nested dicts, or a list of those to try in order.
#   post_id      the key all files of one post share
#   author_*     where the author's id, handle and display name are
#   text, date   caption and posting time
#   likes/comments/views   counters, when the site reports them
#   hashtags     a key holding a list of tags, or a function of the JSON;
#                tags found in the text are always added
#   url          function (post, json) -> public URL of the post
#   posters      file "type" values that are a video's thumbnail
#   sides        file "type" values the post owns but are not media (music,
#                subtitles): claimed, never shown, trashed with the post
#   kinds        subcategory -> post kind, e.g. stories
#   fixup        function (post, json) for what a table cannot say
#   profile      where the author's own dict is (bio and links, for link
#                suggestions): the one whose id is the post's author id
SITES = {
    "twitter": {
        "post_id": "tweet_id",
        "author_id": ("author", "id"), "author_handle": ("author", "name"), "author_name": ("author", "nick"),
        "text": "content", "date": "date",
        "likes": "favorite_count", "comments": "reply_count", "views": "view_count",
        "hashtags": "hashtags",
        "url": _twitter_url,
        "posters": {"preview"},
        "fixup": _twitter_fixup,
        "profile": "author",
    },
    "tiktok": {
        "post_id": "id",
        "author_id": ("author", "id"), "author_handle": [("author", "uniqueId"), "user"],
        "author_name": ("author", "nickname"),
        "text": "desc", "date": ["date", "createTime"],
        "likes": [("stats", "diggCount"), ("statsV2", "diggCount")],
        "comments": [("stats", "commentCount"), ("statsV2", "commentCount")],
        "views": [("stats", "playCount"), ("statsV2", "playCount")],
        "hashtags": _tiktok_hashtags,
        "url": _tiktok_url,
        "posters": {"cover"},
        "sides": {"audio", "subtitle"},
        "profile": "author",
    },
}

# Any other category: the keys most extractors use.
GENERIC = {
    "post_id": ["post_id", "id"],
    # Bluesky: author {did, handle, displayName}.
    "author_id": [("author", "id"), ("user", "id"), ("owner", "id"), "author_id", "user_id", ("author", "did")],
    "author_handle": [("author", "name"), ("author", "username"), ("user", "name"), ("user", "username"),
                      ("owner", "username"), "username", ("author", "handle"), "author", "user", "uploader",
                      "blog_name", ("blog", "name"), ("pinner", "username")],
    "author_name": [("author", "nick"), ("author", "display_name"), ("user", "nick"),
                    ("user", "display_name"), ("owner", "full_name"), "nick", "display_name",
                    ("author", "displayName")],
    "text": ["content", "description", "desc", "caption", "text", "title"],
    "date": ["date", "created_at", "timestamp"],
    "hashtags": ["hashtags", "tags"],
    "kinds": {"stories": "story", "story": "story", "highlights": "story"},
    "profile": ["author", "user", "owner"],
}

# A post's public link from its id and author handle, for the categories
# whose links need nothing else: posts with no SITES "url" of their own, and
# posts rebuilt from file names (parse_filenames, where the handle is the
# folder's name).
POST_URLS = {
    "twitter": lambda pid, handle: f"https://x.com/{handle or 'i'}/status/{pid}",
    "tiktok": lambda pid, handle: f"https://www.tiktok.com/@{handle}/video/{pid}" if handle else None,
    "bluesky": lambda pid, handle: f"https://bsky.app/profile/{handle}/post/{pid}" if handle else None,
    "reddit": lambda pid, handle: f"https://www.reddit.com/comments/{pid}",
    "pixiv": lambda pid, handle: f"https://www.pixiv.net/artworks/{pid}",
    "flickr": lambda pid, handle: f"https://www.flickr.com/photo.gne?id={pid}",
    "tumblr": lambda pid, handle: f"https://www.tumblr.com/{handle}/{pid}" if handle else None,
    "pinterest": lambda pid, handle: f"https://www.pinterest.com/pin/{pid}/",
    "patreon": lambda pid, handle: f"https://www.patreon.com/posts/{pid}",
    "danbooru": lambda pid, handle: f"https://danbooru.donmai.us/posts/{pid}",
    "gelbooru": lambda pid, handle: f"https://gelbooru.com/index.php?page=post&s=view&id={pid}",
    "redgifs": lambda pid, handle: f"https://www.redgifs.com/watch/{pid}",
}

# Bio text and links in an author dict, by the keys extractors use.
_BIO_KEYS = ("description", "signature", "biography", "bio")
_URL_KEYS = ("url", "website", "external_url", ("bioLink", "link"))


def _paths(spec):
    if spec is None:
        return []
    return spec if isinstance(spec, list) else [spec]


def _site(category):
    return SITES.get(category, GENERIC)


def _group_key(d, site):
    return _str(_first(d, _paths(site["post_id"])))


# --- reading a directory ----------------------------------------------------

def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _is_ours(d):
    return (isinstance(d, dict) and isinstance(d.get("category"), str)
            and isinstance(d.get("subcategory"), str))


def _file_for(name, d, names_set):
    """The downloaded file a JSON describes, or None for a post-level JSON
    (or a file that is not there)."""
    if "filename" not in d or "extension" not in d:
        return None
    stem = name[:-5]
    if stem in names_set:                      # <file>.<ext>.json
        return stem
    ext = d.get("extension")
    if isinstance(ext, str) and ext and f"{stem}.{ext}" in names_set:
        return f"{stem}.{ext}"                 # <file>.json
    return None


def _num(d):
    n = _int(d.get("num"))
    return n if n is not None else -1          # post-level JSONs sort first


def _post_from(category, entries, dirpath):
    """One post from the (json name, data, file name) entries of one group."""
    site = _site(category)
    entries.sort(key=lambda e: (_num(e[1]), e[0]))
    files = [e for e in entries if "filename" in e[1]]
    posters = site.get("posters", set())
    sides = site.get("sides", set())
    # The first media file's JSON names the post (it stays put when later
    # items are deleted); a text-only post only has its post-level JSON.
    main = [e for e in files if e[1].get("type") not in posters | sides]
    head = (main or files or entries)[0]
    d = head[1]

    media, side_files = [], []
    expected = []                              # kinds the JSONs list, present or not
    # A thumbnail belongs to the video right before it (twitter writes each
    # preview just after its video) or, when it comes first, to the next one
    # (tiktok's cover shares the video's num and sorts before it). Positions
    # count whether or not the files are there, so one missing file does not
    # shift the others.
    video = None                               # the video a following thumbnail belongs to
    early = []                                 # thumbnails waiting for a video
    for name, fd, fname in files:
        ftype = fd.get("type")
        ext = (fd.get("extension") or ext_of(fname or "")).lower()
        path = os.path.join(dirpath, fname) if fname else None
        if ftype in sides or (ext not in IMAGE_EXT and ext not in VIDEO_EXT):
            if path:
                side_files.append(path)
            continue
        if ftype in posters and ext in IMAGE_EXT:
            if video is not None:
                if video[0] and path:
                    video[0].poster_path = path
                video = None
            else:
                early.append(path)
            continue
        kind = "video" if ext in VIDEO_EXT else "image"
        expected.append(kind)
        m = Media(len(expected), kind, path) if path else None    # idx counts missing files too
        if m:
            media.append(m)
        video = None
        if kind == "video":
            if early:
                poster = early.pop(0)
                if m and poster:
                    m.poster_path = poster
            else:
                video = [m]                    # in a list: the file itself may be missing
    # Thumbnails with no video to belong to are pictures in their own right.
    for path in early:
        expected.append("image")
        if path:
            media.append(Media(len(expected), "image", path))

    pid = _group_key(d, site)
    text = _first(d, _paths(site.get("text")))
    text = text if isinstance(text, str) else ""
    tags = _tags(d, site.get("hashtags")) + _HASHTAG_RE.findall(text)

    kind = (site.get("kinds") or {}).get(d.get("subcategory"))
    if kind is None:
        kind = "text" if not expected else "carousel" if len(expected) > 1 else expected[0]

    post = ParsedPost(
        platform=category,
        post_id=pid,
        url=None,
        kind=kind,
        author_id=_str(_first(d, _paths(site.get("author_id")))),
        author_handle=_str(_first(d, _paths(site.get("author_handle")))),
        author_name=_str(_first(d, _paths(site.get("author_name")))),
        posted_at=_ts(_first(d, _paths(site.get("date")))),
        text=text,
        meta_path=os.path.join(dirpath, head[0]),
        tool=TOOL,
        likes=_int(_first(d, _paths(site.get("likes")))),
        comments=_int(_first(d, _paths(site.get("comments")))),
        views=_int(_first(d, _paths(site.get("views")))),
        hashtags=list(dict.fromkeys(t.lower() for t in tags)),
        media=media,
    )
    if site.get("fixup"):
        site["fixup"](post, d)
    if post.author_id is None and post.author_handle:
        # Some sites give a user name and no id: the name, lowercase, stands
        # for the account, as it does for posts rebuilt from file names.
        post.author_id = post.author_handle.lower()
    if site.get("url"):
        post.url = site["url"](post, d)
    elif _str(d.get("post_url")) and d["post_url"].startswith("https://"):
        post.url = d["post_url"]               # instagram's, for one
    elif category in POST_URLS:
        post.url = POST_URLS[category](post.post_id, post.author_handle)
    post.side_files = [os.path.join(dirpath, e[0]) for e in entries if e is not head] + side_files
    return post


def _profile(site, post, d):
    """The post author's bio and links, when the JSON has any."""
    if not post.author_id:
        return None
    for key in _paths(site.get("profile")):
        a = _dig(d, key)
        if not isinstance(a, dict) or _str(a.get("id")) != post.author_id:
            continue
        bio = next((a[k] for k in _BIO_KEYS if isinstance(a.get(k), str) and a[k]), "")
        urls = [_dig(a, k) for k in _URL_KEYS]
        urls = list(dict.fromkeys(u for u in urls if isinstance(u, str) and u))
        if not bio and not urls:
            return None
        return Profile(post.platform, post.author_id, post.author_handle, bio, urls, post.posted_at, post.meta_path)
    return None


def parse_dir(root, dirpath, names):
    result = DirResult()
    names_set = set(names)
    groups = {}                                # (category, post id) -> [(json, data, file)]

    for n in sorted(names):
        if not n.endswith(".json"):
            continue
        path = os.path.join(dirpath, n)
        try:
            d = _load(path)
        except (OSError, ValueError) as e:
            # Only complain about a JSON named after a file beside it. (instaloader,
            # which runs first, already reports those next to media; this is for
            # the rest, such as a TikTok slideshow's music.)
            if n[:-5] in names_set:
                result.errors.append((path, f"unreadable metadata: {e}"))
                result.claimed.add(n)
            continue
        if not _is_ours(d):
            continue
        category = d["category"]
        site = _site(category)
        pid = _group_key(d, site)
        fname = _file_for(n, d, names_set)
        if pid is None or (category not in SITES and _ts(_first(d, _paths(site["date"]))) is None):
            # gallery-dl's own, but nothing to make a post of: an info.json, or
            # an unknown site without an id and a date. Its file stays unclaimed.
            result.claimed.add(n)
            continue
        groups.setdefault((category, pid), []).append((n, d, fname))

    profiles = {}
    for (category, _), entries in sorted(groups.items()):
        post = _post_from(category, entries, dirpath)
        result.posts.append(post)
        # The newest post's view of its author, one per account.
        profile = _profile(_site(category), post, entries[0][1])
        if profile:
            key = (profile.platform, profile.author_id)
            if key not in profiles or (profile.at or 0) > (profiles[key].at or 0):
                profiles[key] = profile
        result.claimed |= {e[0] for e in entries} | {e[2] for e in entries if e[2]}
    result.profiles = list(profiles.values())
    return result


# --- files with no metadata -------------------------------------------------
#
# A sync with metadata mode "none" writes no JSON: the files are named as
# sync.GALLERY_DL_BARE has it, "<category> <post id> <num> <date>.<ext>"
# (the number 01 on, 00 a cover; the date UTC, %Y%m%d-%H%M%S), which is all
# such a post has. Its account is its folder's, as for instaloader's
# filename-only posts: the folder's name, lowercase, as author id and handle
# (people.refresh_aliases links it to the account's id where the folder has
# posts with metadata too).

# Only gallery-dl's categories (the platforms FeedVault syncs with it, and
# others a route may send to it), each with its post ids' own shape: a name
# of someone's own that happens to fit ("holiday 2024 1.jpg", "twitter cat
# 2.png") stays theirs, on the Unmatched page. A category whose ids have no
# shape to tell them by (redgifs' words, a mastodon instance's own name) is
# not read from names at all.
_BARE_IDS = {
    "twitter": r"\d{15,20}",                   # a snowflake (tweets since late 2010)
    "bluesky": r"[2-7a-j][2-7a-z]{12}",        # a TID, the post's rkey
    "tiktok": r"\d{18,20}",
    "instagram": r"\d{15,20}",                 # the media's pk
    "reddit": r"[0-9a-z]{5,8}",                # base 36
    "pixiv": r"\d{5,10}",
    "tumblr": r"\d{8,20}",
    "flickr": r"\d{9,12}",
    "imgur": r"[A-Za-z0-9]{5,7}",
    "patreon": r"\d{6,12}",
    "fanbox": r"\d{4,12}",
    "danbooru": r"\d{1,9}",
    "gelbooru": r"\d{1,9}",
}
BARE_CATEGORIES = set(_BARE_IDS)
# Exactly sync.GALLERY_DL_BARE's names: the number two digits at least, and
# the date, which every post of these categories has ("twitter None 01.jpg":
# the post had none of the id keys). A fanbox post can have none (its
# extractor sets date to None when publishedDatetime does not parse): such a
# file is left unmatched, as "fanbox 2024 01.jpg" may be the user's own.
_BARE_RE = re.compile(r"(?=(?:" + "|".join(f"{c} {i}" for c, i in _BARE_IDS.items()) + r") )"
                      r"(?P<category>[a-z]+) (?P<id>[A-Za-z0-9]+) (?P<num>\d{2,4})"
                      r" (?P<date>\d{8}-\d{6})\.(?P<ext>[A-Za-z0-9]+)")
_SIDE_EXT = {"mp3", "m4a", "aac", "ogg", "opus", "wav", "vtt", "srt"}
FILENAMES = TOOL + " (filenames)"


def _bare_date(text, path):
    """The time a name says (UTC), else the file's mtime."""
    if text:
        try:
            return int(datetime.strptime(text, "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            pass
    try:
        return int(os.path.getmtime(path))
    except OSError:
        return None


def parse_filenames(root, dirpath, names):
    """Posts rebuilt from the names of files gallery-dl wrote with no
    metadata (sync.GALLERY_DL_BARE), for the files no parser with metadata
    claimed (parsers.PARSERS)."""
    result = DirResult()
    groups = {}                                # (category, post id) -> {date, nums: {num: [names]}}
    for n in names:
        m = _BARE_RE.fullmatch(n)
        ext = m["ext"].lower() if m else None
        if m is None or (ext not in IMAGE_EXT and ext not in VIDEO_EXT and ext not in _SIDE_EXT):
            continue
        g = groups.setdefault((m["category"], m["id"]), {"date": None, "nums": {}})
        g["date"] = g["date"] or m["date"]
        g["nums"].setdefault(int(m["num"]), []).append(n)
    if not groups:
        return result
    inside = os.path.normpath(dirpath) != os.path.normpath(root)
    handle = os.path.basename(os.path.normpath(dirpath)).lower() if inside else None
    for (category, pid), g in sorted(groups.items()):
        media, sides = [], []
        photos = any(ext_of(n) in IMAGE_EXT for num, ns in g["nums"].items() if num > 0 for n in ns)
        for num in sorted(g["nums"]):
            files = sorted(g["nums"][num])
            videos = [f for f in files if ext_of(f) in VIDEO_EXT]
            images = [f for f in files if ext_of(f) in IMAGE_EXT]
            sides += [f for f in files if f not in videos and f not in images]
            if videos:
                # A picture of the same name is its thumbnail (a TikTok cover, an X preview).
                poster = os.path.join(dirpath, images[0]) if images else None
                media.append(Media(len(media) + 1, "video", os.path.join(dirpath, videos[0]), poster))
                sides += videos[1:] + images[1:]
            elif images and num == 0 and photos:
                sides += images                # a slideshow's cover, before its photos
            elif images:
                media.append(Media(len(media) + 1, "image", os.path.join(dirpath, images[0])))
                sides += images[1:]
        result.claimed |= {n for ns in g["nums"].values() for n in ns}
        if not media:
            continue                           # music alone: nothing to show
        url = POST_URLS.get(category)
        result.posts.append(ParsedPost(
            platform=category,
            post_id=pid,
            url=url(pid, handle) if url else None,
            kind="carousel" if len(media) > 1 else media[0].kind,
            author_id=handle,
            author_handle=handle,
            author_name=None,
            posted_at=_bare_date(g["date"], media[0].path),
            text="",
            meta_path=media[0].path,
            tool=FILENAMES,
            media=media,
            side_files=[os.path.join(dirpath, n) for n in sorted(sides)],
        ))
    return result
