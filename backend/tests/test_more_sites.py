"""Sites past the first few: routing, link normalization and the parsers.

The JSONs below are shaped as gallery-dl (1.32) and yt-dlp (2026.11) write
them, built from each extractor's source (the keys it sets and the API
objects it passes on), cut down to what a reader uses. Every id, handle,
name and text is invented; no media is real.
"""
import json
import os

import pytest

import archives
import sources
import sync
from fakes import fake_video, png
from parsers import gallery_dl, parse_dir, yt_dlp


def parse(folder):
    return parse_dir(str(folder), str(folder), os.listdir(folder))


def gdl(folder, name, data, media=True):
    """One gallery-dl file and its JSON (<file>.<ext>.json); a post-level JSON when ``name`` ends in .json."""
    os.makedirs(folder, exist_ok=True)
    if name.endswith(".json"):
        path = os.path.join(folder, name)
    else:
        path = os.path.join(folder, name + ".json")
        if media:
            (fake_video if name.endswith(".mp4") else png)(os.path.join(folder, name))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


def one(folder):
    r = parse(folder)
    assert r.errors == []
    assert r.claimed == set(os.listdir(folder))
    [p] = r.posts
    return p


def file_keys(category, subcategory, num, filename, extension="jpg", **kw):
    return {"category": category, "subcategory": subcategory, "num": num,
            "filename": filename, "extension": extension, **kw}


# --- gallery-dl ---------------------------------------------------------------

def test_tumblr_photo_post(tmp_path):
    # tumblr.py: the API's post with blog, date (from timestamp), tags, and per file num.
    post = {"id": 700000000000000001, "id_string": "700000000000000001", "blog_name": "someblog",
            "blog": {"name": "someblog", "title": "Some Blog", "uuid": "t:exampleuuid"},
            "timestamp": 1717243200, "date": "2024-06-01 12:00:00", "type": "photo",
            "post_url": "https://someblog.tumblr.com/post/700000000000000001/a-walk",
            "caption": "<p>A walk <b>outside</b></p><p>more &amp; more</p>", "summary": "A walk outside",
            "tags": ["walks", "Parks"], "note_count": 12, "reblogged": False, "count": 2}
    for n in (1, 2):
        gdl(tmp_path, f"tumblr_someblog_700000000000000001_0{n}.jpg",
            {**post, **file_keys("tumblr", "user", n, f"tumblr_abc{n}")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("tumblr", "700000000000000001", "carousel")
    assert (p.author_id, p.author_handle, p.author_name) == ("someblog", "someblog", "Some Blog")
    assert p.text == "A walk outside\n\nmore & more"
    assert p.posted_at == 1717243200
    assert p.hashtags == ["walks", "parks"]
    assert p.url == "https://someblog.tumblr.com/post/700000000000000001/a-walk"


def test_pinterest_pin_with_rfc_2822_date(tmp_path):
    # pinterest.py writes the API's pin as it is: no "date", created_at in RFC 2822.
    pin = {"id": "900000000000000001", "created_at": "Sat, 01 Jun 2024 12:00:00 +0000",
           "title": "A nice room", "description": "Lots of plants #green",
           "pinner": {"id": "800000000000000001", "username": "somepinner", "full_name": "Some Pinner"},
           "hashtags": ["#green", "#rooms"], "comment_count": 3, "media_id": "", "page_id": ""}
    gdl(tmp_path, "pinterest_900000000000000001.jpg", {**pin, **file_keys("pinterest", "user", 1, "abc")})
    p = one(tmp_path)
    assert (p.post_id, p.kind, p.posted_at) == ("900000000000000001", "image", 1717243200)
    assert (p.author_id, p.author_handle, p.author_name) == ("800000000000000001", "somepinner", "Some Pinner")
    assert p.text == "A nice room\n\nLots of plants #green"
    assert p.hashtags == ["green", "rooms"]
    assert p.comments == 3
    assert p.url == "https://www.pinterest.com/pin/900000000000000001/"


def test_deviantart_deviation(tmp_path):
    # deviantart.py prepare(): index from the URL, username, date from published_time.
    dev = {"deviationid": "AAAAAAAA-0000-0000-0000-000000000001", "index": 1000000001,
           "index_base36": "gjdgxt", "url": "https://www.deviantart.com/someartist/art/A-Tree-1000000001",
           "title": "A Tree", "author": {"userid": "BBBBBBBB-0000-0000-0000-000000000002", "username": "SomeArtist"},
           "username": "someartist", "published_time": 1717243200, "date": "2024-06-01 12:00:00",
           "stats": {"comments": 4, "favourites": 40}, "tags": [{"tag_name": "tree"}, {"tag_name": "ink"}]}
    gdl(tmp_path, "deviantart_1000000001_A Tree.jpg", {**dev, **file_keys("deviantart", "gallery", 1, "a_tree")})
    p = one(tmp_path)
    assert (p.post_id, p.author_id, p.author_handle) == (
        "1000000001", "BBBBBBBB-0000-0000-0000-000000000002", "SomeArtist")
    assert (p.text, p.likes, p.comments, p.hashtags) == ("A Tree", 40, 4, ["tree", "ink"])
    assert p.url == "https://www.deviantart.com/someartist/art/A-Tree-1000000001"


def test_artstation_project_assets(tmp_path):
    # artstation.py get_project_assets(): the project JSON, one "asset" per file.
    project = {"id": 20000001, "hash_id": "AbCdEf", "title": "Castle", "description": "Concept art",
               "created_at": "2024-06-01T12:00:00.000+00:00", "date": "2024-06-01 12:00:00",
               "permalink": "https://www.artstation.com/artwork/AbCdEf", "tags": ["castle", "concept"],
               "likes_count": 9, "comments_count": 1, "views_count": 99,
               "user": {"id": 30001, "username": "someartist", "full_name": "Some Artist"},
               "userinfo": {"id": 30001, "username": "someartist"}, "count": 2}
    for n in (1, 2):
        gdl(tmp_path, f"artstation_20000001_4000000{n}_castle.jpg",
            {**project, "asset": {"id": 40000000 + n, "has_image": True}, **file_keys("artstation", "user", n, "c")})
    p = one(tmp_path)
    assert (p.post_id, p.kind, p.author_id, p.author_handle, p.author_name) == (
        "20000001", "carousel", "30001", "someartist", "Some Artist")
    assert (p.text, p.likes, p.comments, p.views) == ("Castle\n\nConcept art", 9, 1, 99)
    assert p.url == "https://www.artstation.com/artwork/AbCdEf"


def test_imgur_album_is_one_post(tmp_path):
    # imgur.py album: each image with the album's dict under "album".
    album = {"id": "AbCdE12", "title": "Trip", "description": "Day one", "date": "2024-06-01 12:00:00",
             "account_id": 5551, "account": {"id": 5551, "username": "someuser"}, "view_count": 10,
             "upvote_count": 2, "comment_count": 0, "tags": [{"tag": "travel", "display": "Travel"}]}
    for n, img in ((1, "Img0001"), (2, "Img0002")):
        gdl(tmp_path, f"imgur_AbCdE12_00{n}_{img}.jpg",
            {"id": img, "title": "", "description": "", "date": "2024-06-01 12:00:00", "album": album,
             **file_keys("imgur", "album", n, img)})
    p = one(tmp_path)
    assert (p.post_id, p.kind, p.author_id, p.author_handle) == ("AbCdE12", "carousel", "5551", "someuser")
    assert (p.text, p.views, p.likes, p.hashtags) == ("Trip\n\nDay one", 10, 2, ["travel"])
    assert p.url == "https://imgur.com/a/AbCdE12"


def test_imgur_single_image(tmp_path):
    gdl(tmp_path, "imgur_Img0003.jpg", {"id": "Img0003", "title": "Cat", "description": "",
                                         "date": "2024-06-01 12:00:00", **file_keys("imgur", "image", 1, "Img0003")})
    p = one(tmp_path)
    assert (p.post_id, p.text, p.url) == ("Img0003", "Cat", "https://imgur.com/Img0003")


def test_flickr_photo(tmp_path):
    # flickr.py _extract_format(): owner, title, description, tags split, views.
    photo = {"id": 53000000001, "title": "Bridge", "description": "At dusk", "tags": ["bridge", "dusk"],
             "views": 77, "date": "2024-06-01 12:00:00", "media": "photo",
             "owner": {"nsid": "12345678@N00", "username": "Some Photographer", "path_alias": "somephotographer"},
             "user": {"nsid": "12345678@N00", "username": "Some Photographer", "path_alias": "somephotographer"}}
    gdl(tmp_path, "flickr_53000000001.jpg", {**photo, **file_keys("flickr", "user", 1, "53000000001_abc")})
    p = one(tmp_path)
    assert (p.post_id, p.author_id, p.author_handle, p.author_name) == (
        "53000000001", "12345678@N00", "somephotographer", "Some Photographer")
    assert (p.text, p.views, p.hashtags) == ("Bridge\n\nAt dusk", 77, ["bridge", "dusk"])
    assert p.url == "https://www.flickr.com/photos/somephotographer/53000000001"


def test_vsco_image(tmp_path):
    # vsco.py items(): the dict it builds per image.
    gdl(tmp_path, "64f0000000000000000000a1.jpg",
        {"id": "64f0000000000000000000a1", "user": "someone", "grid": "someone", "meta": {}, "tags": ["film"],
         "date": "2024-06-01 12:00:00", "video": False, "width": 10, "height": 10, "description": "Morning",
         **file_keys("vsco", "gallery", 1, "64f0000000000000000000a1")})
    p = one(tmp_path)
    assert (p.author_id, p.author_handle, p.text, p.hashtags) == ("someone", "someone", "Morning", ["film"])
    assert p.url == "https://vsco.co/someone/media/64f0000000000000000000a1"


def _status(**kw):
    # mastodon.py items(): the API's status with instance, tags as names, date and per file "media".
    d = {"id": "112000000000000001", "created_at": "2024-06-01T12:00:00.000Z", "date": "2024-06-01 12:00:00",
         "content": "<p>Hello <a href=\"https://example.social/tags/art\">#<span>art</span></a></p><p>bye</p>",
         "url": "https://example.social/@someone/112000000000000001",
         "uri": "https://example.social/users/someone/statuses/112000000000000001",
         "account": {"id": "100001", "acct": "someone", "username": "someone", "display_name": "Some One"},
         "tags": ["art"], "favourites_count": 5, "replies_count": 1, "reblog": None,
         "instance": "example.social", "instance_remote": None, "count": 1,
         "media": {"id": "200001", "type": "image"}}
    d.update(kw)
    return d


def test_mastodon_any_instance(tmp_path):
    # Another instance ("mastodon:https://example.social/@someone"): the host is the category.
    gdl(tmp_path, "example.social_112000000000000001_200001.png",
        {**_status(), **file_keys("example.social", "user", 1, "abc", "png")})
    p = one(tmp_path)
    assert (p.platform, p.post_id) == ("example", "112000000000000001")
    assert (p.author_id, p.author_handle, p.author_name) == (
        "someone@example.social", "someone@example.social", "Some One")
    assert p.text == "Hello #art\n\nbye" and p.hashtags == ["art"]
    assert (p.likes, p.comments) == (5, 1)
    assert p.url == "https://example.social/@someone/112000000000000001"


def test_mastodon_known_instance_is_mastodon(tmp_path):
    remote = _status(instance="mastodon.social",
                     account={"id": "9", "acct": "Other@elsewhere.example", "display_name": "Other"})
    gdl(tmp_path, "pawoo_1.png", {**remote, **file_keys("mastodon.social", "user", 1, "abc", "png")})
    p = one(tmp_path)
    assert p.platform == "mastodon"
    assert (p.author_id, p.author_handle) == ("other@elsewhere.example", "Other@elsewhere.example")


def test_weibo_status(tmp_path):
    # weibo.py items(): each file has the status under "status".
    status = {"id": 5000000000000001, "mblogid": "AbCdEfGhI", "created_at": "Sat Jun 01 20:00:00 +0800 2024",
              "date": "2024-06-01 12:00:00", "text": "<span>你好 #话题#</span><br />second",
              "user": {"id": 6000000001, "screen_name": "某人", "description": "about me"},
              "attitudes_count": 8, "comments_count": 2, "reposts_count": 0}
    for n in (1, 2):
        gdl(tmp_path, f"5000000000000001_{n}.jpg",
            {"pid": f"pic{n}", "url": "https://wx1.example/pic.jpg", "status": status,
             **file_keys("weibo", "feed", n, f"pic{n}")})
    p = one(tmp_path)
    assert (p.post_id, p.kind, p.author_id, p.author_handle) == ("5000000000000001", "carousel", "6000000001", "某人")
    assert p.text == "你好 #话题#\nsecond" and p.hashtags == ["话题"]
    assert (p.likes, p.comments, p.posted_at) == (8, 2, 1717243200)
    assert p.url == "https://weibo.com/6000000001/AbCdEfGhI"
    [prof] = parse(tmp_path).profiles
    assert (prof.author_id, prof.bio) == ("6000000001", "about me")


def test_bilibili_article(tmp_path):
    # bilibili.py article: username, user_id, date, title and content as a list of strings.
    art = {"id": 900000000000000001, "username": "某UP", "user_id": 7000001, "date": "2024-06-01 12:00:00",
           "title": "标题", "content": ["第一段", "第二段"], "tags": None, "suffix": "", "count": 1}
    gdl(tmp_path, "900000000000000001_1.jpg", {**art, **file_keys("bilibili", "user-articles", 1, "abc")})
    p = one(tmp_path)
    assert (p.post_id, p.author_id, p.author_handle) == ("900000000000000001", "7000001", "某UP")
    assert p.text == "标题\n\n第一段第二段"
    assert p.url == "https://www.bilibili.com/opus/900000000000000001"


def test_telegraph_article(tmp_path):
    # telegraph.py metadata() and images().
    page = {"title": "A Page", "description": "About things", "date": "2024-06-01 12:00:00",
            "author": "Some Author", "post_url": "https://telegra.ph/A-Page-06-01", "slug": "A-Page-06-01",
            "html": "<p>x</p>", "links": [], "count": 1}
    gdl(tmp_path, "1_image.jpg", {**page, "url": "https://telegra.ph/file/x.jpg", "caption": "",
                                  "num_formatted": "1", **file_keys("telegraph", "gallery", 1, "image")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.author_id, p.author_name) == (
        "telegraph", "A-Page-06-01", "some author", "Some Author")
    assert (p.text, p.url) == ("A Page\n\nAbout things", "https://telegra.ph/A-Page-06-01")


@pytest.mark.parametrize("category, root", [("kemono", "https://kemono.cr"), ("coomer", "https://coomer.st")])
def test_archive_site_post(tmp_path, category, root):
    # kemono.py items(): the post with service, user (the creator's id), username, and each file's type.
    post = {"id": "3000001", "user": "40001", "service": "patreon", "title": "Update",
            "content": "<p>New <i>work</i></p>", "published": "2024-06-01T12:00:00", "date": "2024-06-01 12:00:00",
            "username": "Some Creator", "tags": ["wip"], "count": 2}
    gdl(tmp_path, "3000001_Update_01_a.jpg", {**post, "type": "file", **file_keys(category, "user", 1, "a")})
    gdl(tmp_path, "3000001_Update_02_b.png", {**post, "type": "attachment",
                                              **file_keys(category, "user", 2, "b", "png")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == (category, "3000001", "carousel")
    assert (p.author_id, p.author_handle) == ("40001", "Some Creator")
    assert (p.text, p.hashtags) == ("Update\n\nNew work", ["wip"])
    assert p.url == f"{root}/patreon/user/40001/post/3000001"


def test_album_site_post(tmp_path):
    album = {"album_id": "AbCd1234", "title": "Summer", "user": "someuser", "count": 2,
             "date": "2024-06-01 12:00:00", "tags": ["beach"]}
    gdl(tmp_path, "AbCd1234 Summer 01.jpg", {**album, **file_keys("erome", "album", 1, "a")})
    gdl(tmp_path, "AbCd1234 Summer 02.mp4", {**album, **file_keys("erome", "album", 2, "b", "mp4")})
    p = one(tmp_path)
    assert (p.post_id, p.kind, p.author_id, p.text, p.hashtags) == (
        "AbCd1234", "carousel", "someuser", "Summer", ["beach"])
    assert p.url == "https://www.erome.com/a/AbCd1234"


def test_gif_site_gallery_gifs_stay_posts_of_their_own(tmp_path):
    # redgifs.py: a gallery's gifs each have their own id and the gallery's; only the first has "date".
    # Each stays its own post, as before this site had keys of its own.
    first = {"id": "happyquickfox", "gallery": "0123456789abcdef", "userName": "SomeUser", "createDate": 1717243200,
             "date": "2024-06-01 12:00:00", "tags": ["Funny"], "description": "two clips", "likes": 3, "views": 30}
    second = {"id": "slowlazydog", "gallery": "0123456789abcdef", "userName": "SomeUser", "createDate": 1717243200,
              "tags": ["Funny"], "description": "two clips", "likes": 1, "views": 10}
    gdl(tmp_path, "happyquickfox.mp4", {**first, **file_keys("redgifs", "user", 1, "happyquickfox", "mp4")})
    gdl(tmp_path, "slowlazydog.mp4", {**second, **file_keys("redgifs", "user", 2, "slowlazydog", "mp4")})
    r = parse(tmp_path)
    assert r.claimed == set(os.listdir(tmp_path))
    a, b = sorted(r.posts, key=lambda p: p.post_id)
    assert (a.post_id, a.kind, a.author_id, a.author_handle) == ("happyquickfox", "video", "someuser", "SomeUser")
    assert (a.text, a.hashtags, a.likes, a.views, a.posted_at) == ("two clips", ["funny"], 3, 30, 1717243200)
    assert a.url == "https://www.redgifs.com/watch/happyquickfox"
    assert (b.post_id, b.posted_at, b.url) == ("slowlazydog", 1717243200, "https://www.redgifs.com/watch/slowlazydog")


def test_gif_site_single_gif(tmp_path):
    gdl(tmp_path, "happyquickfox.mp4", {"id": "happyquickfox", "gallery": None, "userName": "SomeUser",
                                        "createDate": 1717243200, "date": "2024-06-01 12:00:00", "tags": [],
                                        **file_keys("redgifs", "user", 0, "happyquickfox", "mp4")})
    p = one(tmp_path)
    assert (p.post_id, p.kind, p.url) == ("happyquickfox", "video", "https://www.redgifs.com/watch/happyquickfox")


def test_snapchat_spotlight_and_avatar(tmp_path):
    # snapchat.py _extract_post() and _extract_avatar(): the avatar is no post.
    gdl(tmp_path, "2024-06-01 12:00:00 SnapId0001_01 Snapchat Spotlight.mp4",
        {"id": "SnapId0001", "user": "someone", "type": "video", "date": "2024-06-01 12:00:00",
         "title": "Snapchat Spotlight", "file_id": "f1", **file_keys("snapchat", "spotlights", 1, "f1", "mp4")})
    gdl(tmp_path, "2024-06-01 12:00:00 someone.jpg",
        {"id": "someone", "user": "someone", "type": "avatar", "date": "2024-06-01 12:00:00",
         "file_id": "av", **file_keys("snapchat", "user", 0, "av")})
    p = one(tmp_path)
    assert (p.post_id, p.kind, p.author_id, p.text) == ("SnapId0001", "video", "someone", "")
    assert p.url == "https://www.snapchat.com/spotlight/SnapId0001"


def test_bare_names_of_more_sites(tmp_path):
    folder = tmp_path / "vsco" / "someone"
    folder.mkdir(parents=True)
    png(str(folder / "vsco 64f0000000000000000000a1 01 20240601-120000.jpg"))
    png(str(folder / "pinterest 900000000000000001 01 20240601-120000.jpg"))
    r = gallery_dl.parse_filenames(str(tmp_path), str(folder), os.listdir(folder))
    assert sorted(p.url for p in r.posts) == ["https://vsco.co/someone/media/64f0000000000000000000a1",
                                              "https://www.pinterest.com/pin/900000000000000001/"]


# --- yt-dlp -------------------------------------------------------------------

def ytd(folder, base, data, video="mp4"):
    os.makedirs(folder, exist_ok=True)
    info = {"_type": "video", "_version": {"version": "2026.11.23"}, **data}
    with open(os.path.join(folder, base + ".info.json"), "w", encoding="utf-8") as f:
        json.dump(info, f)
    if video:
        fake_video(os.path.join(folder, f"{base}.{video}"))
    png(os.path.join(folder, base + ".jpg"))


def test_twitch_clip_belongs_to_the_channel(tmp_path):
    # twitch.py TwitchClipsIE: channel (the streamer) and uploader (who cut the clip).
    ytd(tmp_path, "clip", {"id": "3200000001", "display_id": "FunnyClipSlug-abc", "extractor_key": "TwitchClips",
                           "webpage_url": "https://clips.twitch.tv/FunnyClipSlug-abc", "title": "What a play",
                           "duration": 30, "timestamp": 1717243200, "channel": "SomeStreamer",
                           "channel_id": "71000001", "uploader": "someviewer", "uploader_id": "74000001",
                           "view_count": 500})
    p = one(tmp_path)
    assert (p.id, p.kind, p.url) == ("twitch:3200000001", "video", "https://clips.twitch.tv/FunnyClipSlug-abc")
    assert (p.author_id, p.author_handle, p.author_name) == ("71000001", "SomeStreamer", "SomeStreamer")
    assert (p.text, p.views, p.posted_at) == ("What a play", 500, 1717243200)
    assert archives.yt_dlp_entry(p.id) == "twitchclips 3200000001"


@pytest.mark.parametrize("key, platform, name", [("TwitchVod", "twitch", "Twitch"), ("BiliBili", "bilibili", "Bilibili"),
                                                 ("Vimeo", "vimeo", "Vimeo"), ("Dailymotion", "dailymotion", "Dailymotion"),
                                                 ("KickVOD", "kick", "Kick")])
def test_long_videos_are_not_indexed(tmp_path, key, platform, name):
    ytd(tmp_path, "long", {"id": "v2100000001", "extractor_key": key, "webpage_url": "https://example.com/v",
                           "title": "A whole stream", "duration": 3 * 3600, "uploader_id": "someone"})
    r = parse(tmp_path)
    assert r.posts == [] and r.claimed == set(os.listdir(tmp_path))
    [(path, why)] = r.skipped
    assert os.path.basename(path) == "long.mp4"
    assert why == f"{name} video longer than 3 min: not indexed"


def test_short_video_sites(tmp_path):
    # bilibili.py BiliBiliIE: uploader and its numeric id, tags; douyin (tiktok.py): unique_id, uid, sec_uid.
    ytd(tmp_path / "bili", "bv", {"id": "BV1xx411c7aa", "extractor_key": "BiliBili",
                                   "webpage_url": "https://www.bilibili.com/video/BV1xx411c7aa", "title": "短片",
                                   "description": "说明", "duration": 59, "timestamp": 1717243200,
                                   "uploader": "某UP", "uploader_id": "7000001", "tags": ["日常", "vlog"],
                                   "like_count": 4, "view_count": 40})
    p = one(tmp_path / "bili")
    assert (p.id, p.author_id, p.author_handle) == ("bilibili:BV1xx411c7aa", "7000001", "某UP")
    assert (p.text, p.hashtags) == ("短片\n\n说明", ["日常", "vlog"])
    ytd(tmp_path / "douyin", "dy", {"id": "7300000000000000001", "extractor_key": "Douyin",
                                     "webpage_url": "https://www.douyin.com/video/7300000000000000001",
                                     "title": "跳舞 #舞蹈", "description": "跳舞 #舞蹈", "duration": 15,
                                     "timestamp": 1717243200, "uploader": "someone_dy", "uploader_id": "9900000001",
                                     "channel": "某人", "channel_id": "MS4wLjABAAAAexample",
                                     "uploader_url": "https://www.douyin.com/user/MS4wLjABAAAAexample"})
    p = one(tmp_path / "douyin")
    assert (p.id, p.author_id, p.author_handle, p.author_name) == (
        "douyin:7300000000000000001", "9900000001", "someone_dy", "某人")
    assert p.hashtags == ["舞蹈"]


def test_kick_clip_and_snapchat_spotlight(tmp_path):
    # kick.py _extract_clip_metadata(); snapchat.py SnapchatSpotlightIE (no uploader id at all).
    ytd(tmp_path / "kick", "k", {"id": "clip_01ABCDEF", "extractor_key": "KickClip",
                                  "webpage_url": "https://kick.com/someone/clips/clip_01ABCDEF", "title": "gg",
                                  "duration": 40, "timestamp": 1717243200, "channel": "Someone",
                                  "channel_id": "133001", "uploader": "Someone", "uploader_id": "someone"})
    p = one(tmp_path / "kick")
    assert (p.id, p.author_id, p.author_handle) == ("kick:clip_01ABCDEF", "someone", "someone")
    assert archives.yt_dlp_entry(p.id) == "kickclip clip_01ABCDEF"
    ytd(tmp_path / "snap", "s", {"id": "W7_EDlXWTBiXAEEniNoMPwAAYexample", "extractor_key": "SnapchatSpotlight",
                                  "webpage_url": "https://www.snapchat.com/spotlight/W7_EDlXWTBiXAEEniNoMPwAAYexample",
                                  "title": "Spotlight", "description": "fun #dance", "duration": 10.5,
                                  "timestamp": 1717243200.5, "uploader": "Someone",
                                  "uploader_url": "https://www.snapchat.com/add/someone", "tags": ["#dance"]})
    p = one(tmp_path / "snap")
    assert (p.platform, p.author_id, p.author_handle) == ("snapchat", "someone", "someone")
    assert p.hashtags == ["dance"]
    assert archives.yt_dlp_entry(p.id) == "snapchatspotlight W7_EDlXWTBiXAEEniNoMPwAAYexample"


def test_bare_name_platform(tmp_path):
    folder = tmp_path / "twitch" / "somestreamer"
    folder.mkdir(parents=True)
    fake_video(str(folder / "74000001-20240601-3200000001 [TwitchClips 71000001].mp4"))
    r = yt_dlp.parse_filenames(str(tmp_path), str(folder), os.listdir(folder))
    assert [(p.id, p.author_id) for p in r.posts] == [("twitch:3200000001", "71000001")]


# --- links, routing and sync ----------------------------------------------------

@pytest.mark.parametrize("link, tool, platform, folder", [
    ("https://www.tumblr.com/someblog", "gallery-dl", "tumblr", "someblog"),
    ("https://someblog.tumblr.com/", "gallery-dl", "tumblr", "someblog"),
    ("https://www.pinterest.com/somepinner/", "gallery-dl", "pinterest", "somepinner"),
    ("https://www.deviantart.com/someartist", "gallery-dl", "deviantart", "someartist"),
    ("https://www.artstation.com/someartist", "gallery-dl", "artstation", "someartist"),
    ("https://imgur.com/user/someuser", "gallery-dl", "imgur", "someuser"),
    ("https://www.flickr.com/photos/somephotographer/", "gallery-dl", "flickr", "somephotographer"),
    ("https://vsco.co/someone/gallery", "gallery-dl", "vsco", "someone"),
    ("https://mastodon.social/@someone", "gallery-dl", "mastodon", "someone"),
    ("https://weibo.com/u/6000000001", "gallery-dl", "weibo", "6000000001"),
    ("https://m.weibo.cn/u/6000000001", "gallery-dl", "weibo", "6000000001"),
    ("https://telegra.ph/A-Page-06-01", "gallery-dl", "telegraph", "a-page-06-01"),
    ("https://kemono.cr/patreon/user/40001", "gallery-dl", "kemono", "40001"),
    ("https://coomer.st/onlyfans/user/someone", "gallery-dl", "coomer", "someone"),
    ("https://www.erome.com/someuser", "gallery-dl", "erome", "someuser"),
    ("https://www.redgifs.com/users/someuser", "gallery-dl", "redgifs", "someuser"),
    ("https://www.snapchat.com/add/someone", "gallery-dl", "snapchat", "someone"),
    ("https://www.twitch.tv/somestreamer", "yt-dlp", "twitch", "somestreamer"),
    ("https://kick.com/someone", "yt-dlp", "kick", "someone"),
    ("https://space.bilibili.com/7000001", "yt-dlp", "bilibili", "7000001"),
    ("https://www.douyin.com/user/MS4wLjABAAAAexample", "yt-dlp", "douyin", "ms4wljabaaaaexample"),
    ("https://vimeo.com/someone", "yt-dlp", "vimeo", "someone"),
    ("https://www.dailymotion.com/someone", "yt-dlp", "dailymotion", "someone"),
])
def test_profile_links_route(link, tool, platform, folder):
    r = sources.resolve(link, dict(sources.ROUTES), ["/media"])
    assert (r["tool"], r["platform"], r["folder"]) == (tool, platform, os.path.join("/media", platform, folder))


def test_tumblr_blog_host_becomes_its_page():
    parsed, _ = sources.parse_url("someblog.tumblr.com", dict(sources.ROUTES))
    assert parsed == ("https://tumblr.com/someblog", "tumblr.com", "gallery-dl")
    # A deeper host is not a blog's name.
    assert sources.parse_url("a.b.tumblr.com", dict(sources.ROUTES))[0] is None


def test_new_platforms_get_presets_and_content():
    assert sources.choices("gallery-dl", "deviantart", "https://deviantart.com/someartist")["content"] == [
        "gallery", "scraps", "journal", "status"]
    assert sources.choices("gallery-dl", "weibo", "https://weibo.com/u/6000000001")["content_default"] == ["feed"]
    # Not a profile's own page: the link picks.
    assert sources.choices("gallery-dl", "deviantart", "https://deviantart.com/someartist/gallery/123/x")["content"] == []


def test_sync_targets():
    assert sync.yt_dlp_target("twitch", "https://twitch.tv/somestreamer") == \
        "https://twitch.tv/somestreamer/clips?filter=clips&range=all"
    assert sync.yt_dlp_target("kick", "https://kick.com/someone") == "https://kick.com/someone/clips"
    # A link that already picks (the videos tab, a clip) stays as it is.
    assert sync.yt_dlp_target("twitch", "https://twitch.tv/somestreamer/videos") == "https://twitch.tv/somestreamer/videos"
    assert sync.yt_dlp_target("vimeo", "https://vimeo.com/someone") == "https://vimeo.com/someone"
    assert sync.gallery_dl_target("mastodon", "https://mastodon.social/@someone") == \
        "mastodon:https://mastodon.social/@someone"
    # An instance added in Settings: its own platform name, read as mastodon by its link.
    assert sync.gallery_dl_target("example", "https://example.social/@someone") == \
        "mastodon:https://example.social/@someone"
    assert sync.gallery_dl_target("tiktok", "https://tiktok.com/@someone") == "https://tiktok.com/@someone"
    assert sync.gallery_dl_target("tumblr", "https://tumblr.com/someblog") == "https://tumblr.com/someblog"
