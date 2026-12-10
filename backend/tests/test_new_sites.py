"""The batch after test_more_sites: Newgrounds, Behance, VK, Unsplash,
Patreon and Misskey (gallery-dl), SoundCloud, Rumble, Niconico and Mixcloud
(yt-dlp): their parsers, link routing and sync targets.

The JSONs are hand-written, shaped as gallery-dl (1.32) and yt-dlp write
them, after the keys each extractor's source sets, cut down to what a
reader uses. Every id, handle, name and text is invented; no media is real
and nothing is downloaded.
"""
import os

import pytest

import archives
import sources
import sync
from parsers import gallery_dl, yt_dlp
from test_more_sites import file_keys, gdl, one, parse, ytd


# --- gallery-dl ---------------------------------------------------------------

def test_newgrounds_art_post(tmp_path):
    # newgrounds.py extract_post() and _extract_image_data(): index, title,
    # the author's comment (plain), favorites, sorted tags, user, post_url.
    post = {"index": 5100001, "_index": "5100001", "title": "A Knight", "type": "art", "_type": "i",
            "description": "A knight, drawn.", "comment": "Drawn over a week.\n\nThanks!",
            "comment_html": "<p>Drawn over a week.</p>", "date": "2024-06-01 12:00:00", "rating": "e",
            "favorites": 42, "score": 4.5, "tags": ["fantasy", "knight"], "artist": ["someartist"],
            "user": "someartist", "slug": "a-knight",
            "post_url": "https://www.newgrounds.com/art/view/someartist/a-knight",
            "url": "https://art.ngfiles.com/images/5100000/5100001_someartist_a-knight.png"}
    gdl(tmp_path, "newgrounds_5100001_A Knight.png", {**post, **file_keys("newgrounds", "art", 0, "x", "png")})
    gdl(tmp_path, "newgrounds_5100001_01_A Knight.png", {**post, **file_keys("newgrounds", "art", 1, "y", "png")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("newgrounds", "5100001", "carousel")
    assert (p.author_id, p.author_handle) == ("someartist", "someartist")
    assert p.text == "A Knight\n\nDrawn over a week.\n\nThanks!"
    assert (p.posted_at, p.likes, p.hashtags) == (1717243200, 42, ["fantasy", "knight"])
    assert p.url == "https://www.newgrounds.com/art/view/someartist/a-knight"


def test_behance_project(tmp_path):
    # behance.py _update(): owners as names, tags as titles, date from
    # publishedOn, creator["name"] from its link, title = name.
    project = {"id": 190000001, "gallery_id": 190000001, "name": "Poster Series", "title": "Poster Series",
               "description": "Three posters.", "url": "https://www.behance.net/gallery/190000001/Poster-Series",
               "owners": ["Some Designer"], "user": "Some Designer", "tags": ["Poster", "Typography"],
               "date": "2024-06-01 12:00:00", "publishedOn": 1717243200,
               "creator": {"id": 3300001, "displayName": "Some Designer",
                           "url": "https://www.behance.net/somedesigner", "name": "somedesigner"},
               "stats": {"appreciations": {"all": 120}, "views": {"all": 3400}, "comments": {"all": 7}},
               "count": 2}
    for n in (1, 2):
        gdl(tmp_path, f"behance_190000001_0{n}.jpg",
            {**project, "module": {"type": "image"}, **file_keys("behance", "gallery", n, f"m{n}")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("behance", "190000001", "carousel")
    assert (p.author_id, p.author_handle, p.author_name) == ("3300001", "somedesigner", "Some Designer")
    assert p.text == "Poster Series\n\nThree posters."
    assert (p.likes, p.views, p.comments) == (120, 3400, 7)
    assert p.hashtags == ["poster", "typography"]
    assert p.url == "https://www.behance.net/gallery/190000001/Poster-Series"


def test_vk_photo(tmp_path):
    # vk.py items(): the photo's id after "_", its date and description,
    # and the profile's metadata() under "user".
    photo = {"id": "457239017", "date": "2024-06-01 12:00:00", "description": "At the lake",
             "width": 1280, "height": 960, "num": 1, "count": 1,
             "user": {"id": "1000001", "nick": "Some One", "name": "someone", "info": "Photos"}}
    gdl(tmp_path, "457239017.jpg", {**photo, **file_keys("vk", "photos", 1, "457239017")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("vk", "457239017", "image")
    assert (p.author_id, p.author_handle, p.author_name) == ("1000001", "someone", "Some One")
    assert (p.text, p.posted_at) == ("At the lake", 1717243200)
    assert p.url == "https://vk.com/photo1000001_457239017"


def test_unsplash_photo_and_profile(tmp_path):
    # unsplash.py items(): the API's photo, tags as titles, date from created_at.
    photo = {"id": "AbCdEfGh_jK", "slug": "a-hill-AbCdEfGh_jK", "created_at": "2024-06-01T12:00:00Z",
             "date": "2024-06-01 12:00:00", "description": None, "alt_description": "a green hill at dawn",
             "likes": 31, "views": 900, "tags": ["Hill", "dawn"],
             "links": {"html": "https://unsplash.com/photos/a-hill-AbCdEfGh_jK"},
             "user": {"id": "u-01", "username": "somephotog", "name": "Some Photog",
                      "bio": "Hills and more", "portfolio_url": "https://example.com/folio"}}
    gdl(tmp_path, "AbCdEfGh_jK.jpg", {**photo, **file_keys("unsplash", "user", 1, "AbCdEfGh_jK")})
    r = parse(tmp_path)
    [p] = r.posts
    assert (p.platform, p.post_id) == ("unsplash", "AbCdEfGh_jK")
    assert (p.author_id, p.author_handle, p.author_name) == ("u-01", "somephotog", "Some Photog")
    assert (p.text, p.likes, p.views) == ("a green hill at dawn", 31, 900)
    assert p.hashtags == ["hill", "dawn"]
    assert p.url == "https://unsplash.com/photos/a-hill-AbCdEfGh_jK"
    [profile] = r.profiles
    assert (profile.author_id, profile.bio) == ("u-01", "Hills and more")


def test_patreon_post(tmp_path):
    # patreon.py _process(): the post's attributes, id as a number, date
    # from published_at, tags, creator (the user's attributes with its id).
    post = {"id": 98000001, "title": "Sketch dump", "content": "<p>Some <b>sketches</b></p><p>enjoy</p>",
            "published_at": "2024-06-01T12:00:00.000+00:00", "date": "2024-06-01 12:00:00",
            "url": "https://www.patreon.com/posts/sketch-dump-98000001", "like_count": 15, "comment_count": 2,
            "tags": ["sketch"], "type": "image_file", "current_user_can_view": True,
            "creator": {"id": "4400001", "full_name": "Some Creator", "vanity": "somecreator",
                        "url": "https://www.patreon.com/somecreator"}}
    gdl(tmp_path, "98000001_Sketch dump_01_a.png", {**post, **file_keys("patreon", "creator", 1, "a", "png")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("patreon", "98000001", "image")
    assert (p.author_id, p.author_handle, p.author_name) == ("4400001", "somecreator", "Some Creator")
    assert p.text == "Sketch dump\n\nSome sketches\n\nenjoy"
    assert (p.likes, p.comments, p.hashtags) == (15, 2, ["sketch"])
    assert p.url == "https://www.patreon.com/posts/sketch-dump-98000001"


def _note(**kw):
    # misskey.py items(): the note, its instance and the author's host.
    return {"id": "9abcdefghi", "createdAt": "2024-06-01T12:00:00.000Z", "date": "2024-06-01 12:00:00",
            "text": "Morning sky #sky", "cw": None, "repliesCount": 3, "renoteCount": 1,
            "tags": ["sky"], "instance": "misskey.io", "instance_remote": None, "count": 1,
            "user": {"id": "9zzzzzzzzz", "username": "someone", "name": "Some One", "host": None}, **kw}


def test_misskey_note_and_avatar(tmp_path):
    gdl(tmp_path, "misskey.io_9abcdefghi_f1.jpg",
        {**_note(), "file": {"id": "f1"}, **file_keys("misskey.io", "notes", 1, "f1")})
    # The profile's avatar, a made-up note: claimed, never a post.
    gdl(tmp_path, "misskey.io_avatar_a1.png",
        {**_note(id="avatar", text=None, createdAt=""), **file_keys("misskey.io", "avatar", 1, "a1", "png")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("misskey", "9abcdefghi", "image")
    assert (p.author_id, p.author_handle, p.author_name) == ("someone@misskey.io", "someone@misskey.io", "Some One")
    assert (p.text, p.hashtags, p.comments) == ("Morning sky #sky", ["sky"], 3)
    assert p.url == "https://misskey.io/notes/9abcdefghi"


def test_misskey_remote_author_with_warning(tmp_path):
    note = _note(instance="misskey.design", instance_remote="elsewhere.example", cw="spoiler", text="the end",
                 user={"id": "9y", "username": "Other", "name": None, "host": "elsewhere.example"})
    gdl(tmp_path, "x.jpg", {**note, **file_keys("misskey.design", "notes", 1, "f1")})
    p = one(tmp_path)
    assert p.platform == "misskey"
    assert (p.author_id, p.author_handle) == ("other@elsewhere.example", "Other@elsewhere.example")
    assert p.text == "spoiler\n\nthe end"
    assert p.url == "https://misskey.design/notes/9abcdefghi"


def test_bare_names_of_new_sites(tmp_path):
    folder = tmp_path / "behance" / "somedesigner"
    folder.mkdir(parents=True)
    for name in ("behance 190000001 01 20240601-120000.jpg", "vk 457239017 01 20240601-120000.jpg",
                 "newgrounds 5100001 01 20240601-120000.png"):
        (folder / name).write_bytes(b"x")
    r = gallery_dl.parse_filenames(str(tmp_path), str(folder), os.listdir(folder))
    assert sorted((p.platform, p.post_id, p.url) for p in r.posts) == [
        ("behance", "190000001", "https://www.behance.net/gallery/190000001"),
        ("newgrounds", "5100001", None), ("vk", "457239017", None)]


# --- yt-dlp -------------------------------------------------------------------

def test_soundcloud_track(tmp_path):
    # soundcloud.py _extract_info_dict(): uploader is the display name, its
    # id a number, the account's name the end of uploader_url.
    ytd(tmp_path, "track", {"id": "1500000001", "extractor_key": "Soundcloud", "title": "Night Drive",
                            "description": "A short loop", "uploader": "Some Artist", "uploader_id": "2600001",
                            "uploader_url": "https://soundcloud.com/someartist", "timestamp": 1717243200,
                            "duration": 3605.2, "webpage_url": "https://soundcloud.com/someartist/night-drive",
                            "view_count": 800, "like_count": 60, "comment_count": 4, "repost_count": 2,
                            "genre": "Electronic"}, video="mp3")
    p = one(tmp_path)
    assert (p.id, p.kind, p.url) == ("soundcloud:1500000001", "video",
                                     "https://soundcloud.com/someartist/night-drive")
    assert (p.author_id, p.author_handle, p.author_name) == ("2600001", "someartist", "Some Artist")
    assert (p.text, p.views, p.likes, p.comments) == ("Night Drive\n\nA short loop", 800, 60, 4)
    # Not a long-video site: an hour's mix is kept.
    assert archives.yt_dlp_entry(p.id) == "soundcloud 1500000001"


def test_rumble_video(tmp_path):
    # rumble.py: RumbleIE hands over to RumbleEmbedIE (url_transparent), which
    # sets channel, channel_url and uploader; no ids for the account.
    ytd(tmp_path, "v", {"id": "v5abcde", "extractor_key": "RumbleEmbed", "title": "Quick tip",
                        "description": "In a minute.", "channel": "Some Channel", "uploader": "Some Channel",
                        "channel_url": "https://rumble.com/c/SomeChannel", "timestamp": 1717243200,
                        "duration": 61, "webpage_url": "https://rumble.com/v5abcde-quick-tip.html",
                        "view_count": 300, "like_count": 12})
    p = one(tmp_path)
    assert (p.platform, p.post_id) == ("rumble", "v5abcde")
    assert (p.author_id, p.author_handle, p.author_name) == ("somechannel", "SomeChannel", "Some Channel")
    assert archives.yt_dlp_entry(p.id) == "rumbleembed v5abcde"


def test_niconico_and_mixcloud(tmp_path):
    # niconico.py: owner nickname and id, tags; mixcloud.py: owner username, tags.
    ytd(tmp_path / "nico", "sm", {"id": "sm40000001", "extractor_key": "Niconico", "title": "短い動画",
                                   "description": "説明", "uploader": "誰か", "uploader_id": "12340001",
                                   "timestamp": 1717243200, "duration": 95, "tags": ["日常", "猫"],
                                   "webpage_url": "https://www.nicovideo.jp/watch/sm40000001", "view_count": 50})
    p = one(tmp_path / "nico")
    assert (p.id, p.author_id, p.author_handle) == ("niconico:sm40000001", "12340001", "誰か")
    assert p.hashtags == ["日常", "猫"]
    assert archives.yt_dlp_entry(p.id) == "niconico sm40000001"
    ytd(tmp_path / "mix", "m", {"id": "somedj_friday-mix", "extractor_key": "Mixcloud", "title": "Friday Mix",
                                 "description": "Two hours.", "uploader": "Some DJ", "uploader_id": "somedj",
                                 "uploader_url": "https://www.mixcloud.com/somedj/", "timestamp": 1717243200,
                                 "duration": 7200, "tags": ["House"], "view_count": 90, "like_count": 9,
                                 "webpage_url": "https://www.mixcloud.com/somedj/friday-mix/"}, video="m4a")
    p = one(tmp_path / "mix")
    assert (p.id, p.author_id, p.author_handle, p.author_name) == (
        "mixcloud:somedj_friday-mix", "somedj", "somedj", "Some DJ")
    assert p.hashtags == ["house"]


@pytest.mark.parametrize("key, name", [("RumbleEmbed", "Rumble"), ("Niconico", "Niconico")])
def test_new_long_videos_are_not_indexed(tmp_path, key, name):
    ytd(tmp_path, "long", {"id": "sm40000002", "extractor_key": key, "webpage_url": "https://example.com/v",
                           "title": "A whole stream", "duration": 3 * 3600, "uploader_id": "someone"})
    r = parse(tmp_path)
    assert r.posts == [] and r.claimed == set(os.listdir(tmp_path))
    [(_, why)] = r.skipped
    assert why == f"{name} video longer than 3 min: not indexed"


def test_long_video_filter_in_sync():
    assert {"rumble", "niconico"} <= yt_dlp.LONG_VIDEOS
    assert not {"soundcloud", "mixcloud"} & yt_dlp.LONG_VIDEOS


# --- links, routing and sync ----------------------------------------------------

@pytest.mark.parametrize("link, tool, platform, folder", [
    ("https://someartist.newgrounds.com/", "gallery-dl", "newgrounds", "someartist"),
    ("https://someartist.newgrounds.com/art", "gallery-dl", "newgrounds", "someartist"),
    ("https://www.behance.net/somedesigner", "gallery-dl", "behance", "somedesigner"),
    ("https://vk.com/someone", "gallery-dl", "vk", "someone"),
    ("https://vk.ru/id1000001", "gallery-dl", "vk", "id1000001"),
    ("https://unsplash.com/@somephotog", "gallery-dl", "unsplash", "somephotog"),
    ("https://www.patreon.com/somecreator", "gallery-dl", "patreon", "somecreator"),
    ("https://misskey.io/@someone", "gallery-dl", "misskey", "someone"),
    ("https://sushi.ski/@someone", "gallery-dl", "misskey", "someone"),
    ("https://soundcloud.com/someartist", "yt-dlp", "soundcloud", "someartist"),
    ("https://rumble.com/c/SomeChannel", "yt-dlp", "rumble", "somechannel"),
    ("https://www.nicovideo.jp/user/12340001", "yt-dlp", "niconico", "12340001"),
    ("https://www.mixcloud.com/somedj/", "yt-dlp", "mixcloud", "somedj"),
])
def test_profile_links_route(link, tool, platform, folder):
    r = sources.resolve(link, dict(sources.ROUTES), ["/media"])
    assert (r["tool"], r["platform"], r["folder"]) == (tool, platform, os.path.join("/media", platform, folder))


def test_newgrounds_profile_is_kept_by_name_and_given_back_as_its_subdomain():
    parsed, _ = sources.parse_url("https://someartist.newgrounds.com/movies", dict(sources.ROUTES))
    assert parsed == ("https://newgrounds.com/someartist/movies", "newgrounds.com", "gallery-dl")
    assert sync.gallery_dl_target("newgrounds", "https://newgrounds.com/someartist") == \
        "https://someartist.newgrounds.com"
    assert sync.gallery_dl_target("newgrounds", "https://newgrounds.com/someartist/movies") == \
        "https://someartist.newgrounds.com/movies"
    # The site's own pages stay as they are; so does a name no host can have.
    assert sync.gallery_dl_target("newgrounds", "https://newgrounds.com/art/view/someartist/a-knight") == \
        "https://newgrounds.com/art/view/someartist/a-knight"
    assert sync.gallery_dl_target("newgrounds", "https://newgrounds.com/a%2fb") == "https://newgrounds.com/a%2fb"


def test_at_name_profiles_are_not_taken_for_mastodon():
    # /@name on these sites is their own profile page, not a mastodon one.
    assert sync.gallery_dl_target("unsplash", "https://unsplash.com/@somephotog") == "https://unsplash.com/@somephotog"
    assert sync.gallery_dl_target("misskey", "https://misskey.io/@someone") == "https://misskey.io/@someone"
