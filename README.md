# FeedVlt

A local catalog of the social posts you have downloaded. Point it at the folders
your downloader writes to, and it indexes every post (text, author, date, media)
into a searchable dashboard at `localhost:3380`. A userscript marks posts you
already have while you browse.

FeedVlt does not download anything itself. It reads what
[instaloader](https://instaloader.github.io/) and
[gallery-dl](https://github.com/mikf/gallery-dl) and [yt-dlp](https://github.com/yt-dlp/yt-dlp) write. A post whose files disappear stays in the index, marked missing.

The **Review** page is for sorting: one post at a time, keep or trash it from
the keyboard. **Re-review** (on a creator's Feed, in a person's ⋯ menu, and when a review is
done) goes through the same posts again, the kept ones too: they stay kept
unless you trash them. Deleting moves files to `.feedvlt-trash/` inside the media
folder; only **Empty trash** in Settings → Library, and purging an entry
on the **Trash** page, remove them for good.

Status: in daily use by its author. Instagram via instaloader, X/Twitter and
TikTok via gallery-dl, and TikTok and YouTube Shorts via yt-dlp work end to
end; see [PLANNING.md](PLANNING.md) for what is still open.

## Start

This runs FeedVlt from the source checkout; to have it as an app of its
own, see [Install](#install). You need Python 3 (with its `venv` module), bun or npm, and Rust's
`cargo` ([rustup.rs](https://rustup.rs)) for the native part. The downloaders
(instaloader, gallery-dl, yt-dlp) and ffmpeg are optional and installed
separately: Settings shows the install command for each.

```bash
./run.sh            # build the UI if needed, start on :3380, open the browser
./run.sh --build    # rebuild the UI, then start
./run.sh --dev      # Vite hot reload + backend, real data through the dev proxy
./run.sh --test     # backend tests
./run.sh --help
```

Run from a script or an agent (no terminal, `TERM` unset), `./run.sh`
reopens itself in a terminal window; `FEEDVLT_NO_TERMINAL=1` stops that.

On its first run `./run.sh` creates `backend/venv`, installs the Python
dependencies (`backend/requirements-dev.txt`) into it, installs the UI's
(`npm ci` in `frontend/`, or `bun install` without npm) and builds the UI. It
reinstalls the Python ones when a requirements file changes, the UI's when
`frontend/package.json` or its lockfile does (`./bundle.sh` too), and rebuilds
the UI when `frontend/src` is newer than the build. Every start (and
`--test`) runs `cargo build --release` in `native/`, which rebuilds only what
changed. If the port is taken, it asks before stopping what holds it.

The native part (`native/`, Rust) is two files: `feedvlt-front`, the
server on the public port, which streams the media files itself, answers
the pages' busiest reads (the Feed's posts, a post, stats, the creators
list, people, tags, collections, new posts) straight from the database, and hands every other request
to the Flask app on a loopback port of its own; and the
dHash library the duplicates finder calls. The backend starts the front and
stays its parent: one command, one process to stop. There is no Python
stand-in: without them FeedVlt does not start, and says how to build them.

Then open **Settings** (Library tab), add the folder your downloader writes into, and the scan
starts on its own. **Settings → Appearance** changes the accent colour: one of
eight presets, or a theme of your own, saved in that browser.

### A test instance

`./testapp.sh` runs a throwaway FeedVlt on port 3389 (`FEEDVLT_TEST_PORT`)
beside the real one. It needs `./run.sh` to have run once (the virtualenv
and a built UI).

```bash
./testapp.sh --demo   # invented demo posts, no real data involved
./testapp.sh          # a copy of your database (media read-only with bwrap)
./testapp.sh --reset  # throw the copy away and take a fresh one
./testapp.sh --status # show what exists and where, then exit
```

- `--demo` builds a demo vault once with `scripts/make_demo.py`, in
  `~/.cache/feedvlt-demo` (`$XDG_CACHE_HOME`, or `FEEDVLT_DEMO_DIR`),
  with fake downloaders in it, and reuses it afterwards. `make_demo.py` only
  builds in a new or empty folder or one it made (it leaves a
  `.feedvlt-demo` marker there), and chmods only the folders it creates.
  A vault built before the marker existed is still used as it is; to
  rebuild it, delete it, or `touch <folder>/.feedvlt-demo` once you have
  checked it is the demo.
- Without `--demo` it copies `feedvlt.db` (SQLite's backup, safe while the
  live app runs) into `<data_directory>-test` (or `FEEDVLT_TEST_DATA`, an
  absolute path, for the active profile's), each other
  [profile](#profiles)'s into its own `<data_directory>-test`, uses
  `config.test.json` in `~/.config/feedvlt/` (`$XDG_CONFIG_HOME`;
  `FEEDVLT_CONFIG` is not read here), and pauses all schedules. With
  [bubblewrap](https://github.com/containers/bubblewrap) (`bwrap`) installed
  it runs in a sandbox where your media folders (every profile's), the live
  data directories and the live config are read-only; without it, it warns
  and runs unprotected.
- A test data folder may not be, hold or sit inside a live data folder
  or a media folder (of any profile), nor be or hold `HOME` or `/`. testapp.sh leaves a
  `.feedvlt-test` marker in the folder it makes, and only uses, resets or
  deletes a folder with that marker. A copy made before the marker existed
  is refused with the command to remove it by hand; the next run makes a
  fresh one.
- It is not a full sandbox: it shares your `HOME`, so your scripts folder
  and the downloaders' own logins (instaloader's session, browser cookies)
  are the real ones. A Sync or a script run from it runs the real tool with
  them. Use `--demo` to try anything that downloads.

## Install

FeedVlt can also be one file: its own Python, the backend, the dashboard
and the userscript in a single executable (Linux x86_64, about 20 MB), which
needs neither this checkout nor a virtualenv to run. The downloaders and
ffmpeg are not in it: they stay separate programs, found on your `PATH` or
set in **Settings**, exactly as from source.

**From a release** (no build):

```bash
curl -L -o feedvlt \
  https://github.com/Cotions/FeedVlt/releases/latest/download/feedvlt-linux-x86_64
chmod +x feedvlt
mkdir -p ~/.local/bin && mv feedvlt ~/.local/bin/feedvlt
feedvlt            # starts on :3380 and opens the browser
```

Each release also has `SHA256SUMS.txt` to check the download against, and a
`.tar.gz` with the same binary, this README, the icon and a desktop entry
template.

**Built here** (needs what `./run.sh` needs):

```bash
./bundle.sh             # build ./dist/feedvlt
./bundle.sh --install   # build, then install it
./bundle.sh --uninstall # remove the installed copy
./bundle.sh --help
```

`--install` copies the binary to `~/.local/bin/feedvlt` and adds
**FeedVlt** to your app menu (`FeedVlt.desktop` in
`~/.local/share/applications`, its icon in `~/.local/share/icons`;
`$XDG_DATA_HOME` if set). Run it again after a `git pull` to update the
installed copy. `--uninstall` removes those three files and nothing else:
your config, database, scripts and media stay. The build needs `cargo` (it
stops with a message without it), installs PyInstaller
(`packaging/requirements-build.txt`, pinned) into `backend/venv` and writes
`build/` and `dist/`, both ignored by git.

The installed app takes the same `FEEDVLT_PORT`, `FEEDVLT_CONFIG` and
`FEEDVLT_NO_BROWSER` (or `--no-browser`) as `./run.sh`; `feedvlt
--version` prints the release it was built from (`0.0.0-dev` for a build of
your own). Started from the app menu it has no window of its own: it opens
the dashboard in your browser, and **Quit** in the dashboard stops it.

### The installed app and this checkout

They are the same program in two places, and both read
`~/.config/feedvlt/config.json`: the installed app opens the same library,
database and scripts folder as `./run.sh`. So:

- **Run one or the other, never both.** On the same port the second one
  stops with "Port 3380 already in use"; on another port
  (`FEEDVLT_PORT`) it would start, and two FeedVlts would then write
  one database and one set of `userdata/*.json`. Do not do that.
- The installed app is a copy made when you ran `./bundle.sh --install` (or
  downloaded a release): editing the source changes nothing in it until you
  install again. That is the point: a stable app for daily use while you
  work on the code.
- To try a change without touching the library, use
  [`./testapp.sh`](#a-test-instance): its own port and config, your media
  read-only, or `--demo` for invented data. It can run beside the installed
  app.
- A newer FeedVlt may migrate the database; an older one then refuses to
  open it rather than damage it. If the checkout is ahead of the installed
  app and you ran it on the real library, install again.

### Releasing

```bash
./release.sh v0.1.0     # tag this commit and push it
```

The tag starts `.github/workflows/release.yml`: it writes the tag into
`backend/config.py` (`__version__`), builds the binary with `./bundle.sh` on
Ubuntu 22.04 (an old glibc, so the binary runs on older distros too), starts
it on a demo vault (`scripts/smoke_test.sh`), and only then publishes a
GitHub release with `feedvlt-linux-x86_64`, the `.tar.gz` and
`SHA256SUMS.txt`. The build job has a read-only token; a second job, which
runs none of the repo's code, publishes what it made. Only Linux x86_64 is
built.

## Profiles

A profile is a library of its own: its media roots, and a data directory
with its database, thumbnails, tags, people, collections, links, sources and
job history. Use them to keep, say, a work archive and a personal one apart.
**Settings → Libraries** creates one (a name, a data directory, its media
roots), renames and removes them. With two or more, a menu in the header
shows the active one and switches; with one, nothing changes from before.

- One profile is active at a time, and switching reloads the dashboard in
  the other library. A switch is refused while a job is queued or running
  or a scan is under way (finish or cancel them first), so nothing started
  in one library ever writes into another.
- Two profiles never share a data directory, and a folder is a media root
  of one profile only (nor inside or around another profile's).
- Removing a profile only forgets it. Its media and its data directory stay
  on disk untouched; create a profile on the same data directory to have it
  back.
- Shared by all profiles: the downloaders, their paths and settings
  (logins, pauses, link routing), the scripts folder, and the switch that
  pauses all schedules.
- **Scheduled syncs run for the active profile only.** The other profiles'
  sources wait until theirs is active; one that is overdue then syncs once.
  The browser userscript also saves into whichever profile is active.
- A config from before profiles is read as a single profile named
  "Default", with the same data and folders. Nothing is moved.

See [docs/API.md → Profiles](docs/API.md#profiles).

## Downloading with instaloader

Any instaloader layout works. These flags make life easier:

```bash
instaloader --load-cookies firefox -- -SHORTCODE   # one post
instaloader --load-cookies firefox :saved          # your Saved collection
instaloader --load-cookies firefox some_profile    # a whole profile
```

- instaloader writes each post's metadata compressed (`.json.xz`). Plain `.json`
  (`--no-compress-json`) is read too, and a folder may hold both. Most of such a
  file is nothing FeedVlt reads: Settings → Sync → Metadata files can slim
  the files you have, and the new ones as they arrive (instaloader's "slim"
  mode; what is removed is gone for good)
- `--load-cookies <browser>` reuses your browser session instead of a password login.
  It needs instaloader's optional `browser_cookie3` module, which a plain
  install leaves out: `pipx install 'instaloader[browser_cookie3]'`, or
  `pipx inject instaloader browser_cookie3` for one already installed
- with metadata JSON, any `--filename-pattern` works as long as a post's media
  and its JSON share the base name (the default does)
- without metadata (`save_metadata=False`), FeedVlt rebuilds posts from file
  names shaped like `{target}-{date:%Y-%m-%d}-{shortcode}` (or the older
  `{target} - {shortcode} - N`). Media, author, date and highlight title come
  through; captions and likes do not, since they were never saved. The
  account is the profile's folder, `<media root>/instagram/<name>/` or
  `<media root>/<name>/` (older libraries), and a folder inside it is a
  highlight. `<media root>/instagram/` itself is only read as a profile's
  folder (the profile named `instagram`, in an older library) when files
  right in it are named after it

Files FeedVlt cannot attach to a post show up on the **Unmatched** page.

## Downloading with gallery-dl

gallery-dl writes a metadata JSON per downloaded file when asked to; FeedVlt
groups those into posts. X/Twitter and TikTok are fully mapped; other sites
gallery-dl supports become posts from the common keys (id, date, author, text)
when their metadata has an id and a date.

```bash
gallery-dl --write-metadata \
  -d ~/Media/gallery-dl \
  --download-archive ~/.local/share/feedvlt/gallery-dl/archive.sqlite3 \
  https://x.com/some_account/media https://www.tiktok.com/@some_account
```

- `--write-metadata` is required: it writes `<file>.<ext>.json` next to each
  file. The `metadata` postprocessor works too, with `"extension-format":
  "json"` (`<file>.json`), as long as the JSON stays in the same folder as
  its file
- `-d` is the folder you add in Settings. gallery-dl's default layout below it
  is already one folder per author (`twitter/<handle>/`, `tiktok/<handle>/`);
  if you set your own `directory`, keep the author in it
- `--download-archive` remembers what was downloaded, so a later run skips it.
  Keep it in FeedVlt's data directory (`data_directory` in the config,
  `~/.local/share/feedvlt` by default), at the path FeedVlt's syncs use:
  a post trashed in FeedVlt is added to it, so the next run does not
  download it again
- `-o previews=true` (X) and `-o covers=true` (TikTok) also save a video's
  thumbnail, used as its poster
- retweets (`-o retweets=true`) show under the original author with "Retweeted
  by @<the account you downloaded>"; quoted tweets (`-o quoted=true`) with "Quoted by @…"
- text-only tweets have no file, so `--write-metadata` writes nothing for
  them. To keep them, add to your gallery-dl config:

  ```json
  "twitter": {
      "text-tweets": true,
      "postprocessors": [{"name": "metadata", "event": "post", "filename": "{tweet_id}.json"}]
  }
  ```

X timelines need a logged-in session (`--cookies-from-browser firefox`);
single public tweets and TikTok usually do not.

FeedVlt's own syncs read your gallery-dl and yt-dlp config files too. If
something there changes where or how files are saved, turn on "Ignore my
<tool> config" in that tool's line in Settings → Tools. A sync whose new
files FeedVlt cannot read (metadata turned off, another layout) says so
in its message, and points at that option.

## Downloading with yt-dlp

yt-dlp writes an info JSON per video when asked to; FeedVlt reads it and
the files that share its name: the video, the thumbnail (its poster),
subtitles and the description file. It suits TikTok and short videos;
long YouTube videos are left to VidVlt (see below).

```bash
yt-dlp --write-info-json --write-thumbnail \
  --download-archive ~/.local/share/feedvlt/yt-dlp/archive.txt \
  -o "~/Media/yt-dlp/%(uploader_id)s-%(upload_date)s-%(id)s.%(ext)s" \
  https://www.tiktok.com/@some_account
```

- `--write-info-json` is required: `<name>.info.json` beside `<name>.mp4`.
  Keep the two in the same folder with the same base name
- `--write-thumbnail` saves the poster (TikTok's keeps the `.image` its URL
  has; FeedVlt serves it as the image it is)
- `--download-archive` remembers what was downloaded; keep it in FeedVlt's
  data directory, as for gallery-dl, so a trashed post stays trashed
- a playlist or channel run also writes the playlist's own info JSON: it is
  recognized and ignored, not listed as unmatched
- YouTube videos longer than `youtube_max_seconds` in the config (default
  180) are not indexed: they show on the **Unmatched** page as "left to
  VidVlt". Shorts and short clips are indexed like TikTok videos

## Browser userscript

Install [Tampermonkey](https://www.tampermonkey.net/) or
[Violentmonkey](https://violentmonkey.github.io/), then click **Install the
browser userscript** in Settings › About, or open
<http://localhost:3380/userscript/feedvlt.user.js>. The script is served
with the port of the instance it comes from (in its `API_BASE` and its update
URLs): installed from the demo on 3389, or with `FEEDVLT_PORT` set, it
talks to that instance. It runs on Instagram,
X (x.com, twitter.com), TikTok (www.tiktok.com), Reddit, Bluesky, Pixiv,
Tumblr, Pinterest, DeviantArt, Imgur, Twitch, Bilibili, YouTube (Shorts),
Behance, Patreon, Unsplash, Niconico and one more video site, and on the
link-in-bio sites below. Saved posts get a
green "saved" badge in grids (not on Imgur or Twitch, where a link does not
carry the id FeedVlt indexes the post under).

Everything else is in one small round **FV** bubble, on every page the script
runs on (bottom right; on X left of X's own corner buttons). It stays faded
until the pointer is on it. Drag it anywhere: it remembers its spot per site,
and a double-click (or **Reset bubble position** in its menu) puts it back.
A click opens its menu, toward the side of the screen with room; another
click, Escape or a click elsewhere closes it. What you start there shows its
progress in the menu, and a dot on the closed bubble says how the page
stands: green when its post (or profile) is in FeedVlt, blue and turning
while a save or sync runs, red when one failed or FeedVlt is not running
(its tooltip says which; the menu says why). The menu holds:

- On a post (its page, or the dialog a grid opens on Instagram): **Save
  post** downloads that one post, showing Sending…, Queued, Saving… and, when
  it fails, why (with a link to Settings → Downloaders for a missing tool);
  once FeedVlt has it, **View in FeedVlt**. Several saves in a row queue
  up (at most 20 at once, `save_queue_max` in the config).
- On a profile: **Add profile** adds the profile's source (it asks first,
  naming the tool and folder) and downloads nothing; **Sync now** syncs that
  source, with its progress ("Sync queued", "Syncing…", "Synced: …"); **View
  in FeedVlt** opens the person, the account's posts, or the new source in
  Creators. Each says why when it cannot be used ("Already in FeedVlt", "Add
  the profile first", "Not in FeedVlt yet").
- On a person's link-in-bio page: **Save links** (below).
- Everywhere: **Add this page to Links**, **Open FeedVlt** and **Reset
  bubble position**.

Grid tiles (a profile's grid, timelines, search results, the "more posts"
under a post) can be saved without opening the post: a tile FeedVlt does
not have shows a small round **↓** in its bottom-right corner (top-right on
X, where X has its own button bottom right) while the pointer is on it (or it
has the keyboard focus). It turns while the save runs and gets a red ring
when it fails (why, in its tooltip), until the tile turns "saved". Each tile
saves its own post, several at once, and a post's tile and the bubble's Save
post show the same save. Only tiles whose link names everything a save needs
get one: on TikTok, a link without the `@name`, and photo posts, do not;
on Imgur and Twitch, no tile does.

To save several posts in one go, pick them first: **Pick posts to save** in
the bubble's menu (or Shift+click a tile's **↓**) turns every tile's button
into a ring to tick. The bubble shows how many are picked (50 at most);
**Save N posts** in its menu sends them together. On Instagram they are one
job and one instaloader run, with one pause after it, instead of a job and a
pause per post; a post that fails does not stop the others. **Cancel** puts
the tiles back.

- Instagram: instaloader, into its owner's folder: the one of its source,
  else the one holding its posts, else `<first media root>/instagram/<name>`
  (the folder a source for that profile would use) or
  `<first media root>/<name>` when one is there already (or `_saved/` in your
  first media root, until the owner gets a source: its next sync moves them
  into its folder).
- X: gallery-dl; TikTok videos: yt-dlp (TikTok photo posts are not saved).
  The file names are the ones a sync gives, and the post goes into gallery-dl's
  and yt-dlp's download archives, so a later sync of the profile does not
  download it again. It goes into the folder of the owner's source, else the
  folder holding the owner's posts, else `<first media root>/twitter/<name>`
  or `tiktok/<name>`: the folder a source for that profile would use. Only
  the post's own link is accepted: a short link (t.co, vm.tiktok.com) is
  refused, open it and save from the post's page. The tool's settings apply
  (browser cookies, ignoring your config).
- Reddit, Bluesky, Pixiv, Tumblr, Pinterest, DeviantArt, Imgur, Behance,
  Patreon and Unsplash: gallery-dl; Twitch clips, Bilibili and Niconico
  videos and YouTube Shorts: yt-dlp. The same as X and
  TikTok: one post from its own link (a short link such as pin.it, b23.tv or
  youtu.be is refused), into its owner's folder (`<first media
  root>/reddit/<name>`, …). Only clips are saved from Twitch, and only Shorts
  from YouTube. Add profile on those sites adds the profile with the tool
  the link routing names (Settings → Link routing); a host not in it says so.

A profile's source that runs a script, or one whose sync logs in (browser
cookies, an instaloader session), is only synced from the dashboard: Sync now
says so and links there. One set to Don't sync in FeedVlt offers neither Add
profile nor Sync now. A source Add profile adds downloads without a login,
whatever your presets or tool settings say.

On a person's link-in-bio page (linktr.ee, beacons.ai, lnk.bio, solo.to,
campsite.bio, linkin.bio, allmylinks.com, link.me), the bubble's **Save
links** saves the page and the links it shows into a person's **Links**, or
into Unsorted: pick the person (recent ones first, or search), confirm, and
it says what came of it ("4 saved, 2 already there"). It reads the links as
your browser shows them, so pages drawn by JavaScript work, and nothing is
fetched. As the link-in-bio import in a person's page, it only adds: a link
saved already keeps its title and person, and nothing is removed. It is
under the same switch (**Settings → Tools → Link-in-bio import**).
Links are bookmarks: nothing is downloaded from them.

**Add this page to Links** (in the bubble, and as **Add this page to
FeedVlt Links** in the userscript manager's menu) sends the page's address
and title to Unsorted. The script runs only on the sites above, so neither is
on other sites.

## Jobs and tools

The **Jobs** page shows what FeedVlt is running for you: the queue, a live
log, and the last 100 jobs. Quitting FeedVlt stops running jobs; a job
left running by a crash is stopped on the next start.

**Settings → Tools → Downloaders** shows, for instaloader, gallery-dl, yt-dlp and
ffmpeg, whether each is installed, where, which version, and how (pipx, a
virtualenv, or the system), with the command to install a missing one
(for instaloader, `pipx install 'instaloader[browser_cookie3]'`: the extra
is what reads a browser's cookies). When Instagram syncs use a browser's
cookies and instaloader's virtualenv has no `browser_cookie3`, the card says
so with the command that adds it; a sync that fails for it says the same.
**Test** runs a tool once on a public item with its sync's login and says
whether it works (or needs a login, or is rate limited). **Update** upgrades
a tool installed with pipx or in a virtualenv (`pipx upgrade`, or pip in
that virtualenv) as a job, never during a sync of that tool; for a system
install it shows the command to run instead. Tick **Check PyPI for new
versions** to see when an update is out (off by default). A sync that fails
because its tool is missing, needs a login, or is out of date links there.

## Syncing profiles

A person (or an account) can have **sources**: a profile link and the folder
its posts go to. Paste the link (Instagram, X, TikTok, YouTube, Reddit,
Bluesky, pixiv, Tumblr, Pinterest, DeviantArt, ArtStation, Imgur, Flickr,
VSCO, Weibo, Mastodon, Misskey, Telegraph, Snapchat, Newgrounds, Behance,
Unsplash, Patreon, VK, 500px, Cara, Pexels, SmugMug, Plurk, Boosty,
Facebook, Twitch, Kick, Bilibili, Douyin, Vimeo, Dailymotion, Rumble,
Niconico, Odysee, SoundCloud, Mixcloud, Bandcamp and more) and FeedVlt picks the tool from **Settings →
Tools → Link routing**: instaloader for Instagram, gallery-dl for X,
Reddit, Bluesky, pixiv and the image sites, yt-dlp for YouTube, TikTok and
the video sites. From Twitch and Kick a channel's clips are kept; from the
sites of long videos (YouTube, Twitch, Kick, Bilibili, Vimeo, Dailymotion,
Rumble, Niconico, Odysee) only videos up to the short-video limit (3 minutes by default). Threads
is not supported: neither tool reads it. **Sync** runs that tool as a job and
indexes the folder, so new posts show up in the Feed without a terminal.
gallery-dl and yt-dlp keep their download archives in FeedVlt's data
directory: a sync stops at what they already have, a first sync skips what
is already indexed, and a post you trash is never downloaded again (until
you restore it).

For Instagram, only new posts are fetched: FeedVlt keeps instaloader's `--latest-stamps` file in
its data directory, and a first sync starts after the newest post already
indexed (**Sync full history…** in the source's ⋯ menu fetches everything). **Creators** offers your
existing instaloader folders as sources to confirm, and **Sync all** runs
every source one after another with a pause between them.

What a source downloads is a **preset**: one select on its row. **Settings →
Sync → Presets** holds them, per site and tool (X with gallery-dl, Instagram
with instaloader, YouTube with yt-dlp, …): **Default**, which every new
source follows, and the ones you make with **New preset** ("Images only",
"Weekly", …). A preset says, as far as its tool and platform allow: which
parts of the profile (Instagram posts, reels, stories, highlights, tagged
posts; an X profile's timeline, Media, Posts or Replies tab; and so on),
images only or videos only, nothing older than a date, for gallery-dl and
yt-dlp a first sync that fetches only the last N posts, the login, the
metadata files, a script and the schedule. Stories, highlights and tagged
posts need an Instagram login (**Settings → Tools**). Each preset shows a
summary such as "posts, reels · since 2024-01-01" and how many profiles
follow it.

Editing a preset changes the next sync of every source that follows it.
Deleting one sends its sources back to Default (it asks first, with how
many). Adding a source is the link, then the same select. For the one
profile that fits no preset, **Custom…** in the select opens a form of its
own options; **Profile only** keeps the profile without downloading it. A
source's **⋯ → Sync full history…** walks the whole profile once.

**Settings → Sync → Metadata files** picks, per tool, what is written beside
the media: **full** (the tool's own metadata files, as before), **slim**
(instaloader only: its files slimmed to what FeedVlt reads) or **none** (no
files beside the media: posts are read from their names, which then carry the
post's id and date; yt-dlp embeds the title, description, chapters and
thumbnail in the video, read back with ffprobe). A preset can pick
its own. yt-dlp needs ffmpeg for none: without it, its syncs write the files
(full) and say so in their log. With none, captions, hashtags and counts are
not kept (see
[docs/API.md](docs/API.md#metadata-modes) for the full list). It applies to
new downloads only.

A source can also sync on its own: its **Schedule** option is off (default),
hourly, daily or weekly (daily as soon as you turn its stories on, since they
last 24 hours). The next sync counts from the end of the last one, so a
FeedVlt that was off catches up once at startup; a source that failed waits
twice as long each time, up to a day; sources of one site start a few minutes
apart; and a source whose tool is missing or whose media root is offline is
skipped, with a note. The source shows "daily · next sync in 3 h".
**Settings → Sync → Pause all schedules** stops them all.

When a sync adds posts, a notice says so ("12 new posts from @name") and
links to them. Posts indexed since you last pressed **Mark all seen** are
**new**: the sidebar counts them next to Feed, Creators shows how many each
person and account has, the Feed's "New since last visit" chip (or `is:new`
in the search box) shows only those, and Review can go through just them.
What was already in the archive is never new, whenever it was posted.
**Mark seen** on a Creators card or a person's page does the same for that
person (or that account, when it is linked to nobody) only.

A person's page lists their **Accounts** in one list: an account and the
source that syncs it are one row, with the preset it follows, where its sync
stands (a failure in a few words: hover it, or open the row's details, for
the whole message), **Copy** for the profile's address, **Sync** and a ⋯
menu (the profile on its site, its feed, **Details**, its options, **Sync
full history…**, **Don't sync**, **Move to person…**, **Unlink**, **Remove
source**). An account with several sources shows each on a line of its own
under it; **Details** unfolds the account's id, its other names and former
handles, and each source's tool, folder and last output. **Add account**,
under the list, takes an account link or an Instagram name; **More ways to
add** holds the rest: an account FeedVlt has already indexed, the "Also
them?" suggestions and the link-in-bio import. **Feed** is the page's one
button: Review, Re-review, Overview and Trash for that person are in
the ⋯ menu at the top, with Rename, Mute, Don't sync and Delete person.

A person's page has an **About** box: a gender (Female, Male, Transgender,
or any other you type), a country, and labels of your own ("cosplay",
"travel"), kept apart from the posts' tags. Creators shows each person's
flag and labels on their card, filters people by gender, country and
label, and its search box matches them too.

The **search box in the header** (`/` or Ctrl-K) searches the page you are
on. On Creators it lists what matches in three parts: creators (by name or
label), accounts (any handle, linked to someone or not, each a click from
its posts and its person) and saved links (address, title or notes). On a
person's page it narrows their profiles and links, and counts
their posts that match, one click from the Feed. On Links it searches the
links. Esc or the × goes back to the page as it was, and the search stays
in the address, so a reload or Back keeps it. Anywhere else it searches
the Feed's posts.

A person can have a **profile picture**, a portrait (2:3, as Stash shows
performers): click the portrait placeholder at the top of their page, then
upload one (or drop or paste it), pick a picture from their posts, or take
the profile picture instaloader saved beside them (one click, or Adjust to
frame it), and drag and zoom to frame it. It shows tall on their page and on
their Creators card (**Portraits**; **Compact** keeps the rows), and round
in the person pickers. Nothing is fetched for it; it is saved again as a small
WebP in the data directory (`avatars/`), never in the media folders, and
kept with the person's other data through an index rebuild.

Each sync that brought posts or failed also leaves an entry under the
sidebar's **Notifications** bell ("12 new from X", "X: account not found");
an entry opens exactly the posts that sync brought, or the source. A
scheduled sync that keeps failing the same way is one entry, not one per
retry. **Mute** (the bell on a Creators card or a person's page) keeps a
person or an account out of the list, the toasts and the global new count;
their own page still shows their new posts. **Settings → Sync → Desktop
notifications** (off by default) pops entries up on the desktop: in the
browser while a tab is open (it asks permission when you turn it on), else
with `notify-send` when it is installed.

By default syncs run without a login (public profiles only). **Settings → Tools →
instaloader** can make instaloader use your browser's Instagram cookies
(`--load-cookies`) or a session it saved after `instaloader --login` in a
terminal. FeedVlt only passes the browser or user name on (and the path of
the browser profile you picked, below); it never reads or stores cookies,
passwords or session files (the one exception is removing the cookies
yt-dlp copies into info JSONs, below).

gallery-dl and yt-dlp can use a browser's cookies the same way
(`--cookies-from-browser`, **Settings → Tools**, the gallery-dl and yt-dlp
lines).
yt-dlp copies the cookies it used into each video's `.info.json`; FeedVlt
rewrites the files of each sync without them, and **Settings → Tools →
yt-dlp** can do the same for info JSONs written before.

With several browser profiles (one per account, say), **Browser profile**
next to the browser picks whose cookies a sync uses; a preset can pick
its own. "Default" leaves the choice to the tool, as
before. For Firefox the list is the profile names of its `profiles.ini`
(what `about:profiles` shows); FeedVlt looks the folder up there and
gives it to the tool (`--cookies-from-browser firefox:<folder>`,
`instaloader --load-cookies firefox --cookiefile <folder>/cookies.sqlite`),
without opening the cookies itself. A profile renamed or removed since
stops the sync with a message instead of using another profile's cookies.

## Links

The **Links** page keeps web addresses that are not a profile FeedVlt
downloads: a creator's Linktree, Patreon, personal site or Discord invite,
an interview, an article. A link can belong to a person (it shows on their
page too, socials first, in the order you give them) or to no one. Whether a
link is a social profile or something else is read from its address.
FeedVlt never fetches a saved link itself; it only stores the text and
opens it in a new tab when you click it (or in another browser, see below). The link-in-bio import
on a person's page saves to their Links too: the page's own address and
every link it shows (a shop, a Patreon, a site, the profiles), so they stay
when the page changes or goes. Import again later and only what is new is
added; nothing you saved or edited is replaced or removed. See [docs/API.md](docs/API.md#links).

**+ Add link** at the top of the page (or Alt+L, or a link dropped on any
page) saves an address, to a person or to no one. The links are compact
cards, several to a line (three on a 1440-wide window, more on a wider
one, one on a phone), here and on a creator's page. Each card shows the
link's title, a **Copy** button for its address and one **⋯** menu with
everything else: Open, Open in (another browser), Edit, Assign… or Also
link to…, Move to Downloads, and Delete. Under the title, when there is
something to show: the address in short (no `https://`, no `www.`; hover
it for the whole one, which is also what Copy copies), the notes, and the
link's kind, download state and people. **Select** brings the checkboxes and a bar to copy
the addresses of many links, assign them, move them or delete them at once.
Kind, Site and Person fold behind **Filters**; **Sort** orders any tab
newest first (the default), oldest first, or by site, A to Z, under a
heading per site with its count.

Three tabs sit over the list: **All links**, **Unsorted** (the links of no
one yet, each with an Assign… to give it to a person) and **Downloads**.
The count beside the page title is every link; each tab's badge counts its
own. When a link's address names someone you know (one of their handles,
an old handle, an alias or their name, as in `linktr.ee/juniper.makes`),
its button is that person: one click gives it to them. Assign… opens the
picker over the page, that person first ("Matches @juniper.makes"). In All
links, a link of no one says **Unsorted** and has the same button.

A **download** is a link to something you want another app to download: a
set, a video, a file. It is a category of its own, apart from a creator's
socials and other links, and FeedVlt never downloads from it: it only
keeps your note of what is **to download** and what is **downloaded**.
Tick **Download later** when you add a link (it is ticked already in the
Downloads tab, and Import many… has the same box), or choose **Move to
Downloads** in a link's ⋯ menu. The Downloads tab lists them all, whoever's
they are, **To download** by default (its count is on the tab); Filters
holds **Status** (To download, Downloaded or All) and **Has a person** (Anyone,
With person or No person). The check on a row marks it downloaded: it leaves To download,
with an Undo, and shows dimmed under Downloaded, where the same check takes
it back. A download of no one still shows in Unsorted until you assign it,
which keeps it a download; All links never lists one. On a creator's page
their downloads have a **Downloads** section of their own under Links,
with the same two states and a **Copy URLs** for what is left to download,
to paste into the other app.

A link can open in another browser than the one showing FeedVlt, in one of
its profiles, or in a private window: set it in **Settings → Tools →
Link settings → Open links in** (Firefox, Google Chrome, Chromium,
Brave or Microsoft Edge, installed on this machine or as a Flatpak; the
profiles are the browser's own: Firefox's names, the others' `Default`,
`Profile 1`). A click on a link's title then starts that browser on it;
Ctrl-click or a middle click still opens a tab here. Under **Open in**, each
link's ⋯ menu lists every browser, profile and private window for that link
only, and **Open** for a tab here. FeedVlt starts the
browser as you would from a terminal, on that one address and nothing else;
if it cannot (the browser removed, a profile renamed), a message says why,
with **Open here**. See [docs/API.md](docs/API.md#opening-a-link-elsewhere).

To save the page you are reading in another tab, drag **Save to FeedVlt**
(the Links page's **More → Bookmarklet…**) to your bookmarks bar. Clicked on any
page, this bookmarklet opens FeedVlt's `/links/add` in a small window
with that page's address and title filled in; choose a person (or no one)
with the arrows or a click (tick **Download** for something to download),
press Enter, and the window closes. Nothing is
saved until you choose (Enter alone does nothing at first), and the other
site is never sent anything: the bookmarklet only opens the window, and the
save is FeedVlt's own page talking to FeedVlt. The address and title
travel in the URL's fragment (`/links/add#url=…&title=…`), so they never
reach FeedVlt's request log. Each click opens its own window. If the
browser blocks it, the page opens in the same tab instead (Back returns).

To bring in many links at once, choose **More → Import many…** on the Links
page. Everything goes to **Unsorted**, to give to people from there (with
**Download** ticked, to Downloads as well); an address saved already is
left as it is, and nothing is fetched.

- **Open tabs**: paste their addresses into the box, any number, one per
  line or with anything between them (`Title - https://…` lines and
  Markdown links keep their title). Or bookmark all tabs into a folder
  (right-click a tab, **Bookmark all tabs**) and import the bookmarks as
  below.
- **Favorites / bookmarks**: export them to an HTML file (Firefox:
  Bookmarks → Manage bookmarks → Import and Backup → **Export Bookmarks to
  HTML**; Chrome and Edge: Bookmarks manager → ⋮ → **Export bookmarks**),
  then **Choose file** and pick it. Each bookmark keeps its title, the date
  you bookmarked it (so newest first means newest bookmarked) and its
  folder, written in its notes (`Folder: Bookmarks bar / Art`). A Firefox
  JSON backup or a plain `.txt` list works too. Entries that are not web
  addresses (`javascript:`, `place:`, `about:`, `file:`) are skipped.

## Scripts

When the built-in commands are not what you want, write your own as files in
`~/.config/feedvlt/scripts/` (beside `config.json`). FeedVlt never writes
there: you create and edit them in a text editor, and the **Scripts** page
lists them, shows them read-only and runs them as jobs (live log, cancel,
history). The folder is read again each time, so an edit counts at once.

- **A command**, `my-insta.json`: `{"needs": "target", "rescan": "{root}",
  "argv": ["instaloader", "--no-videos", "--dirname-pattern", "{root}", "--", "{target}"]}`.
  The program is instaloader, gallery-dl, yt-dlp or ffmpeg (found as in
  Settings) or an absolute path. `{target}`, `{url}`, `{root}`,
  `{data_dir}` and `{archive}` are replaced inside their own element; the
  list is run as it is, without a shell.
  A placeholder where it would be read as code (yt-dlp `--exec`,
  gallery-dl `--exec`, `-o`, `--filter`, a shell's `-c` text, `env -S`
  or `-iS`, …) is refused: use the tool's own fields (`%(webpage_url)q`,
  `{_path}`) or a shell script. So is one in a gallery-dl format string
  that starts with `\f` (`-f "\fE …"`, `--print "post:\fF …"`: Python or
  a template file); a plain one (`-f "{url}"`) is fine, the value's braces escaped.
  In `--print-to-file FORMAT FILE` only FILE's name is a format string:
  its folder (up to the last `/`) keeps a value as it is, and a run whose
  value puts a `$` there (expanded) or `\f` in the name is refused.
  So is one whose link or target puts a `..` or leading `~` there, or a
  `..` in a path option (`-D`, `-o`, env's `-C`…), or a leading `~` or a
  `$` in one where the tool expands them (gallery-dl, yt-dlp).
  After `--` nothing is an option, as the tools read it: what follows is never checked or escaped.
- **A shell script**, `my-script.sh`, executable, with a `#!` line and a
  `# needs: url` (or `target`, `none`) header. It gets its inputs only as
  `FV_TARGET`, `FV_URL`, `FV_ROOT`, `FV_DATA_DIR` and `FV_ARCHIVE` in a
  minimal environment: quote them (`"$FV_URL"`). It runs from the bytes
  that were checked (its interpreter reads them from `/dev/fd/N`, so `$0`
  is `/dev/fd/N`; `FV_SCRIPT` is the file's path).

**Copy template** on a built-in (instaloader profile, saved posts, one post,
stories and highlights; gallery-dl profile media, one link; yt-dlp one
video, a channel) shows the file to create and its content, with copy
buttons. A preset's **Command** picks a script the Sync (and the
schedule) of its sources runs instead of the tool's own command; a script that is missing
or refused fails that sync with the reason, never running the built-in one.

A file is refused, with the reason shown, and never run when it is a
symlink, someone else's, writable by group or others (as is the folder,
or a folder above it that is not sticky or not root's or yours),
over 64 KiB, not named `<name>.json` / `<name>.sh` (`<name>`: 1 to 64 of
`a-z`, `0-9`, `_` and `-`), or malformed; a mode
refusal says the `chmod go-w '<path>'` to run. FeedVlt makes its own
folders `0700` whatever the umask, and tightens its config and scripts
folders on start if they were left group-writable. A script
changed between queueing and starting fails its run. Inputs are checked:
a link must be `http(s)://`, an Instagram target a profile name or
shortcode, and nothing may start with `-`. Details:
[docs/API.md → Scripts](docs/API.md#scripts).

**Anyone who can reach FeedVlt's port can run every script in that
folder.** FeedVlt binds to `127.0.0.1` for that reason: do not expose it
(`0.0.0.0`, a reverse proxy, a tunnel). Pages on other sites, the
userscript's included, cannot list, run or attach a script.

## Where things live

| What | Where |
|---|---|
| Config | `~/.config/feedvlt/config.json` (`$XDG_CONFIG_HOME/feedvlt/`; override with `FEEDVLT_CONFIG`) |
| Scripts | `scripts/` beside the config; FeedVlt only reads it |
| Data | each [profile](#profiles)'s `data_directory` in the config, by default `~/.local/share/feedvlt/` (`$XDG_DATA_HOME/feedvlt/`): the index `feedvlt.db` (rebuilt from your folders by a rescan), `userdata/*.json` (your decisions, tags, people, links, sources and the rest, restored from there after a rebuild), thumbnails, and the downloaders' archives and stamps |
| Media | wherever your downloader put it; FeedVlt only reads it, and trashing moves files to `.feedvlt-trash/` inside that media folder |
| Port | 3380 (`FEEDVLT_PORT`, 1 to 65535; `./run.sh --dev`'s Vite proxy follows it); `./testapp.sh` uses 3389 |
| Installed app | `~/.local/bin/feedvlt`, `FeedVlt.desktop` and its icon under `~/.local/share` (`./bundle.sh --install`); it reads the config above, see [Install](#install) |

`FEEDVLT_NO_BROWSER=1` (or `--no-browser`) starts without opening the
browser.

## Security

The server binds to `127.0.0.1` only. Every `/api` call needs an `X-FeedVlt`
header and a local `Host`, and no CORS is ever granted, so other websites in
your browser cannot read or change your library. Jobs are started by kind,
with parameters each kind checks; the API never takes a command, and tools run
without a shell. Your [scripts](#scripts) are the exception you write
yourself: whoever reaches the port can run them, so never expose it. The server itself contacts the network for two things only,
each only if you turn it on: PyPI's JSON page of instaloader, gallery-dl and yt-dlp, at most once a day,
to say when an update is out (**Settings → Tools → Downloaders → Check PyPI for new versions**); and a
person's link-in-bio page (linktr.ee and a few like it), one page each time you click Import on their page
(**Settings → Tools → Link-in-bio import**), read for the accounts it lists and for the links it shows,
which are saved to that person's Links as text (the page itself is never stored, and no saved link is ever fetched). The dashboard
loads nothing from other sites: its fonts are bundled with it. The rules each request is under:
[docs/API.md → Security rules](docs/API.md#security-rules). API reference:
[docs/API.md](docs/API.md).

AI agents (Claude Code and other MCP clients) can search the library and sort links through a small local MCP server: see [mcp/README.md](mcp/README.md).

## Development and tests

The commands below use npm (bun alone is enough to run the app, not for
these). Full details, including what each browser test project checks:
[docs/TESTING.md](docs/TESTING.md).

```bash
backend/venv/bin/python -m pytest -q -n auto --basetemp=/dev/shm/feedvlt-tests backend/tests   # backend, about a minute
./bundle.sh && scripts/smoke_test.sh ./dist/feedvlt   # the binary, on a demo vault
cd frontend
npx eslint .                                         # lint (npm run lint)
npm test                                             # Node unit tests
npm run build                                        # the UI, into frontend/dist
npx playwright install chromium                      # once
npm run e2e                                          # browser tests on a throwaway instance
projects=$(node e2e/shards.js 2) && npm run e2e -- $projects   # one CI shard (1 to 6)
```

- **Backend tests** run under a guard (`backend/tests/toolguard.py`): each
  test gets an empty `PATH`, its own `HOME` and XDG folders, and fails if it
  starts a program outside its tmp dir and the fakes in `backend/tests/`,
  imports a downloader's Python package, or reaches the network. Tests use
  fake instaloader, gallery-dl and yt-dlp, never the real ones.
- **Browser tests** (Playwright, `frontend/e2e/`) build a demo vault with
  fake downloaders in a fresh `$TMPDIR/feedvlt-e2e-*` folder, with its own
  `HOME`, an empty `PATH` and the same guard, start a backend on a free port,
  and delete it all afterwards. They refuse ports 3380 and 3389 and never
  touch `~/.config/feedvlt` or `~/.cache/feedvlt-demo`. Build the UI
  first. `FEEDVLT_E2E_PYTHON` picks the Python that runs the backend
  (default `backend/venv/bin/python`). Eleven projects: six of
  desktop specs (`desktop`, `desktop-links`, … grouped in
  `playwright.config.js` so CI's shards are even), `layout`,
  `layout-zoom`, `states`, `themes` and `phone`. A new project goes into a
  shard in `frontend/e2e/shards.js`, or `npm test` fails. The checks measure
  layout and contrast instead of comparing screenshots, because CI's font
  (DejaVu Sans) differs from a desktop's; TESTING.md shows how to run them
  with CI's font.
- **The binary** is checked by `scripts/smoke_test.sh <binary>`: it starts
  it on port 3392 (`SMOKE_PORT`; never 3380 or 3389) on a demo vault in a
  temp dir, with its own `HOME` and a `PATH` that holds a stand-in ffmpeg
  and nothing else, and asks it for the dashboard, a font, the userscript,
  a few `/api` routes, a picture and its thumbnail, then quits it. What the
  frozen app does differently from source is in `backend/tests/test_frozen.py`.
- **CI** (`.github/workflows/ci.yml`) runs, on a pull request, the jobs
  its change can affect (`.github/scripts/ci-changes.sh`): `backend`,
  `mcp`, `frontend` (lint, `npm test`, build), `bundle` (builds the binary
  and runs the smoke test on it) and the browser tests in six shards,
  `e2e shard 1/6` to `6/6`. The `e2e` job is the one result for them:
  green when every shard passed or none was needed. A push to `main` runs
  no test, only refreshes the caches when `native/` or a dependency list
  changed. Details in docs/TESTING.md.

**Rules for contributors and coding agents:**

- Never run the real download tools from a test, not even `--help`: use the
  fakes. Never add `tool_guard.allow` to get past the guard.
- Never test deleting (trash, purge, Empty trash) on real data: use the demo
  vault or a temp directory.
- Never loosen a security rule (the header, Host, frame and media rules, the
  test guard, the browser harness's refusals) to make something pass.
