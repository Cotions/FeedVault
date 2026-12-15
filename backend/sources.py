"""Sources: where a person's posts are downloaded from.

A source is a tool and its target (instaloader and a profile name), and the
folder inside a media root the tool writes to. It is user data, like people:
kept in ``sources``, mirrored to JSON by userdata.py (by tool and target, its
person by name), never touched by a rescan.

A source belongs to an account (platform and author id, as indexed) once one
is known, and then shows with whoever that account is linked to: link the
account to a person later and the source follows. A source added to a person
for a profile not downloaded yet has no account; it keeps that person until
posts indexed in its folder give it one: its sync's, a post saved there, or
files put there and a rescan (see adopt, adopt_all).

A source is added by pasting a profile link: the link's host picks the tool
from the routing table in the config (``routes``, editable in Settings), and
the target is the link, normalized (instaloader's is the profile name).

A source can also be profile only (#218): the account is theirs and shown
with them, never downloaded. Its ``download`` option says so ("off"), or
follows the platform ("platform", the default) when Settings lists the
platform in ``profile_only_platforms``; "on" downloads whatever the platform
says. One for a site no downloader takes (Spotify, Twitch) has the tool
``none`` and no folder (""): it is profile only whatever it says, until it
is given a tool and a folder (give_tool). A profile-only source never
syncs: no job, no folder made (see profile_only).

Nothing here runs a tool: sync.py builds the job from a stored source.
"""
import json
import os
import re
import secrets
from datetime import date
from urllib.parse import urlsplit

import browsers
import config
import db
import health
import nosync
import people
from parsers import gallery_dl

TOOLS = ("instaloader", "gallery-dl", "yt-dlp")
# The tool of a profile-only source no downloader takes: no folder, no sync.
NONE = "none"
PLATFORM = {"instaloader": "instagram"}
# The routing table's defaults: host -> tool. A host also covers its
# subdomains (www.x.com, m.youtube.com), never a longer name (x.com.evil.example).
ROUTES = {
    "instagram.com": "instaloader",
    "x.com": "gallery-dl", "twitter.com": "gallery-dl", "reddit.com": "gallery-dl",
    "bsky.app": "gallery-dl", "pixiv.net": "gallery-dl",
    "tumblr.com": "gallery-dl", "pinterest.com": "gallery-dl", "deviantart.com": "gallery-dl",
    "artstation.com": "gallery-dl", "imgur.com": "gallery-dl", "flickr.com": "gallery-dl",
    "vsco.co": "gallery-dl", "weibo.com": "gallery-dl", "weibo.cn": "gallery-dl",
    "telegra.ph": "gallery-dl", "snapchat.com": "gallery-dl",
    # gallery-dl's own mastodon instances; another one can be added in Settings.
    "mastodon.social": "gallery-dl", "mastodon.art": "gallery-dl", "pawoo.net": "gallery-dl",
    "baraag.net": "gallery-dl",
    "kemono.cr": "gallery-dl", "kemono.su": "gallery-dl", "coomer.st": "gallery-dl", "coomer.su": "gallery-dl",
    "erome.com": "gallery-dl", "redgifs.com": "gallery-dl",
    "newgrounds.com": "gallery-dl", "behance.net": "gallery-dl", "vk.com": "gallery-dl", "vk.ru": "gallery-dl",
    "unsplash.com": "gallery-dl", "patreon.com": "gallery-dl",
    # gallery-dl's own misskey instances.
    "misskey.io": "gallery-dl", "misskey.design": "gallery-dl", "misskey.art": "gallery-dl",
    "sushi.ski": "gallery-dl",
    "500px.com": "gallery-dl", "cara.app": "gallery-dl", "pexels.com": "gallery-dl",
    "smugmug.com": "gallery-dl", "plurk.com": "gallery-dl", "boosty.to": "gallery-dl",
    "facebook.com": "gallery-dl",              # a profile's photos; videos one by one
    "youtube.com": "yt-dlp",
    "tiktok.com": "yt-dlp",                    # or gallery-dl, in Settings
    # Long-video sites: only their short videos and clips are kept (sync.py, parsers.yt_dlp).
    "twitch.tv": "yt-dlp", "kick.com": "yt-dlp",
    "bilibili.com": "yt-dlp",                  # gallery-dl for a profile's articles (/dynamic)
    "vimeo.com": "yt-dlp", "dailymotion.com": "yt-dlp", "douyin.com": "yt-dlp",
    "rumble.com": "yt-dlp", "nicovideo.jp": "yt-dlp",
    "soundcloud.com": "yt-dlp", "mixcloud.com": "yt-dlp", "bandcamp.com": "yt-dlp",
    "odysee.com": "yt-dlp",
}
ROUTES_MAX = 100
# The platform a host's posts are indexed under (the tools' own names for it);
# any other host: the first part of its name ("patreon.com": "patreon").
HOST_PLATFORMS = {"instagram.com": "instagram", "x.com": "twitter", "twitter.com": "twitter",
                  "reddit.com": "reddit", "bsky.app": "bluesky", "pixiv.net": "pixiv",
                  "youtube.com": "youtube", "tiktok.com": "tiktok",
                  "telegra.ph": "telegraph", "weibo.cn": "weibo", "kemono.su": "kemono", "kemono.party": "kemono",
                  "coomer.su": "coomer", "coomer.party": "coomer",
                  "newgrounds.com": "newgrounds", "behance.net": "behance", "vk.com": "vk", "vk.ru": "vk",
                  "unsplash.com": "unsplash", "patreon.com": "patreon",
                  "rumble.com": "rumble", "nicovideo.jp": "niconico", "soundcloud.com": "soundcloud",
                  "mixcloud.com": "mixcloud",
                  "500px.com": "500px", "cara.app": "cara", "pexels.com": "pexels", "smugmug.com": "smugmug",
                  "plurk.com": "plurk", "boosty.to": "boosty", "facebook.com": "facebook",
                  "bandcamp.com": "bandcamp", "odysee.com": "odysee",
                  **{h: "mastodon" for h in gallery_dl.MASTODON_HOSTS},
                  **{h: "misskey" for h in gallery_dl.MISSKEY}}
BROWSERS = ("firefox", "chrome", "chromium", "brave", "edge")
# In a session error, after the browsers: the optional browser profile.
PROFILE_HINT = ', "profile": "<a browser profile\'s name, optional>"'
SESSION_MODES = ("none", "cookies", "login")
COOKIE_MODES = ("none", "cookies")             # gallery-dl and yt-dlp: a browser's cookies or nothing
ERRORS = ("login_required", "private", "not_found", "rate_limited", "missing", "setup", "generic")

# Under the first media root: posts the Save button got for accounts with no
# folder (save.py). Never a source's folder: a sync would take them for its
# own, and gather moves them out of it.
SAVED = "_saved"

# An Instagram username: letters, digits, dots and underscores, at most 30.
_HANDLE_RE = re.compile(r"[A-Za-z0-9._]{1,30}")
_URL_RE = re.compile(r"(?:https?://)?(?:www\.|m\.)?instagram\.com/([^/?#]+)/?(?:[?#].*)?", re.IGNORECASE)


class Refused(ValueError):
    """A change that cannot be made; the message is for the user."""


class NotSynced(Refused):
    """The account or person is set to Don't sync (nosync.py)."""


NOT_SYNCED = ("{who} is set to Don't sync: FeedVault does not download from it. "
              "Turn Don't sync off on its card or page first")
PROFILE_ONLY = ("{who} is profile only: FeedVault shows it, never downloads from it. "
                "Set its Download to always in its Options first")
NEEDS_TOOL = ("{who} has no downloader: pick a tool and a folder for it first "
              "(its host must be in Settings → Link routing)")


# ---------------------------------------------------------------------------
# Profile links and the routing table
# ---------------------------------------------------------------------------

_HOST_RE = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
# What a profile path may hold: no spaces, quotes, backslashes or controls.
_PATH_RE = re.compile(r"(?:/[A-Za-z0-9._~@%+-]+)+")
URL_MAX = 500
# Path parts that say what kind of page it is, not whose: skipped when
# naming a source's folder.
# Pages that are what their query string says (?v=…, ?list=…, ?q=…): the
# query is dropped, so they are refused rather than saved as a broken link.
_QUERY_PAGES = {"watch", "playlist", "results", "search", "hashtag", "explore"}
_PAGE_WORDS = {"user", "users", "u", "n", "p", "profile", "channel", "c", "en", "ja", "media", "videos", "shorts",
               "streams", "tweets", "with_replies", "likes", "submitted", "posts", "artworks", "illustrations",
               "featured", "playlists", "member", "creator", "artist", "photos", "add", "blog", "view"}
# Profile links whose name is not their first part: a kemono or coomer
# creator (/<service>/user/<id>, the id), a bilibili space (/<id>).
_PROFILE_PATHS = (re.compile(r"/[^/]+/user/([^/]+)(?:/.*)?"),)


def clean_routes(value):
    """A routing table from Settings, or (None, error): {host: tool}, each
    host a lowercase domain name, each tool known; instaloader only for
    instagram.com (it downloads nothing else)."""
    if not isinstance(value, dict) or not value or len(value) > ROUTES_MAX:
        return None, f"routes must map 1 to {ROUTES_MAX} hosts to a tool"
    out = {}
    for host, tool in value.items():
        h = host.strip().lower() if isinstance(host, str) else ""
        if h.startswith("www."):
            h = h[4:]
        if not _HOST_RE.fullmatch(h):
            return None, f"not a host name: {host}"
        if tool not in TOOLS:
            return None, f"{h}: tool must be one of: {', '.join(TOOLS)}"
        if tool == "instaloader" and h != "instagram.com":
            return None, f"{h}: instaloader only downloads from instagram.com"
        out[h] = tool
    return out, None


def routes(cfg):
    """The routing table in use: the config's when it is valid, else the defaults."""
    table, _ = clean_routes(cfg.get("routes")) if cfg.get("routes") is not None else (None, None)
    return table or dict(ROUTES)


def route(host, table):
    """(table host, tool) for a link's host: the longest table entry that
    is the host or a domain it is under; None when there is none."""
    best = None
    for h, tool in table.items():
        if (host == h or host.endswith("." + h)) and (best is None or len(h) > len(best[0])):
            best = (h, tool)
    return best


def parse_url(text, table, any_host=False):
    """(normalized link, table host, tool) for a pasted profile link, else
    (None, error). The link becomes ``https://<host><path>``: lowercase
    host without ``www.``, ``m.`` or ``mobile.``, no login part, port, query or fragment, no
    trailing slash (a tumblr blog's own host, name.tumblr.com, becomes
    tumblr.com/name; a newgrounds, smugmug or bandcamp profile's,
    name.newgrounds.com/art, newgrounds.com/name/art; an odysee channel's
    claim id, @name:3, dropped). Its host must be in the routing table; with
    ``any_host`` (a profile-only source) any site's is taken, one not in the
    table as (its site, NONE)."""
    if not isinstance(text, str):
        return None, "paste a profile link"
    text = text.strip()
    if not text or len(text) > URL_MAX or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in text):
        return None, "paste a profile link"
    if "://" not in text:
        text = "https://" + text
    try:
        u = urlsplit(text)
        port = u.port
    except ValueError:
        return None, "not a link"
    if u.scheme.lower() not in ("http", "https"):
        return None, "only http and https links"
    if u.username is not None or u.password is not None or "@" in u.netloc:
        return None, "a link with a login part is refused"
    if port not in (None, 80, 443):
        return None, "a link with a port is refused"
    host = (u.hostname or "").lower()
    # The same profile under the site's www or mobile host: one target.
    for prefix in ("www.", "m.", "mobile."):
        if host.startswith(prefix):
            host = host[len(prefix):]
            break
    if not _HOST_RE.fullmatch(host):
        return None, "not a link to a website"
    found = route(host, table)
    if found is None and any_host:
        found = (site_of(host), NONE)
    if found is None:
        return None, f"{host} is not in the routing table (Settings → Link routing)"
    path = re.sub(r"/{2,}", "/", u.path).rstrip("/")
    sub = host[:-len(found[0]) - 1] if host.endswith("." + found[0]) else ""
    if not path and found[0] in _SUBDOMAIN_PROFILES and sub and "." not in sub:
        host, path = found[0], "/" + sub         # name.tumblr.com: tumblr.com/name
    elif found[0] in _SUBDOMAIN_PAGES and sub and "." not in sub:
        host, path = found[0], "/" + sub + path  # name.newgrounds.com/art: newgrounds.com/name/art
    if found[0] in _CLAIM_SUFFIX:
        path = _CLAIM_RE.sub(r"\1", path)       # odysee.com/@name:3: odysee.com/@name
    if not path:
        return None, "paste a link to a profile, not to the site's home page"
    if path.rsplit("/", 1)[-1].lower() in _QUERY_PAGES:
        return None, "that is a link to a video, playlist or search, not to a profile"
    if not _PATH_RE.fullmatch(path) or any(p in (".", "..") for p in path.split("/")):
        return None, "the link has characters a profile link does not"
    return (f"https://{host}{path}", found[0], found[1]), None


# Sites where a profile can be its own subdomain (name.tumblr.com).
_SUBDOMAIN_PROFILES = {"tumblr.com"}
# Sites where a profile and its pages are only under its subdomain
# (name.newgrounds.com/art): kept as <site>/<name>/<page>, and given to
# the tool as the subdomain again (sync.subdomain_target).
_SUBDOMAIN_PAGES = {"newgrounds.com", "smugmug.com", "bandcamp.com"}
# Sites whose channel link may end in its claim id (odysee.com/@name:3):
# dropped, as the tool finds the channel by its name alone.
_CLAIM_SUFFIX = {"odysee.com"}
_CLAIM_RE = re.compile(r"^(/@[^/:]+):[0-9a-fA-F]{1,40}(?=/|$)")


def platform_of(table_host):
    return HOST_PLATFORMS.get(table_host) or table_host.split(".")[0]


# Names a country's registry puts sites under (bbc.co.uk): the site is one label more.
_SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "edu", "ne", "or"}


def site_of(host):
    """The site a host not in the routing table is part of, which names its
    platform (platform_of): ``open.spotify.com`` is spotify.com."""
    parts = host.split(".")
    n = 3 if len(parts) > 2 and parts[-2] in _SECOND_LEVEL and len(parts[-1]) == 2 else 2
    return ".".join(parts[-n:])


def profile_handle(url):
    """The profile's name in a link: its first part that is not a page kind
    (``/user/``, ``/media``), without ``@``; else None."""
    path = urlsplit(url).path
    for pattern in _PROFILE_PATHS:
        m = pattern.fullmatch(path)
        if m:
            return m.group(1)
    for part in path.split("/"):
        part = part.lstrip("@")
        if part and part.lower() not in _PAGE_WORDS:
            return part
    return None


def folder_name(url):
    """A folder name for a profile link: its profile name, lowercase (``_name``
    and ``name_`` are other profiles than ``name``); else "profile"."""
    name = re.sub(r"[^a-z0-9._-]+", "_", (profile_handle(url) or "").lower()).strip(".")
    return name[:80] or "profile"


def resolve(text, table, roots, tool=None):
    """What adding a source for a pasted link would make: {tool, platform,
    target, folder}, or raises Refused. An Instagram link with instaloader
    gives the profile name as target; any other tool, the normalized link.
    The folder is ``<first media root>/<platform>/<name>``: the target for
    instaloader, the link's profile name for the others. ``tool`` NONE: a
    profile-only source of any site, the link as target and no folder."""
    parsed, error = parse_url(text, table, any_host=tool == NONE)
    if parsed is None:
        raise Refused(error)
    url, host, tool = parsed[0], parsed[1], NONE if tool == NONE else parsed[2]
    platform = platform_of(host)
    target = url
    if tool == NONE:
        return {"tool": tool, "platform": platform, "target": target, "folder": None}
    if tool == "instaloader":
        target = parse_target("instaloader", url)
        if target is None:
            raise Refused("paste a link to an Instagram profile, not to a post")
    return _resolved(tool, platform, target, roots)


def resolve_name(text, roots):
    """resolve() for an Instagram profile name or @name, with instaloader."""
    target = parse_target("instaloader", text)
    if target is None:
        raise Refused("not an Instagram profile name")
    return _resolved("instaloader", PLATFORM["instaloader"], target, roots)


def default_folder(tool, platform, target, roots):
    """Where a new source's posts go unless another folder is picked:
    ``<first media root>/<platform>/<name>``, the name being instaloader's
    target as it is (a profile name), else the link's (folder_name). None
    for NONE, which downloads nothing."""
    if tool == NONE:
        return None
    if tool == "instaloader":
        return os.path.join(roots[0], platform, target)
    return os.path.join(roots[0], platform, folder_name(target))


def _resolved(tool, platform, target, roots):
    folder = default_folder(tool, platform, target, roots) if roots else None
    if folder and in_saved(folder, roots):
        raise Refused(SAVED_REFUSED.format(folder=folder))
    return {"tool": tool, "platform": platform, "target": target, "folder": folder}


SAVED_REFUSED = ("{folder} is where the Save button keeps posts of accounts that have no folder "
                 f"({SAVED}): a source cannot download into it or a folder inside it; pick another folder")


def in_saved(folder, roots):
    """Whether ``folder`` (symlinks followed) is a media root's ``_saved``
    or inside one. Checked wherever a source's folder is: here when one is
    added, and in sync.py before each run."""
    real = os.path.realpath(folder)
    for r in roots:
        d = os.path.realpath(os.path.join(r, SAVED))
        if real == d or real.startswith(d.rstrip(os.sep) + os.sep):
            return True
    return False


def check_target(tool, target, table):
    """``target`` when it is still a valid stored target for ``tool`` (a
    profile name for instaloader; else a normalized link whose host is in
    the routing table), else None. sync.py checks again before each run."""
    if tool == "instaloader":
        return target if parse_target("instaloader", target) == target else None
    parsed, _ = parse_url(target, table, any_host=tool == NONE)
    return target if parsed is not None and parsed[0] == target else None


def parse_target(tool, text):
    """The target a pasted profile URL, @handle or handle names (lowercase),
    or None when it is not one."""
    if tool != "instaloader" or not isinstance(text, str):
        return None
    text = text.strip()
    m = _URL_RE.fullmatch(text)
    handle = m.group(1) if m else text[1:] if text.startswith("@") else text
    # Pages that are not profiles (/p/<code>, /reel/…, /stories/…).
    if not _HANDLE_RE.fullmatch(handle) or handle.lower() in people._NOT_HANDLES or handle.strip(".") == "":
        return None
    return handle.lower()


def clean_session(value, modes=SESSION_MODES):
    """A session setting, or None when malformed: {"mode": "none"} |
    {"mode": "cookies", "browser": "firefox"}, with an optional "profile"
    (a browser profile's name, browsers.clean_name; null as absent) |
    {"mode": "login", "user": "name"} (instaloader only), among ``modes``.
    FeedVault only passes on the browser's name, the folder of the browser
    profile named (browsers.py) or the user name; the tool reads the
    cookies or its own saved session file, never FeedVault."""
    if not isinstance(value, dict) or value.get("mode") not in modes:
        return None
    mode = value["mode"]
    if set(value) - {"mode", *{"cookies": ("browser", "profile"), "login": ("user",)}.get(mode, ())}:
        return None
    if mode == "cookies":
        if value.get("browser") not in BROWSERS:
            return None
        if value.get("profile") is None:
            return {"mode": mode, "browser": value["browser"]}
        profile = browsers.clean_name(value["browser"], value["profile"])
        return {"mode": mode, "browser": value["browser"], "profile": profile} if profile else None
    if mode == "login":
        user = value.get("user")
        return {"mode": mode, "user": user} if isinstance(user, str) and _HANDLE_RE.fullmatch(user) else None
    return {"mode": "none"}


# ---------------------------------------------------------------------------
# What a source downloads (sync.py turns it into flags)
# ---------------------------------------------------------------------------

# What a source can fetch besides the defaults, by tool and platform, in the
# order shown; the first entry of DEFAULT_CONTENT is what it gets with none
# chosen. gallery-dl only on a profile's own page (its "include" option),
# yt-dlp never: there the link picks it (x.com/name/media, a YouTube tab).
CONTENT = {
    ("instaloader", "instagram"): ("posts", "reels", "stories", "highlights", "tagged"),
    ("gallery-dl", "instagram"): ("posts", "reels", "stories", "highlights", "tagged"),
    ("gallery-dl", "twitter"): ("timeline", "media", "tweets", "with_replies"),
    ("gallery-dl", "bluesky"): ("media", "posts", "replies", "video"),
    ("gallery-dl", "tiktok"): ("posts", "reposts", "stories"),
    ("gallery-dl", "deviantart"): ("gallery", "scraps", "journal", "status"),
    ("gallery-dl", "weibo"): ("feed", "album", "videos", "article"),
    ("gallery-dl", "vsco"): ("gallery", "collection"),
}
DEFAULT_CONTENT = {key: (kinds[0],) for key, kinds in CONTENT.items()}
# A profile's own page on each platform gallery-dl has content choices for
# (the extractors that read "include"), as normalized links have it.
_PROFILE_PAGES = {
    "instagram": re.compile(r"/[A-Za-z0-9._]+"),
    "twitter": re.compile(r"/[A-Za-z0-9_]+"),
    "bluesky": re.compile(r"/profile/[^/]+"),
    "tiktok": re.compile(r"/@[^/]+"),
    "deviantart": re.compile(r"/[A-Za-z0-9_-]+"),
    "weibo": re.compile(r"/(?:u/|n/)?[^/]+"),
    "vsco": re.compile(r"/[A-Za-z0-9_.-]+"),
}
# Instagram shows these to logged-in viewers only.
LOGIN_CONTENT = {"stories", "highlights", "tagged"}
MEDIA = ("all", "images", "videos")
MEDIA_TOOLS = ("instaloader", "gallery-dl")
# instaloader cannot stop after N posts of a profile (its --count only
# applies to hashtags, locations, the feed and saved posts).
FIRST_POSTS_TOOLS = ("gallery-dl", "yt-dlp")
FIRST_POSTS_MAX = 10000
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
# How often the scheduler syncs a source (scheduler.py); off by default.
SCHEDULES = ("off", "hourly", "daily", "weekly")
# Which metadata files a sync writes beside the media (sync.metadata_flags):
# full (the tool's own), slim (instaloader's, slimmed after the run:
# slim.py), none (nothing beside the media; yt-dlp embeds it in the file).
METADATA = {"instaloader": ("full", "slim", "none"), "gallery-dl": ("full", "none"), "yt-dlp": ("full", "none")}
# Whether a source downloads at all (#218): as its platform says
# (Settings → Profile only), always, or never (profile only).
DOWNLOAD = ("platform", "on", "off")
# Last: stored_options applies the keys in this order, and a stored
# schedule wins over the one content's stories would pick.
OPTION_KEYS = ("download", "full_history", "session", "content", "media", "since", "first_posts", "script",
               "metadata", "schedule")
# What a preset (Settings → Presets; a platform's Default and its named
# ones) can set: every option but full history, which is a one-off, and download,
# which Settings → Profile only sets per platform.
DEFAULT_KEYS = OPTION_KEYS[2:]
# A script's id (scripts.py): a file's name without its suffix, or a built-in's.
SCRIPT_ID_RE = re.compile(r"(?:builtin:)?[a-z0-9_-]{1,64}")
LOGIN_REFUSED = ("{kinds} need a logged-in session: choose one for this source, or set one in "
                 "Settings → Tools")
# Every option as a source has it when neither it nor its platform's
# defaults say otherwise.
BUILTIN = {"download": "platform", "full_history": False, "session": None, "content": None, "media": "all", "since": None,
           "first_posts": None, "script": None, "metadata": None, "schedule": "off"}


def choices(tool, platform, target, defaults=False):
    """What the options of a source can be: {content (the kinds it can
    fetch, empty when the link picks), content_default, login (kinds that
    need a logged-in session), media, since, first_posts (whether each can
    be set), metadata (the modes its tool has)}. ``defaults``: a platform's
    download defaults, which offer the kinds of a profile's own page
    whatever the target (a source whose link picks ignores them)."""
    kinds = CONTENT.get((tool, platform), ())
    if tool == "gallery-dl" and kinds and not defaults:
        page = _PROFILE_PAGES[platform]
        if not isinstance(target, str) or not page.fullmatch(urlsplit(target).path):
            kinds = ()
    return {"content": list(kinds), "content_default": list(DEFAULT_CONTENT[(tool, platform)]) if kinds else [],
            "login": [k for k in kinds if platform == "instagram" and k in LOGIN_CONTENT],
            "media": tool in MEDIA_TOOLS, "since": True, "first_posts": tool in FIRST_POSTS_TOOLS,
            "metadata": list(METADATA.get(tool, ("full",)))}


def _since(value):
    """A YYYY-MM-DD date from 1970-01-01 to today, else None."""
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return None
    return value if date(1970, 1, 1) <= day <= date.today() else None


def parse_options(value, base=None, tool="instaloader", platform="instagram", target=None, stories_daily=True,
                  defaults=False):
    """A source's options merged over ``base``: (options, None), or (None,
    error) when ``value`` is malformed or asks for what the source cannot
    do (see choices; ``defaults``: what a platform's defaults can). The
    options:

    - download: platform (as Settings → Profile only says for its
      platform), on or off (profile only: never synced); never on for a
      NONE source, which has no tool to download with (give_tool);
    - full_history: bool, the next sync walks everything instead of
      starting after what is already there;
    - session: null (the tool's setting), else see clean_session (no login
      for gallery-dl and yt-dlp);
    - content: null (the default), else the kinds to fetch, of choices();
      the default alone is stored as null;
    - media: all, images or videos (instaloader and gallery-dl);
    - since: null, or a YYYY-MM-DD date: nothing older is downloaded;
    - first_posts: null, or 1 to 10000: the first sync gets only that many
      of the newest posts (gallery-dl and yt-dlp; not with full_history);
    - script: null (the tool's own command), else the id of a script its
      sync runs instead (scripts.py; whether it exists is checked when it
      runs, and by the API when it is set);
    - metadata: null (the tool's setting), else full, slim (instaloader
      only) or none: which metadata files its syncs write (METADATA);
    - schedule: off, hourly, daily or weekly. Stories last 24 h: content
      that turns them on makes an off schedule daily, unless ``value``
      sends a schedule too (``stories_daily`` False: never)."""
    out = {**BUILTIN, **(base or {})}
    if value is None:
        return out, None
    if not isinstance(value, dict):
        return None, "options must be an object"
    unknown = set(value) - set(OPTION_KEYS)
    if unknown:
        return None, f"unknown option {sorted(unknown)[0]!r}: options are {', '.join(OPTION_KEYS)}"
    can = choices(tool, platform, target, defaults)
    if "download" in value:
        if value["download"] not in DOWNLOAD:
            return None, f"download must be one of: {', '.join(DOWNLOAD)}"
        if value["download"] == "on" and tool == NONE:
            return None, "this profile has no downloader: send a tool and a folder with download on"
        out["download"] = value["download"]
    if "full_history" in value:
        if not isinstance(value["full_history"], bool):
            return None, "full_history must be true or false"
        out["full_history"] = value["full_history"]
    if "session" in value:
        if value["session"] is None:
            out["session"] = None
        else:
            out["session"] = clean_session(value["session"], SESSION_MODES if tool == "instaloader" else COOKIE_MODES)
            if out["session"] is None:
                return None, ('session must be null, { "mode": "none" }, { "mode": "cookies", "browser": '
                              f'{" | ".join(BROWSERS)}{PROFILE_HINT} }}'
                              + (' or { "mode": "login", "user": "<name>" }' if tool == "instaloader" else ""))
    if "content" in value:
        content = value["content"]
        if content is not None:
            if not can["content"]:
                return None, ("this link picks what it downloads (a profile's own page offers a choice)"
                              if tool == "gallery-dl" else f"{tool} downloads what the link lists: pick it "
                                                            "with the link (a YouTube tab, for instance)")
            if not isinstance(content, list) or not content or \
                    any(not isinstance(k, str) or k not in can["content"] for k in content):
                return None, f"content must be a non-empty list of: {', '.join(can['content'])}"
            content = [k for k in can["content"] if k in content]
            if stories_daily and "stories" in content and "stories" not in (out["content"] or ()) \
                    and "schedule" not in value and out["schedule"] == "off":
                out["schedule"] = "daily"
            if content == can["content_default"]:
                content = None
        out["content"] = content
    if "media" in value:
        if value["media"] not in MEDIA:
            return None, f"media must be one of: {', '.join(MEDIA)}"
        if value["media"] != "all" and not can["media"]:
            return None, f"{tool} downloads every video: media must be all"
        out["media"] = value["media"]
    if "since" in value:
        if value["since"] is not None and _since(value["since"]) is None:
            return None, "since must be a date as YYYY-MM-DD, from 1970-01-01 to today"
        out["since"] = value["since"]
    if "first_posts" in value:
        n = value["first_posts"]
        if n is not None:
            if not can["first_posts"]:
                return None, f"{tool} cannot stop after a number of posts: first_posts must be null"
            if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= FIRST_POSTS_MAX:
                return None, f"first_posts must be null or a whole number from 1 to {FIRST_POSTS_MAX}"
        out["first_posts"] = n
    if "script" in value:
        if value["script"] is not None and not (isinstance(value["script"], str)
                                                and SCRIPT_ID_RE.fullmatch(value["script"])):
            return None, "script must be null or a script's id"
        out["script"] = value["script"]
    if "metadata" in value:
        if value["metadata"] is not None and value["metadata"] not in can["metadata"]:
            return None, f"metadata must be null or one of: {', '.join(can['metadata'])}"
        out["metadata"] = value["metadata"]
    if "schedule" in value:
        if value["schedule"] not in SCHEDULES:
            return None, f"schedule must be one of: {', '.join(SCHEDULES)}"
        out["schedule"] = value["schedule"]
    if out["full_history"] and out["first_posts"] is not None:
        return None, "the first sync is either the full history or only the last posts, not both"
    return out, None


def clean_options(value, base=None, tool="instaloader", platform="instagram", target=None, stories_daily=True,
                  defaults=False):
    """parse_options' options, or None when malformed."""
    return parse_options(value, base, tool, platform, target, stories_daily, defaults)[0]


# ---------------------------------------------------------------------------
# Presets: what a source follows
# ---------------------------------------------------------------------------
#
# A source picks a preset of its tool and platform; presets are made in
# Settings → Presets. Each pair always has the Default one: config
# ``source_defaults``: {tool: {platform: {option: value}}}. The named ones
# are beside it, ``source_presets``: {tool: {platform: [{id, name,
# options}]}}. A source stores which it follows and what it sets itself, as
# {"v": 2, "preset": id, option: value, ...} (OVERRIDES):
#
# - a named preset ("preset", one there is): the preset's options over
#   BUILTIN, never over Default; of its own it keeps only ``download`` and
#   ``full_history``;
# - Default (no "preset", or one that is gone, and no option of its own):
#   Default's options over BUILTIN;
# - Custom (options of its own, no preset): its own over Default's.
#
# So a preset changed in Settings reaches every source that follows it, at
# its next sync. Options as stored before (every key, no "v") are read as
# overrides of what differs from BUILTIN.

OVERRIDES = 2                                  # "v" of a source's options as stored now
_PLATFORM_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
# Per source, never a preset's: whether it downloads, and the one-off full history.
OWN_KEYS = ("download", "full_history")
# Beside a source's options, what is not one: the preset it follows, and what
# its first sync left when its "last N" came from a preset (first_synced):
# "floor", the day nothing older is downloaded from, or "first_pending",
# when that sync found no such day and "last N" is for the next one too.
STATE_KEYS = ("preset", "floor", "first_pending")
PRESETS_MAX = 20                               # named presets per tool and platform
PRESET_NAME_MAX = 40
# The names the two choices that are no named preset show under.
PRESET_RESERVED = ("default", "custom", "custom…", "custom...")
_PRESET_ID_RE = re.compile(r"[a-z0-9]{4,16}")


def _checked(block, tool, platform):
    """The options of a preset's block as config.json has it ({option:
    value}), each checked again (it can be edited by hand): one that is
    malformed is left out."""
    out, where = {}, {"tool": tool, "platform": platform, "target": None, "defaults": True}
    for key in DEFAULT_KEYS:
        got = clean_options({key: block[key]}, **where, stories_daily=False) if key in block else None
        if got is not None:
            out[key] = got[key]
    return out


def defaults_of(cfg, tool, platform, memo=None):
    """The Default preset of ``tool`` on ``platform`` ({option: value},
    only those set), each checked again (_checked). ``memo``: a dict a
    caller going through many sources passes to each call."""
    key = ("defaults", tool, platform)
    if memo is not None and key in memo:
        return memo[key]
    block = ((cfg or {}).get("source_defaults") or {})
    block = block.get(tool) if isinstance(block, dict) else None
    block = block.get(platform) if isinstance(block, dict) else None
    out = _checked(block, tool, platform) if isinstance(block, dict) else {}
    if memo is not None:
        memo[key] = out
    return out


def clean_preset_name(value):
    """A preset's name as kept (trimmed, spaces collapsed), or None."""
    if not isinstance(value, str):
        return None
    name = " ".join(value.split())
    if not name or len(name) > PRESET_NAME_MAX or any(ord(c) < 32 or ord(c) == 127 for c in name):
        return None
    return name


def _preset_lists(cfg):
    """config ``source_presets`` as far as it is shaped: {(tool, platform): list}."""
    stored = (cfg or {}).get("source_presets")
    out = {}
    for tool, platforms in (stored.items() if isinstance(stored, dict) else ()):
        if tool not in TOOLS or not isinstance(platforms, dict):
            continue
        for platform, found in platforms.items():
            if isinstance(platform, str) and _PLATFORM_RE.fullmatch(platform) and isinstance(found, list) \
                    and (tool != "instaloader" or platform == PLATFORM[tool]):
                out[(tool, platform)] = found
    return out


def presets_of(cfg, tool, platform, memo=None):
    """The named presets of ``tool`` on ``platform``, in the order made:
    [{id, name, options (only those set)}], each checked again (config.json
    can be edited by hand): one with no proper id or name, or an id seen
    already, is left out, as is any past PRESETS_MAX. ``memo``: as
    defaults_of's."""
    key = ("presets", tool, platform)
    if memo is not None and key in memo:
        return memo[key]
    out, seen = [], set()
    for p in _preset_lists(cfg).get((tool, platform), ()):
        if len(out) >= PRESETS_MAX:
            break
        if not isinstance(p, dict):
            continue
        pid, name = p.get("id"), clean_preset_name(p.get("name"))
        if not isinstance(pid, str) or not _PRESET_ID_RE.fullmatch(pid) or pid in seen or name is None:
            continue
        seen.add(pid)
        options = p.get("options")
        out.append({"id": pid, "name": name, "options": _checked(options if isinstance(options, dict) else {},
                                                                  tool, platform)})
    if memo is not None:
        memo[key] = out
    return out


def find_preset(cfg, pid):
    """(tool, platform, preset) of the named preset with id ``pid``, else None."""
    if not isinstance(pid, str):
        return None
    for tool, platform in _preset_lists(cfg):
        for p in presets_of(cfg, tool, platform):
            if p["id"] == pid:
                return tool, platform, p
    return None


def preset_public(tool, platform, preset):
    """A named preset as the API gives it: its options are BUILTIN with
    its own over them, ``set`` names those."""
    return {"id": preset["id"], "name": preset["name"], "tool": tool, "platform": platform,
            "options": {**{k: BUILTIN[k] for k in DEFAULT_KEYS}, **preset["options"]}, "set": sorted(preset["options"])}


def _clean_block(block, tool, platform):
    """What a preset's options sent to the API ({option: value}) keep, or
    (None, error): each checked as a source's, for what its tool can do on
    its platform; one equal to BUILTIN is not kept."""
    if not isinstance(block, dict):
        return None, "send { option: value }"
    if set(block) - set(DEFAULT_KEYS):
        return None, f"a preset's options are {', '.join(DEFAULT_KEYS)}"
    options, error = parse_options(block, tool=tool, platform=platform, stories_daily=False, defaults=True)
    if error:
        return None, error
    return {k: options[k] for k in DEFAULT_KEYS if k in block and options[k] != BUILTIN[k]}, None


def _preset_pair(tool, platform):
    """Why ``tool`` on ``platform`` can have no preset, else None."""
    if tool not in TOOLS:
        return f"tool must be one of: {', '.join(TOOLS)}"
    if not isinstance(platform, str) or not _PLATFORM_RE.fullmatch(platform) \
            or (tool == "instaloader" and platform != PLATFORM[tool]):
        return f"{tool}: not a platform it downloads from: {str(platform)[:64]}"
    return None


def _preset_name(cfg, tool, platform, value, exclude=None):
    """(name, None) for a preset of the pair named ``value``, or (None,
    error): 1 to PRESET_NAME_MAX characters, not Default's or Custom's, and
    not another preset's of the pair (``exclude``: its own id)."""
    name = clean_preset_name(value)
    if name is None:
        return None, f"name must be 1 to {PRESET_NAME_MAX} characters"
    if name.casefold() in PRESET_RESERVED:
        return None, f"{name} is not a name a preset can have"
    if any(p["id"] != exclude and p["name"].casefold() == name.casefold() for p in presets_of(cfg, tool, platform)):
        return None, f"there is already a preset named {name} for {platform} ({tool})"
    return name, None


def _with_presets(cfg, tool, platform, presets):
    """config ``source_presets`` with the pair's list replaced (an empty
    one removed); the other pairs stay as config.json has them."""
    stored = cfg.get("source_presets")
    out = {t: dict(p) for t, p in stored.items() if isinstance(p, dict)} if isinstance(stored, dict) else {}
    if presets:
        out.setdefault(tool, {})[platform] = presets
    else:
        out.get(tool, {}).pop(platform, None)
    return {t: p for t, p in out.items() if p}


def add_preset(cfg, tool, platform, name, options):
    """A new named preset: (config ``source_presets`` with it, the preset),
    or (None, error). ``options``: {option: value}, None for none (BUILTIN).
    Its id is new in the whole config."""
    error = _preset_pair(tool, platform)
    if error:
        return None, error
    name, error = _preset_name(cfg, tool, platform, name)
    if error:
        return None, error
    kept, error = _clean_block({} if options is None else options, tool, platform)
    if error:
        return None, f"{tool} {platform}: {error}"
    there = presets_of(cfg, tool, platform)
    if len(there) >= PRESETS_MAX:
        return None, f"{platform} ({tool}) has {PRESETS_MAX} presets already: delete one first"
    taken = {p["id"] for pair in _preset_lists(cfg) for p in presets_of(cfg, *pair)}
    pid = secrets.token_hex(3)
    while pid in taken:
        pid = secrets.token_hex(3)
    preset = {"id": pid, "name": name, "options": kept}
    return _with_presets(cfg, tool, platform, [*there, preset]), preset


def change_preset(cfg, pid, name=None, options=None):
    """A named preset renamed and/or with other options (each None: as it
    is): (config ``source_presets`` with it, (tool, platform, preset)), or
    (None, error); (None, None) when there is none with that id."""
    found = find_preset(cfg, pid)
    if found is None:
        return None, None
    tool, platform, preset = found
    if name is not None:
        name, error = _preset_name(cfg, tool, platform, name, exclude=pid)
        if error:
            return None, error
    if options is not None:
        options, error = _clean_block(options, tool, platform)
        if error:
            return None, f"{tool} {platform}: {error}"
    new = {"id": pid, "name": preset["name"] if name is None else name,
           "options": preset["options"] if options is None else options}
    return _with_presets(cfg, tool, platform, [new if p["id"] == pid else p
                                               for p in presets_of(cfg, tool, platform)]), (tool, platform, new)


def remove_preset(cfg, pid):
    """config ``source_presets`` without the named preset ``pid``, or None
    when there is none. The sources that follow it read as Default from
    then on (_resolve); unfollow() takes its id off them."""
    found = find_preset(cfg, pid)
    if found is None:
        return None
    tool, platform, _ = found
    return _with_presets(cfg, tool, platform, [p for p in presets_of(cfg, tool, platform) if p["id"] != pid])


def unfollow(conn, pid):
    """Take a deleted preset's id off the sources that stored it: they
    follow Default. Returns how many."""
    with conn:
        return conn.execute(
            "UPDATE sources SET options = json_remove(options, '$.preset') WHERE json_valid(options) "
            "AND json_type(options) = 'object' AND json_extract(options, '$.preset') = ?", (pid,)).rowcount


def clean_defaults(value, current=None):
    """The Default presets from POST /api/config ({tool: {platform:
    {option: value}}}), merged over ``current`` per tool and platform (a
    platform sent replaces its block; null or {} removes it), or (None,
    error). An option equal to BUILTIN is not kept: no default."""
    if not isinstance(value, dict) or set(value) - set(TOOLS):
        return None, f"source_defaults must be {{ tool: {{ platform: {{ option: value }} }} }}, tools: {', '.join(TOOLS)}"
    out = {t: dict(p) for t, p in (current or {}).items() if t in TOOLS and isinstance(p, dict)}
    for tool, platforms in value.items():
        if not isinstance(platforms, dict) or len(platforms) > ROUTES_MAX:
            return None, f"{tool}: send {{ platform: {{ option: value }} }}"
        for platform, block in platforms.items():
            if not isinstance(platform, str) or not _PLATFORM_RE.fullmatch(platform) \
                    or (tool == "instaloader" and platform != PLATFORM[tool]):
                return None, f"{tool}: not a platform it downloads from: {str(platform)[:64]}"
            if block is None or block == {}:
                out.get(tool, {}).pop(platform, None)
                continue
            kept, error = _clean_block(block, tool, platform)
            if error:
                return None, f"{tool} {platform}: {error}"
            if kept:
                out.setdefault(tool, {})[platform] = kept
            else:
                out.get(tool, {}).pop(platform, None)
    return {t: p for t, p in out.items() if p}, None


def _stored(src):
    """What a source row stores, as stored (unchecked): its overrides
    ({option: value}) and, beside them, STATE_KEYS (the preset it follows,
    what its first sync left). Options stored before overrides (no "v")
    keep what differs from BUILTIN; anything else is inherited."""
    try:
        stored = json.loads(src["options"] or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(stored, dict):
        return {}
    if stored.get("v") == OVERRIDES:
        return {k: v for k, v in stored.items() if k in OPTION_KEYS or k in STATE_KEYS}
    return {k: v for k, v in stored.items() if k in OPTION_KEYS and v != BUILTIN[k]}


def synced_ok(src):
    """Whether a sync of the source has worked (ended done) once: a failed
    or cancelled first sync leaves it a first sync, for "last N". A row
    synced with no result state stored (from before results were kept, or
    one edited by hand) counts as synced: an established source."""
    if src["last_sync_at"] is None:
        return False
    result = last_result(src)
    if not isinstance((result or {}).get("state"), str):
        return True
    return health.public(result, src["last_sync_at"], 0)["ok_at"] is not None


def _resolve(src, stored, cfg, memo=None):
    """(options, overridden keys, preset): what a source with ``stored``
    (_stored) downloads, option by option, each checked again (a malformed
    value is skipped), and the named preset it follows ({id, name,
    options}; None for Default or Custom). Following a named preset: its
    options over BUILTIN, the source's own being only OWN_KEYS. Else its
    own over Default's over BUILTIN. Of a preset, only what the source can
    have: its kinds (none when its link picks), and "last N" only before
    its first sync (it is for that one; or again, "first_pending") and
    never with full history. Its floor ("floor"), when it sets no date
    itself, is the least its date can be. ``memo``: as defaults_of's."""
    tool, platform = src["tool"], src["platform"]
    where = {"tool": tool, "platform": platform, "target": src["target"]}
    out = clean_options(None, **where)
    pid = stored.get("preset")
    # An id with no preset behind it (deleted, a hand-edited file): Default.
    preset = next((p for p in presets_of(cfg, tool, platform, memo) if p["id"] == pid), None) \
        if isinstance(pid, str) else None
    base = preset["options"] if preset else defaults_of(cfg, tool, platform, memo)
    can = choices(**where)
    overridden = []
    for key in OPTION_KEYS:
        if key in stored and (preset is None or key in OWN_KEYS):
            got = clean_options({key: stored[key]}, out, **where, stories_daily=False)
            if got is not None:
                out = got
                overridden.append(key)
                continue
        if key not in base:
            continue
        if key == "content" and not can["content"]:
            continue
        if key == "first_posts" and (out["full_history"]
                                     or (stored.get("first_pending") is not True and synced_ok(src))):
            continue
        out = clean_options({key: base[key]}, out, **where, stories_daily=False) or out
    floor = _since(stored.get("floor"))
    if floor and "since" not in overridden and (out["since"] is None or floor > out["since"]):
        out = {**out, "since": floor}
    return out, overridden, preset


def stored_options(src, cfg=None):
    """A stored source's options as its syncs use them (_resolve): the
    preset it follows, else its overrides over Default (``cfg``: the
    config, read when not given), else BUILTIN; each checked again one by
    one, a malformed value skipped (sources.json can be edited by hand).
    A source stored without a schedule has its preset's: its stories do
    not pick one."""
    return _resolve(src, _stored(src), cfg if cfg is not None else config.load())[0]


def _state(stored):
    return {k: v for k, v in stored.items() if k in STATE_KEYS}


def inherited(src, cfg=None, memo=None):
    """What a source's options would be with no overrides: what each
    option it does not set follows (the preset it follows, else Default)."""
    return _resolve(src, _state(_stored(src)), cfg if cfg is not None else config.load(), memo)[0]


def overridden(src, cfg=None):
    """The options a source sets itself (valid ones), in OPTION_KEYS order."""
    return _resolve(src, _stored(src), cfg if cfg is not None else config.load())[1]


def is_custom(overrides, preset):
    """Whether a source with those overrides (_resolve's), following
    ``preset``, is Custom: it follows no named preset and sets an option a
    preset has (not only OWN_KEYS)."""
    return preset is None and any(k not in OWN_KEYS for k in overrides)


def following(src, pid, cfg, own=None):
    """The options ``src`` (a row, or new_row) would have following the
    preset ``pid`` (None: Default) with no option of its own but OWN_KEYS,
    as stored or as ``own`` ({download, full_history}, checked) has them. A
    full history asked for drops its floor (it is to walk everything)."""
    stored = _stored(src)
    kept = {**{k: v for k, v in stored.items() if k in OWN_KEYS or k in ("floor", "first_pending")}, **(own or {})}
    if kept.get("full_history") is True:
        kept.pop("floor", None)
    return _resolve(src, {**kept, **({"preset": pid} if pid else {})}, cfg)[0]


def overrides_of(options, base):
    """The options to store for a source: those of ``options`` that differ
    from ``base`` (what it would inherit), as stored ({"v": 2, ...})."""
    return {"v": OVERRIDES, **{k: options[k] for k in OPTION_KEYS if k in options and options[k] != base[k]}}


DEFAULT_PAIRS = (("instaloader", "instagram"), ("gallery-dl", "twitter"), ("gallery-dl", "bluesky"),
                 ("gallery-dl", "tiktok"), ("gallery-dl", "instagram"), ("yt-dlp", "youtube"), ("yt-dlp", "tiktok"))


def default_blocks(conn, cfg):
    """The (tool, platform) pairs Settings → Presets shows: those the
    routing table routes to, those of a source, those with a preset set;
    each with its choices, its Default preset (BUILTIN with what it sets
    over it), its named presets, and how many sources follow each or are
    Custom."""
    table = routes(cfg)
    # Those a link can be routed to either way (Settings → Link routing)
    # are always there, so a platform's presets can be made before it is.
    pairs = set(DEFAULT_PAIRS)
    pairs |= {(tool, PLATFORM.get(tool) or platform_of(host)) for host, tool in table.items()}
    rows = conn.execute("SELECT * FROM sources").fetchall()
    pairs |= {(r["tool"], r["platform"]) for r in rows if r["tool"] in TOOLS}
    stored = (cfg.get("source_defaults") or {}) if isinstance(cfg.get("source_defaults"), dict) else {}
    pairs |= {(t, p) for t, ps in stored.items() if t in TOOLS and isinstance(ps, dict) for p in ps
              if isinstance(p, str) and _PLATFORM_RE.fullmatch(p)}
    pairs |= set(_preset_lists(cfg))
    memo, counts = {}, {}                      # counts: (tool, platform, preset id | None | "custom") -> sources
    for r in rows:
        _, own, preset = _resolve(r, _stored(r), cfg, memo)
        k = (r["tool"], r["platform"], "custom" if is_custom(own, preset) else preset and preset["id"])
        counts[k] = counts.get(k, 0) + 1
    out = []
    for tool, platform in sorted(pairs, key=lambda p: (TOOLS.index(p[0]), p[1])):
        if tool == "instaloader" and platform != PLATFORM[tool]:
            continue
        set_ = defaults_of(cfg, tool, platform, memo)
        out.append({"tool": tool, "platform": platform,
                    "choices": choices(tool, platform, None, defaults=True),
                    "defaults": {**{k: BUILTIN[k] for k in DEFAULT_KEYS}, **set_}, "set": sorted(set_),
                    "sources": sum(1 for r in rows if (r["tool"], r["platform"]) == (tool, platform)),
                    # How many follow Default, set their own (Custom), or follow each named preset.
                    "default_sources": counts.get((tool, platform, None), 0),
                    "custom": counts.get((tool, platform, "custom"), 0),
                    "presets": [{**preset_public(tool, platform, p), "sources": counts.get((tool, platform, p["id"]), 0)}
                                for p in presets_of(cfg, tool, platform, memo)]})
    return out


def login_refused(options, platform, session):
    """The message refusing what ``options`` fetch when it needs a login
    that ``session`` (the one a sync would use) is not, else None."""
    need = [k for k in (options["content"] or ()) if platform == "instagram" and k in LOGIN_CONTENT]
    if not need or session["mode"] != "none":
        return None
    return LOGIN_REFUSED.format(kinds=", ".join(need).capitalize())


# ---------------------------------------------------------------------------
# Profile only (#218): shown as theirs, never downloaded
# ---------------------------------------------------------------------------
#
# config ``profile_only_platforms``: [platform, ...], set in Settings →
# Profile only. A source's ``download`` option "platform" follows it.

PLATFORMS_MAX = ROUTES_MAX


def clean_platforms(value):
    """The profile-only platforms from POST /api/config, or (None, error):
    a list of platform names (as sources have them: lowercase), sorted,
    each once."""
    if not isinstance(value, list) or len(value) > PLATFORMS_MAX:
        return None, f"profile_only_platforms must be a list of at most {PLATFORMS_MAX} platforms"
    out = set()
    for p in value:
        if not isinstance(p, str) or not _PLATFORM_RE.fullmatch(p.strip().lower()):
            return None, f"not a platform: {str(p)[:64]}"
        out.add(p.strip().lower())
    return sorted(out), None


def profile_only_platforms(cfg=None):
    """The platforms whose sources are profile only unless they say
    otherwise: the config's, each checked again (config.json can be edited
    by hand)."""
    value = (cfg if cfg is not None else config.load()).get("profile_only_platforms")
    if not isinstance(value, list):
        return []
    return sorted({p for p in value if isinstance(p, str) and _PLATFORM_RE.fullmatch(p)})


def known_platforms(conn, cfg):
    """The platforms Settings → Profile only offers: those the routing
    table routes to, those of a source, those listed already."""
    found = {platform_of(h) for h in routes(cfg)} | {PLATFORM["instaloader"]}
    found |= {r[0] for r in conn.execute("SELECT DISTINCT platform FROM sources")}
    return sorted(found | set(profile_only_platforms(cfg)))


def wants_download(platform, options, cfg=None):
    """Whether a source with ``options`` on ``platform`` is to download:
    its download option, "platform" as Settings lists the platform."""
    d = options.get("download", "platform")
    return d == "on" or (d == "platform" and platform not in profile_only_platforms(cfg))


def profile_only(src, cfg=None, options=None):
    """Whether a source row is profile only: shown, never synced (no job,
    no folder made). A NONE source always is; any other as its download
    option says (wants_download). ``options``: its stored_options, when
    the caller has them."""
    if src["tool"] == NONE:
        return True
    cfg = cfg if cfg is not None else config.load()
    return not wants_download(src["platform"], options or stored_options(src, cfg), cfg)


def profile_only_error(conn, row, accounts=None):
    """PROFILE_ONLY (NEEDS_TOOL for a NONE source wanting to download),
    naming the source's person or account."""
    accounts = accounts if accounts is not None else db.accounts(conn)
    key, person = _owner(conn, row, accounts)
    if person is not None:
        who = person["name"]
    elif key is not None and accounts.get(key):
        who = f"@{accounts[key]['handle'] or key[1]}"
    else:
        who = f"@{row['target']}" if row["tool"] == "instaloader" else row["target"]
    return (NEEDS_TOOL if row["tool"] == NONE else PROFILE_ONLY).format(who=who)


def inside_root(folder, roots, real_roots=None):
    """``folder`` normalized, when it resolves (symlinks followed) inside a
    media root or to one, else None. It need not exist yet. Kept unresolved,
    as the scanner sees it under the root. ``real_roots``: the roots
    resolved already (os.path.realpath), by a caller asking for many
    folders: an lstat per path component each, a round trip on a FUSE mount."""
    if not isinstance(folder, str) or not os.path.isabs(folder) or "\0" in folder:
        return None
    real = os.path.realpath(folder)
    for rr in (real_roots if real_roots is not None else map(os.path.realpath, roots)):
        if real == rr or real.startswith(rr.rstrip(os.sep) + os.sep):
            return os.path.normpath(folder)
    return None


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------

def _owner(conn, row, accounts):
    """(account key or None, person {id, name} or None) of a source row."""
    key = None
    if row["author_id"] is not None:
        key = people.canonical(conn, row["platform"], row["author_id"])
        a = accounts.get(key)
        if a and a["person"]:
            return key, a["person"]
    if row["person_id"] is not None:
        p = conn.execute("SELECT id, name FROM people WHERE id = ?", (row["person_id"],)).fetchone()
        if p:
            return key, {"id": p["id"], "name": p["name"]}
    return key, None


def _sync_owner(conn, row, accounts, cache=None):
    """_owner, for Don't sync: a source not tied to an account yet
    stands for the account create() found for it
    (_first_sync_account), and that account's person when it has no person
    of its own. ``cache``: one dict a caller going through many sources
    passes to each call (see _first_sync_account)."""
    key, person = _owner(conn, row, accounts)
    if key is None and row["author_id"] is None:
        key = _first_sync_account(conn, row, accounts, {} if cache is None else cache)
        if key is not None and person is None:
            person = (accounts.get(key) or {}).get("person")
    return key, person


def _first_sync_account(conn, row, accounts, cache):
    """The account a source not tied to one yet stands for, as create()
    finds it: its folder's (_folder_account), else the one with its link's
    handle (_handle_account), so one whose folder is still empty counts too.
    ``cache`` keeps the media roots (read once) and each answer, so going
    through every source costs one lookup per folder."""
    if "roots" not in cache:
        cache["roots"] = config.load()["media_roots"]
    if "real_roots" not in cache:
        cache["real_roots"] = [os.path.realpath(r) for r in cache["roots"]]
    roots = cache["roots"]
    platform, tool, target = row["platform"], row["tool"], row["target"]
    k = ("first-sync", platform, tool, row["folder"], target)
    if k not in cache:
        real = inside_root(row["folder"], roots, cache["real_roots"]) if row["folder"] else None
        key = _folder_account(conn, platform, real, roots, accounts) if real else None
        if key is None:
            key = _handle_account(conn, platform, target if tool == "instaloader" else profile_handle(target),
                                  accounts)
        cache[k] = key
    return cache[k]


def not_synced(conn, row, accounts=None, flags=None, cache=None):
    """Whether a source row is not synced: its account (before it has one,
    the one create() found for it), the person it shows with, or the
    person it was added to, is set to Don't sync (nosync.py). ``accounts``,
    ``flags`` (nosync.flags) and ``cache`` (_sync_owner): read once by a
    caller going through many."""
    accounts = accounts if accounts is not None else db.accounts(conn)
    keys, pids = flags if flags is not None else nosync.flags(conn)
    key, person = _sync_owner(conn, row, accounts, cache)
    if key is not None and key in keys:
        return True
    if row["author_id"] is not None and (row["platform"], row["author_id"]) in keys:
        return True
    if row["person_id"] is not None and row["person_id"] in pids:
        return True
    return person is not None and person["id"] in pids


def not_synced_error(conn, row, accounts=None):
    """NOT_SYNCED for a source row, naming its person or account."""
    accounts = accounts if accounts is not None else db.accounts(conn)
    key, person = _sync_owner(conn, row, accounts)
    pids = nosync.flags(conn)[1]
    if row["person_id"] is not None and row["person_id"] in pids and (person is None or person["id"] not in pids):
        p = conn.execute("SELECT id, name FROM people WHERE id = ?", (row["person_id"],)).fetchone()
        person = {"id": p["id"], "name": p["name"]} if p else person
    if person is not None:
        who = person["name"]
    elif key is not None and accounts.get(key):
        who = f"@{accounts[key]['handle'] or key[1]}"
    else:
        who = "Its account"
    return NOT_SYNCED.format(who=who)


def _public(conn, row, accounts, active, cfg=None, flags=None, cache=None):
    key, person = _owner(conn, row, accounts)
    result = last_result(row)
    job = active.get(row["id"])
    cfg = cfg if cfg is not None else config.load()
    options, overrides, preset = _resolve(row, _stored(row), cfg, cache)
    only = profile_only(row, cfg, options)
    return {
        "id": row["id"], "tool": row["tool"], "platform": row["platform"], "target": row["target"],
        "url": row["target"] if row["tool"] != "instaloader" else db.profile_url(row["platform"], row["target"]),
        "folder": row["folder"],
        "account": {"platform": key[0], "id": key[1]} if key else None,
        "person": person,
        "options": options,
        # The named preset it follows (null: Default, or Custom), whether
        # it is Custom, and the named ones it can follow instead.
        "preset": {"id": preset["id"], "name": preset["name"]} if preset else None,
        "custom": is_custom(overrides, preset),
        "presets": [{"id": p["id"], "name": p["name"]} for p in presets_of(cfg, row["tool"], row["platform"], cache)],
        # The options it sets itself; any other follows "defaults": what
        # it inherits (the preset it follows, else Default, else BUILTIN).
        "overrides": overrides,
        "defaults": inherited(row, cfg, cache),
        "choices": choices(row["tool"], row["platform"], row["target"]),
        "created_at": row["created_at"], "last_sync_at": row["last_sync_at"],
        "last_job_id": row["last_job_id"],
        "synced": synced_ok(row),
        "last_result": result,
        "health": health.public(result, row["last_sync_at"], failures(result), row["target"]),
        "job": job,
        # Its account or person is set to Don't sync: kept, never synced.
        "no_sync": not_synced(conn, row, accounts, flags, cache),
        # Shown as theirs, never synced (#218); one with no tool that is
        # to download (its download option or its platform's) needs a tool
        # and a folder first (give_tool).
        "profile_only": only,
        "needs_tool": row["tool"] == NONE and wants_download(row["platform"], options, cfg),
        # Its platform is in Settings → Profile only: what download "platform" means for it.
        "platform_profile_only": row["platform"] in profile_only_platforms(cfg),
    }


def get(conn, sid, active=None):
    row = conn.execute("SELECT * FROM sources WHERE id = ?", (sid,)).fetchone() if 0 <= sid < 2**53 else None
    return _public(conn, row, db.accounts(conn), active or {}, flags=nosync.flags(conn)) if row else None


def row(conn, sid):
    return conn.execute("SELECT * FROM sources WHERE id = ?", (sid,)).fetchone() if 0 <= sid < 2**53 else None


def listing(conn, roots, active=None):
    """Every source, by target, and the folders that could be one."""
    # The rows without bytes: no source shows them, and adding them up again
    # after a write to the posts is a third of the accounts' cost.
    accounts, cfg, flags = db._accounts(conn, sizes=False), config.load(), nosync.flags(conn)
    cache = {"roots": cfg["media_roots"]}
    rows = conn.execute("SELECT * FROM sources ORDER BY target, tool").fetchall()
    return {"sources": [_public(conn, r, accounts, active or {}, cfg, flags, cache) for r in rows],
            "suggestions": suggestions(conn, roots)}


def of_person(conn, pid):
    """The ids of a person's sources, as listing() shows them (sources._owner)."""
    accounts = db.accounts(conn)
    return [r["id"] for r in conn.execute("SELECT * FROM sources ORDER BY target, tool").fetchall()
            if (_owner(conn, r, accounts)[1] or {}).get("id") == pid]


def of_account(conn, platform, author_id):
    """The ids of the sources of an account (canonical, or an alias of it),
    a source not tied to an account yet counted as create() found it (_sync_owner)."""
    key = people.canonical(conn, platform, author_id)
    accounts, cache = db.accounts(conn), {}
    return [r["id"] for r in conn.execute("SELECT * FROM sources WHERE platform = ? ORDER BY target, tool",
                                          (platform,)).fetchall()
            if _sync_owner(conn, r, accounts, cache)[0] == key]


def of_person_all(conn, pid):
    """The ids of the sources Don't sync set on a person stops (not_synced):
    of_person's, those added to them whose account is someone else's, and
    those not tied to an account yet whose account (_sync_owner) is theirs."""
    accounts, cache = db.accounts(conn), {}
    return [r["id"] for r in conn.execute("SELECT * FROM sources ORDER BY target, tool").fetchall()
            if r["person_id"] == pid or (_sync_owner(conn, r, accounts, cache)[1] or {}).get("id") == pid]


def account_folder(conn, platform, author_id, roots):
    """The folder holding the account's instaloader posts (aliases included),
    the one with the most, or None: a folder right under a media root, or
    right under the platform's there (``<root>/instagram/<name>``)."""
    clause, args = db.post_filter(platform=platform, author=author_id)
    counts = {}
    for (path,) in conn.execute(f"SELECT p.meta_path {db._FROM} {clause} AND p.tool LIKE 'instaloader%'", args):
        top = _top(path, roots)
        if top and os.path.basename(top).lower() == platform:
            top = _top(path, [top]) or top
        if top:
            counts[top] = counts.get(top, 0) + 1
    return max(counts, key=lambda f: (counts[f], f)) if counts else None


def _top(path, roots):
    """The folder right under a media root that holds ``path``, or None."""
    for r in roots:
        r = r.rstrip(os.sep)
        if path.startswith(r + os.sep):
            first = path[len(r) + 1:].split(os.sep, 1)
            return os.path.join(r, first[0]) if len(first) == 2 else None
    return None


# A folder whose posts are this much one account's is that account's own
# folder; a folder holding one is never another account's.
OWN_SHARE = 0.9


def _under_root(folder, roots):
    """The media root ``folder`` is strictly inside, or None."""
    for r in roots:
        r = r.rstrip(os.sep)
        if folder.startswith(r + os.sep):
            return r
    return None


def _folder_counts(conn, rows, roots, accounts):
    """From ``rows`` of (platform, author id, folder, posts, instaloader
    posts), each folder's posts by account (canonical): right in it, under
    it (itself included), and instaloader's under it. Folders inside a media
    root only: posts right in a root are in no folder."""
    direct, under, insta = {}, {}, {}
    alias = db.aliases(conn)                   # people.canonical, without a _memo call per row
    # Per folder as stored: (folder, the folders holding it up to its root's
    # child), or None outside every root. Folders hold many accounts' rows.
    paths = {}
    for platform, aid, stored, n, ni in rows:
        p = paths.get(stored, False)
        if p is False:
            folder = stored.rstrip(os.sep)
            root = _under_root(folder, roots)
            if root is None:
                p = None
            else:
                parts = folder[len(root) + 1:].split(os.sep)
                p = (folder, [os.path.join(root, *parts[:i]) for i in range(1, len(parts) + 1)])
            paths[stored] = p
        if p is None:
            continue
        target = alias.get((platform, aid))
        key = (platform, target) if target is not None else (platform, aid)
        if key not in accounts:
            continue
        folder, holding = p
        # Each table: {folder: {key: posts}}, a count of 0 never added.
        if n:
            c = direct.get(folder)
            if c is None:
                c = direct[folder] = {}
            c[key] = c.get(key, 0) + n
        for f in holding:
            if n:
                c = under.get(f)
                if c is None:
                    c = under[f] = {}
                c[key] = c.get(key, 0) + n
            if ni:
                c = insta.get(f)
                if c is None:
                    c = insta[f] = {}
                c[key] = c.get(key, 0) + ni
    return direct, under, insta


def _main(counts):
    return max(counts, key=lambda k: (counts[k], k))


def _own_folders(direct, under):
    """{folder: account key} of the folders that are one account's own, as
    the tools lay them out (``<root>/<platform>/<name>``, instaloader's
    ``<root>/<name>`` of older libraries, or wherever a source was pointed):
    posts right in it, most of them that account's, most of the posts under
    it that account's, and no folder under it that is nearly all
    (OWN_SHARE) another account's. A platform folder (``<root>/instagram``
    with a folder per account) is never one: it has no posts of its own, or
    holds other accounts' folders. Of an account's nested folders (a
    profile's highlight subfolders) only the topmost is kept."""
    holds = {}                                 # folder -> accounts with a folder under it
    for f, c in under.items():
        k = _main(c)
        if c[k] >= OWN_SHARE * sum(c.values()):
            p = os.path.dirname(f)
            while p in under:
                holds.setdefault(p, set()).add(k)
                p = os.path.dirname(p)
    own = {}
    for f, c in direct.items():
        k = _main(c)
        if under[f][k] * 2 > sum(under[f].values()) and not holds.get(f, set()) - {k}:
            own[f] = k

    def nested(f, k):
        p = os.path.dirname(f)
        while p in under:
            if own.get(p) == k:
                return True
            p = os.path.dirname(p)
        return False
    return {f: k for f, k in own.items() if not nested(f, k)}


# Posts by account and folder (meta_path up to its last "/"), and how many
# of them instaloader's: account_folders, kept by triggers on posts
# (db._migrate_39). A folder ends with "/", so a prefix ending with "/" is
# the folder's exactly when it is its posts' meta_path's.
_BY_FOLDER = "SELECT platform, author_id, folder, n, ni FROM account_folders WHERE 1"


def _as_indexed(folder, roots):
    """``folder`` with symlinks followed, as the scanner sees it under its
    media root (posts are indexed by those paths), else as given."""
    real = os.path.realpath(folder)
    for r in roots:
        rr = os.path.realpath(r)
        if real == rr or real.startswith(rr.rstrip(os.sep) + os.sep):
            return os.path.normpath(os.path.join(r, os.path.relpath(real, rr)))
    return os.path.normpath(folder)


def folder_owners(conn, folder, roots):
    """The accounts (canonical keys) with their own folder (_own_folders) at
    ``folder`` or under it, symlinks followed."""
    prefix = _as_indexed(folder, roots).rstrip(os.sep) + os.sep
    rows = conn.execute(_BY_FOLDER + " AND substr(folder, 1, ?) = ?", (len(prefix), prefix)).fetchall()
    direct, under, _ = _folder_counts(conn, rows, roots, db.accounts(conn))
    return set(_own_folders(direct, under).values())


def platform_folder(folder, roots, table):
    """Whether ``folder`` is right under a media root and named after a
    platform or a tool (``<root>/instagram``, ``<root>/gallery-dl``): where
    each account gets its own folder, not one account's. Symlinks followed."""
    folder = _as_indexed(folder, roots)
    names = {*HOST_PLATFORMS.values(), *(platform_of(h) for h in table), *TOOLS}
    return (os.path.dirname(folder) in {os.path.normpath(r) for r in roots}
            and os.path.basename(folder).lower() in names)


def _taken(folder, taken):
    """Whether ``folder`` is one of ``taken`` (a set of folders, no
    trailing separator) or under one: the same as testing each with
    ``folder == t or folder.startswith(t + os.sep)``, a lookup per
    separator in ``folder`` instead of a test per source."""
    if folder in taken:
        return True
    i = folder.find(os.sep)
    while i >= 0:
        if folder[:i] in taken:
            return True
        i = folder.find(os.sep, i + 1)
    return False


def suggestions(conn, roots):
    """Profile folders with instaloader posts and no source yet, offered as
    sources for the user to confirm (never created on their own): one per
    account, its own folder (_own_folders: never one holding other accounts'
    folders, never _saved) with the most of its instaloader posts, counted;
    as target the account's current handle (else the folder's name). Only
    metadata names a handle reliably: for an account known from file names
    alone (its id is the folder's name, not a number), the folder's name is
    the target, as a stray file named after someone else would set its handle.
    None for an account, or a person, set to Don't sync (nosync.py)."""
    def compute(conn):
        accounts = db._accounts(conn, sizes=False)     # no bytes: those read every media row
        off = nosync.flags(conn)[0]
        taken = {r[0].rstrip(os.sep) for r in conn.execute("SELECT folder FROM sources WHERE folder != ''")}
        taken_targets = {r[0] for r in conn.execute("SELECT target FROM sources WHERE tool = 'instaloader'")}
        # Posts in _saved left out, or they could stand for an account's folder.
        saved = [os.path.join(r.rstrip(os.sep), SAVED) + os.sep for r in roots]
        cur = conn.cursor()
        cur.row_factory = None                 # plain tuples: some 9k rows
        rows = cur.execute(
            _BY_FOLDER + "".join(" AND substr(folder, 1, ?) != ?" for _ in saved),
            [x for d in saved for x in (len(d), d)]).fetchall()
        direct, under, insta = _folder_counts(conn, rows, roots, accounts)
        best = {}                              # account -> (its instaloader posts there, folder)
        for folder, key in _own_folders(direct, under).items():
            n = insta.get(folder, {}).get(key, 0)
            if key[0] != "instagram" or not n or key in off:
                continue
            if _taken(folder, taken):
                continue                       # a source has it already
            if key not in best or (n, folder) > best[key]:
                best[key] = (n, folder)
        out = []
        for key, (n, folder) in sorted(best.items(), key=lambda x: x[1][1]):
            a = accounts[key]
            name = os.path.basename(folder).lower()
            handle = (a["handle"] or "").lower() if key[1].isdigit() else ""
            target = next((t for t in (handle, name)
                           if _HANDLE_RE.fullmatch(t) and t not in people._NOT_HANDLES), None)
            if target is None or target in taken_targets:
                continue
            out.append({"tool": "instaloader", "platform": "instagram", "target": target, "folder": folder,
                        "account": {"platform": key[0], "id": key[1]}, "handle": a["handle"],
                        "count": n, "person": a["person"]})
        return out
    return db._memo(conn, ("source-suggestions", tuple(roots)), compute)


# ---------------------------------------------------------------------------
# Changes (the caller notes userdata)
# ---------------------------------------------------------------------------

def create(conn, roots, tool, target, folder, person_id, account, options, now, table=None, pin=(), preset=None):
    """A new source. ``target``: checked (check_target). ``folder``: an
    existing folder inside a media root, or None for resolve()'s default.
    ``account``: (platform, id) of an indexed account, else found from the
    folder's posts when it has some. ``options``: what it downloads (see
    update: what equals its platform's defaults is inherited), or None:
    everything inherited. ``pin``: options set on it even when equal to
    what it inherits (one another site created has no script or login,
    whatever the defaults say later). ``preset``: the id of the named
    preset it follows (one of its tool and platform: the caller checked);
    of ``options`` (following()'s) only OWN_KEYS are then its own.
    ``tool`` NONE: a profile-only source of any site (``target`` a
    normalized link), no folder (create_profile)."""
    if tool == NONE:
        return create_profile(conn, target, person_id, account, options, now, table)
    if tool not in TOOLS:
        raise Refused(f"tool must be one of: {', '.join(TOOLS)}")
    if not roots:
        raise Refused("add a media root in Settings first")
    table = table or dict(ROUTES)
    if check_target(tool, target, table) is None:
        raise Refused("the target is not a profile name or a profile link in the routing table")
    real, platform, key = _checked_folder(conn, roots, tool, target, folder, account, table)
    if person_id is not None and not people.exists(conn, person_id):
        raise Refused("no such person")
    # A profile-only one downloads nothing: Don't sync does not keep it out.
    if options is None or wants_download(platform, options):
        refused = _not_synced_target(conn, key, person_id)
        if refused:
            raise NotSynced(refused)
    if preset is not None:
        stored = {"v": OVERRIDES, "preset": preset,
                  **{k: options[k] for k in OWN_KEYS if options is not None and options[k] != BUILTIN[k]}}
    else:
        base = inherited(new_row(tool, platform, target))
        stored = overrides_of(options, base) if options is not None else {"v": OVERRIDES}
        stored.update({k: options[k] for k in pin if options is not None})
    with conn:
        sid = conn.execute(
            "INSERT INTO sources(person_id, platform, author_id, tool, target, folder, options, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (person_id, platform, key[1] if key else None, tool, target, real, json.dumps(stored), now)).lastrowid
    return sid


def create_profile(conn, target, person_id, account, options, now, table=None):
    """A profile-only source with no downloader (NONE): any site's profile
    link (``target``, normalized as parse_url does), no folder. Its account:
    ``account`` ((platform, id) of an indexed one), else the one with its
    link's handle when exactly one has it. Added as profile only: its
    download option is off, or follows its platform when Settings lists it
    as profile only, so taking it off the list asks for a tool (give_tool)."""
    table = table or dict(ROUTES)
    parsed, _ = parse_url(target, table, any_host=True)
    if parsed is None or parsed[0] != target:
        raise Refused("the target is not a profile link")
    platform = platform_of(parsed[1])
    if existing(conn, NONE, target, platform=platform) is not None:
        raise Refused(f"there is already a source for {target}")
    if account is not None:
        key = people.canonical(conn, *account)
        if key not in db.accounts(conn) or key[0] != platform:
            raise Refused(f"unknown account {account[0]}:{account[1]}")
    else:
        key = _handle_account(conn, platform, profile_handle(target))
    if person_id is not None and not people.exists(conn, person_id):
        raise Refused("no such person")
    base = inherited(new_row(NONE, platform, target))
    options = dict(options if options is not None else base)
    if wants_download(platform, options):
        options["download"] = "off"
    stored = overrides_of(options, base)
    with conn:
        return conn.execute(
            "INSERT INTO sources(person_id, platform, author_id, tool, target, folder, options, created_at) "
            "VALUES (?, ?, ?, ?, ?, '', ?, ?)",
            (person_id, platform, key[1] if key else None, NONE, target, json.dumps(stored), now)).lastrowid


def give_tool(conn, sid, roots, folder, table, options):
    """A NONE source becomes one that downloads: the tool the routing table
    picks for its link (instaloader's target is the profile name), and
    ``folder`` (None: the default one), checked as create() checks a new
    source's; then ``options`` (with download on, as sent) are written.
    Raises Refused (NotSynced: its account is set to Don't sync)."""
    src = row(conn, sid)
    if src is None or src["tool"] != NONE:
        raise Refused("only a profile with no downloader is given one")
    if not roots:
        raise Refused("add a media root in Settings first")
    parsed, error = parse_url(src["target"], table)
    if parsed is None:
        raise Refused(f"no downloader takes this link: {error}")
    tool, target = parsed[2], src["target"]
    if tool == "instaloader":
        target = parse_target("instaloader", target)
        if target is None:
            raise Refused("instaloader takes an Instagram profile's link only")
    account = (src["platform"], src["author_id"]) if src["author_id"] else None
    if account is not None and people.canonical(conn, *account) not in db.accounts(conn):
        account = None                         # gone from the index since: found again below
    real, platform, key = _checked_folder(conn, roots, tool, target, folder, account, table, exclude=sid)
    if platform != src["platform"]:
        raise Refused(f"this link is a {platform} profile now, not {src['platform']}: remove it and add it again")
    refused = _not_synced_target(conn, key, src["person_id"])
    if refused:
        raise NotSynced(refused)
    with conn:
        conn.execute("UPDATE sources SET tool = ?, target = ?, folder = ?, author_id = ? WHERE id = ?",
                     (tool, target, real, key[1] if key else None, sid))
    update(conn, sid, options)


def _checked_folder(conn, roots, tool, target, folder, account, table, exclude=None):
    """(folder, platform, account key or None) of a source of ``tool`` for
    ``target`` downloading into ``folder`` (None: its default), each checked
    as create() needs them; raises Refused. ``exclude``: the source being
    given a tool (give_tool), not another one there already."""
    if tool == "instaloader":
        platform = PLATFORM[tool]
    else:
        platform = platform_of(route(urlsplit(target).hostname, table)[0])
    if folder is None:
        folder = default_folder(tool, platform, target, roots)
    real = inside_root(folder, roots)
    if real is None:
        raise Refused("the folder must be inside a media root")
    if in_saved(real, roots):
        raise Refused(SAVED_REFUSED.format(folder=real))
    if os.path.exists(real) and not os.path.isdir(real):
        raise Refused("the folder path is a file")
    # A source's syncs write into its folder: one account's own, never a
    # media root or a platform's folder holding everyone's.
    default = os.path.normpath(default_folder(tool, platform, target, roots))
    if any(os.path.realpath(real) == os.path.realpath(r) for r in roots):
        raise Refused(f"{real} is a media root: pick the account's own folder inside it, such as {default}")
    if platform_folder(real, roots, table):
        raise Refused(f"{real} is a platform's folder, where each account has a folder of its own: "
                      f"pick the account's, such as {default}")
    there = existing(conn, tool, target, real, platform)
    if there is not None and there != exclude:
        raise Refused(f"there is already a {tool} source for {target} or its folder")
    refused = _other_tool_folder(conn, tool, real, exclude)
    if refused:
        raise Refused(refused)
    if account is not None:
        key = people.canonical(conn, *account)
        if key not in db.accounts(conn) or key[0] != platform:
            raise Refused(f"unknown account {account[0]}:{account[1]}")
    else:
        key = _folder_account(conn, platform, real, roots)
        if key is None:
            key = _handle_account(conn, platform, target if tool == "instaloader" else profile_handle(target))
            # An account known from file names alone (its id is its folder's
            # name) is that folder's, not the profile's: the first sync finds
            # it. Set to Don't sync, it is refused all the same.
            if key and tool == "instaloader" and not key[1].isdigit():
                refused = _not_synced_target(conn, key, None)
                if refused:
                    raise NotSynced(refused)
                key = None
    others = folder_owners(conn, real, roots) - {key}
    if others:
        accounts = db.accounts(conn)
        names = sorted(accounts[k]["handle"] or k[1] for k in others)
        shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        raise Refused(f"{real} holds other accounts' posts ({shown}): pick the account's own folder, "
                      f"such as {default}")
    return real, platform, key


def _other_tool_folder(conn, tool, folder, exclude=None):
    """Why ``folder`` is refused to a source of ``tool`` when one of
    another tool downloads into it, inside it or around it (symlinks
    followed), else None: two tools name the same posts two ways and keep
    two sets of stopping points (instaloader's stamps, gallery-dl's
    archive), so posts come twice. ``exclude``: as _checked_folder's."""
    real = os.path.realpath(folder)
    for sid, other, target, f in conn.execute("SELECT id, tool, target, folder FROM sources "
                                              "WHERE tool NOT IN (?, ?) AND folder != '' ORDER BY id",
                                              (tool, NONE)):
        if sid == exclude:
            continue
        theirs = os.path.realpath(f)
        if real == theirs:
            where = "is the folder"
        elif real.startswith(theirs.rstrip(os.sep) + os.sep):
            where = "is inside the folder"
        elif theirs.startswith(real.rstrip(os.sep) + os.sep):
            where = "holds the folder"
        else:
            continue
        return (f"{folder} {where} of the {other} source for {target}: two tools in one folder "
                f"download posts twice; pick another folder")
    return None


def _not_synced_target(conn, key, person_id):
    """NOT_SYNCED for a new source of account ``key`` (or None) added to
    ``person_id`` (or None) when either, or the account's person, is set to
    Don't sync. Else None."""
    keys, pids = nosync.flags(conn)
    if key is not None and key in keys:
        a = db.accounts(conn).get(key)
        who = a["person"]["name"] if a and a["person"] and a["person"]["id"] in pids \
            else f"@{(a and a['handle']) or key[1]}"
        return NOT_SYNCED.format(who=who)
    if person_id is not None and person_id in pids:
        row = conn.execute("SELECT name FROM people WHERE id = ?", (person_id,)).fetchone()
        return NOT_SYNCED.format(who=row[0] if row else "That person")
    return None


def resolved_not_synced(conn, tool, platform, target, folder, roots):
    """Whether a profile resolve() answers for belongs to an account (its
    folder's, else the one with its handle) set to Don't sync: adding it
    would be refused."""
    real = inside_root(folder, roots) if folder else None
    key = _folder_account(conn, platform, real, roots) if real else None
    if key is None:
        key = _handle_account(conn, platform, target if tool == "instaloader" else profile_handle(target))
    return key is not None and key in nosync.flags(conn)[0]


def existing(conn, tool, target, folder=None, platform=None):
    """The id of the source of ``tool`` that is already there for a target:
    the same one in any case (X, TikTok and YouTube names are not
    case-sensitive), or one that downloads into the same folder (x.com and
    twitter.com links to one profile). Else, as a profile-only source with
    no tool (NONE) is the same profile whatever the tool: a NONE source of
    that profile (same platform and handle, so x.com and twitter.com links
    count as one), or for NONE, one of any tool. ``platform``: the
    target's, when the caller has it. Else None."""
    row = conn.execute("SELECT id FROM sources WHERE tool = ? AND (lower(target) = lower(?) "
                       "OR (folder = ? AND folder != '')) ORDER BY lower(target) = lower(?) DESC, id LIMIT 1",
                       (tool, target, folder, target)).fetchone()
    if row:
        return row[0]
    key = profile_key(platform or target_platform(tool, target), tool, target)
    for sid, p, t, other in conn.execute("SELECT id, platform, tool, target FROM sources WHERE tool = ? OR ? = ? "
                                         "ORDER BY id", (NONE, tool, NONE)):
        if profile_key(p, t, other) == key:
            return sid
    return None


def target_platform(tool, target):
    """The platform of a target with no row yet: instagram for an
    instaloader name, else its link's host (platform_of over site_of, as a
    NONE source's)."""
    if tool == "instaloader":
        return PLATFORM["instaloader"]
    host = (urlsplit(target).hostname or "").lower().removeprefix("www.")
    return platform_of(host) if host in HOST_PLATFORMS else platform_of(site_of(host))


def profile_key(platform, tool, target):
    """A source's profile whatever its tool or its link's host: (platform,
    its handle, lowercase), so x.com/name and twitter.com/name are one;
    a link with no handle, by the link itself."""
    handle = target if tool == "instaloader" else profile_handle(target)
    return (platform, (handle or target).lower())


def _handle_account(conn, platform, handle, accounts=None):
    """The indexed account whose handle (any it had) is a link's profile
    name, when exactly one has it: posts downloaded before, into another
    folder, so the first sync does not fetch them again. ``accounts``:
    db.accounts, when the caller has it."""
    if not handle:
        return None
    accounts = accounts if accounts is not None else db._accounts(conn, sizes=False)
    now, before = _handle_index(accounts)
    key = (platform, handle.lower())
    # An account using the handle now wins over one that used it before (a
    # handle another account took after a rename).
    found = now.get(key) or before.get(key, ())
    return found[0] if len(found) == 1 else None


_handles = (None, None)                        # (the accounts dict indexed, its index)


def _handle_index(accounts):
    """({(platform, lowercased handle): [account keys]} of each account's
    current handle, the same of the handles it had before), in
    ``accounts``' order, made once per accounts dict (db.accounts gives the
    same one until a write changes it): /api/sources asks for every source
    not tied to an account yet, and a pass over every account each time
    cost some 2 ms a source on a library of 6k accounts. An account's
    "handles" are its spans ([{handle, first, last}]), renames and id files
    included."""
    global _handles
    held, index = _handles
    if held is accounts:
        return index
    now, before = {}, {}
    for key, a in accounts.items():
        current = a["handle"].lower() if isinstance(a["handle"], str) else None
        if current:
            now.setdefault((key[0], current), []).append(key)
        past = {s["handle"].lower() for s in a["handles"]
                if isinstance(s, dict) and isinstance(s.get("handle"), str)} - {current}
        for h in past:
            before.setdefault((key[0], h), []).append(key)
    index = (now, before)
    _handles = (accounts, index)
    return index


def _folder_account(conn, platform, folder, roots, accounts=None):
    """The account of a profile folder's posts: its name as filename-only
    posts carry it, canonical (the numeric id once metadata names it), else
    the account with the most posts in it. ``accounts``: db.accounts, when
    the caller has it."""
    if not folder:                             # a profile only source's "": "/" would take every post
        return None
    accounts = accounts if accounts is not None else db.accounts(conn)
    if _top(os.path.join(folder, "x"), roots) == folder:
        key = people.canonical(conn, platform, os.path.basename(folder).lower())
        if key in accounts:
            return key
    found = conn.execute(
        "SELECT author_id, COUNT(*) FROM posts WHERE +platform = ? AND +author_id IS NOT NULL "
        "AND meta_path >= ? AND meta_path < ? GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 1",
        (platform, *_paths_under(folder))).fetchone()
    key = people.canonical(conn, platform, found[0]) if found else None
    return key if key in accounts else None


def _paths_under(folder):
    """The paths under a folder, as a range of meta_path's unique index
    ("/" + 1 is "0"); the queries' "+" keeps the planner off the platform
    index."""
    prefix = folder.rstrip(os.sep) + os.sep
    return prefix, prefix[:-1] + chr(ord(os.sep) + 1)


def new_row(tool, platform, target):
    """What _resolve reads of a source not stored yet."""
    return {"tool": tool, "platform": platform, "target": target, "last_sync_at": None, "options": None}


def update(conn, sid, options, keys=None, cfg=None):
    """Store a source's options (as its syncs would use them): an option
    equal to what it inherits is stored as inherited, so it follows its
    platform's defaults from then on; any other is its override.
    ``keys``: only these change, in one statement over what is stored, so
    a sync's end (full history, last N) and a schedule changed meanwhile
    never undo each other."""
    src = row(conn, sid)
    if src is None:
        return
    cfg = cfg if cfg is not None else config.load()
    base = inherited(src, cfg)
    with conn:
        if keys is None:
            conn.execute("UPDATE sources SET options = ? WHERE id = ?",
                         (json.dumps(overrides_of(options, base)), sid))
            return
        # Options stored before overrides are rewritten whole first.
        stored = _stored(src)
        whole = {**overrides_of({**_resolve(src, stored, cfg)[0], **{k: options[k] for k in keys}}, base),
                 **_state(stored)}
        kept = [k for k in keys if options[k] != base[k]]
        gone = [k for k in keys if options[k] == base[k]]
        paths = [a for k in kept for a in (f"$.{k}", json.dumps(options[k]))]
        conn.execute(
            "UPDATE sources SET options = CASE WHEN json_valid(options) AND json_type(options) = 'object' "
            "AND json_extract(options, '$.v') = ? "
            f"THEN json_set(json_remove(options{', ?' * len(gone)}){', ?, json(?)' * len(kept)}) "
            "ELSE ? END WHERE id = ?",
            (OVERRIDES, *(f"$.{k}" for k in gone), *paths, json.dumps(whole), sid))


def write(conn, sid, pin, drop=()):
    """What a change to a source saves: ``pin`` ({option: value}, those
    that changed) become its overrides, even one equal to what it inherits
    now, so a later default does not move it; ``drop`` (those reset) are
    inherited again. Any other stays as it was, set or inherited. A full
    history asked for drops its floor: it is to walk everything. In one
    statement over what is stored, as update() with ``keys``."""
    src = row(conn, sid)
    if src is None:
        return
    drop = [k for k in drop if k not in pin]
    gone = [*drop, *(["floor"] if pin.get("full_history") is True else [])]
    # Options stored before overrides are rewritten whole first.
    whole = {"v": OVERRIDES, **{k: v for k, v in _stored(src).items() if k not in gone}, **pin}
    paths = [a for k, v in pin.items() for a in (f"$.{k}", json.dumps(v))]
    with conn:
        conn.execute(
            "UPDATE sources SET options = CASE WHEN json_valid(options) AND json_type(options) = 'object' "
            "AND json_extract(options, '$.v') = ? "
            f"THEN json_set(json_remove(options{', ?' * len(gone)}){', ?, json(?)' * len(pin)}) "
            "ELSE ? END WHERE id = ?",
            (OVERRIDES, *(f"$.{k}" for k in gone), *paths, json.dumps(whole), sid))


def reset(conn, sid, keys=None):
    """Drop a source's overrides of ``keys`` (None: all of them): it
    inherits those options again. The preset it follows stays."""
    src = row(conn, sid)
    if src is None:
        return
    left = {k: v for k, v in _stored(src).items() if k in STATE_KEYS or (keys is not None and k not in keys)}
    with conn:
        conn.execute("UPDATE sources SET options = ? WHERE id = ?", (json.dumps({"v": OVERRIDES, **left}), sid))


def set_preset(conn, sid, pid, options):
    """A source follows a preset from now on (``pid``: a named one's id;
    None: Default): the options it set itself go. Whether it downloads and
    a full history asked for stay its own, as ``options`` (following()'s)
    has them; what its first sync left stays too, but its floor when a
    full history is asked for. The caller refuses while its sync is queued
    or running (its end writes its options)."""
    src = row(conn, sid)
    if src is None:
        return
    left = {k: v for k, v in _stored(src).items() if k in ("floor", "first_pending")}
    if options["full_history"]:
        left.pop("floor", None)
    new = {"v": OVERRIDES, **({"preset": pid} if pid else {}),
           **{k: options[k] for k in OWN_KEYS if options[k] != BUILTIN[k]}, **left}
    with conn:
        conn.execute("UPDATE sources SET options = ? WHERE id = ?", (json.dumps(new), sid))


def customize(conn, sid, options):
    """A source becomes Custom: every option a preset has is its own from
    now on, as ``options`` has them (what it had, with what the form
    changed), so no preset moves it; it follows none. Its floor is in them
    (its date), so it is no longer kept apart. The caller refuses while
    its sync is queued or running."""
    new = {"v": OVERRIDES, **{k: options[k] for k in OWN_KEYS if options[k] != BUILTIN[k]},
           **{k: options[k] for k in DEFAULT_KEYS}}
    with conn:
        conn.execute("UPDATE sources SET options = ? WHERE id = ?", (json.dumps(new), sid))


def first_synced(conn, sid, options, floor, cfg=None):
    """After a sync that worked with full history or "last N" (``options``:
    as the run had them; ``floor``: the day of the oldest post a "last N"
    got, or None): once is enough for full history, and "last N" ends with
    a floor, or stays for the next run when there is none to stop it.

    A Custom source keeps both in its own options (its date becomes the
    floor, or the later of the two). One that follows a preset keeps its
    floor beside its options ("floor"; "first_pending" with none), so it
    goes on following the preset. In one statement over what is stored
    (update with ``keys``, or this one), so a schedule changed meanwhile
    is not undone."""
    src = row(conn, sid)
    if src is None:
        return
    cfg = cfg if cfg is not None else config.load()
    stored = _stored(src)
    _, own, preset = _resolve(src, stored, cfg)
    if is_custom(own, preset):
        since = max(filter(None, (floor, options["since"])), default=None)
        update(conn, sid, {**options, "full_history": False, "since": since,
                           "first_posts": options["first_posts"] if floor is None else None},
               keys=("full_history", "since", "first_posts"), cfg=cfg)
        return
    pending = floor is None and bool(options["first_posts"])
    floor = max(filter(None, (floor, _since(stored.get("floor")))), default=None)
    state = {**({"floor": floor} if floor else {}), **({"first_pending": True} if pending else {})}
    # Options stored before overrides are rewritten whole first.
    whole = {"v": OVERRIDES, **{k: v for k, v in stored.items()
                                if k not in ("full_history", "floor", "first_pending")}, **state}
    paths = [a for k, v in state.items() for a in (f"$.{k}", json.dumps(v))]
    with conn:
        conn.execute(
            "UPDATE sources SET options = CASE WHEN json_valid(options) AND json_type(options) = 'object' "
            "AND json_extract(options, '$.v') = ? "
            f"THEN json_set(json_remove(options, '$.full_history', '$.floor', '$.first_pending')"
            f"{', ?, json(?)' * len(state)}) ELSE ? END WHERE id = ?",
            (OVERRIDES, *paths, json.dumps(whole), sid))


def set_person(conn, sid, pid, now):
    """Add a source to a person (an existing id), or to none (None). A
    source shows with its account's person first (_owner), so one tied to
    an account takes it along: linked to ``pid`` (people._attach, as
    _adopt does on a first sync), or, with None, unlinked from the person
    it showed with (else it would stay with them). Returns
    (person id, account) of the link removed, or None; the caller notes
    userdata."""
    src = row(conn, sid)
    if src is None:
        return None
    accounts = db.accounts(conn)
    key = _owner(conn, src, accounts)[0]
    known = key is not None and key in accounts
    with conn:
        conn.execute("UPDATE sources SET person_id = ? WHERE id = ?", (pid, sid))
        if pid is not None and known:
            people._attach(conn, pid, [key], now)
    if pid is None and known and accounts[key]["person"]:
        owner = accounts[key]["person"]["id"]
        people.link(conn, owner, [], [key], now)
        return owner, key
    return None


def last_result(row):
    """A source row's last_result as stored: the object, or None (none yet,
    not JSON or not an object: sources.json can be edited by hand)."""
    try:
        r = json.loads(row["last_result"]) if row is not None and row["last_result"] else None
    except (TypeError, ValueError):
        return None
    return r if isinstance(r, dict) else None


def failures(result):
    """Failed syncs in a row in a stored last_result (any value), else 0."""
    n = result.get("failures") if isinstance(result, dict) else None
    return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0


# A run that reported a new name worked: once the suggestion is answered its state is ok.
_ANSWERED = (", '$.health', CASE WHEN json_extract(last_result, '$.health') = 'renamed' THEN 'ok' "
             "ELSE json_extract(last_result, '$.health') END")


def rename(conn, sid, old, new, now):
    """Accept a rename suggestion: the source's target becomes ``new`` (its
    folder and files stay as they are) and the suggestion goes. False when
    the target is no longer ``old`` (changed meanwhile). A source the
    scheduler had stopped (account not found) is scheduled again. Its
    account, when it has one, keeps both handles in its history
    (handle_renames, user data)."""
    src = row(conn, sid)
    key = people.canonical(conn, src["platform"], src["author_id"]) if src and src["author_id"] else None
    with conn:
        done = conn.execute(
            "UPDATE sources SET target = ?, last_result = CASE WHEN json_valid(last_result) "
            "AND json_type(last_result) = 'object' THEN json_set(json_remove(last_result, '$.rename'), "
            f"'$.resumed', json('true'){_ANSWERED}) ELSE last_result END WHERE id = ? AND target = ?",
            (new, sid, old)).rowcount > 0
        if done and key:                       # only a rename that happened goes in the history
            conn.execute("INSERT OR REPLACE INTO handle_renames(platform, author_id, old, new, at) "
                         "VALUES (?, ?, ?, ?, ?)", (*key, old.lower(), new.lower(), now))
        return done


def resume(conn, sid):
    """Schedule again a source the scheduler stopped (health.paused): its
    schedule changed. Its next sync's result replaces the mark, and counts
    blocking results from none (health.record)."""
    with conn:
        conn.execute(
            "UPDATE sources SET last_result = json_set(last_result, '$.resumed', json('true')) "
            "WHERE id = ? AND json_valid(last_result) AND json_type(last_result) = 'object'", (sid,))


def resume_tool(conn, tool):
    """Schedule again the sources of ``tool`` the scheduler stopped, or
    counting blocking results towards a stop, that use the tool's session
    (none of their own): that session changed in Settings, the count starts
    again. Returns their ids."""
    ids, cfg = [], config.load()
    for r in conn.execute("SELECT * FROM sources WHERE tool = ? ORDER BY id", (tool,)).fetchall():
        if health.blocking(last_result(r)) and stored_options(r, cfg)["session"] is None:
            resume(conn, r["id"])
            ids.append(r["id"])
    return ids


def dismiss_rename(conn, sid):
    """Forget a source's rename suggestion; the next one the tool reports comes back."""
    with conn:
        conn.execute(
            f"UPDATE sources SET last_result = json_set(json_remove(last_result, '$.rename'){_ANSWERED}) "
            "WHERE id = ? AND json_valid(last_result) AND json_type(last_result) = 'object'", (sid,))


def delete(conn, sid):
    """Forget a source. Its folder and posts stay."""
    with conn:
        return conn.execute("DELETE FROM sources WHERE id = ?", (sid,)).rowcount


def record(conn, sid, job_id, ended_at, result):
    """Store how a sync ended. False when the source is gone."""
    with conn:
        return conn.execute(
            "UPDATE sources SET last_sync_at = ?, last_job_id = ?, last_result = ? WHERE id = ?",
            (ended_at, job_id, json.dumps(result), sid)).rowcount > 0


def adopt(conn, sid, roots, now):
    """After a sync: a source with no account takes the one its folder's
    posts now have, and a source added to a person links that account to
    them when it has no person yet. Returns which user tables changed."""
    src = row(conn, sid)
    if src is None or src["author_id"] is not None:
        return []
    accounts = db.accounts(conn)
    with conn:
        return _adopt(conn, src, roots, now, accounts, set())


def adopt_all(conn, roots, now):
    """After indexing (scanner.py), in its transaction: what adopt does, for
    every source with no account whose folder holds posts now, however
    they came (a sync, a post saved into it, files put there and a
    rescan). Commits nothing. Returns which user tables changed."""
    rows = [r for r in conn.execute("SELECT * FROM sources WHERE author_id IS NULL AND folder != '' "
                                    "ORDER BY id").fetchall()
            if _has_posts(conn, r["platform"], r["folder"])]
    if not rows:
        return []
    accounts, linked, changed = db.accounts(conn), set(), set()
    for src in rows:
        changed.update(_adopt(conn, src, roots, now, accounts, linked))
    return sorted(changed)


def _has_posts(conn, platform, folder):
    """Whether posts of an author on ``platform`` are indexed under ``folder``
    (those _folder_account counts): one lookup on meta_path's index, so the
    accounts are read only for a source about to take one."""
    return conn.execute("SELECT 1 FROM posts WHERE +platform = ? AND +author_id IS NOT NULL "
                        "AND meta_path >= ? AND meta_path < ? LIMIT 1",
                        (platform, *_paths_under(folder))).fetchone() is not None


def _adopt(conn, src, roots, now, accounts, linked):
    """adopt for one source row with no account, in the caller's
    transaction. ``accounts``: db.accounts; ``linked``: the accounts linked
    by this pass (their rows do not say so yet): never one from a person.
    A profile-only source with no folder (NONE) takes none."""
    if not src["folder"]:
        return []
    key = _folder_account(conn, src["platform"], src["folder"], roots, accounts)
    if key is None:
        return []
    link = src["person_id"] is not None and key not in linked and not accounts[key]["person"] \
        and people.exists(conn, src["person_id"])
    conn.execute("UPDATE sources SET author_id = ? WHERE id = ?", (key[1], src["id"]))
    if link:
        people._attach(conn, src["person_id"], [key], now)
        linked.add(key)
    return ["sources", "person_accounts"] if link else ["sources"]
