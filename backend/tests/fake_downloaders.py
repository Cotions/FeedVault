#!/usr/bin/env python3
"""Stand-ins for gallery-dl and yt-dlp, for tests and the demo: never touch the network.

Install on a PATH as ``gallery-dl`` / ``yt-dlp`` (a small script calling
``gallery_dl_main`` or ``yt_dlp_main``). Both read their accounts from the
JSON file named by FAKE_DOWNLOADS (default ``fake_downloads.json`` beside
this script), keyed by the profile link FeedVault passes:

    {"accounts": {
        "https://x.com/someone/media": {
            "category": "twitter", "user": {"id": 900, "name": "someone", "nick": "Some One"},
            "posts": [{"id": "1800000000000000001", "ts": 1717243200, "text": "…", "files": 2}]},
        "https://tiktok.com/@someone": {
            "extractor_key": "TikTok", "uploader_id": "6800000000000000009", "uploader": "someone",
            "channel": "Some One", "videos": [{"id": "7300000000000000001", "ts": 1717243200,
                                               "title": "…", "description": "…", "duration": 12}],
            "pinned": ["7300000000000000001"]}},
     "fail": null | "429" | "login" | "private" | "notfound",
     "config_cookies": false, "config_no_metadata": false}

An account may have its own "fail" (one of the same, or "cookies" for
yt-dlp: its browser's cookie database is not there), used when the top
one is null. Failures print the lines the real tools print for them
(health.py lists them).

and behave like gallery-dl 1.32 and yt-dlp 2026.08 for one profile link with
the flags FeedVault passes, newest post first:

- both: the flag that skips the user's config (``--config-ignore``,
  ``--ignore-config``). Its only effect: with ``config_no_metadata`` (the
  user's config turns metadata off) no metadata is written without it.
- both: ``--simulate`` (and yt-dlp's ``--no-playlist``), as Settings →
  Downloaders → Test runs them on one public item: one line and exit 0,
  or the ``fail`` setting's output and exit code; writes nothing.
- gallery-dl: ``--write-metadata`` (``<file>.<ext>.json`` beside each file,
  shaped like the fixtures), ``--download-archive`` (its SQLite table, one
  ``<category><archive_fmt>`` entry per file), ``-o skip=abort:N`` (stops
  after N files in a row already in the archive or on disk), ``-D``,
  ``-o include=a,b`` (one child per kind, each with its own abort count: a
  post lists the kinds it is in as ``"in": [...]``; without include, the
  posts with no ``in`` or the account's ``"default"`` kind in it),
  ``--filter`` (evaluated as gallery-dl does: the file's metadata as names,
  ``date`` a datetime, a missing one None, ``datetime``, ``exts_image`` and
  ``exts_video`` defined), ``--date-after`` (stops at the first post at or
  before it), ``--post-range 1-N`` (stops after the Nth post) and ``-f``
  (the file name: ``{a|b}``, ``{num:>02}`` and ``{date:?<before>/<after>/<strftime>}``
  of the file's metadata, as gallery-dl's formatter has them).
- yt-dlp: ``--write-info-json --write-thumbnail``, ``--download-archive``
  (``<extractor> <id>`` lines), ``--break-on-existing`` (exit 101 at the first
  archived video), ``-o`` (``%(uploader_id)s``, ``%(upload_date)s``,
  ``%(id)s``, ``%(ext)s``, ``%%``), ``--match-filters "duration <= N"``,
  ``--dateafter YYYYMMDD`` (skips older videos), ``--break-match-filters
  "upload_date >=? YYYYMMDD"`` (exit 101 at the first older one) and
  ``--playlist-items 1:N`` (the first N listed), ``%(a,b)s`` and
  ``%(extractor_key)s`` in ``-o``, ``--no-write-info-json``,
  ``--no-write-thumbnail``, ``--embed-metadata`` (the title, description,
  uploader and link appended to the video as a FAKETAGS line that
  fake_ffprobe reads back; ``--embed-thumbnail``, ``--embed-chapters``,
  ``--no-embed-info-json``, ``--remux-video`` and ``--ffmpeg-location``
  change nothing else). A
  YouTube channel also gets its playlist info JSON. ``pinned`` videos are
  listed first, as TikTok lists a profile's pinned videos. With
  ``--cookies-from-browser`` (or ``config_cookies``: cookies from the
  user's own yt-dlp config) the info JSON holds the cookies, as yt-dlp's
  does (``cookies`` in each format and at the top, a ``Cookie`` in their
  ``http_headers``). Each tool says it read the browser's cookies as it
  does ("[cookies][info] Extracted 12 cookies from Firefox", "Extracted 12
  cookies from firefox"), unless the "cookies" fail says it could not.

A link to one post (gallery-dl ``https://x.com/i/web/status/<id>``, yt-dlp
``https://www.tiktok.com/@<name>/video/<id>``, as Save passes them) gets
that post from whichever account has it, alone (a post of another site:
an account put under the link Save passes, its "category" any other
gallery-dl category, its posts' metadata the keys most extractors use); one no account has fails as
the tools do for a removed post ("NotFoundError: Requested Tweet could not
be found", "Video not available, status code 10204"). A tweet with
"retweet_of": <id> saves that tweet's files (a retweet's link gives the
original), one with "cut": true stops with an error after its first file.

Every run appends {"tool", "argv", "at"} as one JSON line to
FAKE_DOWNLOADS_LOG, when set.
"""
import argparse
import collections
import json
import os
import re
import sqlite3
import struct
import sys
import time
import zlib
from datetime import datetime, timezone


def png(path, rgb):
    raw = b"".join(b"\x00" + bytes(rgb) * 32 for _ in range(32))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def mp4(path):
    with open(path, "wb") as f:
        f.write(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)


def colour(text):
    return tuple((sum(map(ord, text)) * k) % 256 for k in (3, 7, 11))


def _data():
    path = os.environ.get("FAKE_DOWNLOADS") or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                            "fake_downloads.json")
    with open(path) as f:
        return json.load(f)


def _log(tool, argv):
    if os.environ.get("FAKE_DOWNLOADS_LOG"):
        with open(os.environ["FAKE_DOWNLOADS_LOG"], "a") as f:
            f.write(json.dumps({"tool": tool, "argv": argv, "at": time.time()}) + "\n")


# --- gallery-dl ---------------------------------------------------------------

GALLERY_DL_FAIL = {
    "429": ("HttpError", "'429 Too Many Requests' for 'https://api.x.com/graphql'", 4),
    "login": ("AuthRequired", "authenticated cookies needed to access this timeline", 16),
    "private": ("AuthorizationError", "{name}'s Tweets are protected", 16),
    "notfound": ("NotFoundError", "Requested user could not be found", 4),
    "odd": ("HttpError", "'500 Internal Server Error' for 'https://api.x.com/graphql'", 4),   # no state: an error
}


def _gallery_dl_files(account, post):
    """(file name, metadata) per file of a post, as gallery-dl would name them."""
    date = datetime.fromtimestamp(post["ts"], timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    user = account["user"]
    out = []
    if account["category"] == "twitter":
        for num in range(1, post.get("files", 1) + 1):
            ext = "mp4" if post.get("video") else "jpg"
            out.append((f"{post['id']}_{num}.{ext}", {
                "category": "twitter", "subcategory": "media", "tweet_id": int(post["id"]), "retweet_id": 0,
                "quote_id": 0, "num": num, "count": post.get("files", 1), "date": date,
                "content": post.get("text", ""), "author": user, "user": user, "favorite_count": 3,
                "reply_count": 1, "view_count": 40, "hashtags": [], "type": "video" if post.get("video") else "photo",
                "filename": f"{post['id']}{num:x}", "extension": ext}))
    elif account["category"] != "tiktok":       # any other site: the keys most extractors use
        for num in range(1, post.get("files", 1) + 1):
            ext = "mp4" if post.get("video") else "jpg"
            out.append((f"{account['category']}_{post['id']}_{num}.{ext}", {
                "category": account["category"], "subcategory": "post", "id": post["id"], "num": num,
                "date": date, "title": post.get("text", ""), "author": user, "filename": f"{post['id']}_{num}",
                "extension": ext}))
    else:                                       # tiktok
        n = post.get("files", 0)
        items = [(0, "", "mp4")] if not n else [(i, f"{post['id'][-6:]}{i:02d}", "jpg") for i in range(1, n + 1)]
        for num, file_id, ext in items:
            name = f"{post['id']} {post.get('text', '')[:20]}".strip()
            name = f"{post['id']}_{num:02d} {file_id}" if num else name
            out.append((f"{name}.{ext}", {
                "category": "tiktok", "subcategory": "post", "id": post["id"], "num": num, "file_id": file_id,
                "date": date, "createTime": post["ts"], "desc": post.get("text", ""),
                "author": {"id": str(user["id"]), "uniqueId": user["name"], "nickname": user.get("nick")},
                "post_type": "image" if n else "video", "filename": file_id, "extension": ext}))
    return out


def _gallery_dl_name(fmt, name, d):
    """The file name -f gives (gallery-dl's formatter, the parts FeedVault
    uses), else gallery-dl's own."""
    if not fmt:
        return name
    when = datetime.strptime(d["date"], "%Y-%m-%d %H:%M:%S") if d.get("date") else None

    def field(m):
        keys, spec = m.group(1).split("|"), m.group(2)
        found = [when if k == "date" else d.get(k) for k in keys]
        v = next((x for x in found if x), found[-1])
        if spec is None:
            return str(v)
        if spec.startswith("?"):
            before, after, rest = spec[1:].split("/", 2)
            return f"{before}{format(v, rest)}{after}" if v else ""
        return format(v, spec)
    return re.sub(r"\{([\w|]+)(?::([^}]*))?\}", field, fmt)


def _gallery_dl_key(d):
    if d["category"] == "twitter":
        return f"twitter{d['tweet_id']}_{d['retweet_id']}_{d['num']}"
    if d["category"] != "tiktok":
        return f"{d['category']}{d['id']}_{d['num']}"
    return f"tiktok{d['id']}_{d['num']}_{d['file_id']}"


GALLERY_DL_GLOBALS = {"datetime": datetime,
                      "exts_image": {"jpg", "jpeg", "png", "gif", "bmp", "svg", "psd", "ico", "webp", "avif", "heic",
                                     "heif"},
                      "exts_video": {"mp4", "m4v", "mov", "webm", "mkv", "ogv", "flv", "avi", "wmv"}}


def _gallery_dl_filter(text):
    if text is None:
        return lambda d: True
    code = compile(text, "<file filter>", "eval")

    def keep(d):
        names = collections.defaultdict(lambda: None, {**GALLERY_DL_GLOBALS, **d})   # missing names: None
        names["date"] = datetime.strptime(d["date"], "%Y-%m-%d %H:%M:%S")
        return bool(eval(code, GALLERY_DL_GLOBALS, names))
    return keep


def _children(account, include):
    """(kind, posts) per child extractor, newest first."""
    posts = sorted(account["posts"], key=lambda p: -p["ts"])
    if not include:
        default = account.get("default", "timeline")
        return [(None, [p for p in posts if "in" not in p or default in p["in"]])]
    return [(kind, [p for p in posts if "in" not in p or kind in p["in"]]) for kind in include.split(",")]


def _config_drops_metadata(ignored):
    """The user's own config turns the metadata off, unless it is skipped."""
    return bool(_data().get("config_no_metadata")) and not ignored


def gallery_dl_main(argv):
    if argv == ["--version"]:
        print("1.32.14")
        return 0
    _log("gallery-dl", argv)
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--write-metadata", action="store_true")
    ap.add_argument("--config-ignore", action="store_true")
    ap.add_argument("-s", "--simulate", action="store_true")
    ap.add_argument("--download-archive")
    ap.add_argument("-o", action="append", default=[])
    ap.add_argument("-D")
    ap.add_argument("--cookies-from-browser")
    ap.add_argument("--filter")
    ap.add_argument("--date-after")
    ap.add_argument("--post-range")
    ap.add_argument("-f")
    ap.add_argument("urls", nargs="*")
    args = ap.parse_args(argv)
    options = dict(o.split("=", 1) for o in args.o)
    abort = int(options["skip"].split(":")[1]) if options.get("skip", "").startswith("abort:") else None
    keep = _gallery_dl_filter(args.filter)
    after = datetime.fromisoformat(args.date_after).replace(tzinfo=timezone.utc) if args.date_after else None
    last = int(re.fullmatch(r"1-(\d+)", args.post_range).group(1)) if args.post_range else None
    data = _data()
    status = 0
    if args.cookies_from_browser:
        print(f"[cookies][info] Extracted 12 cookies from {args.cookies_from_browser.capitalize()}", file=sys.stderr)
    for url in args.urls:
        account = data["accounts"].get(url)
        if args.simulate and not data.get("fail"):
            print(f"# {url.rsplit('/', 1)[-1]}_1.jpg")      # the test item: nothing written
            continue
        one = re.fullmatch(r"https://x\.com/i/web/status/(\d+)", url)
        if one and account is None:
            status |= _gallery_dl_post(data, one.group(1), args)
            continue
        fail = data.get("fail") or (account or {}).get("fail")
        if fail or account is None:
            exc, msg, code = GALLERY_DL_FAIL[fail or "notfound"]
            name = (account or {}).get("user", {}).get("name", "someone")
            print(f"[{(account or {}).get('category', 'twitter')}][error] {exc}: {msg.format(name=name)}",
                  file=sys.stderr)
            status |= code
            continue
        folder = args.D or os.path.join("gallery-dl", account["category"], account["user"]["name"])
        os.makedirs(folder, exist_ok=True)
        archive = None
        if args.download_archive:
            os.makedirs(os.path.dirname(args.download_archive), exist_ok=True)
            archive = sqlite3.connect(args.download_archive)
            archive.execute("CREATE TABLE IF NOT EXISTS archive (entry TEXT PRIMARY KEY) WITHOUT ROWID")
        try:
            for _, posts in _children(account, options.get("include")):
                _gallery_dl_child(posts, account, folder, archive, args, abort, keep, after, last)
        finally:
            if archive:
                archive.close()
    return status


def _single(data, key, pid):
    """(account, post) of the account whose ``key`` list has a post ``pid``."""
    for account in data["accounts"].values():
        for post in account.get(key) or ():
            if post["id"] == pid:
                return account, post
    return None, None


def _gallery_dl_post(data, pid, args):
    """One tweet by its id, as gallery-dl's tweet extractor saves it."""
    account, post = _single(data, "posts", pid)
    fail = data.get("fail") or (account or {}).get("fail")
    if fail or account is None or account["category"] != "twitter":
        exc, msg, code = GALLERY_DL_FAIL[fail] if fail else ("NotFoundError", "Requested Tweet could not be found", 4)
        print(f"[twitter][error] {exc}: {msg.format(name=account['user']['name'] if account else 'someone')}",
              file=sys.stderr)
        return code
    folder = args.D or os.path.join("gallery-dl", "twitter", account["user"]["name"])
    os.makedirs(folder, exist_ok=True)
    for name, d in _gallery_dl_files(account, {**post, "id": post.get("retweet_of") or post["id"]}):
        d["subcategory"] = "tweet"
        path = os.path.join(folder, _gallery_dl_name(args.f, name, d))
        (mp4 if d["extension"] == "mp4" else lambda p: png(p, colour(name)))(path)
        if args.write_metadata and not _config_drops_metadata(args.config_ignore):
            with open(path + ".json", "w", encoding="utf-8") as f:
                json.dump(d, f, indent=4)
        print(path)
        if post.get("cut"):
            print("[downloader.http][error] ConnectionError: Connection reset by peer", file=sys.stderr)
            return 1
    return 0


def _gallery_dl_child(posts, account, folder, archive, args, abort, keep, after, last):
    skipped = 0
    for index, post in enumerate(posts, start=1):
        if after is not None and datetime.fromtimestamp(post["ts"], timezone.utc) <= after:
            return                                  # --date-after: stop at the first older post
        if last is not None and index > last:
            return                                  # --post-range 1-N
        for name, d in _gallery_dl_files(account, post):
            if not keep(d):
                continue
            path = os.path.join(folder, _gallery_dl_name(args.f, name, d))
            key = _gallery_dl_key(d)
            if (archive and archive.execute("SELECT 1 FROM archive WHERE entry = ?", (key,)).fetchone()) \
                    or os.path.exists(path):
                print(f"# {path}")
                skipped += 1
                if abort is not None and skipped >= abort:
                    return
                continue
            skipped = 0
            (mp4 if d["extension"] == "mp4" else lambda p: png(p, colour(name)))(path)
            if args.write_metadata and not _config_drops_metadata(args.config_ignore):
                with open(path + ".json", "w", encoding="utf-8") as f:
                    json.dump(d, f, indent=4)
            if archive:
                archive.execute("INSERT OR IGNORE INTO archive(entry) VALUES (?)", (key,))
                archive.commit()
            print(path)


# --- yt-dlp ---------------------------------------------------------------------

# As yt-dlp 2026.08 words them (see health.py), by the list extractor that fails.
COOKIES_HINT = ("Use --cookies-from-browser or --cookies for the authentication. See  "
                "https://github.com/yt-dlp/yt-dlp/wiki/FAQ#how-do-i-pass-cookies-to-yt-dlp  for how to manually "
                "pass cookies")
YT_DLP_FAIL = {
    "429": "ERROR: [{ie}] {id}: Unable to download webpage: HTTP Error 429: Too Many Requests "
           "(caused by <HTTPError 429: Too Many Requests>)",
    "login": {"tiktok:user": "ERROR: [tiktok:user] {id}: TikTok is requiring login for access to this content. "
                             + COOKIES_HINT,
              None: "ERROR: [{ie}] {id}: Sign in to confirm you’re not a bot. " + COOKIES_HINT},
    "private": {"tiktok:user": "ERROR: [tiktok:user] {id}: This user's account is private. Log into an account "
                               "that has access. " + COOKIES_HINT,
                None: "ERROR: [{ie}] {id}: Private video. Sign in if you've been granted access to this video. "
                      + COOKIES_HINT},
    "notfound": {"tiktok:user": "ERROR: [tiktok:user] {id}: Unable to extract secondary user ID. If you are able "
                                "to get the channel_id from a video posted by this user, try using "
                                "\"tiktokuser:channel_id\" as the input URL (replacing `channel_id` with its "
                                "actual value)",
                 None: "ERROR: [{ie}] {id}: Unable to download webpage: HTTP Error 404: Not Found "
                       "(caused by <HTTPError 404: Not Found>)"},
    "cookies": "ERROR: could not find {browser} cookies database in \"/home/someone/.mozilla/{browser}\"",
}
THUMB = {"TikTok": "image", "Youtube": "webp"}
FAKE_COOKIE = "sessionid=FAKE-SECRET"


def _formats(video_id, cookies):
    """Two formats as yt-dlp lists them; with the cookies it used when it had some."""
    out = []
    for fid in ("h264_540p", "h264_720p"):
        f = {"format_id": fid, "url": f"https://v16.example.invalid/{video_id}/{fid}.mp4", "ext": "mp4",
             "http_headers": {"User-Agent": "Mozilla/5.0", "Accept": "*/*"}}
        if cookies:
            f["cookies"] = f"{FAKE_COOKIE}; Domain=.tiktok.com; Path=/; Secure"
            f["http_headers"]["Cookie"] = FAKE_COOKIE
        out.append(f)
    return out


def _chosen(video_id, cookies):
    """The formats, and the chosen one's fields copied to the top, as yt-dlp does."""
    formats = _formats(video_id, cookies)
    return {"formats": formats, **{k: v for k, v in formats[-1].items() if k in ("format_id", "url", "http_headers",
                                                                               "cookies")}}


def _fill(template, fields):
    def one(m):
        if m.group(0) == "%%":
            return "%"
        found = [fields.get(k) for k in m.group(1).split(",") if fields.get(k) is not None]
        return str(found[0]) if found else "NA"
    return re.sub(r"%%|%\(([\w,]+)\)s", one, template)


TAGS = b"\nFAKETAGS "                         # what --embed-metadata embeds, as fake_ffprobe reads it


def yt_dlp_main(argv):
    if argv == ["--version"]:
        print("2026.08.19")
        return 0
    _log("yt-dlp", argv)
    ap = argparse.ArgumentParser(add_help=False)
    for flag in ("--write-info-json", "--write-thumbnail", "--break-on-existing", "--ignore-config",
                 "--simulate", "--no-playlist", "--embed-metadata", "--embed-chapters", "--embed-thumbnail",
                 "--no-embed-info-json"):
        ap.add_argument(flag, action="store_true")
    ap.add_argument("--no-write-info-json", dest="write_info_json", action="store_false")
    ap.add_argument("--no-write-thumbnail", dest="write_thumbnail", action="store_false")
    ap.add_argument("--remux-video")
    ap.add_argument("--ffmpeg-location")
    ap.add_argument("--download-archive")
    ap.add_argument("-o", default="%(title)s [%(id)s].%(ext)s")
    ap.add_argument("--match-filters")
    ap.add_argument("--break-match-filters")
    ap.add_argument("--dateafter")
    ap.add_argument("--playlist-items")
    ap.add_argument("--cookies-from-browser")
    ap.add_argument("urls", nargs="*")
    args = ap.parse_args(argv)
    floor = re.fullmatch(r"upload_date >=\? (\d{8})", args.break_match_filters).group(1) \
        if args.break_match_filters else None
    first = int(re.fullmatch(r"1:(\d+)", args.playlist_items).group(1)) if args.playlist_items else None
    longest = None
    if args.match_filters:
        m = re.fullmatch(r"duration <= (\d+)", args.match_filters)
        longest = int(m.group(1))
    data = _data()
    status = 0
    if args.cookies_from_browser and "cookies" not in [data.get("fail")] + [
            (data["accounts"].get(u) or {}).get("fail") for u in args.urls]:
        print(f"Extracting cookies from {args.cookies_from_browser}\n"
              f"Extracted 12 cookies from {args.cookies_from_browser}")
    for url in args.urls:
        account = data["accounts"].get(url)
        if args.simulate and not data.get("fail"):
            vid = url.rsplit("=", 1)[-1]
            print(f"[youtube] Extracting URL: {url}\n[youtube] {vid}: Downloading webpage\n"
                  f"[info] {vid}: Downloading 1 format(s): 18")
            continue
        one = re.fullmatch(r"https://www\.tiktok\.com/@[A-Za-z0-9._]+/video/(\d+)", url)
        if one and account is None:
            account, video = _single(data, "videos", one.group(1))
            fail = data.get("fail") or (account or {}).get("fail")
            if fail or account is None:
                line = YT_DLP_FAIL[fail] if fail else "ERROR: [{ie}] {id}: Video not available, status code 10204"
                line = line.get(None) if isinstance(line, dict) else line
                print(line.format(ie="TikTok", id=one.group(1), browser=args.cookies_from_browser or "firefox"),
                      file=sys.stderr)
                status = 1
                continue
            account = {**account, "videos": [video], "pinned": []}
        fail = data.get("fail") or (account or {}).get("fail")
        if fail or account is None:
            # A profile's errors come from its list extractor, as yt-dlp's do.
            ie = {"TikTok": "tiktok:user", "Youtube": "youtube:tab"}.get(
                (account or {}).get("extractor_key"), "generic")
            line = YT_DLP_FAIL[fail or "notfound"]
            if isinstance(line, dict):
                line = line.get(ie, line[None])
            print(line.format(ie=ie, id=url.rsplit("/", 1)[-1], browser=args.cookies_from_browser or "firefox"),
                  file=sys.stderr)
            status = 1
            continue
        ie = account["extractor_key"]
        have = set()
        if args.download_archive and os.path.exists(args.download_archive):
            with open(args.download_archive, encoding="utf-8") as f:
                have = set(f.read().splitlines())
        base_fields = {k: account.get(k) for k in ("uploader_id", "uploader", "channel", "channel_id")}
        if ie == "Youtube" and args.write_info_json:
            fields = {**base_fields, "id": account["channel_id"], "upload_date": "NA", "ext": "info.json"}
            path = _fill(args.o, fields)
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path[:-len(".info.json")] + ".info.json", "w", encoding="utf-8") as f:
                json.dump({"_type": "playlist", "id": account["channel_id"], "extractor": "youtube:tab",
                           "extractor_key": "YoutubeTab", "webpage_url": url, "title": f"{account['uploader']} - Videos",
                           **base_fields}, f, indent=1)
        pinned = account.get("pinned") or []
        listed = sorted(account["videos"], key=lambda v: (v["id"] not in pinned, -v["ts"]))
        for v in listed[:first]:
            line = f"{ie.lower()} {v['id']}"
            if line in have:
                print(f"[download] {v['id']}: has already been recorded in the archive")
                if args.break_on_existing:
                    print("[info] Encountered a video that is already in the archive, stopping due to "
                          "--break-on-existing")
                    return 101
                continue
            day = datetime.fromtimestamp(v["ts"], timezone.utc).strftime("%Y%m%d")
            if floor is not None and day < floor:
                print(f"[download] {v.get('title')} does not pass filter (upload_date >=? {floor}), stopping ..")
                print("[info] Encountered a video that did not match filter, stopping due to --break-match-filter")
                return 101
            if longest is not None and v.get("duration", 0) > longest:
                print(f"[download] {v.get('title')} does not pass filter (duration <= {longest}), skipping ..")
                continue
            if args.dateafter and day < args.dateafter:
                print(f"[download] {day} upload date is not in range {args.dateafter} to 99991231")
                continue
            fields = {**base_fields, "id": v["id"], "upload_date": day, "ext": "mp4", "extractor_key": ie}
            path = _fill(args.o, fields)
            base = path[:-len(".mp4")]
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            mp4(path)
            web = (f"https://www.tiktok.com/@{account['uploader']}/video/{v['id']}" if ie == "TikTok"
                   else f"https://www.youtube.com/watch?v={v['id']}")
            if args.embed_metadata:
                with open(path, "ab") as f:
                    f.write(TAGS + json.dumps({"title": v.get("title", ""), "description": v.get("description", ""),
                                               "artist": account.get("channel") or account.get("uploader"),
                                               "purl": web, "comment": web}).encode() + b"\n")
            if args.write_thumbnail:
                png(f"{base}.{THUMB.get(ie, 'jpg')}", colour(v["id"]))
            if args.write_info_json and not _config_drops_metadata(args.ignore_config):
                with open(base + ".info.json", "w", encoding="utf-8") as f:
                    json.dump({"_type": "video", "id": v["id"], "extractor": ie.lower(), "extractor_key": ie,
                               "webpage_url": web, "title": v.get("title", ""), "description": v.get("description", ""),
                               "timestamp": v["ts"], "upload_date": day, "duration": v.get("duration"),
                               "uploader_url": account.get("uploader_url"), "like_count": 5, "view_count": 50,
                               "comment_count": 2, "ext": "mp4", "_version": {"version": "2026.08.19"},
                               **_chosen(v["id"], args.cookies_from_browser or data.get("config_cookies")),
                               **base_fields}, f, indent=1)
            if args.download_archive:
                with open(args.download_archive, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            print(f"[download] Destination: {path}")
    return status


if __name__ == "__main__":
    tool = os.path.basename(sys.argv[0])
    sys.exit((yt_dlp_main if tool.startswith("yt-dlp") else gallery_dl_main)(sys.argv[1:]))
