"""The batch after test_new_sites: 500px, Cara, Pexels, SmugMug, Plurk,
Boosty and Facebook (gallery-dl), Bandcamp and Odysee (yt-dlp): their
parsers, link routing and sync targets.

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
from parsers import yt_dlp
from test_more_sites import file_keys, gdl, one, parse, ytd


# --- gallery-dl ---------------------------------------------------------------

def test_500px_photo(tmp_path):
    # 500px.py items() over pageResources: title, description, uploadedAt
    # (as "date"), uploader {id, username, displayName}, type photo.
    photo = {"id": "1100000001", "title": "Fjord", "description": "Morning light on the water",
             "uploadedAt": "2024-06-01T12:00:00.000Z", "date": "2024-06-01 12:00:00",
             "takenAt": "2024-05-30T06:00:00.000Z", "type": "photo", "id_num": "1100000001",
             "uploader": {"id": "2200001", "username": "somephotog", "displayName": "Some Photog"},
             "width": 4000, "height": 3000, "isNsfw": False}
    gdl(tmp_path, "2024-06-01 Fjord (1100000001).jpg", {**photo, **file_keys("500px", "user", 1, "v2")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("500px", "1100000001", "image")
    assert (p.author_id, p.author_handle, p.author_name) == ("2200001", "somephotog", "Some Photog")
    assert (p.text, p.posted_at) == ("Fjord\n\nMorning light on the water", 1717243200)
    assert p.url == "https://500px.com/photo/1100000001"


def test_cara_post_with_two_images(tmp_path):
    # cara.py items(): the post, its images in order, each image's id as file_id.
    post = {"id": "01234567-89ab-cdef-0123-456789abcdef", "authorId": "a-0001", "name": "Some Artist",
            "slug": "someartist", "title": "Studies", "content": "Two hand studies #sketch",
            "createdAt": "2024-06-01T12:00:00.000Z", "date": "2024-06-01 12:00:00",
            "tags": ["drawing"], "likesCount": 40, "commentsCount": 3, "count": 2}
    for n in (1, 2):
        gdl(tmp_path, f"2024-06-01 Studies 0{n} (x).jpg",
            {**post, "file_id": f"img-{n}", "src": f"post/{n}.jpg", "order": n,
             **file_keys("cara", "user", n, f"{n}")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("cara", "01234567-89ab-cdef-0123-456789abcdef", "carousel")
    assert (p.author_id, p.author_handle, p.author_name) == ("a-0001", "someartist", "Some Artist")
    assert p.text == "Studies\n\nTwo hand studies #sketch"
    assert (p.likes, p.comments, p.hashtags) == (40, 3, ["drawing", "sketch"])
    assert p.url == "https://cara.app/post/01234567-89ab-cdef-0123-456789abcdef"
    assert [m.idx for m in p.media] == [1, 2]


def test_pexels_photo(tmp_path):
    # pexels.py items(): the medium's attributes, created_at, user, its type.
    photo = {"id": 25000001, "slug": "a-quiet-street", "title": "A quiet street", "description": "",
             "created_at": "2024-06-01T12:00:00.000-00:00", "date": "2024-06-01 12:00:00", "type": "photo",
             "tags": ["street", "City"], "width": 4000, "height": 6000,
             "user": {"id": 3300001, "username": "somephotog", "slug": "somephotog-3300001",
                      "first_name": "Some", "last_name": "Photog"}}
    gdl(tmp_path, "pexels-photo-25000001.jpg", {**photo, **file_keys("pexels", "user", 1, "pexels-photo-25000001")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("pexels", "25000001", "image")
    assert (p.author_id, p.author_handle, p.author_name) == ("3300001", "somephotog", "Some Photog")
    assert (p.text, p.hashtags) == ("A quiet street", ["street", "city"])
    assert p.url == "https://www.pexels.com/photo/a-quiet-street-25000001/"


def test_smugmug_album_image(tmp_path):
    # smugmug.py SmugmugAlbumExtractor: {"Album", "User", "Image"} from the API.
    data = {"Album": {"AlbumKey": "AbCd12", "Name": "Iceland"},
            "User": {"NickName": "somephotog", "Name": "Some Photog"},
            "Image": {"ImageKey": "x7Yz9Q2", "UploadKey": "11000001", "Title": "Glacier",
                      "Caption": "Below the ice cap", "KeywordArray": ["ice", "Iceland"],
                      "DateTimeUploaded": "2024-06-01T12:00:00+00:00", "IsVideo": False,
                      "WebUri": "https://somephotog.smugmug.com/Travel/Iceland/i-x7Yz9Q2"}}
    gdl(tmp_path, "smugmug_somephotog_11000001_x7Yz9Q2.jpg",
        {**data, **file_keys("smugmug", "album", 1, "smugmug_somephotog_11000001_x7Yz9Q2")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("smugmug", "x7Yz9Q2", "image")
    assert (p.author_id, p.author_handle, p.author_name) == ("somephotog", "somephotog", "Some Photog")
    assert (p.text, p.posted_at) == ("Glacier\n\nBelow the ice cap", 1717243200)
    assert p.hashtags == ["ice", "iceland"]
    assert p.url == "https://somephotog.smugmug.com/Travel/Iceland/i-x7Yz9Q2"


def test_plurk_with_two_pictures(tmp_path):
    # plurk.py items(): the plurk, its base 36 id, "posted" (RFC 2822) as date.
    plurk = {"plurk_id": 1600000001, "plurk_id_base36": "qh3x8h", "owner_id": 5500001, "user_id": 5500001,
             "content": 'Our cat <a href="https://images.plurk.com/a.jpg" class="pictureservices">'
                        '<img src="https://images.plurk.com/mx_a.jpg"></a> &amp; garden',
             "content_raw": "Our cat https://images.plurk.com/a.jpg & garden",
             "posted": "Sat, 01 Jun 2024 12:00:00 GMT", "date": "2024-06-01 12:00:00",
             "favorite_count": 8, "response_count": 2, "replurked": False}
    for n in (1, 2):
        gdl(tmp_path, f"1600000001_{n}.jpg", {**plurk, **file_keys("plurk", "timeline", n, "x")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("plurk", "1600000001", "carousel")
    assert (p.author_id, p.author_handle) == ("5500001", None)
    assert (p.text, p.likes, p.comments) == ("Our cat  & garden", 8, 2)
    assert p.url == "https://www.plurk.com/p/qh3x8h"


def test_boosty_post(tmp_path):
    # boosty.py items(): {"post", "user", "count", "file"}; the post's text
    # blocks in "content", its date from createdAt.
    data = {"post": {"id": "0f0e0d0c-0b0a-0908-0706-050403020100", "int_id": 7700001, "title": "New track",
                     "content": ["Out today.", "Thanks for listening!"], "links": [],
                     "createdAt": 1717243200, "date": "2024-06-01 12:00:00", "hasAccess": True,
                     "tags": [{"id": 1, "title": "music"}], "count": {"likes": 30, "comments": 5}},
            "user": {"id": 8800001, "blogUrl": "somecreator", "name": "Some Creator"},
            "count": 1, "file": {"id": "f-1", "type": "image"}}
    gdl(tmp_path, "01 f-1.jpg", {**data, **file_keys("boosty", "user", 1, "f-1")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("boosty", "0f0e0d0c-0b0a-0908-0706-050403020100", "image")
    assert (p.author_id, p.author_handle, p.author_name) == ("8800001", "somecreator", "Some Creator")
    assert p.text == "New track\n\nOut today.\nThanks for listening!"
    assert (p.likes, p.comments, p.hashtags) == (30, 5, ["music"])
    assert p.url == "https://boosty.to/somecreator/posts/0f0e0d0c-0b0a-0908-0706-050403020100"


def test_facebook_photo_and_avatar(tmp_path):
    # facebook.py parse_photo_page(): id, user_id, username (the display
    # name), caption, date; the avatar is the same shape with type "avatar".
    photo = {"id": "122100000000000001", "set_id": "a.122100000000000000", "user_id": "100090000000001",
             "user_pfbid": "", "username": "Some Page", "caption": "Opening night", "date": "2024-06-01 12:00:00",
             "url": "https://scontent.example/x.jpg", "followups_ids": []}
    gdl(tmp_path, "122100000000000001.jpg", {**photo, **file_keys("facebook", "photos", 1, "x")})
    gdl(tmp_path, "122100000000000002.jpg",
        {**photo, "id": "122100000000000002", "type": "avatar", "caption": "",
         **file_keys("facebook", "avatar", 1, "y")})
    p = one(tmp_path)
    assert (p.platform, p.post_id, p.kind) == ("facebook", "122100000000000001", "image")
    assert (p.author_id, p.author_handle, p.author_name) == ("100090000000001", None, "Some Page")
    assert (p.text, p.posted_at) == ("Opening night", 1717243200)
    assert p.url == "https://www.facebook.com/photo/?fbid=122100000000000001"


def test_facebook_video_with_its_audio(tmp_path):
    # FacebookVideoExtractor: a video and, apart, its audio (type "audio", m4a).
    video = {"id": "900000000000001", "user_id": "100090000000001", "username": "Some Page",
             "date": "2024-06-01 12:00:00", "type": "video"}
    gdl(tmp_path, "900000000000001.mp4", {**video, **file_keys("facebook", "video", 0, "v", "mp4")})
    gdl(tmp_path, "900000000000001.m4a", {**video, "type": "audio", **file_keys("facebook", "video", 0, "v", "m4a")},
        media=False)
    (tmp_path / "900000000000001.m4a").write_bytes(b"x")
    p = one(tmp_path)
    assert (p.post_id, p.kind) == ("900000000000001", "video")
    assert p.url == "https://www.facebook.com/watch/?v=900000000000001"
    assert any(f.endswith(".m4a") for f in p.side_files)


# --- yt-dlp -------------------------------------------------------------------

def test_bandcamp_track(tmp_path):
    # bandcamp.py BandcampIE: the artist's subdomain as uploader id and link.
    ytd(tmp_path, "t", {"id": "3300000001", "extractor_key": "Bandcamp", "title": "Some Artist - Night Drive",
                        "track": "Night Drive", "artist": "Some Artist", "album": "Roads",
                        "uploader": "Some Artist", "uploader_id": "someartist",
                        "uploader_url": "https://someartist.bandcamp.com", "timestamp": 1717243200,
                        "duration": 1250.0,
                        "webpage_url": "https://someartist.bandcamp.com/track/night-drive"}, video="mp3")
    p = one(tmp_path)
    assert (p.id, p.kind, p.url) == ("bandcamp:3300000001", "video",
                                     "https://someartist.bandcamp.com/track/night-drive")
    assert (p.author_id, p.author_handle, p.author_name) == ("someartist", "someartist", "Some Artist")
    # Music: a long track is kept.
    assert "bandcamp" not in yt_dlp.LONG_VIDEOS
    assert archives.yt_dlp_entry(p.id) == "bandcamp 3300000001"


def _odysee(**kw):
    # lbry.py LBRYIE: the claim id as id, the channel's claim id, its @name, its tags.
    return {"id": "0123456789abcdef0123456789abcdef01234567", "extractor_key": "LBRY", "title": "Quick fix",
            "description": "In a minute.", "channel": "Some Channel",
            "channel_id": "fedcba9876543210fedcba9876543210fedcba98", "uploader_id": "@SomeChannel",
            "channel_url": "https://odysee.com/@SomeChannel:fedcba9876543210fedcba9876543210fedcba98",
            "timestamp": 1717243200, "duration": 70, "tags": ["howto", "#bikes"],
            "webpage_url": "https://odysee.com/@SomeChannel:f/quick-fix:0", **kw}


def test_odysee_video(tmp_path):
    ytd(tmp_path, "v", _odysee())
    p = one(tmp_path)
    assert (p.platform, p.post_id) == ("odysee", "0123456789abcdef0123456789abcdef01234567")
    assert (p.author_id, p.author_handle, p.author_name) == (
        "fedcba9876543210fedcba9876543210fedcba98", "SomeChannel", "Some Channel")
    assert p.hashtags == ["howto", "bikes"]
    assert archives.yt_dlp_entry(p.id) == "lbry 0123456789abcdef0123456789abcdef01234567"


def test_long_odysee_video_is_not_indexed(tmp_path):
    ytd(tmp_path, "long", _odysee(duration=3 * 3600))
    r = parse(tmp_path)
    assert r.posts == [] and r.claimed == set(os.listdir(tmp_path))
    [(_, why)] = r.skipped
    assert why == "Odysee video longer than 3 min: not indexed"


# --- links, routing and sync ----------------------------------------------------

@pytest.mark.parametrize("link, tool, platform, folder", [
    ("https://500px.com/p/somephotog", "gallery-dl", "500px", "somephotog"),
    ("https://cara.app/someartist", "gallery-dl", "cara", "someartist"),
    ("https://www.pexels.com/@somephotog-3300001/", "gallery-dl", "pexels", "somephotog-3300001"),
    ("https://somephotog.smugmug.com/", "gallery-dl", "smugmug", "somephotog"),
    ("https://somephotog.smugmug.com/Travel/Iceland", "gallery-dl", "smugmug", "somephotog"),
    ("https://www.plurk.com/someone", "gallery-dl", "plurk", "someone"),
    ("https://boosty.to/somecreator", "gallery-dl", "boosty", "somecreator"),
    ("https://www.facebook.com/somepage", "gallery-dl", "facebook", "somepage"),
    ("https://m.facebook.com/somepage/photos", "gallery-dl", "facebook", "somepage"),
    ("https://someartist.bandcamp.com", "yt-dlp", "bandcamp", "someartist"),
    ("https://someartist.bandcamp.com/music", "yt-dlp", "bandcamp", "someartist"),
    ("https://odysee.com/@SomeChannel:f", "yt-dlp", "odysee", "somechannel"),
])
def test_profile_links_route(link, tool, platform, folder):
    r = sources.resolve(link, dict(sources.ROUTES), ["/media"])
    assert (r["tool"], r["platform"], r["folder"]) == (tool, platform, os.path.join("/media", platform, folder))


def test_odysee_channel_link_drops_its_claim_id():
    table = dict(sources.ROUTES)
    for link in ("https://odysee.com/@SomeChannel:f", "odysee.com/@SomeChannel:fedcba98",
                 "https://odysee.com/@SomeChannel"):
        parsed, _ = sources.parse_url(link, table)
        assert parsed == ("https://odysee.com/@SomeChannel", "odysee.com", "yt-dlp")
    # A video's link (its own claim id after a colon) is not a profile's.
    parsed, error = sources.parse_url("https://odysee.com/@SomeChannel:f/quick-fix:0", table)
    assert parsed is None and error == "the link has characters a profile link does not"


def test_subdomain_profiles_are_kept_by_name_and_given_back():
    table = dict(sources.ROUTES)
    parsed, _ = sources.parse_url("https://someartist.bandcamp.com/music", table)
    assert parsed == ("https://bandcamp.com/someartist/music", "bandcamp.com", "yt-dlp")
    assert sync.yt_dlp_target("bandcamp", "https://bandcamp.com/someartist") == "https://someartist.bandcamp.com"
    assert sync.yt_dlp_target("bandcamp", "https://bandcamp.com/someartist/music") == \
        "https://someartist.bandcamp.com/music"
    parsed, _ = sources.parse_url("https://somephotog.smugmug.com/Travel", table)
    assert parsed == ("https://smugmug.com/somephotog/Travel", "smugmug.com", "gallery-dl")
    assert sync.gallery_dl_target("smugmug", "https://smugmug.com/somephotog/Travel") == \
        "https://somephotog.smugmug.com/Travel"
    # The sites' own pages, and other platforms, stay as they are.
    assert sync.yt_dlp_target("bandcamp", "https://bandcamp.com/discover") == "https://bandcamp.com/discover"
    assert sync.gallery_dl_target("smugmug", "https://smugmug.com/app/x") == "https://smugmug.com/app/x"
    assert sync.yt_dlp_target("soundcloud", "https://soundcloud.com/someartist") == \
        "https://soundcloud.com/someartist"
    # Newgrounds still as before.
    assert sync.gallery_dl_target("newgrounds", "https://newgrounds.com/someartist") == \
        "https://someartist.newgrounds.com"


def test_pexels_at_name_is_not_taken_for_mastodon():
    assert sync.gallery_dl_target("pexels", "https://pexels.com/@somephotog-3300001") == \
        "https://pexels.com/@somephotog-3300001"


def test_bandcamp_sync_does_not_stop_at_the_first_archived_track():
    assert sync.STOPS_AT_ARCHIVED["bandcamp"] is False
