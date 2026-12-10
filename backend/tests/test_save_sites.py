"""POST /api/save with a post's link from the sites after X and TikTok:
Reddit, Bluesky, Pixiv, Tumblr, Pinterest, DeviantArt, Imgur, Twitch clips,
Bilibili, YouTube Shorts, Redgifs, Behance, Patreon, Unsplash and Niconico.
gallery-dl and yt-dlp fakes only."""
import os

import pytest

from test_save_tools import data_dir, save_link, save_now
from test_sync_tools import TS, USER, ended, fake, post, yt_account  # noqa: F401

import jobs
import save_tools

BSKY = "3kq2ab4cdefgh"
BV = "BV1xx411c7mD"
SHORT = "aBcD_e-F123"
UNSPLASH = "AbCdEfGh_jK"

GOOD = [
    # Reddit
    ("https://www.reddit.com/r/pics/comments/1abc2d/a_title_here/", {"platform": "reddit", "id": "1abc2d"}),
    ("https://old.reddit.com/r/pics/comments/1abc2d/", {"platform": "reddit", "id": "1abc2d"}),
    ("https://reddit.com/comments/1abc2d", {"platform": "reddit", "id": "1abc2d"}),
    ("https://www.reddit.com/user/some_one/comments/1abc2d/t/", {"platform": "reddit", "id": "1abc2d"}),
    ("https://www.reddit.com/r/pics/comments/1abc2d/a_title/kx9y8z7/?context=3",
     {"platform": "reddit", "id": "1abc2d"}),
    ("https://www.reddit.com/gallery/1abc2d", {"platform": "reddit", "id": "1abc2d"}),
    ("https://redd.it/1abc2d", {"platform": "reddit", "id": "1abc2d"}),
    # Bluesky
    (f"https://bsky.app/profile/someone.bsky.social/post/{BSKY}",
     {"platform": "bluesky", "id": BSKY, "handle": "someone.bsky.social"}),
    (f"https://bsky.app/profile/did:plc:{'a' * 24}/post/{BSKY}",
     {"platform": "bluesky", "id": BSKY, "handle": f"did:plc:{'a' * 24}"}),
    (f"https://BSKY.app/profile/Some-One.example.com/post/{BSKY}/",
     {"platform": "bluesky", "id": BSKY, "handle": "some-one.example.com"}),
    # Pixiv
    ("https://www.pixiv.net/artworks/123456789", {"platform": "pixiv", "id": "123456789"}),
    ("https://www.pixiv.net/en/artworks/123456789?p=1", {"platform": "pixiv", "id": "123456789"}),
    # Tumblr
    ("https://www.tumblr.com/some-blog/712345678901234567/a-slug",
     {"platform": "tumblr", "id": "712345678901234567", "handle": "some-blog"}),
    ("https://www.tumblr.com/blog/view/some-blog/712345678901234567",
     {"platform": "tumblr", "id": "712345678901234567", "handle": "some-blog"}),
    ("https://some-blog.tumblr.com/post/712345678901234567/a-slug",
     {"platform": "tumblr", "id": "712345678901234567", "handle": "some-blog"}),
    # Pinterest
    ("https://www.pinterest.com/pin/1234567890123/", {"platform": "pinterest", "id": "1234567890123"}),
    ("https://fr.pinterest.com/pin/1234567890123/", {"platform": "pinterest", "id": "1234567890123"}),
    ("https://www.pinterest.co.uk/pin/some-title--1234567890123/", {"platform": "pinterest", "id": "1234567890123"}),
    # DeviantArt
    ("https://www.deviantart.com/someone/art/A-Title-2024-987654321",
     {"platform": "deviantart", "id": "987654321", "handle": "someone"}),
    ("https://www.deviantart.com/someone/art/987654321", {"platform": "deviantart", "id": "987654321",
                                                          "handle": "someone"}),
    ("https://www.deviantart.com/deviation/987654321", {"platform": "deviantart", "id": "987654321"}),
    # Imgur
    ("https://imgur.com/AbC1234", {"platform": "imgur", "id": "AbC1234"}),
    ("https://i.imgur.com/AbC1234.jpg", {"platform": "imgur", "id": "AbC1234"}),
    ("https://imgur.com/a/AbC12", {"platform": "imgur", "id": "AbC12", "kind": "album"}),
    ("https://imgur.com/gallery/a-funny-title-AbC1234", {"platform": "imgur", "id": "AbC1234", "kind": "gallery"}),
    ("https://imgur.com/t/cats/AbC1234", {"platform": "imgur", "id": "AbC1234", "kind": "gallery"}),
    # Twitch clips
    ("https://clips.twitch.tv/FunnyClipName-AbC_12dEf", {"platform": "twitch", "id": "FunnyClipName-AbC_12dEf"}),
    ("https://www.twitch.tv/somechannel/clip/FunnyClipName?filter=clips",
     {"platform": "twitch", "id": "FunnyClipName"}),
    # Bilibili
    (f"https://www.bilibili.com/video/{BV}/?spm_id_from=333", {"platform": "bilibili", "id": BV}),
    (f"https://m.bilibili.com/video/{BV}", {"platform": "bilibili", "id": BV}),
    # YouTube Shorts
    (f"https://www.youtube.com/shorts/{SHORT}", {"platform": "youtube", "id": SHORT}),
    (f"https://m.youtube.com/shorts/{SHORT}/?feature=share", {"platform": "youtube", "id": SHORT}),
    # Redgifs
    ("https://www.redgifs.com/watch/HappyExcitedCat", {"platform": "redgifs", "id": "happyexcitedcat"}),
    ("https://redgifs.com/ifr/happyexcitedcat", {"platform": "redgifs", "id": "happyexcitedcat"}),
    # Behance
    ("https://www.behance.net/gallery/190000001/Poster-Series", {"platform": "behance", "id": "190000001"}),
    ("https://behance.net/gallery/190000001", {"platform": "behance", "id": "190000001"}),
    # Patreon
    ("https://www.patreon.com/posts/sketch-dump-98000001", {"platform": "patreon", "id": "98000001"}),
    ("https://www.patreon.com/posts/98000001?utm_source=x", {"platform": "patreon", "id": "98000001"}),
    # Unsplash
    (f"https://unsplash.com/photos/a-green-hill-{UNSPLASH}", {"platform": "unsplash", "id": UNSPLASH}),
    (f"https://unsplash.com/photos/{UNSPLASH}", {"platform": "unsplash", "id": UNSPLASH}),
    # Niconico
    ("https://www.nicovideo.jp/watch/sm40000001", {"platform": "niconico", "id": "sm40000001"}),
    ("https://sp.nicovideo.jp/watch/so40000001?ref=x", {"platform": "niconico", "id": "so40000001"}),
]


@pytest.mark.parametrize("url,want", GOOD, ids=[u for u, _ in GOOD])
def test_post_links_parse(url, want):
    assert save_tools.parse_link(url) == want


BAD = [
    # look-alike hosts, other hosts' paths, logins, ports, short links
    "https://reddit.com.evil.example/r/pics/comments/1abc2d/",
    "https://evilreddit.com/r/pics/comments/1abc2d/",
    "https://www.reddit.com@evil.example/r/pics/comments/1abc2d/",
    "https://www.reddit.com:8443/r/pics/comments/1abc2d/",
    "https://evil.example/www.reddit.com/r/pics/comments/1abc2d/",
    f"https://bsky.app.evil.example/profile/someone.bsky.social/post/{BSKY}",
    f"https://staging.bsky.app/profile/someone.bsky.social/post/{BSKY}",
    "https://pixiv.net.evil.example/artworks/123456789",
    "https://tumblr.com.evil.example/some-blog/712345678901234567",
    "https://some.blog.tumblr.com/post/712345678901234567",
    "https://www.tumblr.com.evil.example/post/712345678901234567",
    "https://api.tumblr.com/post/712345678901234567",
    "https://pinterest.com.evil.example/pin/1234567890123/",
    "https://www.pinterest.evil/pin/1234567890123/",
    "https://pin.it/AbCdEf",
    "https://deviantart.com.evil.example/someone/art/987654321",
    "https://fav.me/dabcdef",
    "https://imgur.com.evil.example/AbC1234",
    "https://evil.imgur.com/AbC1234",
    "https://clips.twitch.tv.evil.example/FunnyClipName",
    "https://bilibili.com.evil.example/video/BV1xx411c7mD",
    "https://b23.tv/AbCdEf",
    f"https://youtube.com.evil.example/shorts/{SHORT}",
    f"https://youtu.be/{SHORT}",
    "https://redgifs.com.evil.example/watch/happyexcitedcat",
    "https://api.redgifs.com/watch/happyexcitedcat",
    # not a post's path
    "https://www.reddit.com/r/pics/",
    "https://www.reddit.com/r/pics/s/AbCdEf12",
    "https://www.reddit.com/user/someone",
    "https://www.reddit.com/r/pics/comments/1ABC2D/",
    "https://www.reddit.com/r/pics/comments/1abc2d/x/../../../etc",
    "https://bsky.app/profile/someone.bsky.social",
    "https://bsky.app/profile/someone.bsky.social/post/not-a-key",
    f"https://bsky.app/profile/-x/post/{BSKY}",
    f"https://bsky.app/profile/someone/post/{BSKY}",
    "https://www.pixiv.net/users/12345",
    "https://www.pixiv.net/artworks/0123",
    "https://www.tumblr.com/some-blog",
    "https://www.tumblr.com/tagged/712345678901234567",
    "https://www.tumblr.com/search/712345678901234567",
    "https://www.tumblr.com/some_blog/712345678901234567",
    "https://www.tumblr.com/some-blog/712345678901234567/a/b",
    "https://www.pinterest.com/someone/",
    "https://www.pinterest.com/pin/abc/",
    "https://www.deviantart.com/someone",
    "https://www.deviantart.com/someone/gallery/123",
    "https://www.deviantart.com/some_one/art/987654321",
    "https://imgur.com/upload",
    "https://imgur.com/privacy",
    "https://imgur.com/AbC123",
    "https://imgur.com/a/AbC1234/extra",
    "https://i.imgur.com/AbC1234.exe",
    "https://www.twitch.tv/somechannel",
    "https://www.twitch.tv/videos/123456",
    "https://clips.twitch.tv/embed",
    "https://clips.twitch.tv/-flag",
    "https://www.bilibili.com/video/av170001",
    "https://www.bilibili.com/video/BV1xx411c7m",
    f"https://www.youtube.com/watch?v={SHORT}",
    "https://www.youtube.com/shorts/short",
    "https://www.redgifs.com/users/someone",
    "https://www.redgifs.com/watch/ab",
    "https://www.redgifs.com/watch/happy1cat",
    # injection: refused before anything is built from it
    "https://www.reddit.com/r/pics/comments/x; rm -rf ~",
    "https://www.reddit.com/r/pics/comments/x;rm",
    f"https://bsky.app/profile/$(id)/post/{BSKY}",
    f"https://bsky.app/profile/someone.bsky.social/post/{BSKY};id",
    "https://www.pixiv.net/artworks/1;id",
    "https://www.tumblr.com/$(id)/712345678901234567",
    "https://$(id).tumblr.com/post/712345678901234567",
    "https://www.pinterest.com/pin/1%0a2/",
    "https://www.deviantart.com/$(id)/art/987654321",
    "https://imgur.com/a/$(id)",
    "https://clips.twitch.tv/x;id",
    "https://clips.twitch.tv/--exec=id",
    f"https://www.bilibili.com/video/{BV};id",
    "https://www.youtube.com/shorts/--exec=id",
    "https://www.redgifs.com/watch/$(id)",
    "https://www.behance.net/gallery/$(id)/x",
    "https://www.behance.net/somedesigner",
    "https://behance.net.evil.example/gallery/190000001",
    "https://www.patreon.com/posts/x;id",
    "https://www.patreon.com/somecreator",
    "https://unsplash.com/photos/short",
    "https://unsplash.com/photos/a-hill-AbCdEf;h_jK",
    "https://unsplash.com/@somephotog",
    "https://www.nicovideo.jp/watch/sm1;id",
    "https://www.nicovideo.jp/watch/lv40000001",
    "https://nico.ms/sm40000001",
    "x; rm -rf ~",
    "--exec=id",
]


@pytest.mark.parametrize("url", BAD, ids=repr)
def test_other_links_are_refused(env, client, fake, url):
    with pytest.raises(save_tools.BadLink):
        save_tools.parse_link(url)
    r = save_link(client, url, 400)
    assert r["ok"] is False and r["error"]
    assert fake.runs() == [] and jobs.active() == []


def test_refusals_say_what_to_send(env, client, fake):
    for url, words in [("https://www.youtube.com/watch?v=aBcD_e-F123", "only Shorts"),
                       ("https://www.twitch.tv/videos/123456", "only clips"),
                       ("https://www.bilibili.com/video/av170001", "BV link"),
                       ("https://www.reddit.com/r/pics/s/AbCdEf12", "share link"),
                       ("https://pin.it/AbCdEf", "short link"), ("https://b23.tv/AbCdEf", "short link")]:
        assert words in save_link(client, url, 400)["error"], url
    assert fake.runs() == []


# One link per site, with a query that must not reach the tool, and the link the tool gets.
BUILT = [
    ("https://www.reddit.com/r/pics/comments/1abc2d/t/?x=;rm%20-rf%20~", "gallery-dl",
     "https://www.reddit.com/gallery/1abc2d"),
    (f"https://bsky.app/profile/someone.bsky.social/post/{BSKY}?x=$(id)", "gallery-dl",
     f"https://bsky.app/profile/someone.bsky.social/post/{BSKY}"),
    ("https://www.pixiv.net/en/artworks/123456789?x=$(id)", "gallery-dl", "https://www.pixiv.net/artworks/123456789"),
    ("https://some-blog.tumblr.com/post/712345678901234567/slug?x=$(id)", "gallery-dl",
     "https://www.tumblr.com/some-blog/712345678901234567"),
    ("https://www.pinterest.co.uk/pin/title--1234567890123/?x=$(id)", "gallery-dl",
     "https://www.pinterest.com/pin/1234567890123/"),
    ("https://www.deviantart.com/someone/art/Title-987654321?x=$(id)", "gallery-dl",
     "https://www.deviantart.com/someone/art/987654321"),
    ("https://www.deviantart.com/deviation/987654321", "gallery-dl", "https://www.deviantart.com/view/987654321"),
    ("https://i.imgur.com/AbC1234.png?x=$(id)", "gallery-dl", "https://imgur.com/AbC1234"),
    ("https://imgur.com/a/AbC12#--exec", "gallery-dl", "https://imgur.com/a/AbC12"),
    ("https://imgur.com/t/cats/AbC1234", "gallery-dl", "https://imgur.com/gallery/AbC1234"),
    ("https://www.twitch.tv/chan/clip/FunnyClip-Ab_1?x=$(id)", "yt-dlp", "https://clips.twitch.tv/FunnyClip-Ab_1"),
    (f"https://www.bilibili.com/video/{BV}?x=$(id)", "yt-dlp", f"https://www.bilibili.com/video/{BV}"),
    (f"https://www.youtube.com/shorts/{SHORT}?x=;id", "yt-dlp", f"https://www.youtube.com/shorts/{SHORT}"),
    ("https://www.redgifs.com/watch/HappyExcitedCat?x=$(id)", "gallery-dl",
     "https://www.redgifs.com/watch/happyexcitedcat"),
    ("https://www.behance.net/gallery/190000001/Poster?x=$(id)", "gallery-dl",
     "https://www.behance.net/gallery/190000001"),
    ("https://www.patreon.com/posts/sketch-dump-98000001?x=$(id)", "gallery-dl",
     "https://www.patreon.com/posts/98000001"),
    (f"https://unsplash.com/photos/a-hill-{UNSPLASH}?x=;id", "gallery-dl", f"https://unsplash.com/photos/{UNSPLASH}"),
    ("https://www.nicovideo.jp/watch/sm40000001?x=$(id)", "yt-dlp", "https://www.nicovideo.jp/watch/sm40000001"),
]


@pytest.mark.parametrize("url,tool,link", BUILT, ids=[u for u, _, _ in BUILT])
def test_the_tool_gets_a_link_built_from_the_id(env, client, fake, url, tool, link):
    """Whatever else the link holds, the tool gets one literal argument
    after --, built from the checked id; nothing it has is found there, so
    the save fails as the tool says."""
    job = save_now(client, url)
    assert job["state"] == "failed"
    runs = fake.runs()
    assert [r["tool"] for r in runs] == [tool]
    argv = runs[0]["argv"]
    assert argv[-2:] == ["--", link] and argv.count("--") == 1
    assert not any("$(id)" in a or ";" in a for a in argv)
    params = save_tools.parse_link(url)
    stage = os.path.join(data_dir(), tool, "saving", f"{params['platform']}-{params['id']}")
    assert stage in " ".join(argv)
    assert not os.path.exists(stage)


def test_a_hostile_job_is_refused_before_it_runs(env, client, fake):
    """A forged job (not through the route) is checked again when built."""
    for kind, params in [
            ("gallery-dl-post", {"platform": "reddit", "id": "1abc2d", "handle": "someone"}),
            ("gallery-dl-post", {"platform": "reddit", "id": "x; rm -rf ~"}),
            ("gallery-dl-post", {"platform": "reddit", "id": "1abc2d", "kind": "album"}),
            ("gallery-dl-post", {"platform": "bluesky", "id": BSKY}),
            ("gallery-dl-post", {"platform": "bluesky", "id": BSKY, "handle": "-x"}),
            ("gallery-dl-post", {"platform": "tumblr", "id": "712345678901234567", "handle": "a/b"}),
            ("gallery-dl-post", {"platform": "imgur", "id": "--exec"}),
            ("gallery-dl-post", {"platform": "youtube", "id": SHORT}),
            ("yt-dlp-post", {"platform": "reddit", "id": "1abc2d"}),
            ("yt-dlp-post", {"platform": "twitch", "id": "-x"}),
            ("yt-dlp-post", {"platform": "bilibili", "id": "BV1;rm -rf ~"}),
            ("yt-dlp-post", {"platform": "youtube", "id": "--exec=id"})]:
        with pytest.raises(jobs.BadRequest):
            jobs.submit(kind, params)
    assert fake.runs() == [] and jobs.active() == []


def account(category, *ids):
    return {"category": category, "user": USER,
            "posts": [{"id": pid, "ts": TS, "text": f"post {pid}", "files": 1} for pid in ids]}


def test_reddit_post_saved_and_known_afterwards(env, client, fake):
    fake.put("https://www.reddit.com/gallery/1abc2d", account("reddit", "1abc2d"))
    job = save_now(client, "https://www.reddit.com/r/pics/comments/1abc2d/a_title/")
    assert job["state"] == "done", job
    assert job["result"]["post"] == "reddit:1abc2d"
    folder = os.path.join(env["roots"][0], "reddit", "someone")
    assert job["result"]["folder"] == folder
    assert sorted(os.listdir(folder)) == ["reddit_1abc2d_1.jpg", "reddit_1abc2d_1.jpg.json"]
    r = save_link(client, "https://redd.it/1abc2d")
    assert r == {"ok": True, "have": True, "post": {"id": "reddit:1abc2d", "path": "/p/reddit/1abc2d"}}
    assert len(fake.runs()) == 1


def test_youtube_short_saved(env, client, fake):
    vid = "VIDEO000001"
    fake.put(f"https://www.youtube.com/shorts/{vid}", yt_account((1, 30)))
    job = save_now(client, f"https://www.youtube.com/shorts/{vid}")
    assert job["state"] == "done", job
    assert job["result"]["post"] == f"youtube:{vid}"
    assert save_link(client, f"https://m.youtube.com/shorts/{vid}")["have"] is True


def test_a_twitch_clip_is_the_post_saved_and_never_asked_for_first(env, client, fake):
    """A clip's indexed id is a number only Twitch knows: the one post the
    run saved is it, and a second Save runs again rather than guess."""
    fake.put("https://clips.twitch.tv/FunnyClip", {
        "extractor_key": "TwitchClips", "uploader_id": "somechannel", "uploader": "somechannel",
        "channel": "somechannel", "videos": [{"id": "1234567890", "ts": TS, "title": "a clip", "duration": 20}]})
    job = save_now(client, "https://www.twitch.tv/somechannel/clip/FunnyClip")
    assert job["state"] == "done", job
    assert job["result"]["post"] == "twitch:1234567890"
    assert job["result"]["folder"] == os.path.join(env["roots"][0], "twitch", "somechannel")
    r = save_link(client, "https://clips.twitch.tv/FunnyClip")
    assert r["have"] is False
    assert ended(r["job"]["id"])["state"] == "done"
    assert post(client, "/api/saved", {"ids": ["twitch:1234567890"]})["saved"] == ["twitch:1234567890"]


def test_another_post_in_the_folder_is_not_taken_for_it(env, client, fake):
    """Where the link names the id, only that post counts."""
    fake.put("https://www.pixiv.net/artworks/123456789", account("pixiv", "555"))
    job = save_now(client, "https://www.pixiv.net/artworks/123456789")
    assert job["state"] == "failed" and job["result"]["post"] is None
