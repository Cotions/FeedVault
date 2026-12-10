"""Save one post from X, TikTok, Reddit, Bluesky, Pixiv, Tumblr, Pinterest,
DeviantArt, Imgur, Twitch (clips), Bilibili, YouTube (Shorts), Behance,
Patreon, Unsplash, Niconico and one more video site: the userscript's Save
button, as a job.

The request names a post link and nothing else. It is parsed strictly
(parse_link): a host from a fixed list per platform (never a subdomain
match, except a Tumblr blog's own host and Pinterest's country hosts, each
a fixed pattern; never a short link, which only the site could resolve), a
path of the post's shape, the post id of the site's own pattern (digits,
base 36, a Bluesky record key, a BV id...). What reaches the tool is not
that link but one built here from the checked id (and, where the site's
link needs it, the checked profile name or Imgur's album or gallery),
after ``--`` (PLATFORMS ``link``), for example:

    X       gallery-dl  https://x.com/i/web/status/<id>
    TikTok  yt-dlp      https://www.tiktok.com/@<name>/video/<id>
    Reddit  gallery-dl  https://www.reddit.com/gallery/<id>
    Shorts  yt-dlp      https://www.youtube.com/shorts/<id>

Each runs as its tool's sync does (sync._build_gallery_dl, _build_yt_dlp:
the same metadata flags, the tool's own settings for the user's config and
cookies), into a folder of its own in the data directory
(``<tool>/saving/<platform>-<id>``), the files named as a sync names them
(gallery-dl's default names, yt-dlp's sync.YT_DLP_NAME). Whose post it is is
only known once it is there: the metadata names the owner, and the files
move to the owner's folder (owner_folder), never over a file already there.
That folder is then indexed, and the post's entries go into the download
archives (archives.py) as trashing would add them: a later sync of the
profile does not download it again (with gallery-dl or yt-dlp for X; with
the tool that saved it for the others, as no gallery-dl entry can be made
from yt-dlp's files).
Only a run that exited 0 moves anything: what a failed one left (an info
JSON and thumbnail without their video) is dropped with the saving folder.

With the tool's metadata setting "none", the files are named (and yt-dlp's
video embedded) as such a sync's; the metadata is still written, to find
the owner and the archive entries, and stays behind with the saving folder
when the owner's folder has no metadata files either (sync.folder_metadata).

Same lock group and pause as the tool's syncs; the queue limit is
save.py's, Instagram saves included.
"""
import json
import os
import re
import shutil
from urllib.parse import urlsplit

import archives
import config
import db
import health
import info_cookies
import jobs
import people
import save
import scanner
import sources
import sync
from parsers import gallery_dl as gallery_dl_parser, yt_dlp as yt_dlp_parser

LINK_MAX = 500
# A post id: digits only, ASCII, no leading zero (X's, TikTok's, Pixiv's,
# Tumblr's, Pinterest's and DeviantArt's ids are numbers).
ID_RE = re.compile(r"[1-9][0-9]{0,19}")
# A slug in a post's link (Reddit's title, a DeviantArt or Imgur title): not
# sent anywhere, only allowed to be there.
_SLUG = r"[A-Za-z0-9_%.~-]{0,300}"
# X: /<name>/status/<id>, /i/web/status/<id>, /i/status/<id>, optionally a
# photo or video of it (/photo/1). The name is not used: the id says it all.
_X_PATH_RE = re.compile(r"/(?:i/web|i|[A-Za-z0-9_]{1,15})/status/([0-9]+)(?:/(?:photo|video)/[1-4])?/?")
# TikTok: /@<name>/video/<id>. Its names: letters, digits, _ and ., at most 24.
TIKTOK_HANDLE_RE = re.compile(r"[A-Za-z0-9._]{1,24}")
_TIKTOK_PATH_RE = re.compile(r"/@([^/]+)/(video|photo)/([0-9]+)/?")
# Reddit: /r/<sub>/comments/<id>/<title>/ (or /u/<name>/..., or no prefix),
# optionally a comment's id after the title (the post is saved); /gallery/<id>;
# redd.it/<id>. Ids are base 36, lowercase.
REDDIT_ID_RE = re.compile(r"[a-z0-9]{1,12}")
_REDDIT_PATH_RE = re.compile(r"/(?:(?:r|u|user)/[A-Za-z0-9_-]{1,21}/)?comments/([a-z0-9]{1,12})"
                             rf"(?:/{_SLUG}(?:/[a-z0-9]{{1,12}})?)?/?|/gallery/([a-z0-9]{{1,12}})/?")
_REDDIT_SHARE_RE = re.compile(r"/r/[A-Za-z0-9_]{1,21}/s/[A-Za-z0-9]+/?")
# Bluesky: /profile/<handle or did>/post/<record key> (a TID: 13 of a-z 2-7).
BSKY_ID_RE = re.compile(r"[a-z2-7]{13}")
BSKY_HANDLE_RE = re.compile(r"did:plc:[a-z2-7]{24}|(?=[A-Za-z0-9.-]{1,253}$)"
                            r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_BSKY_PATH_RE = re.compile(r"/profile/([^/]+)/post/([^/]+)/?")
# Pixiv: /artworks/<id>, also under a language (/en/artworks/<id>).
_PIXIV_PATH_RE = re.compile(r"/(?:[a-z]{2}(?:-[a-z]{2,4})?/)?artworks/([0-9]+)/?")
# Tumblr: www.tumblr.com/<blog>/<id>[/<slug>] (or /blog/view/<blog>/<id>), and
# <blog>.tumblr.com/post/<id>[/<slug>]. Blog names: a-z, 0-9 and -, at most 32.
TUMBLR_HANDLE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_TUMBLR_HOST_RE = re.compile(r"([a-z0-9][a-z0-9-]{0,31})\.tumblr\.com")
_TUMBLR_PATH_RE = re.compile(rf"/(?:blog/view/)?([A-Za-z0-9-]{{1,32}})/([0-9]+)(?:/{_SLUG})?/?")
_TUMBLR_BLOG_PATH_RE = re.compile(rf"/post/([0-9]+)(?:/{_SLUG})?/?")
# Tumblr's own pages and hosts, never a blog.
TUMBLR_NOT_BLOGS = {"www", "api", "assets", "static", "media", "help", "embed", "blog", "tagged", "search",
                    "explore", "dashboard", "settings", "inbox", "likes", "following", "new", "communities",
                    "login", "register", "about", "policy", "docs", "safe-mode", "post"}
# Pinterest: /pin/<id>/ or /pin/<title>--<id>/, on its own host and its countries'.
_PINTEREST_HOST_RE = re.compile(r"(?:www\.|[a-z]{2}\.)?pinterest\.(?:com|ca|de|fr|es|it|jp|nz|ie|ch|at|pt|se|dk|cl|ph|nl|"
                                r"be|co\.uk|com\.au|com\.mx|co\.kr)")
_PINTEREST_PATH_RE = re.compile(r"/pin/(?:[A-Za-z0-9-]{1,200}--)?([0-9]+)/?")
# DeviantArt: /<name>/art/<title>-<id> (or /<name>/art/<id>), /deviation/<id>, /view/<id>.
DEVIANTART_HANDLE_RE = re.compile(r"[A-Za-z0-9-]{1,32}")
_DEVIANTART_PATH_RE = re.compile(r"/([A-Za-z0-9-]{1,32})/art/(?:[A-Za-z0-9_%.~-]{0,300}-)?([0-9]+)/?"
                                 r"|/(?:deviation|view)/([0-9]+)/?")
# Imgur: an image (/<id>, i.imgur.com/<id>.<ext>), an album (/a/<id>) or a
# gallery post (/gallery/<id>, /t/<tag>/<id>), each optionally <title>-<id>.
# Ids: 5 or 7 letters and digits.
IMGUR_ID_RE = re.compile(r"[A-Za-z0-9]{7}|[A-Za-z0-9]{5}")
_IMGUR_PATH_RE = re.compile(r"/(?:(a|gallery|t/[A-Za-z0-9_]{1,50})/(?:[A-Za-z0-9_%.~-]{0,300}-)?)?"
                            r"([A-Za-z0-9]{7}|[A-Za-z0-9]{5})/?")
_IMGUR_FILE_RE = re.compile(r"/([A-Za-z0-9]{7}|[A-Za-z0-9]{5})\.(?:jpe?g|png|gif|gifv|mp4|webp)")
# Imgur's own pages that have the shape of an image's id.
_IMGUR_PREFIX = {"album": "a/", "gallery": "gallery/"}
IMGUR_NOT_IDS = {"privacy", "explore", "emerald", "account", "removal", "upgrade", "contact", "signin", "upload",
                 "search", "random", "rules", "about", "apps"}
# Twitch: a clip, clips.twitch.tv/<slug> or twitch.tv/<channel>/clip/<slug>.
TWITCH_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")
_TWITCH_CLIPS_PATH_RE = re.compile(r"/([^/]+)/?")
_TWITCH_PATH_RE = re.compile(r"/[A-Za-z0-9_]{1,25}/clip/([^/]+)/?")
# Bilibili: /video/BV<10>. Old av<number> links: their BV link is asked for.
BILIBILI_ID_RE = re.compile(r"BV[0-9A-Za-z]{10}")
_BILIBILI_PATH_RE = re.compile(r"/video/(BV[0-9A-Za-z]{10})/?")
# YouTube: Shorts only, /shorts/<11>.
YOUTUBE_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")
_YOUTUBE_PATH_RE = re.compile(r"/shorts/([A-Za-z0-9_-]{11})/?")
# Redgifs: /watch/<id> or /ifr/<id>; ids are lowercase letters.
REDGIFS_ID_RE = re.compile(r"[a-z]{3,80}")
_REDGIFS_PATH_RE = re.compile(r"/(?:watch|ifr)/([A-Za-z]{3,80})/?")

_BEHANCE_PATH_RE = re.compile(rf"/gallery/([0-9]+)(?:/{_SLUG})?/?")
_PATREON_PATH_RE = re.compile(r"/posts/(?:[A-Za-z0-9_%.~-]{0,300}-)?([0-9]+)/?")
UNSPLASH_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")
_UNSPLASH_PATH_RE = re.compile(r"/photos/(?:[A-Za-z0-9%.~-]{0,300}-)?([A-Za-z0-9_-]{11})/?")
NICONICO_ID_RE = re.compile(r"(?:sm|nm|so)[1-9][0-9]{0,11}")
_NICONICO_PATH_RE = re.compile(r"/watch/((?:sm|nm|so)[0-9]{1,12})/?")


def _x(host, path):
    m = _X_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to a post on X (https://x.com/<name>/status/<id>)")
    return {"id": m.group(1)}


def _tiktok(host, path):
    m = _TIKTOK_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to a TikTok video (https://www.tiktok.com/@<name>/video/<id>)")
    handle, what, pid = m.groups()
    if what == "photo":
        raise BadLink("TikTok photo posts cannot be saved: yt-dlp downloads videos")
    if not TIKTOK_HANDLE_RE.fullmatch(handle):
        raise BadLink("not a TikTok profile name")
    return {"id": pid, "handle": handle}


def _reddit(host, path):
    if host == "redd.it":
        m = re.fullmatch(r"/([a-z0-9]{1,12})/?", path)
        if m is None:
            raise BadLink("not a link to a Reddit post (https://redd.it/<id>)")
        return {"id": m.group(1)}
    if _REDDIT_SHARE_RE.fullmatch(path):
        raise BadLink("a Reddit share link (/s/...) only Reddit can resolve: open it and save from the post's "
                      "own page")
    m = _REDDIT_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to a Reddit post (https://www.reddit.com/r/<sub>/comments/<id>/...)")
    return {"id": m.group(1) or m.group(2)}


def _bluesky(host, path):
    m = _BSKY_PATH_RE.fullmatch(path)
    if m is None or not BSKY_ID_RE.fullmatch(m.group(2)):
        raise BadLink("not a link to a Bluesky post (https://bsky.app/profile/<handle>/post/<id>)")
    if not BSKY_HANDLE_RE.fullmatch(m.group(1)):
        raise BadLink("not a Bluesky handle")
    return {"id": m.group(2), "handle": m.group(1).lower()}


def _pixiv(host, path):
    m = _PIXIV_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to a Pixiv artwork (https://www.pixiv.net/artworks/<id>)")
    return {"id": m.group(1)}


def _tumblr(host, path):
    blog = _TUMBLR_HOST_RE.fullmatch(host)
    if blog and blog.group(1) in TUMBLR_NOT_BLOGS:
        if host != "www.tumblr.com":
            raise BadLink(f"{host} is Tumblr's own, not a blog")
        blog = None
    if blog:
        m = _TUMBLR_BLOG_PATH_RE.fullmatch(path)
        name, pid = blog.group(1), m and m.group(1)
    else:
        m = _TUMBLR_PATH_RE.fullmatch(path)
        name, pid = m and m.group(1).lower(), m and m.group(2)
    if m is None:
        raise BadLink("not a link to a Tumblr post (https://www.tumblr.com/<blog>/<id>)")
    if not TUMBLR_HANDLE_RE.fullmatch(name) or name in TUMBLR_NOT_BLOGS:
        raise BadLink("not a Tumblr blog name")
    return {"id": pid, "handle": name}


def _pinterest(host, path):
    m = _PINTEREST_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to a Pinterest pin (https://www.pinterest.com/pin/<id>/)")
    return {"id": m.group(1)}


def _deviantart(host, path):
    m = _DEVIANTART_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to a DeviantArt deviation (https://www.deviantart.com/<name>/art/<title>-<id>)")
    if m.group(3):
        return {"id": m.group(3)}
    return {"id": m.group(2), "handle": m.group(1)}


def _imgur(host, path):
    if host == "i.imgur.com":
        m = _IMGUR_FILE_RE.fullmatch(path)
        if m is None:
            raise BadLink("not a link to an Imgur image (https://i.imgur.com/<id>.jpg)")
        return {"id": m.group(1)}
    m = _IMGUR_PATH_RE.fullmatch(path)
    if m is None or (m.group(1) is None and m.group(2).lower() in IMGUR_NOT_IDS):
        raise BadLink("not a link to an Imgur image, album or post (https://imgur.com/a/<id>)")
    kind = {None: None, "a": "album"}.get(m.group(1), "gallery")
    return {"id": m.group(2), **({"kind": kind} if kind else {})}


def _twitch(host, path):
    m = (_TWITCH_CLIPS_PATH_RE if host == "clips.twitch.tv" else _TWITCH_PATH_RE).fullmatch(path)
    if m is None or not TWITCH_ID_RE.fullmatch(m.group(1)) or m.group(1) == "embed":
        raise BadLink("not a link to a Twitch clip (https://clips.twitch.tv/<clip>); only clips can be saved")
    return {"id": m.group(1)}


def _bilibili(host, path):
    m = _BILIBILI_PATH_RE.fullmatch(path)
    if m is None:
        if re.fullmatch(r"/video/av[0-9]+/?", path, re.IGNORECASE):
            raise BadLink("an old av link: open it and save from the video's BV link (/video/BV...)")
        raise BadLink("not a link to a Bilibili video (https://www.bilibili.com/video/BV...)")
    return {"id": m.group(1)}


def _youtube(host, path):
    m = _YOUTUBE_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to a YouTube Short (https://www.youtube.com/shorts/<id>); only Shorts can be "
                      "saved")
    return {"id": m.group(1)}


def _redgifs(host, path):
    m = _REDGIFS_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to a video on that site (/watch/<id>)")
    return {"id": m.group(1).lower()}


def _behance(host, path):
    m = _BEHANCE_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to a Behance project (https://www.behance.net/gallery/<id>/<title>)")
    return {"id": m.group(1)}


def _patreon(host, path):
    m = _PATREON_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to a Patreon post (https://www.patreon.com/posts/<title>-<id>)")
    return {"id": m.group(1)}


def _unsplash(host, path):
    m = _UNSPLASH_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to an Unsplash photo (https://unsplash.com/photos/<title>-<id>)")
    return {"id": m.group(1)}


def _niconico(host, path):
    m = _NICONICO_PATH_RE.fullmatch(path)
    if m is None:
        raise BadLink("not a link to a Niconico video (https://www.nicovideo.jp/watch/sm<number>)")
    return {"id": m.group(1)}


def _same(pid, want):
    return pid == want


# platform -> what saves one of its posts. ``hosts``: the link's host, whole
# (lowercase), nothing else, or matching ``host_re`` whole; ``short``:
# short-link hosts, refused with a hint. ``parse(host, path)``: the params
# of a link of that host (id, and handle or kind where the tool's link needs
# them), else raises BadLink. ``id``/``handle``: the patterns the params are
# held to again before a run; ``link``: the link the tool gets, from them.
# ``indexed``: the platform names its parser gives the post (the first is
# the one FeedVault's post id has); ``same(post id, id)``: whether a post the
# tool saved is the one asked for; ``any(params)``: when the link names no
# post id FeedVault indexes (a Twitch clip's id is a number only the site
# knows, an Imgur album's files are posts of their own), the saved post with
# the lowest id stands for it and FeedVault is not asked beforehand.
PLATFORMS = {
    "twitter": {"tool": "gallery-dl", "name": "X", "parse": _x, "id": ID_RE,
                "hosts": {"x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com",
                          "mobile.twitter.com"},
                "short": {"t.co"},
                "link": lambda p: f"https://x.com/i/web/status/{p['id']}",
                "profile": "https://x.com/{handle}"},
    "tiktok": {"tool": "yt-dlp", "name": "TikTok", "parse": _tiktok, "id": ID_RE, "handle": TIKTOK_HANDLE_RE,
               "handle_required": True,
               "hosts": {"tiktok.com", "www.tiktok.com", "m.tiktok.com"},
               "short": {"vm.tiktok.com", "vt.tiktok.com"},
               "link": lambda p: f"https://www.tiktok.com/@{p['handle']}/video/{p['id']}",
               "profile": "https://www.tiktok.com/@{handle}"},
    "reddit": {"tool": "gallery-dl", "name": "Reddit", "parse": _reddit, "id": REDDIT_ID_RE,
               "hosts": {"reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com", "np.reddit.com",
                         "m.reddit.com", "sh.reddit.com", "redd.it"},
               "short": set(),
               "link": lambda p: f"https://www.reddit.com/gallery/{p['id']}",
               "profile": "https://www.reddit.com/user/{handle}"},
    "bluesky": {"tool": "gallery-dl", "name": "Bluesky", "parse": _bluesky, "id": BSKY_ID_RE,
                "handle": BSKY_HANDLE_RE, "handle_required": True,
                "hosts": {"bsky.app"}, "short": set(),
                "link": lambda p: f"https://bsky.app/profile/{p['handle']}/post/{p['id']}",
                "profile": "https://bsky.app/profile/{handle}"},
    "pixiv": {"tool": "gallery-dl", "name": "Pixiv", "parse": _pixiv, "id": ID_RE,
              "hosts": {"pixiv.net", "www.pixiv.net"}, "short": set(),
              "link": lambda p: f"https://www.pixiv.net/artworks/{p['id']}",
              "profile": "https://www.pixiv.net/users/{handle}"},
    "tumblr": {"tool": "gallery-dl", "name": "Tumblr", "parse": _tumblr, "id": ID_RE, "handle": TUMBLR_HANDLE_RE,
               "handle_required": True,
               "hosts": {"tumblr.com", "www.tumblr.com"}, "host_re": _TUMBLR_HOST_RE, "short": {"tmblr.co"},
               "link": lambda p: f"https://www.tumblr.com/{p['handle']}/{p['id']}",
               "profile": "https://www.tumblr.com/{handle}"},
    "pinterest": {"tool": "gallery-dl", "name": "Pinterest", "parse": _pinterest, "id": ID_RE,
                  "hosts": {"pinterest.com", "www.pinterest.com"}, "host_re": _PINTEREST_HOST_RE,
                  "short": {"pin.it"},
                  "link": lambda p: f"https://www.pinterest.com/pin/{p['id']}/",
                  "profile": "https://www.pinterest.com/{handle}/"},
    "deviantart": {"tool": "gallery-dl", "name": "DeviantArt", "parse": _deviantart, "id": ID_RE,
                   "handle": DEVIANTART_HANDLE_RE,
                   "hosts": {"deviantart.com", "www.deviantart.com"}, "short": {"fav.me"},
                   "link": lambda p: (f"https://www.deviantart.com/{p['handle']}/art/{p['id']}" if p.get("handle")
                                      else f"https://www.deviantart.com/view/{p['id']}"),
                   "profile": "https://www.deviantart.com/{handle}",
                   # Its metadata's ids are not all the link's number: the one post saved is it.
                   "any": lambda p: True},
    "imgur": {"tool": "gallery-dl", "name": "Imgur", "parse": _imgur, "id": IMGUR_ID_RE,
              "kinds": ("album", "gallery"),
              "hosts": {"imgur.com", "www.imgur.com", "m.imgur.com", "i.imgur.com"}, "short": set(),
              "link": lambda p: f"https://imgur.com/{_IMGUR_PREFIX.get(p.get('kind'), '')}{p['id']}",
              "profile": "https://imgur.com/user/{handle}",
              "any": lambda p: p.get("kind") is not None},
    "twitch": {"tool": "yt-dlp", "name": "Twitch", "parse": _twitch, "id": TWITCH_ID_RE,
               "hosts": {"clips.twitch.tv", "twitch.tv", "www.twitch.tv", "m.twitch.tv"}, "short": set(),
               "indexed": ("twitch", "twitchclips"),
               "link": lambda p: f"https://clips.twitch.tv/{p['id']}",
               "profile": "https://www.twitch.tv/{handle}",
               "any": lambda p: True},
    "bilibili": {"tool": "yt-dlp", "name": "Bilibili", "parse": _bilibili, "id": BILIBILI_ID_RE,
                 "hosts": {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}, "short": {"b23.tv"},
                 "link": lambda p: f"https://www.bilibili.com/video/{p['id']}",
                 "profile": "https://space.bilibili.com/{handle}",
                 # A video in parts: yt-dlp saves the first, as <id>_p1.
                 "same": lambda pid, want: pid == want or re.fullmatch(rf"{want}_p[0-9]+", pid) is not None},
    "youtube": {"tool": "yt-dlp", "name": "YouTube", "parse": _youtube, "id": YOUTUBE_ID_RE,
                "hosts": {"youtube.com", "www.youtube.com", "m.youtube.com"}, "short": {"youtu.be"},
                "link": lambda p: f"https://www.youtube.com/shorts/{p['id']}",
                "profile": "https://www.youtube.com/@{handle}"},
    "redgifs": {"tool": "gallery-dl", "name": "that site", "parse": _redgifs, "id": REDGIFS_ID_RE,
                "hosts": {"redgifs.com", "www.redgifs.com", "v3.redgifs.com"}, "short": set(),
                "link": lambda p: f"https://www.redgifs.com/watch/{p['id']}",
                "profile": "https://www.redgifs.com/users/{handle}"},
    "behance": {"tool": "gallery-dl", "name": "Behance", "parse": _behance, "id": ID_RE,
                "hosts": {"behance.net", "www.behance.net"}, "short": set(),
                "link": lambda p: f"https://www.behance.net/gallery/{p['id']}",
                "profile": "https://behance.net/{handle}"},
    "patreon": {"tool": "gallery-dl", "name": "Patreon", "parse": _patreon, "id": ID_RE,
                "hosts": {"patreon.com", "www.patreon.com"}, "short": set(),
                "link": lambda p: f"https://www.patreon.com/posts/{p['id']}",
                "profile": "https://patreon.com/{handle}"},
    "unsplash": {"tool": "gallery-dl", "name": "Unsplash", "parse": _unsplash, "id": UNSPLASH_ID_RE,
                 "hosts": {"unsplash.com", "www.unsplash.com"}, "short": set(),
                 "link": lambda p: f"https://unsplash.com/photos/{p['id']}",
                 "profile": "https://unsplash.com/@{handle}"},
    "niconico": {"tool": "yt-dlp", "name": "Niconico", "parse": _niconico, "id": NICONICO_ID_RE,
                 "hosts": {"nicovideo.jp", "www.nicovideo.jp", "sp.nicovideo.jp"}, "short": {"nico.ms"},
                 "link": lambda p: f"https://www.nicovideo.jp/watch/{p['id']}",
                 "profile": "https://nicovideo.jp/user/{handle}"},
}
for _platform, _spec in PLATFORMS.items():
    _spec.setdefault("indexed", (_platform,))
    _spec.setdefault("same", _same)
    _spec.setdefault("any", lambda p: False)
    _spec["kind"] = f"{_spec['tool']}-post"
del _platform, _spec

# A profile's link, as the userscript's Add profile adds it: the folder a
# save falls back to is the one that source would get (sources.default_folder).
PROFILE_LINKS = {p: spec["profile"] for p, spec in PLATFORMS.items()}
LINK_HELP = ("send { \"url\": \"<a post's link>\" }: a post on X, TikTok, Reddit, Bluesky, Pixiv, Tumblr, "
             "Pinterest, DeviantArt, Imgur, Behance, Patreon or Unsplash, a Twitch clip, a Bilibili or Niconico "
             "video or a YouTube Short, and nothing else")


class BadLink(ValueError):
    """Not a post link this can save; the message is for the user."""


def _platform_of(host):
    for platform, spec in PLATFORMS.items():
        if host in spec["hosts"] or (spec.get("host_re") and spec["host_re"].fullmatch(host)):
            return platform
    return None


def parse_link(text):
    """{platform, id, and handle or kind where the tool's link needs them} of
    a post link, else raises BadLink. Query and fragment are dropped;
    nothing is fetched (a short link is refused, not followed)."""
    if not isinstance(text, str) or not text or len(text) > LINK_MAX \
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in text) or not text.isascii():
        raise BadLink("not a post link")
    try:
        u = urlsplit(text)
        port = u.port
    except ValueError:
        raise BadLink("not a post link")
    if u.scheme not in ("http", "https"):
        raise BadLink("only http and https links")
    if u.username is not None or u.password is not None or "@" in u.netloc or port not in (None, 80, 443):
        raise BadLink("a link with a login part or a port is refused")
    host = (u.hostname or "").lower()
    platform = _platform_of(host)
    if platform is None:
        short = next((spec["name"] for spec in PLATFORMS.values() if host in spec["short"]), None)
        if short:
            raise BadLink(f"{host} is a short link, which only {short} can resolve: open it and save "
                          "from the post's own page")
        raise BadLink(f"{host or 'that'} is not a site FeedVault can save a post from")
    params = PLATFORMS[platform]["parse"](host, u.path)
    if not PLATFORMS[platform]["id"].fullmatch(params["id"]):
        raise BadLink("not a post id")
    return {"platform": platform, **params}


def link_of(params):
    """The link the tool gets, built from checked params only. Raises
    jobs.BadRequest."""
    platform, pid, handle, kind = (params.get(k) for k in ("platform", "id", "handle", "kind"))
    spec = PLATFORMS.get(platform) if isinstance(platform, str) else None
    if spec is None or not isinstance(pid, str) or not spec["id"].fullmatch(pid):
        raise jobs.BadRequest("not a post FeedVault can save")
    if handle is not None or spec.get("handle_required"):
        if spec.get("handle") is None:
            raise jobs.BadRequest(f"a {spec['name']} save takes no name")
        if not isinstance(handle, str) or not spec["handle"].fullmatch(handle):
            raise jobs.BadRequest(f"not a {spec['name']} profile name")
    if kind is not None and kind not in spec.get("kinds", ()):
        raise jobs.BadRequest(f"a {spec['name']} save takes no kind")
    return spec["link"](params)


def post_id(params):
    """The FeedVault post id the save is for, or None when only the saved
    post says it (the spec's ``any``)."""
    spec = PLATFORMS[params["platform"]]
    return None if spec["any"](params) else f"{spec['indexed'][0]}:{params['id']}"


def staging(params, cfg=None):
    tool = PLATFORMS[params["platform"]]["tool"]
    return os.path.join((cfg or config.load())["data_directory"], tool, "saving", f"{params['platform']}-{params['id']}")


def _build(params, tool):
    if (PLATFORMS.get(params.get("platform")) or {}).get("tool") != tool:
        raise jobs.BadRequest("not a post of this kind")
    link = link_of(params)
    cfg = config.load()
    if not cfg["media_roots"]:
        raise jobs.BadRequest("add a media root in Settings first")
    stage = staging(params, cfg)
    # Both tools expand $NAME in the folder they are given (os.path.expandvars).
    if "$" in stage:
        raise jobs.BadRequest("the data directory holds a $, which the tool would expand")
    session = sync.session_of(tool, sources.clean_options(None), cfg)
    # With no metadata files (the setting), named and embedded as such a
    # sync's: the metadata is still written, only to find the owner, and
    # left in the saving folder (_place).
    # yt-dlp embeds with ffmpeg: with none found, a full save (sync.yt_dlp_mode).
    mode = sync.metadata_of(tool, {}, cfg)
    bare = (sync.yt_dlp_mode(mode) if tool == "yt-dlp" else mode) == "none"
    if tool == "gallery-dl":
        args = [*sync.config_flags(tool, cfg), "--write-metadata",
                *(["-f", sync.GALLERY_DL_BARE] if bare else []), "-D", stage]
    else:
        flags = ["--write-info-json", *[f for f in sync.YT_DLP_EMBED if f != "--no-write-info-json"],
                 *sync.ffmpeg_flags("none")] if bare else ["--write-info-json", "--write-thumbnail"]
        # The output template is %-formatted: a % in the folder is doubled.
        args = [*sync.config_flags(tool, cfg), *flags, "--no-playlist",
                "-o", os.path.join(stage.replace("%", "%%"), sync.yt_dlp_name("none" if bare else "full"))]
    return {"tool": tool, "args": [*args, *sync.cookie_flags(session), "--", link]}


def _start(params, note, argv=None):
    """Right before the tool starts: an empty saving folder (a cancelled
    run may have left files)."""
    link_of(params)
    stage = staging(params)
    save._clear(stage)
    config.make_private_dir(stage)


def _strip_cookies(job, note):
    """After yt-dlp: the info JSON it wrote without the cookies it copies
    into it, before anything moves (as after a sync)."""
    params = job["params"]
    if job["started_at"] is None:
        return
    cleaned, failed = info_cookies.after_sync(staging(params), {})
    if cleaned:
        note(f"cookies removed from {cleaned} info JSON{'' if cleaned == 1 else 's'}")
    for path, error in failed:
        note(f"could not remove the cookies from {path}: {error}")


# ---------------------------------------------------------------------------
# Where the files go
# ---------------------------------------------------------------------------

def _usable(folder, roots):
    real = sources.inside_root(folder, roots) if folder else None
    return real if real and not sources.in_saved(real, roots) else None


def owner_folder(conn, roots, platform, tool, author_id, handle, site=None):
    """The folder a post of this owner goes to: the folder of the owner's
    gallery-dl or yt-dlp source (this tool's first), else of one whose link
    names the handle, else the folder holding most of the owner's posts
    those tools got, else the folder a new source for the handle would
    download into (``<first root>/<site>/<name>``, made), else
    ``<first root>/_saved``. Always inside a media root. ``platform``: the
    one the post is indexed under; ``site``: the PLATFORMS key whose profile
    link that new source would have (the same unless the tool names it
    otherwise)."""
    site = site or platform
    handle = handle if isinstance(handle, str) and handle else None
    keys = [people.canonical(conn, platform, a) for a in (author_id, handle and handle.lower()) if a]
    for key in keys:
        for (folder,) in conn.execute("SELECT folder FROM sources WHERE tool != 'instaloader' AND platform = ? "
                                      "AND author_id = ? ORDER BY tool = ? DESC, id", (*key, tool)):
            if _usable(folder, roots):
                return folder
    if handle:
        for folder, target in conn.execute("SELECT folder, target FROM sources WHERE tool != 'instaloader' "
                                           "AND platform = ? ORDER BY tool = ? DESC, id", (platform, tool)):
            if (sources.profile_handle(target) or "").lower() == handle.lower() and _usable(folder, roots):
                return folder
    for key in keys:
        clause, args = db.post_filter(platform=key[0], author=key[1])
        counts = {}
        for (path,) in conn.execute(f"SELECT p.meta_path {db._FROM} {clause} "
                                    f"AND p.tool IN ('gallery-dl', 'yt-dlp')", args):
            folder = os.path.dirname(path)
            if _usable(folder, roots):
                counts[folder] = counts.get(folder, 0) + 1
        if counts:
            return max(counts, key=lambda f: (counts[f], f))
    name = handle.lstrip("@") if handle else None
    if name and site in PROFILE_LINKS and re.sub(r"[^a-z0-9._-]+", "_", name.lower()).strip("."):
        return sources.default_folder(tool, site, PROFILE_LINKS[site].format(handle=name), roots)
    return os.path.join(roots[0], save.SAVED)


def _read(params, stage):
    """The post the tool saved, as its parser reads the saving folder, or None."""
    platform = params["platform"]
    try:
        names = [n for n in os.listdir(stage) if os.path.isfile(os.path.join(stage, n))]
    except OSError:
        return None
    spec = PLATFORMS[platform]
    parser = gallery_dl_parser if spec["tool"] == "gallery-dl" else yt_dlp_parser
    # Only the post asked for: a retweet's link saves the original under its
    # own id, which is not the one FeedVault would answer for. Where the link
    # names no id FeedVault indexes (the spec's ``any``), the one saved.
    posts = [p for p in parser.parse_dir(stage, stage, names).posts if p.platform in spec["indexed"] and p.post_id]
    found = next((p for p in posts if spec["same"](p.post_id, params["id"])), None)
    if found is None and spec["any"](params) and posts:
        found = min(posts, key=lambda p: p.post_id)
    return found


def _place(params, stage, roots, note):
    """Move the saved files to the owner's folder. Returns (the folder, the
    post's archive entries as its metadata gives them: archives.post_entries,
    its FeedVault post id), or (None, None, None) when the tool saved no post."""
    post = _read(params, stage)
    if post is None:
        return None, None, None
    conn = db.connect()
    tool = PLATFORMS[params["platform"]]["tool"]
    parser = gallery_dl_parser if tool == "gallery-dl" else yt_dlp_parser
    if tool == "gallery-dl":
        archives.installed_formats()           # read now, so post_entries has them (it never starts gallery-dl)
    entries = archives.post_entries({"id": post.id, "tool": post.tool, "meta_path": post.meta_path,
                                     "side_files": json.dumps(post.side_files)})
    folder = owner_folder(conn, roots, post.platform, tool, post.author_id, post.author_handle,
                          site=params["platform"])
    os.makedirs(folder, exist_ok=True)
    # Without its metadata only where the folder's syncs write none either,
    # and named so (_build) that the parser reads it from its names; there
    # the folder is the account (never _saved, which is nobody's).
    named = bool(post.media) and parser._BARE_RE.fullmatch(os.path.basename(post.media[0].path)) is not None
    bare = sync.folder_metadata(conn, tool, folder) == "none" and not sources.in_saved(folder, roots)
    if bare and not named:
        note("metadata kept: the post was downloaded with it (the setting is not none)")
    bare = bare and named
    moved = kept = 0
    for name in sorted(os.listdir(stage)):
        src, dst = os.path.join(stage, name), os.path.join(folder, name)
        if not os.path.isfile(src) or os.path.islink(src):
            continue
        if bare and name.endswith(".json"):
            continue                           # left in the saving folder, removed with it
        if os.path.lexists(dst):
            kept += 1                          # never over a file already there
            continue
        shutil.move(src, dst)
        moved += 1
    note(f"{moved} file{'' if moved == 1 else 's'} moved to {folder}"
         + (f"; {kept} already there, kept as they were" if kept else ""))
    return folder, entries, f"{post.platform}:{post.post_id}"


def record(conn, pid, entries=None):
    """Add the post's entries to the download archives, as trashing it
    would (archives.post_entries, with the installed gallery-dl's formats):
    a sync of its profile skips it. ``entries``: as its metadata gave them
    before it moved (it may have moved without), else the indexed post's.
    Returns how many were new."""
    data_dir = config.load()["data_directory"]
    if entries is not None:
        return sum(len(archives.add(tool, e, data_dir)) for tool, e in entries.items())
    row = conn.execute("SELECT id, tool, meta_path, side_files FROM posts WHERE id = ?", (pid,)).fetchone()
    if row is None:
        return 0
    if row["tool"] == "gallery-dl":
        archives.installed_formats()           # read now, so post_entries has them (it never starts gallery-dl)
    return sum(len(archives.add(tool, e, data_dir)) for tool, e in archives.post_entries(row).items())


# ---------------------------------------------------------------------------
# How it went
# ---------------------------------------------------------------------------

MESSAGES = {
    "rate_limited": "{name} is limiting requests: wait a while before saving again",
    "not_found": "Post not found: removed, or only visible when logged in",
    "private": "Private post: the cookies in use do not have access to it",
    "login_required": "{name} wants a logged-in session for this post; see Settings → Tools (browser cookies)",
    "generic": "{tool} failed",
}
# A private post when the save used no cookies (mode "none", #124).
NO_SESSION = "Private post and no cookies in use: set a browser's cookies with access in Settings → Tools"


def _outcome(params, code, lines, index, note=None):
    platform = params["platform"]
    spec = PLATFORMS[platform]
    stage = staging(params)
    roots = config.load()["media_roots"]
    result = {"post": None, "folder": None, "added": 0, "updated": 0, "error": None, "line": None,
              "account": None, "person": None, "archived": 0}
    notes = []
    label = f"{platform}:{params['id']}"
    pid = None
    try:
        folder, entries, pid = _place(params, stage, roots, notes.append) if roots and code == 0 \
            else (None, None, None)
    except OSError as e:                       # a folder that cannot be made or written
        folder, entries = None, None
        result["error"] = "generic"
        notes.append(f"could not move the files: {e.strerror or e}")
    for text in notes:
        print(f"[save] {label}: {text}")
        if note:
            note(text)
    save._clear(stage)
    if folder:
        report = scanner.index_dirs(roots, [folder], new=True)
        result.update(folder=folder, added=report["added"], updated=report["updated"])
        conn = db.connect()
        if pid and db.saved_ids(conn, [pid]):
            result["post"] = pid
            result["archived"] = record(conn, pid, entries)
            row = conn.execute("SELECT platform, author_id FROM posts WHERE id = ?", (pid,)).fetchone()
            if row["author_id"]:
                key = people.canonical(conn, row["platform"], row["author_id"])
                result["account"] = {"platform": key[0], "id": key[1]}
                a = db.accounts(conn).get(key)
                result["person"] = a["person"]["id"] if a and a["person"] else None
    if result["error"]:
        return "failed", result, f"Downloaded, but {notes[-1]}"
    if code == 0 and result["post"]:
        return "done", result, f"Saved in {os.path.basename(folder)}"
    if code == 0:
        result["error"] = "generic"
        return "failed", result, f"{spec['tool']} saved no post" + (" (a post with no media?)" if
                                                                     platform == "twitter" else "")
    result["error"], line = sync.classify(lines, health.TABLES[spec["tool"]])
    result["line"] = health.scrub(line)
    message = MESSAGES[result["error"]].format(name=spec["name"], tool=spec["tool"])
    if result["error"] == "private" and sync.tool_settings(spec["tool"])["session"]["mode"] == "none":
        message = NO_SESSION                   # the setting _build read: a save has no session of its own
    if result["error"] == "generic" and result["line"]:
        message = f"{message}: {result['line'][:200]}"
    return "failed", result, message


def _name_of(params):
    return (PLATFORMS.get(params.get("platform")) or {}).get("name", "a")


def _ended(job):
    """What a run left in its saving folder (see save._ended)."""
    params = job["params"]
    if job["started_at"] is not None and params.get("platform") in PLATFORMS \
            and isinstance(params.get("id"), str) and PLATFORMS[params["platform"]]["id"].fullmatch(params["id"]):
        save._clear(staging(params))


PARAMS = {"platform": {"type": "choice", "choices": sorted(PLATFORMS)}, "id": {"type": "text", "max": 100},
          "handle": {"type": "text", "max": 253, "required": False},
          "kind": {"type": "choice", "choices": ["album", "gallery"], "required": False}}
TOOL_NAMES = {}
for _spec in PLATFORMS.values():
    TOOL_NAMES.setdefault(_spec["tool"], []).append(_spec["name"])

# One job kind per tool, for every platform it saves (``_build`` checks the pair).
for _tool, _names in TOOL_NAMES.items():
    jobs.register(f"{_tool}-post", label=f"Save a post ({_tool})", params=PARAMS,
                  build=lambda params, t=_tool: _build(params, t), group=_tool,
                  start=_start, outcome=_outcome, ended=_ended,
                  after=_strip_cookies if _tool == "yt-dlp" else None,
                  pause=lambda params, t=_tool: sync.tool_settings(t)["pause"],
                  describe=lambda params, argv: f"Save {_name_of(params)} post {params.get('id')}")
    save.KINDS.add(f"{_tool}-post")


# ---------------------------------------------------------------------------
# Starting one
# ---------------------------------------------------------------------------

def submit(params):
    """save.queue for a parsed link: (job, already queued or running)."""
    return save.queue(PLATFORMS[params["platform"]]["kind"], params, ("platform", "id", "kind"))
