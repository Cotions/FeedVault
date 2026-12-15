"""yt-dlp output.

With ``--write-info-json --write-thumbnail`` yt-dlp writes, per video, files
that share one base name (the output template without its extension):

    someone-20240601-7400000000000000000.mp4         the video (or .webm, .mkv, .m4a…)
    someone-20240601-7400000000000000000.info.json   its metadata
    someone-20240601-7400000000000000000.webp        the thumbnail (.jpg, .webp; TikTok's is .image)
    someone-20240601-7400000000000000000.en.vtt      subtitles, .description, .live_chat.json

The info JSON is recognized by its keys (``extractor_key``, ``id``,
``webpage_url``), never by folder name. A playlist or channel download also
writes the playlist's own info JSON (``_type: playlist``) and thumbnail: they
are claimed and are not a post.

Long YouTube videos belong to VidVlt: one longer than the config's
``youtube_max_seconds`` (default 180) is claimed and listed on the Unmatched
page with that reason, never indexed. The same limit holds for the other
sites of long videos (LONG_VIDEOS: Twitch, Kick, Bilibili, Vimeo,
Dailymotion, Rumble, Niconico, Odysee): their clips and short videos are indexed, a
stream's VOD or a film is not.

A post's platform is the extractor's key, lowercase, but for the
extractors of one site that have keys of their own (PLATFORMS: Twitch's
clips and VODs are "twitch", Odysee's LBRY videos "odysee").
"""
import bisect
import json
import os
import re
from datetime import datetime, timezone

from . import DirResult, Media, ParsedPost, ext_of, IMAGE_EXT, VIDEO_EXT

TOOL = "yt-dlp"
INFO = ".info.json"
YOUTUBE_MAX_DEFAULT = 180

AUDIO_EXT = {"m4a", "mp3", "opus", "ogg", "oga", "wav", "flac", "aac"}
# yt-dlp keeps a thumbnail's extension from its URL: TikTok's end in ".image".
THUMB_EXT = IMAGE_EXT | {"image"}

_HASHTAG_RE = re.compile(r"(?<!\w)#(\w+)", re.UNICODE)

# Extractor key (lowercase) -> platform, where they differ.
PLATFORMS = {
    "twitchclips": "twitch", "twitchvod": "twitch", "twitchstream": "twitch",
    "kickclip": "kick", "kickvod": "kick",
    "snapchatspotlight": "snapchat",
    "rumbleembed": "rumble",                   # a rumble.com video page hands over to it
    "lbry": "odysee",                          # odysee.com's videos (the LBRY network's)
}
# Platforms of long videos: longer than youtube_max_seconds, not indexed.
LONG_VIDEOS = {"youtube", "twitch", "kick", "bilibili", "vimeo", "dailymotion", "rumble", "niconico", "odysee"}
# Where the channel is the account, not the uploader: a YouTube @handle can
# change (its channel id cannot), a Twitch clip's uploader is whoever cut it,
# an Odysee channel's claim id stays when its @name is given up.
CHANNEL_FIRST = {"youtube", "twitch", "odysee"}
# Platforms whose info JSON tags are the post's own (YouTube's are search keywords).
TAGGED = {"bilibili", "vimeo", "dailymotion", "snapchat", "kick", "niconico", "mixcloud", "odysee"}
# Where the account's name is only the last part of its profile link
# (soundcloud.com/<name>, rumble.com/c/<name>): its uploader is a display
# name, its uploader id a number or nothing.
NAMED_BY_LINK = {"soundcloud": "uploader_url", "rumble": "channel_url"}
_NAMES = {"youtube": "YouTube", "twitch": "Twitch", "kick": "Kick", "bilibili": "Bilibili",
          "vimeo": "Vimeo", "dailymotion": "Dailymotion", "rumble": "Rumble", "niconico": "Niconico",
          "odysee": "Odysee"}


def platform_of(extractor_key):
    key = extractor_key.lower()
    return PLATFORMS.get(key, key)


def archive_line(platform, pid):
    """yt-dlp's archive line for a post ("<extractor key lowercase> <id>"):
    the platform, or for those with several extractors the one whose ids
    look like ``pid``."""
    if platform == "twitch":
        key = "twitchvod" if re.fullmatch(r"v\d+", pid) else "twitchclips"
    elif platform == "kick":
        key = "kickclip" if pid.startswith("clip_") else "kickvod"
    elif platform == "snapchat":
        key = "snapchatspotlight"
    elif platform == "rumble":
        key = "rumbleembed"
    elif platform == "odysee":
        key = "lbry"
    else:
        key = platform
    return f"{key} {pid}"


def youtube_max_seconds(cfg=None):
    """The longest YouTube video FeedVlt indexes, from the config."""
    if cfg is None:
        import config
        cfg = config.load()
    v = cfg.get("youtube_max_seconds")
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else YOUTUBE_MAX_DEFAULT


def skip_rule(max_seconds):
    """A skip's rule (DirResult.skipped_meta) under this limit."""
    return f"youtube_max_seconds={max_seconds}"


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _is_ours(d):
    return (isinstance(d, dict) and isinstance(d.get("extractor_key"), str) and d["extractor_key"]
            and isinstance(d.get("id"), str) and d["id"] and isinstance(d.get("webpage_url"), str))


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _str(v):
    return v if isinstance(v, str) and v else None


def _posted_at(d):
    ts = d.get("timestamp")
    if isinstance(ts, (int, float)) and not isinstance(ts, bool):
        return int(ts)
    day = d.get("upload_date")
    if isinstance(day, str):
        try:
            return int(datetime.strptime(day, "%Y%m%d").replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            pass
    return None


def _handle(platform, d):
    """The account's handle: the last part of its profile URL (``@name``),
    else an uploader id that is not a number (TikTok's are). A Twitch
    clip's channel is its streamer (the uploader cut it); a SoundCloud or
    Rumble account's name is the end of its link (NAMED_BY_LINK)."""
    if platform == "twitch" and _str(d.get("channel")):
        return d["channel"]
    if platform in NAMED_BY_LINK:
        link = _str(d.get(NAMED_BY_LINK[platform]))
        last = link.rstrip("/").rsplit("/", 1)[-1] if link and "://" in link else None
        if last and "." not in last:
            return last
    url = _str(d.get("uploader_url"))
    if url:
        last = url.rstrip("/").rsplit("/", 1)[-1]
        if last.startswith("@") and len(last) > 1:
            return last[1:]
        if url.rstrip("/").rsplit("/", 2)[-2:-1] == ["add"] and last:
            return last                        # snapchat.com/add/<name>
    uid = _str(d.get("uploader_id"))
    if uid and not uid.isdigit():
        return uid.lstrip("@") or None
    return _str(d.get("uploader")) if uid else None


def _author_id(platform, d):
    keys = ("channel_id", "uploader_id") if platform in CHANNEL_FIRST else ("uploader_id", "channel_id")
    found = next((d[k] for k in keys if _str(d.get(k))), None)
    if found is None and platform != "youtube":
        # Only a name (a Snapchat Spotlight's): it stands for the account.
        handle = _handle(platform, d)
        found = handle.lower() if handle else None
    return found


def _tags(platform, d):
    tags = d.get("tags") if platform in TAGGED else None
    if not isinstance(tags, list):
        return []
    return [t.strip().lstrip("#") for t in tags if isinstance(t, str) and t.strip().lstrip("#")]


def _text(d):
    """The description, with the title in front when it says something else
    (not when it is the description cut short, as TikTok's are)."""
    desc = _str(d.get("description")) or ""
    title = _str(d.get("title")) or ""
    cut = title.rstrip(".…").rstrip()
    if not title or (cut and desc.startswith(cut)) or title == d.get("id"):
        return desc
    return f"{title}\n\n{desc}" if desc else title


def _named(base, ordered):
    """The names in ``ordered`` (sorted) that start with ``<base>.``: found by
    bisection, so a folder of thousands of videos is not walked per video."""
    prefix = base + "."
    i = bisect.bisect_left(ordered, prefix)
    while i < len(ordered) and ordered[i].startswith(prefix):
        yield ordered[i]
        i += 1


def _files_of(base, ordered):
    """(media, thumbnails, side files) named ``<base>.<something>``."""
    media, thumbs, sides = [], [], []
    for n in _named(base, ordered):
        if n == base + INFO:
            continue
        rest = n[len(base) + 1:]
        ext = ext_of(n)
        if "." not in rest and ext in VIDEO_EXT | AUDIO_EXT:
            media.append(n)
        elif "." not in rest and ext in THUMB_EXT:
            thumbs.append(n)
        else:
            sides.append(n)                    # subtitles (<base>.en.vtt), .description, .live_chat.json
    return sorted(media), sorted(thumbs), sorted(sides)


def _media(dirpath, media_files, thumbs, sides):
    """(media, kind, side file names) of a post with these files."""
    poster = os.path.join(dirpath, thumbs[0]) if thumbs else None
    if media_files:
        media = [Media(1, "video", os.path.join(dirpath, media_files[0]), poster)]
        kind = "video"
    elif poster and ext_of(poster) in IMAGE_EXT:
        media, kind = [Media(1, "image", poster)], "image"    # the video is not there: its picture is
    else:
        media, kind = [], "text"
    others = media_files[1:] + thumbs[1:] + sides
    if poster and not media:
        others.append(thumbs[0])               # a picture no browser shows by its name (.image)
    return media, kind, others


def layout(dirpath, info_name, ordered):
    """(media, side file paths, names claimed) of the post read from
    ``info_name`` among ``ordered`` (a folder's names, sorted), as
    parse_dir makes them, from the names alone: what a rescan checks an
    unchanged post's files against without reading it (scanner._reusable)."""
    base = info_name[:-len(INFO)]
    media_files, thumbs, sides = _files_of(base, ordered)
    media, _, others = _media(dirpath, media_files, thumbs, sides)
    return media, [os.path.join(dirpath, n) for n in others], {info_name, *media_files, *thumbs, *sides}


def _post(d, dirpath, base, media_files, thumbs, sides):
    platform = platform_of(d["extractor_key"])
    media, kind, others = _media(dirpath, media_files, thumbs, sides)
    text = _text(d)
    version = d.get("_version")
    return ParsedPost(
        platform=platform,
        post_id=d["id"],
        url=d["webpage_url"],
        kind=kind,
        author_id=_author_id(platform, d),
        author_handle=_handle(platform, d),
        author_name=_str(d.get("channel")) or _str(d.get("uploader")),
        posted_at=_posted_at(d),
        text=text,
        meta_path=os.path.join(dirpath, base + INFO),
        tool=TOOL,
        tool_version=_str(version.get("version")) if isinstance(version, dict) else None,
        likes=_int(d.get("like_count")),
        comments=_int(d.get("comment_count")),
        views=_int(d.get("view_count")),
        hashtags=list(dict.fromkeys(t.lower() for t in _tags(platform, d) + _HASHTAG_RE.findall(text))),
        media=media,
        side_files=[os.path.join(dirpath, n) for n in others],
    )


def parse_dir(root, dirpath, names):
    result = DirResult()
    max_seconds = None                         # read from the config once a long-video site's video turns up

    ordered = sorted(names)
    for n in ordered:
        if not n.endswith(INFO):
            continue
        path = os.path.join(dirpath, n)
        base = n[:-len(INFO)]
        try:
            d = _load(path)
        except (OSError, ValueError) as e:
            # Only ours when something beside it shares its name.
            if any(m != n for m in _named(base, ordered)):
                result.errors.append((path, f"unreadable metadata: {e}"))
                result.claimed.add(n)
            continue
        if not _is_ours(d):
            continue
        media_files, thumbs, sides = _files_of(base, ordered)
        mine = {n, *media_files, *thumbs, *sides}
        result.claimed |= mine
        if d.get("_type") == "playlist":
            continue                           # a playlist's or channel's own JSON and picture
        platform = platform_of(d["extractor_key"])
        if platform in LONG_VIDEOS:
            if max_seconds is None:
                max_seconds = youtube_max_seconds()
            duration = d.get("duration")
            if isinstance(duration, (int, float)) and duration > max_seconds:
                shown = os.path.join(dirpath, media_files[0]) if media_files else path
                why = "left to VidVlt" if platform == "youtube" else "not indexed"
                reason = f"{_NAMES[platform]} video longer than {_minutes(max_seconds)}: {why}"
                result.skipped.append((shown, reason))
                if not any(m != n and m.endswith(INFO) for m in mine):
                    # Not when another video's info JSON is among its files
                    # (named like it): a rescan that does not read this one
                    # must still read that one.
                    result.skipped_meta.append((path, sorted(mine), shown, reason,
                                                skip_rule(max_seconds)))
                continue
        result.posts.append(_post(d, dirpath, base, media_files, thumbs, sides))
    return result


def _minutes(seconds):
    if seconds % 60:
        return f"{seconds} s"
    return f"{seconds // 60} min"


# --- videos with no info JSON -----------------------------------------------
#
# A sync with metadata mode "none" writes the video alone, its metadata
# embedded (--embed-metadata, --embed-thumbnail), named as sync.YT_DLP_BARE
# has it: "<uploader id>-<upload date>-<id> [<extractor key> <account id>].<ext>",
# "NA" for what yt-dlp did not know. The name gives the post and its
# account; the title, description and link are read back from the file
# with ffprobe when it is indexed (enrich), when there is one.

_BARE_RE = re.compile(r"(?P<uploader>.*?)-(?P<date>\d{8}|NA)-(?P<id>[^ /]+) "
                      r"\[(?P<key>[A-Za-z0-9]+) (?P<author>[^\]\s/]+)\]\.(?P<ext>[A-Za-z0-9]+)")
FILENAMES = TOOL + " (filenames)"
FFPROBE_TIMEOUT = 10                           # seconds per file
_BARE_URLS = {
    "youtube": lambda pid, handle: f"https://www.youtube.com/watch?v={pid}",
    "tiktok": lambda pid, handle: f"https://www.tiktok.com/@{handle}/video/{pid}" if handle else None,
}


def _bare_posted(day, path):
    """The upload day (UTC) from the name, the file's mtime when it falls
    on it (±1 day for time zones), else the day; the mtime without one."""
    try:
        mtime = int(os.path.getmtime(path))
    except OSError:
        mtime = None
    if day == "NA":
        return mtime
    start = int(datetime.strptime(day, "%Y%m%d").replace(tzinfo=timezone.utc).timestamp())
    if mtime is not None and abs(mtime - (start + 43200)) <= 36 * 3600:
        return mtime
    return start


def tags(path, ffprobe=None):
    """The format tags embedded in a media file ({name lowercase: text}),
    read by ffprobe (thumbs.ffprobe_path when not given); {} when there is
    none or it fails."""
    import subprocess
    import thumbs
    ffprobe = ffprobe or thumbs.ffprobe_path()
    if ffprobe is None or not os.path.isabs(path):
        return {}
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format_tags", "-of", "json", path],
                           capture_output=True, text=True, timeout=FFPROBE_TIMEOUT)
        found = json.loads(r.stdout or "{}").get("format", {}).get("tags", {})
    except (subprocess.TimeoutExpired, OSError, ValueError, AttributeError):
        return {}
    if not isinstance(found, dict):
        return {}
    return {str(k).lower(): v for k, v in found.items() if isinstance(v, str)}


def _enrich(post):
    """What yt-dlp embedded (--embed-metadata): title and description as
    the text, the uploader's name, the link."""
    t = tags(post.media[0].path)
    if not t:
        return
    post.text = _text({"id": post.post_id, "title": t.get("title"),
                       "description": t.get("description") or t.get("synopsis")})
    post.hashtags = list(dict.fromkeys(h.lower() for h in _HASHTAG_RE.findall(post.text)))
    post.author_name = _str(t.get("artist")) or post.author_name
    link = t.get("purl") or t.get("comment") or ""
    if re.fullmatch(r"https?://[^\s]{1,500}", link):
        post.url = link


def parse_filenames(root, dirpath, names):
    """Posts rebuilt from the names of videos yt-dlp wrote with no info
    JSON (sync.YT_DLP_BARE), for the files no parser with metadata claimed
    (parsers.PARSERS). Audio-only downloads count as videos, as above."""
    result = DirResult()
    inside = os.path.normpath(dirpath) != os.path.normpath(root)
    folder = os.path.basename(os.path.normpath(dirpath)).lower() if inside else None
    for n in sorted(names):
        m = _BARE_RE.fullmatch(n)
        if m is None or m["ext"].lower() not in VIDEO_EXT | AUDIO_EXT:
            continue
        path = os.path.join(dirpath, n)
        result.claimed.add(n)
        platform = platform_of(m["key"])
        uploader = m["uploader"] if m["uploader"] not in ("", "NA") else None
        # A YouTube uploader id is the @handle; TikTok's is a number: the folder's name then.
        handle = uploader.lstrip("@") if uploader and not uploader.isdigit() else folder
        url = _BARE_URLS.get(platform)
        result.posts.append(ParsedPost(
            platform=platform,
            post_id=m["id"],
            url=url(m["id"], handle) if url else None,
            kind="video",
            author_id=m["author"] if m["author"] != "NA" else folder,
            author_handle=handle,
            author_name=None,
            posted_at=_bare_posted(m["date"], path),
            text="",
            meta_path=path,
            tool=FILENAMES,
            media=[Media(1, "video", path)],
            enrich=_enrich,
        ))
    return result
