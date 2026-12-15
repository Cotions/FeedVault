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
import html
import json
import os
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from . import DirResult, Media, ParsedPost, Profile, ext_of, newer, IMAGE_EXT, VIDEO_EXT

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
    tags = [t.get("name") or t.get("tag") or t.get("tag_name") or t.get("title") if isinstance(t, dict) else t
            for t in tags]
    # Some sites write a tag with its "#" (pinterest's hashtags).
    tags = [t.lstrip("#") if isinstance(t, str) else t for t in tags]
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
    """gallery-dl writes dates as "YYYY-MM-DD HH:MM:SS" in UTC; a site's
    own date may be an ISO time or, as pinterest's created_at, an RFC 2822
    one ("Tue, 04 Jun 2024 12:00:00 +0000")."""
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
        try:
            d = parsedate_to_datetime(v)
        except (TypeError, ValueError, IndexError):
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


_BREAK_RE = re.compile(r"<br\s*/?>|</(?:div|li)>", re.IGNORECASE)
_PARAGRAPH_RE = re.compile(r"</(?:p|h[1-6]|blockquote)>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]*>")


def _plain(v):
    """Text from a site's HTML (a toot, a tumblr caption, a weibo): a
    break as a new line, a paragraph's end as a blank line, no tags,
    entities decoded."""
    if not isinstance(v, str) or not v:
        return None
    if "<" in v:
        v = _TAG_RE.sub("", _BREAK_RE.sub("\n", _PARAGRAPH_RE.sub("\n\n", v)))
    v = html.unescape(v)
    return re.sub(r"\n{3,}", "\n\n", v).strip() or None


def _html(spec):
    """The text along ``spec`` (keys to try in order), as plain text."""
    return lambda d: _plain(_first(d, _paths(spec)))


def _joined(title, body):
    """A title and a body, each along keys to try in order: both, one
    blank line apart, unless one says it all (the body starting with the
    title, as some sites cut it from there)."""
    def text(d):
        parts = [_plain(_first(d, _paths(spec))) for spec in (title, body)]
        parts = [p for p in parts if p]
        if len(parts) == 2 and parts[1].startswith(parts[0].rstrip(".…").rstrip()):
            parts = parts[1:]
        return "\n\n".join(parts)
    return text


def _https(spec):
    """A post's own link along ``spec`` (the site's page for it), only an https:// one."""
    def url(post, d):
        v = _first(d, _paths(spec))
        return v if isinstance(v, str) and v.startswith("https://") else None
    return url


def _deviantart_url(post, d):
    return _https("url")(post, d) or (f"https://www.deviantart.com/{post.author_handle}" if post.author_handle else None)


def _artstation_url(post, d):
    return _https("permalink")(post, d) or (f"https://www.artstation.com/artwork/{d['hash_id']}"
                                            if _str(d.get("hash_id")) else None)


def _imgur_text(d):
    album = d.get("album") if isinstance(d.get("album"), dict) else None
    return _joined("title", "description")(album or d)


def _imgur_url(post, d):
    album = _str(_dig(d, ("album", "id")))
    return f"https://imgur.com/a/{album}" if album else f"https://imgur.com/{post.post_id}"


def _flickr_url(post, d):
    who = _first(d, [("owner", "path_alias"), ("owner", "nsid")])
    return f"https://www.flickr.com/photos/{who}/{post.post_id}" if who else POST_URLS["flickr"](post.post_id, None)


def _vsco_url(post, d):
    kind = "video" if d.get("video") is True else "media"
    return f"https://vsco.co/{post.author_handle}/{kind}/{post.post_id}" if post.author_handle else None


def _mastodon_fixup(post, d):
    """An account's acct is "name" on its own instance and "name@instance"
    elsewhere: always the latter, the one name it has everywhere."""
    instance = _str(d.get("instance"))
    if post.author_handle and "@" not in post.author_handle and instance:
        post.author_handle = f"{post.author_handle}@{instance}"
    post.author_id = post.author_handle.lower() if post.author_handle else None


def _weibo_url(post, d):
    status = d.get("status") if isinstance(d.get("status"), dict) else d
    bid = _str(status.get("mblogid")) or _str(status.get("bid"))
    if bid and post.author_id:
        return f"https://weibo.com/{post.author_id}/{bid}"
    return f"https://m.weibo.cn/detail/{post.post_id}"


def _bilibili_text(d):
    content = d.get("content")
    body = "".join(c for c in content if isinstance(c, str)) if isinstance(content, list) else content
    return _joined("title", "body")({"title": d.get("title"), "body": body})


def _kemono_url(post, d):
    service, user, pid = _str(d.get("service")), _str(d.get("user")), _str(d.get("id"))
    root = {"kemono": "https://kemono.cr", "coomer": "https://coomer.st"}.get(d.get("category"))
    return f"{root}/{service}/user/{user}/post/{pid}" if root and service and user and pid else None


# snapchat's title when a story has none of its own.
_SNAPCHAT_TITLES = {"Snapchat Story", "Snapchat Spotlight"}


def _snapchat_text(d):
    title = _str(d.get("title"))
    return "" if title in _SNAPCHAT_TITLES else title or ""


def _snapchat_url(post, d):
    if "spotlight" in (d.get("subcategory") or ""):
        return f"https://www.snapchat.com/spotlight/{post.post_id}"
    return f"https://www.snapchat.com/@{post.author_handle}" if post.author_handle else None


def _vk_url(post, d):
    owner = _str(_dig(d, ("user", "id")))
    return f"https://vk.com/photo{owner}_{post.post_id}" if owner else None


def _misskey_fixup(post, d):
    """A note's author is "name" on its own instance: always "name@host",
    the one name it has everywhere (as for mastodon); its instance, the
    host gallery-dl read it from."""
    host = _str(d.get("instance_remote")) or _str(d.get("instance"))
    if post.author_handle and "@" not in post.author_handle and host:
        post.author_handle = f"{post.author_handle}@{host}"
    post.author_id = post.author_handle.lower() if post.author_handle else None


def _misskey_url(post, d):
    instance = _str(d.get("instance"))
    return f"https://{instance}/notes/{post.post_id}" if instance else None


def _500px_url(post, d):
    """A photo's page: its number (the API's id, or its legacy one)."""
    pid = _str(d.get("legacyId")) or post.post_id
    return f"https://500px.com/photo/{pid}" if pid and pid.isdigit() else None


def _pexels_fixup(post, d):
    """A photographer's name is in two parts."""
    user = d.get("user") if isinstance(d.get("user"), dict) else {}
    name = " ".join(p for p in (_str(user.get("first_name")), _str(user.get("last_name"))) if p)
    post.author_name = name or post.author_name


def _pexels_url(post, d):
    slug = _str(d.get("slug"))
    if not (post.post_id or "").isdigit():
        return None
    return f"https://www.pexels.com/photo/{slug + '-' if slug else ''}{post.post_id}/"


def _plurk_url(post, d):
    b36 = _str(d.get("plurk_id_base36"))
    return f"https://www.plurk.com/p/{b36}" if b36 and b36.isalnum() else None


def _boosty_text(d):
    post = d.get("post") if isinstance(d.get("post"), dict) else {}
    content = post.get("content")
    body = "\n".join(c for c in content if isinstance(c, str) and c.strip()) if isinstance(content, list) else None
    return _joined("title", "body")({"title": post.get("title"), "body": body})


def _boosty_url(post, d):
    blog = _str(_dig(d, ("user", "blogUrl")))
    return f"https://boosty.to/{blog}/posts/{post.post_id}" if blog and post.post_id else None


def _facebook_url(post, d):
    if not (post.post_id or "").isdigit():
        return None
    if d.get("type") in ("video", "audio"):
        return f"https://www.facebook.com/watch/?v={post.post_id}"
    return f"https://www.facebook.com/photo/?fbid={post.post_id}"


# One entry per gallery-dl category. Values are a key, a tuple of keys into
# nested dicts, or a list of those to try in order.
#   post_id      the key all files of one post share
#   author_*     where the author's id, handle and display name are
#   text, date   caption and posting time (text: keys, or a function of the JSON)
#   likes/comments/views   counters, when the site reports them
#   hashtags     a key holding a list of tags, or a function of the JSON;
#                tags found in the text are always added
#   url          function (post, json) -> public URL of the post
#   posters      file "type" values that are a video's thumbnail
#   sides        file "type" values the post owns but are not media (music,
#                subtitles): claimed, never shown, trashed with the post
#   skip         file "type" values that are no post (a profile's avatar):
#                claimed, never indexed
#   skip_subcategories   the same for whole subcategories (misskey's avatar)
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
    # The key sets below follow each extractor's source (gallery-dl 1.32).
    "tumblr": {
        # The blog's name is the account: its uuid is not always written.
        "post_id": "id",
        "author_handle": "blog_name", "author_name": ("blog", "title"),
        "text": _html(["caption", "body", "summary"]), "date": ["date", "timestamp"],
        "hashtags": "tags",
    },
    "pinterest": {
        # A board's pins are the pinner's: the profile's own account.
        "post_id": "id",
        "author_id": ("pinner", "id"), "author_handle": ("pinner", "username"),
        "author_name": ("pinner", "full_name"),
        "text": _joined(["title", "grid_title"], ["description", "closeup_unified_description"]),
        "date": ["date", "created_at"],
        "comments": "comment_count",
        "hashtags": "hashtags",
    },
    "deviantart": {
        "post_id": "index",
        "author_id": ("author", "userid"), "author_handle": ("author", "username"),
        "text": _joined("title", "description"), "date": "date",
        "likes": ("stats", "favourites"), "comments": ("stats", "comments"),
        "hashtags": "tags",
        "url": _deviantart_url,
    },
    "artstation": {
        "post_id": "id",
        "author_id": ("user", "id"), "author_handle": ("user", "username"),
        "author_name": ("user", "full_name"),
        "text": _joined("title", "description"), "date": "date",
        "likes": "likes_count", "comments": "comments_count", "views": "views_count",
        "hashtags": "tags",
        "url": _artstation_url,
    },
    "imgur": {
        # An album's images are one post; an image on its own, its own.
        "post_id": [("album", "id"), "id"],
        "author_id": [("album", "account_id"), ("album", "account", "id"), "account_id", ("account", "id")],
        "author_handle": [("album", "account", "username"), ("account", "username")],
        "text": _imgur_text, "date": [("album", "date"), "date"],
        "likes": [("album", "upvote_count"), "upvote_count"],
        "comments": [("album", "comment_count"), "comment_count"],
        "views": [("album", "view_count"), "view_count"],
        "hashtags": [("album", "tags"), "tags"],
        "url": _imgur_url,
    },
    "flickr": {
        "post_id": "id",
        "author_id": ("owner", "nsid"), "author_handle": [("owner", "path_alias"), ("owner", "username")],
        "author_name": [("owner", "realname"), ("owner", "username")],
        "text": _joined("title", "description"), "date": "date",
        "views": "views",
        "hashtags": "tags",
        "url": _flickr_url,
    },
    "vsco": {
        # Only the profile's name is always there: it is the account.
        "post_id": "id",
        "author_handle": "user",
        "text": "description", "date": "date",
        "hashtags": "tags",
        "url": _vsco_url,
    },
    "mastodon": {
        # Any instance (category_of): a status, its account and the instance.
        "post_id": "id",
        "author_handle": ("account", "acct"), "author_name": ("account", "display_name"),
        "text": _html("content"), "date": ["date", "created_at"],
        "likes": "favourites_count", "comments": "replies_count",
        "hashtags": "tags",
        "url": _https(["url", "uri"]),
        "fixup": _mastodon_fixup,
    },
    "weibo": {
        # A file's JSON holds its status under "status"; a post-level one is the status.
        "post_id": [("status", "id"), "id"],
        "author_id": [("status", "user", "id"), ("user", "id")],
        "author_handle": [("status", "user", "screen_name"), ("user", "screen_name")],
        "author_name": [("status", "user", "screen_name"), ("user", "screen_name")],
        "text": _html([("status", "text_raw"), ("status", "text"), "text_raw", "text"]),
        "date": [("status", "date"), "date"],
        "likes": [("status", "attitudes_count"), "attitudes_count"],
        "comments": [("status", "comments_count"), "comments_count"],
        "url": _weibo_url,
        "profile": [("status", "user"), "user"],
    },
    "bilibili": {
        # gallery-dl reads bilibili's articles and dynamics (opus); videos are yt-dlp's.
        "post_id": "id",
        "author_id": "user_id", "author_handle": "username", "author_name": "username",
        "text": _bilibili_text, "date": "date",
        "hashtags": "tags",
        "url": lambda post, d: f"https://www.bilibili.com/opus/{post.post_id}",
    },
    "telegraph": {
        # An article: its slug is its id; the author is a name, when it has one.
        "post_id": "slug",
        "author_handle": "author", "author_name": "author",
        "text": _joined("title", "description"), "date": "date",
    },
    "kemono": {
        # The creator's id ("user"), as the generic keys read it before.
        "post_id": "id",
        "author_id": "user", "author_handle": "username", "author_name": "username",
        "text": _joined("title", "content"), "date": "date",
        "hashtags": "tags",
        "url": _kemono_url,
    },
    "erome": {
        "post_id": "album_id",
        "author_handle": "user",
        "text": "title", "date": "date",
        "hashtags": "tags",
        "url": lambda post, d: f"https://www.erome.com/a/{post.post_id}",
    },
    "redgifs": {
        # Each gif its own post, a gallery's too, as the generic keys had them
        # (the gallery's id would change the ids of posts already indexed).
        # A gallery's later gifs have no "date": createDate is the same time.
        "post_id": "id",
        "author_handle": "userName",
        "text": "description", "date": ["date", "createDate"],
        "likes": "likes", "views": "views",
        "hashtags": "tags",
        "url": lambda post, d: f"https://www.redgifs.com/watch/{post.post_id}",
    },
    "snapchat": {
        "post_id": "id",
        "author_handle": "user",
        "text": _snapchat_text, "date": "date",
        "url": _snapchat_url,
        "skip": {"avatar"},
    },
    # Added with gallery-dl 1.32's extractors as their source has them.
    "newgrounds": {
        # The profile's name (its subdomain) is the account; "index" the
        # art, audio or movie's number.
        "post_id": "index",
        "author_handle": "user",
        "text": _joined("title", ["comment", "description"]), "date": "date",
        "likes": "favorites",
        "hashtags": "tags",
        "url": _https("post_url"),
    },
    "behance": {
        # A project ("gallery"): its creator's dict, with the name from its link.
        "post_id": "id",
        "author_id": ("creator", "id"), "author_handle": [("creator", "name"), ("creator", "username")],
        "author_name": [("creator", "displayName"), ("creator", "display_name"), "user"],
        "text": _joined("name", "description"), "date": "date",
        "likes": [("stats", "appreciations", "all"), ("stats", "appreciations")],
        "comments": [("stats", "comments", "all"), ("stats", "comments")],
        "views": [("stats", "views", "all"), ("stats", "views")],
        "hashtags": "tags",
        "url": _https("url"),
    },
    "vk": {
        # A photo of a profile's or album's: the profile in "user".
        "post_id": "id",
        "author_id": ("user", "id"), "author_handle": ("user", "name"), "author_name": ("user", "nick"),
        "text": "description", "date": "date",
        "url": _vk_url,
    },
    "unsplash": {
        "post_id": "id",
        "author_id": ("user", "id"), "author_handle": ("user", "username"), "author_name": ("user", "name"),
        "text": ["description", "alt_description"], "date": "date",
        "likes": "likes", "views": "views",
        "hashtags": "tags",
        "url": _https(("links", "html")),
        "profile": "user",
    },
    "patreon": {
        # A post's attributes; "creator" the campaign's user, "vanity" its name.
        "post_id": "id",
        "author_id": ("creator", "id"), "author_handle": [("creator", "vanity"), ("creator", "full_name")],
        "author_name": ("creator", "full_name"),
        "text": _joined("title", "content"), "date": "date",
        "likes": "like_count", "comments": "comment_count",
        "hashtags": "tags",
        "url": _https("url"),
        "profile": "creator",
    },
    "misskey": {
        # Any of gallery-dl's misskey instances (MISSKEY): a note and its user.
        "post_id": "id",
        "author_handle": ("user", "username"), "author_name": ("user", "name"),
        "text": _joined("cw", "text"), "date": ["date", "createdAt"],
        "comments": "repliesCount",
        "hashtags": "tags",
        "url": _misskey_url,
        "fixup": _misskey_fixup,
        "skip_subcategories": {"avatar", "background", "info"},
    },
    # The batch after those, from the same extractors' source.
    "500px": {
        # A photo of the API's (pageResources): its uploader is the account.
        "post_id": "id",
        "author_id": ("uploader", "id"), "author_handle": ("uploader", "username"),
        "author_name": ("uploader", "displayName"),
        "text": _joined("title", "description"), "date": ["date", "uploadedAt"],
        "url": _500px_url,
    },
    "cara": {
        # A post and its images (each image's own id is "file_id").
        "post_id": "id",
        "author_id": "authorId", "author_handle": ["slug", "username"], "author_name": "name",
        "text": _joined("title", "content"), "date": ["date", "createdAt"],
        "likes": ["likesCount", "likeCount"], "comments": ["commentsCount", "commentCount"],
        "hashtags": "tags",
        "url": lambda post, d: f"https://cara.app/post/{post.post_id}",
    },
    "pexels": {
        # A photo or video's attributes, and its photographer under "user".
        "post_id": "id",
        "author_id": ("user", "id"), "author_handle": [("user", "username"), ("user", "slug")],
        "author_name": ("user", "first_name"),
        "text": _joined("title", "description"), "date": ["date", "created_at"],
        "hashtags": "tags",
        "url": _pexels_url,
        "fixup": _pexels_fixup,
    },
    "smugmug": {
        # The API's Image, User and Album dicts, each image its own post.
        "post_id": ("Image", "ImageKey"),
        "author_handle": ("User", "NickName"), "author_name": ("User", "Name"),
        "text": _joined(("Image", "Title"), ("Image", "Caption")),
        "date": [("Image", "DateTimeUploaded"), ("Image", "Date"), ("Image", "DateTimeOriginal")],
        "hashtags": ("Image", "KeywordArray"),
        "url": _https(("Image", "WebUri")),
    },
    "plurk": {
        # A plurk: its author's id ("owner_id"; "user_id" the timeline's),
        # its HTML content, and the user's dict on a single plurk's page.
        "post_id": "plurk_id",
        "author_id": ["owner_id", "user_id"], "author_handle": ("user", "nick_name"),
        "author_name": ("user", "display_name"),
        "text": _html(["content", "content_raw"]), "date": ["date", "posted"],
        "likes": "favorite_count", "comments": "response_count",
        "url": _plurk_url,
    },
    "boosty": {
        # {"post": ..., "user": ..., "file": ...}: the post's text blocks in
        # "content", its blog's name in user["blogUrl"].
        "post_id": ("post", "id"),
        "author_id": ("user", "id"), "author_handle": ("user", "blogUrl"), "author_name": ("user", "name"),
        "text": _boosty_text, "date": [("post", "date"), ("post", "createdAt")],
        "likes": ("post", "count", "likes"), "comments": ("post", "count", "comments"),
        "hashtags": ("post", "tags"),
        "url": _boosty_url,
    },
    "facebook": {
        # A profile's photos (each its own post) and videos; "username" is
        # the profile's display name, never its vanity name.
        "post_id": "id",
        "author_id": "user_id", "author_name": "username",
        "text": "caption", "date": "date",
        "url": _facebook_url,
        "sides": {"audio"},
        "skip": {"avatar"},
        "skip_subcategories": {"avatar", "info"},
    },
}
SITES["coomer"] = SITES["kemono"]

# gallery-dl's misskey instances: their category is the instance's name.
MISSKEY = {"misskey.io", "misskey.design", "misskey.art", "sushi.ski"}

# gallery-dl's own mastodon instances (its category for them) and their
# hosts: their posts are the "mastodon" platform. Another instance, reached
# with a "mastodon:" link (sync.py), has its host as category: its platform
# is the host's first part, as sources.platform_of names one not in its table.
MASTODON = {"mastodon.social": "mastodon.social", "mastodon.art": "mastodon.art", "pawoo": "pawoo.net",
            "baraag": "baraag.net", "aethy": "aethy.com"}
MASTODON_HOSTS = set(MASTODON.values())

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
    "imgur": lambda pid, handle: f"https://imgur.com/{pid}",
    "vsco": lambda pid, handle: f"https://vsco.co/{handle}/media/{pid}" if handle else None,
    "weibo": lambda pid, handle: f"https://m.weibo.cn/detail/{pid}",
    "bilibili": lambda pid, handle: f"https://www.bilibili.com/opus/{pid}",
    "erome": lambda pid, handle: f"https://www.erome.com/a/{pid}",
    "behance": lambda pid, handle: f"https://www.behance.net/gallery/{pid}",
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


def _mastodon_like(d):
    return (isinstance(d.get("instance"), str) and isinstance(d.get("account"), dict)
            and isinstance(d["account"].get("acct"), str))


def category_of(d):
    """(platform, SITES key) of a gallery-dl JSON: its category, but a
    mastodon instance's status is "mastodon" (one of gallery-dl's own
    instances) or its host's first part (another one), read as mastodon;
    a note of one of gallery-dl's misskey instances is "misskey"."""
    category = d["category"]
    if category in MISSKEY:
        return "misskey", "misskey"
    if category in SITES or not _mastodon_like(d):
        return category, category
    host = d["instance"].lower()
    if category in MASTODON or host in MASTODON_HOSTS:
        return "mastodon", "mastodon"
    return host.split(".")[0], "mastodon"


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


def _post_from(platform, category, entries, dirpath):
    """One post of ``platform`` from the (json name, data, file name)
    entries of one group, read as ``category`` (its SITES key)."""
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
    spec = site.get("text")
    text = spec(d) if callable(spec) else _first(d, _paths(spec))
    text = text if isinstance(text, str) else ""
    tags = _tags(d, site.get("hashtags")) + _HASHTAG_RE.findall(text)

    kind = (site.get("kinds") or {}).get(d.get("subcategory"))
    if kind is None:
        kind = "text" if not expected else "carousel" if len(expected) > 1 else expected[0]

    post = ParsedPost(
        platform=platform,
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
    if post.url is not None and not post.url.startswith("https://"):
        post.url = None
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
    groups = {}                                # (platform, category, post id) -> [(json, data, file)]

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
        platform, category = category_of(d)
        site = _site(category)
        pid = _group_key(d, site)
        fname = _file_for(n, d, names_set)
        if d.get("type") in site.get("skip", ()) or d.get("subcategory") in site.get("skip_subcategories", ()):
            # Not a post (snapchat's or misskey's avatar): its own, claimed with its file.
            result.claimed |= {n, fname} - {None}
            continue
        if pid is None or (category not in SITES and _ts(_first(d, _paths(site["date"]))) is None):
            # gallery-dl's own, but nothing to make a post of: an info.json, or
            # an unknown site without an id and a date. Its file stays unclaimed.
            result.claimed.add(n)
            continue
        groups.setdefault((platform, category, pid), []).append((n, d, fname))

    profiles = {}
    for (platform, category, _), entries in sorted(groups.items()):
        post = _post_from(platform, category, entries, dirpath)
        result.posts.append(post)
        # The newest post's view of its author, one per account.
        profile = post.profile = _profile(_site(category), post, entries[0][1])
        if profile:
            key = (profile.platform, profile.author_id)
            if key not in profiles or newer(profile, profiles[key]):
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
    "pinterest": r"\d{6,20}",
    "vsco": r"[0-9a-f]{24}",
    "bilibili": r"\d{15,20}",                 # an article's (opus) id
    "patreon": r"\d{6,12}",
    "fanbox": r"\d{4,12}",
    "danbooru": r"\d{1,9}",
    "gelbooru": r"\d{1,9}",
    "behance": r"\d{6,12}",
    "newgrounds": r"\d{4,10}",
    "vk": r"\d{6,12}",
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
