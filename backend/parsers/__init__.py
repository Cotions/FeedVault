"""Parsers turn a downloader's output folder into posts.

One parser per tool, not per platform: instaloader writes one metadata file per
post, gallery-dl one per media file, yt-dlp one per video. So a parser is handed
a whole directory listing and decides which files it understands.

A parser never touches the network and never writes to the media folder.
"""
import os
from dataclasses import dataclass, field
from typing import Callable, Optional

IMAGE_EXT = {"jpg", "jpeg", "png", "webp", "gif", "heic", "avif"}
VIDEO_EXT = {"mp4", "mov", "webm", "m4v", "mkv"}
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT


def ext_of(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def is_media(name):
    return ext_of(name) in MEDIA_EXT


@dataclass
class Media:
    idx: int
    kind: str                       # "image" | "video"
    path: str
    poster_path: Optional[str] = None


@dataclass
class ParsedPost:
    platform: str
    post_id: str
    url: str
    kind: str                       # image | video | carousel | story | text
    author_id: Optional[str]
    author_handle: Optional[str]
    author_name: Optional[str]
    posted_at: Optional[int]
    text: str
    meta_path: str
    tool: str
    tool_version: Optional[str] = None
    likes: Optional[int] = None
    comments: Optional[int] = None
    views: Optional[int] = None
    location: Optional[str] = None
    album: Optional[str] = None     # highlight title, collection name
    hashtags: list = field(default_factory=list)
    media: list = field(default_factory=list)
    # Other files that belong to the post and go to the trash with it: the
    # per-file metadata JSONs besides meta_path, music, subtitles.
    side_files: list = field(default_factory=list)
    # What reading the media file itself adds (a function of the post that
    # fills it in), called by the scanner only when the post is indexed or
    # its file changed: too slow for every scan (ffprobe, parsers.yt_dlp).
    enrich: Optional[Callable] = field(default=None, compare=False, repr=False)
    # What this post's metadata says about its author (Profile below), kept
    # with the post (db.post_profiles) so a rescan that skips its unchanged
    # file still knows it. DirResult.profiles has the newest per account.
    profile: Optional["Profile"] = field(default=None, compare=False, repr=False)

    @property
    def id(self):
        return f"{self.platform}:{self.post_id}"


@dataclass
class DirResult:
    posts: list = field(default_factory=list)
    # Files the parser owns, whether or not they became a post: media, captions,
    # profile metadata. Anything not claimed by any parser and that looks like
    # media ends up on the Unmatched page.
    claimed: set = field(default_factory=set)
    # (path, message) for files that look like ours but could not be read.
    errors: list = field(default_factory=list)
    # What the metadata says about accounts beyond their posts, for link
    # suggestions (Profile below), at most one per account and directory.
    profiles: list = field(default_factory=list)
    # (path, reason) for files that are ours but deliberately not indexed
    # (a long YouTube video): listed on the Unmatched page with the reason.
    skipped: list = field(default_factory=list)
    # For each of ``skipped`` that is a metadata file's decision: (that
    # file's path, the names it claimed, the path shown, the reason, the
    # rule it was decided by: skip_rule's then). A rescan gives the same
    # outcome from these while the file is unchanged, without reading it
    # (scanner._skips, db's skipped_meta).
    skipped_meta: list = field(default_factory=list)
    # A tool's own note of whose folder this is (AccountFile below).
    account_files: list = field(default_factory=list)


@dataclass
class Profile:
    platform: str
    author_id: str
    handle: Optional[str]
    bio: str                        # the profile's description, may be empty
    urls: list                      # links the profile shows (website, bio links)
    at: Optional[int]               # how recent: the post's time, or the file's mtime
    source: str                     # the metadata file it was read from


@dataclass
class AccountFile:
    """A file a tool keeps to tell whose folder it is: instaloader's ``id``
    (``<profile>/id``, or ``<profile>_id`` beside the folders), the
    account's numeric id under the handle it had when written."""
    platform: str
    author_id: str
    handle: str                     # the folder's name, or the name before "_id", lowercase
    path: str
    at: Optional[int]               # the file's mtime


def newer(a, b):
    """Whether Profile ``a`` is a more recent view of its account than ``b``:
    a later ``at``, or on a tie the greater source path, so which one is
    kept never depends on the order they are met in (a rescan meets some
    posts read again and some kept as indexed: scanner._reusable)."""
    return ((a.at or 0), a.source) > ((b.at or 0), b.source)


from . import instaloader, gallery_dl, yt_dlp  # noqa: E402

# Parsers that read metadata first; guessing posts from file names comes last,
# on whatever is left: the names a sync with no metadata files writes
# (sync.GALLERY_DL_BARE, YT_DLP_BARE), then instaloader's, the loosest.
PARSERS = [instaloader.parse_dir, gallery_dl.parse_dir, yt_dlp.parse_dir, gallery_dl.parse_filenames,
           yt_dlp.parse_filenames, instaloader.parse_filenames]


def parse_dir(root, dirpath, names):
    """Run every parser over one directory. Earlier parsers win a file.

    ``root`` is the media root the directory sits under; parsers that infer
    things from folder layout (whose profile a folder is) need it.
    """
    result = DirResult()
    remaining = list(names)
    for parse in PARSERS:
        r = parse(root, dirpath, remaining)
        result.posts.extend(r.posts)
        result.claimed |= r.claimed
        result.errors.extend(r.errors)
        result.profiles.extend(r.profiles)
        result.skipped.extend(r.skipped)
        result.skipped_meta.extend(r.skipped_meta)
        result.account_files.extend(r.account_files)
        remaining = [n for n in remaining if n not in r.claimed]
    return foreign_ids(result, [p.tool for p in result.posts])


def skip_rule():
    """What a parser's decision to skip a metadata file depends on besides
    the file and its neighbours' names (DirResult.skipped_meta): the
    config's longest video, as text. A decision taken under another rule
    is taken again."""
    return yt_dlp.skip_rule(yt_dlp.youtube_max_seconds())


def foreign_ids(result, tools):
    """An "id" file in a folder with posts of another tool than instaloader
    (``tools``: those of the folder's posts) is not instaloader's note: its
    AccountFile dropped from ``result``, unclaimed. Returns ``result``. For
    the posts a rescan keeps without parsing them too (scanner._parse)."""
    if any(not t.startswith(instaloader.TOOL) for t in tools):
        result.claimed -= {os.path.basename(a.path) for a in result.account_files}
        result.account_files = []
    return result
