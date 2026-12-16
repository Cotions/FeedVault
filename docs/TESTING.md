# Testing FeedVlt

How to run the checks, what each one covers, and the rules that keep them
from touching real data or real tools. The short version is in the
[README](../README.md#development-and-tests).

All commands run from the repository root unless a step says `cd frontend`.
`./run.sh` creates `backend/venv` and installs the Python dependencies on
its first run; `npm ci` (or `npm install`) in `frontend/` installs the UI's.

## Safety rules

These hold for people and for coding agents alike.

- **Never run the real download tools from a test.** Not instaloader,
  gallery-dl or yt-dlp, not their `--help`, not an import of their Python
  packages. The tests use the fakes in `backend/tests/` (below), and the
  guard fails any test that reaches anything else.
- **Never test deleting on real data.** Trash, purge and Empty trash are
  tried on the demo vault or a temp directory only, never on your own media
  folders.
- **Never loosen a security rule to make a test pass**: the `X-FeedVlt`
  header, the Host allowlist, the frame rules, the media rules (see the top
  of [API.md](API.md#security-rules)), the backend test guard or the browser
  test harness's refusals.
- **Keep the browser tests away from the real app.** They run their own
  instance on a free port; they never use ports 3380 (the live app) or 3389
  (`./testapp.sh`), your `~/.config/feedvlt` or `~/.cache/feedvlt-demo`.

## Backend tests

```bash
backend/venv/bin/python -m pytest -q backend/tests
# or
./run.sh --test
# on every core, temp dirs in RAM (what CI runs; about a minute)
backend/venv/bin/python -m pytest -q -n auto --basetemp=/dev/shm/feedvlt-tests backend/tests
```

About 1,900 tests (some 800 test functions, many of them parametrized) in
`backend/tests/`; the whole run takes about 5 minutes on a 12-core laptop, about a minute
with `-n auto` and `--basetemp` in RAM: the tests write and fsync many
small files, and a disk, not the CPU, sets the pace. pytest and
pytest-xdist (`-n`) are the only extra dependencies
(`backend/requirements-dev.txt`). Each test gets an isolated config,
database and media root from the `env` fixture, and a Flask test client
from `client` (`backend/tests/conftest.py`).

The native part must be built first (`cargo build --release` in `native/`;
`./run.sh --test` does it): the duplicates tests call its dHash library, and
`test_front.py` starts the real `feedvlt-front` in front of the Flask app
and checks every answer through it is the one Flask gives directly, byte for
byte: the media files, and the API routes the front answers itself
(`native/src/bin/feedvlt-front/api*.rs`: `/api/posts`, its summary, a
post, `/api/stats`, `/api/authors`, `/api/new`, `/api/people`, `/api/tags`,
`/api/collections`, a collection) on a generated library, through every
filter, sort and paging edge, search text in other scripts, accents and
emoji, with and without ffmpeg, and after each kind of write (nothing it
caches outlives a write to a table it read). `scripts/gen_pyunicode.py`
writes the front's table of Python's `str.isalnum`/`str.isspace`
(`pyuni.rs`); a test checks it matches the Python running the tests.
`scripts/bench_api.py` times those routes, and the ones it leaves to Flask,
on a demo vault.
`test_native_parity.py` holds the dHash lookup to the Python version it
replaced (`dhash_reference.py`) on generated data. `cargo test --release`
in `native/` runs the Rust side's own tests.

### The tool guard

`backend/tests/toolguard.py`, installed for every test by the autouse
`tool_guard` fixture in `conftest.py` (#56). For each test:

- `PATH` is an empty folder of the test's own, and `HOME`, the
  `XDG_*` folders and the temp dir are folders beside the test's tmp dir.
  `PIPX_HOME`, `VIRTUAL_ENV`, `DISPLAY`, `DBUS_SESSION_BUS_ADDRESS` and
  the like are unset.
- Starting a program (`subprocess.Popen`, `os.exec*`, `os.spawn*`,
  `posix_spawn`, `os.system`) is refused unless its real path is inside the
  test's tmp dir or `backend/tests/` (the fakes), or it is this Python
  (`/bin/sh` is let through only as the `#!` of a script a test wrote). A
  script's `#!` interpreter is checked too, and so is a script run from a
  memfd (how FeedVlt runs a user's shell script).
- `shutil.which` and `jobs.tool_path` (which includes a tool path set in
  Settings) are refused when they find something outside those folders.
- Importing `instaloader`, `gallery_dl`, `yt_dlp`, `pip` or `pipx` from
  anywhere else is refused.
- A connection or name lookup to anything but this machine is refused.
- Every Python a test starts runs under the same guard
  (`backend/tests/guard_site/sitecustomize.py` on `PYTHONPATH`), so a fake or
  a script cannot get around it.

A refusal raises `ToolGuardError` and is written to a log; the test then
fails at teardown even if the code caught the error. A refusal outside any
test (from a thread a test left running) fails the whole run.

The fakes:

- `fakes.py` writes instaloader, gallery-dl and yt-dlp **output** (posts,
  JSON, media) with the standard library. `scripts/make_demo.py` uses it too.
- `fake_instaloader.py` and `fake_downloaders.py` (gallery-dl, yt-dlp) are
  stand-in programs for the flags FeedVlt passes. They read what to
  "download", or which failure to act out (rate limit, login, private, not
  found), from a JSON file named in an environment variable, and never touch
  the network. Tests install them as `#!<this Python>` scripts in a `bin/`
  folder in their tmp dir, put first on `PATH`.

A test must never reach a real tool, a real `HOME` or the network. The
guard has a `tool_guard.allow(path, why)` escape hatch (see `conftest.py`);
do not add one to get around a refusal: give the test a fake instead.

Never call `monkeypatch.undo()` in a test: it also undoes the guard's and
`env`'s patches (`FEEDVLT_CONFIG`, `HOME`, `PATH`...), so the rest of the
test reaches the real config, DB and tools. Undo only your own with
`with monkeypatch.context() as mp:`, or a `pytest.MonkeyPatch()` of the
test's own (the `spy` fixture in `test_incremental_index.py`).
`test_guard.py` fails on any `monkeypatch.undo(`.

`backend/tests/test_api_doc.py` checks that [API.md](API.md) lists every
route of the app's URL map and nothing else (see the top of API.md for the
row format it reads).

## Frontend checks

```bash
cd frontend
npm ci              # once
npx eslint .        # or: npm run lint
npm test            # Node unit tests (node --test)
npm run build       # Vite build into frontend/dist
```

`npm test` runs the files listed in `package.json`'s `test` script (all in
`frontend/scripts/`): formatting helpers, themes, source options, the header search's scopes, account
health, a person's rating (stars, clicks and keys, the colors' bands, sort and filter), the userscript, the Vite dev server's settings (its proxy follows
`FEEDVLT_PORT`), the review queue, the browser test harness and shards
(below), the port checks of `run.sh` and `testapp.sh` and `testapp.sh`'s
test data checks, reset and copy (each block runs alone in bash, against a
tmp dir with a fake `HOME` and live config, flat and with profiles), the
profile header `lib/api.js` sends, and the `--help` of `run.sh`
and `testapp.sh` (the only way either is started). A new `*.test.js` file has
to be added to that list.

## Browser tests

```bash
cd frontend
npm run build                         # the backend serves frontend/dist
npx playwright install chromium       # once
npm run e2e                           # every project
npm run e2e -- --project=themes       # one project
projects=$(node e2e/shards.js 3) && npm run e2e -- $projects   # one CI shard
```

Playwright (`frontend/playwright.config.js`, specs in `frontend/e2e/`)
against a throwaway FeedVlt that `e2e/global-setup.js` starts once for the
run and deletes afterwards. Tests run one at a time on that one instance:
about 130 tests, 4 to 5 minutes for a full local run.

### What the harness isolates and refuses

`frontend/e2e/harness.js`:

- Everything lives in a fresh `$TMPDIR/feedvlt-e2e-*` folder: the demo
  vault that `scripts/make_demo.py --stress` builds there (invented posts and
  fake gallery-dl, yt-dlp and instaloader in its `bin/`), its config and
  database, and a `HOME`, XDG folders, `TMPDIR` and an empty `PATH` of its
  own. Schedules are paused.
- The backend and the demo generator run under the backend tests' guard (see
  [The tool guard](#the-tool-guard)); the harness first checks that the guard
  is in force, and fails the run if the guard refused anything.
- Every tool in the instance's config must be one of the vault's fakes.
- It refuses ports 3380 and 3389, a port something already listens on, and a
  config or folder inside (or containing) `~/.config/feedvlt`,
  `$XDG_CONFIG_HOME/feedvlt`, `~/.cache/feedvlt-demo`,
  `$XDG_CACHE_HOME/feedvlt-demo` or `$FEEDVLT_DEMO_DIR`. Before running
  tests, it checks that the server answering on its port reports this
  vault's data directory.
- When the run ends, the backend is stopped by its PID (SIGTERM, then SIGKILL
  after 10 s), any process of the run's left in the folder is stopped, the
  backend log is copied to `frontend/test-results/backend.log`, and the
  folder is deleted. A process counts as the run's only if its working
  folder or command line is in the folder and its environment
  (`/proc/<pid>/environ`) holds the run's `FEEDVLT_TEST_GUARD`: a shell
  `cd`'d there, or a `tail -f` of the backend log, is left alone.

#### An interrupted run

A run cut short (Ctrl+C, `kill`, SIGKILL, a CI cancel, a crash) leaves
nothing running, and its folder goes at the latest at the next run (Linux):

- The backend starts through `e2e/die-with-runner.py`, which sets
  `PR_SET_PDEATHSIG` and then execs it: the kernel sends it SIGTERM when the
  Playwright runner dies, however it dies. SIGTERM is the backend's usual
  shutdown, which stops the jobs it started in sessions of their own.
- If the runner exits before teardown (setup failed or was interrupted, or it
  exits mid-run), its exit stops the backend (SIGTERM, up to 5 s, then
  SIGKILL), stops the run's processes left, and deletes the folder.
- Each run writes `owner.pid` in its folder (the runner's PID, its start time
  and the boot id, so a reused PID does not count, and the run's guard). Each
  start then deletes this user's `feedvlt-e2e-*` folders whose runner is
  gone, after stopping by PID what still runs there with that run's guard. A
  folder whose runner is alive (another checkout's run) is left alone, and so
  is one with no `owner.pid` (from before this change): delete that by hand
  once no run uses it.

Environment variables:

| Variable | What it does |
|---|---|
| `FEEDVLT_E2E_PYTHON` | The Python to run the backend with (needs `backend/requirements.txt`). Default: `backend/venv/bin/python`, else `python3` on `PATH`. CI sets it to setup-python's |
| `FEEDVLT_E2E_PORT` | A fixed port instead of a free one. 3380, 3389 or a busy port is refused |
| `FEEDVLT_E2E_SHOTS` | A folder: `layout` writes a screenshot of each view there, to compare by eye before and after a change. Not a baseline |

`fixtures.js` fails any test that logs a console error or a page error, or
gets an `/api` response of 400 or more. A test can let one expected error
through with `pageErrors.allow(...)`. It also aborts every request the
browser makes to another origin than the instance's (another site, or
another port of this machine: `offsite` in `harness.js`) and fails the
test with the list, so no run reaches the network (#148: every page asked
Google Fonts for its fonts). Pages a test opens in its own tab count too;
`npm test` (`scripts/selfHosted.test.js`) checks the rule and that the
source and built HTML and CSS point at no other origin.

### Projects

| Project | Spec | Viewport | Checks |
|---|---|---|---|
| `desktop`, `desktop-links`, `desktop-menus`, `desktop-edits`, `desktop-people`, `desktop-more` | The desktop specs (`desktop.spec.js`, `links.spec.js`, `menus.spec.js`, `profiles.spec.js`, `personprofiles.spec.js`, `search.spec.js`, `trash.spec.js`, `rating.spec.js` and more), grouped by file in `DESKTOP` in `playwright.config.js`: six projects with the same settings, split only so the CI shards come out even | 1440×900 (the ⋯ menus at 1280×800) | Every page loads without errors, the Feed shows posts, Review keeps, trashes and undoes from the keyboard (the Last: line beside the title, the toast naming what came back, the Restored mark, no Loading…), a delete's Undo on the Feed, the post page, a single item and Storage brings the post back and says so (Open post for one, an older Undo refused once a later delete took the same post), a re-review goes through a creator's kept posts and leaves them kept, and K on a new post takes one off the sidebar's New count at once and Z puts it back; saved links added, edited, reordered and deleted, a link shared by two people (Also link…, a chip for each in the edit form, shown on both their pages, Remove from one person with Undo, the other keeping it), a link's whole notes in view when editing, Tab out of a picker; a second library made in Settings → Libraries, switched to and back from the header (a long name never reaching the search field, 1024 to 1440 wide), then removed with its files left on disk; the ⋯ menus of cards, rows and the person page opened and closed by mouse and keyboard, focus given back to ⋯, in the window and on top, turned upward near the bottom, and the Muted and Not synced markers; the header search staying on Creators as its one search box (the cards narrowed in place, the links that match under them, kept through a reload and Back, dropped by Esc), an account card's Sync in its ⋯ menu and one "needs a look" mark for a failed source, listed in Sources, and opening the Feed elsewhere, a person's page included (the Feed's placeholder there); a person's Accounts (an account and its source as one row, an account's two sources under it, an account alone, a source alone, the details folded, a failure in a few words, Copy, Unlink taking the account and its sources, the other ways to add folded behind a line that counts the suggestions), their newest posts (two rows at most, See all to the Feed) and their head's ⋯ menu holding Review … Trash and Add picture; the Trash page's History showing a post trashed from its page as in the trash, restoring it from there and opening it, and a restore on the trash's list marked on its entry at once (Restoring…, then Restored) with the rest usable and no list loaded again; a person rated from their page (the left half of a star for half, arrows and Delete, a second click clearing it), their Creators card's border color and stars after it, sorted by rating and filtered to rated at least 4 stars or not rated, and a band's color changed in Settings → Appearance → Rating colors followed by the card's border (switched off: the plain border, the stars kept), each at 1024 to 1920 wide with no overlap |
| `layout` | `layout.spec.js` | 1024×768, 1280×800, 1440×900, 1920×1080 | 23 views and 7 dialogs: nothing overlaps, no text is clipped without a title, nothing is off screen, no sideways scroll, click targets of at least 24×24; every page title sits in the same place; the person page's and Links page's parts line up (1280 to 1920) |
| `layout-zoom` | `layout.spec.js` | 1152×720 at 1.25 device pixels (1440×900 at 125% zoom) | The same layout rules (the title test is skipped) |
| `states` | `states.spec.js` | 1280×800, 1440×900 | Focus rings (and Tab never dropping focus on `<body>`) on every page in the nav, a post and a person, hover, popovers, scrolled pages, jumps landing below the header |
| `themes` | `themes.spec.js` | 1440×900 | WCAG AA text contrast in each of the 8 preset themes |
| `phone` | `phone.spec.js`, `safe-area.spec.js` | 375×812 with touch (iPhone X, in Chromium) | No sideways scroll, the nav drawer, Review's bar, folded Feed filters, tables as cards, a person's rating stars on screen and beside their text at 390 and 375 wide (a tap rates), notch and home bar insets |

### Shards

CI runs the projects in 6 shards, one job each (`frontend/e2e/shards.js`):

| Shard | Projects |
|---|---|
| 1 | `layout` |
| 2 | `desktop`, `themes` |
| 3 | `desktop-links`, `desktop-edits` |
| 4 | `states`, `desktop-menus` |
| 5 | `phone`, `desktop-people` |
| 6 | `layout-zoom`, `desktop-more` |

Each shard takes about 2.5 minutes of tests; `e2e/shards.js` has each
project's CI time. A project is whole spec files, so a slow one can be
split by file into two (as the desktop specs are, in `DESKTOP`) to even the shards out.

`node e2e/shards.js <n>` prints shard n's `--project=…` arguments, and
fails for a shard that does not exist. Keep it a step of its own, as above
and in CI: inside `npm run e2e -- $(…)` a failure leaves no arguments, and
every project runs. Locally, `npm run e2e` runs every
project in one go.

To add a project:

1. Add it to `projects` in `playwright.config.js`.
2. Add it to a shard in `SHARDS` in `e2e/shards.js` (or add a shard).
3. If the number of shards changed, update the `e2e-shard` job in
   `.github/workflows/ci.yml`: its `matrix.shard` list and the `/6` in its
   name.

`npm test` (`scripts/e2eShards.test.js`) fails until every project is in
exactly one shard and `ci.yml` matches the number of shards.

### No pixel baselines

The tests check geometry and computed styles (overlap, clipping, contrast),
never screenshots against a baseline (`toHaveScreenshot`). Titles and
monospace text use the fonts the build bundles (Bricolage Grotesque and
JetBrains Mono, the same everywhere), but body text uses the system font
(`system-ui`), and CI's Ubuntu runner falls back to DejaVu Sans, which is
wider and has a shorter line than the Noto Sans of a typical desktop, so
pixels would never match. A layout check can still pass locally and fail in
CI because text wraps differently.

To run the browser tests with CI's font, point fontconfig at a config that
only has DejaVu Sans (installed on most Linux systems as
`fonts-dejavu-core`):

```bash
cat > /tmp/fonts-ci.conf <<'EOF'
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <dir>/usr/share/fonts/truetype/dejavu</dir>
  <cachedir>/tmp/fonts-ci-cache</cachedir>
  <include ignore_missing="yes">/etc/fonts/conf.d</include>
</fontconfig>
EOF
FONTCONFIG_FILE=/tmp/fonts-ci.conf fc-match system-ui   # should say DejaVu Sans
cd frontend && FONTCONFIG_FILE=/tmp/fonts-ci.conf npm run e2e
```

`/usr/share/fonts/truetype/dejavu` is Debian's and Ubuntu's folder; on
other systems use the one `fc-list | grep DejaVuSans.ttf` shows. Chromium
inherits `FONTCONFIG_FILE` from the test runner; nothing else changes.

## Performance

### A large vault

`scripts/make_demo.py --large N` adds N invented posts to the demo vault:
about 300 accounts over Instagram, Twitter/X, TikTok and YouTube, 50
people, 40 tags, 15 collections, 300 links, copies in typo'd folders,
reposts (some resized), stray files and 300 posts in the trash. Every
picture is a small PNG of random noise, every name made up. It keeps the
demo's safety: the root must be empty or already carry the demo's marker,
and nothing is downloaded or run (the downloaders are the fakes).

```bash
backend/venv/bin/python scripts/make_demo.py --large 20000 /tmp/fv-large
```

Use a tmp dir of your own, never `~/.cache/feedvlt-demo`, and delete it
afterwards (20,000 posts take about 450 MB with the index).

`scripts/gen_large_vault.py DIR` builds the same kind of vault in the shape
of a real library (December 2026): 40,000 posts and some 80,000 media
files, 75 people (the first ones holding the busiest accounts, thousands
of posts each), 200 sources as their last sync left them (none scheduled),
76 links, no tags, and a trash with a history (600 posts trashed 50 at a
time, two batches put back). `--posts`, `--people`, `--sources`, `--links`,
`--trash`, `--restore` and `--tags` change it. It goes through the
backend's own migrations and scanner, and takes under a minute and a half.

`scripts/bench_api.py --vault DIR --repo . --port N` times the calls the
pages make on such a vault, the ones the front answers and the ones Python
does (Profiles, a person, search, the trash, sync status), cached, right
after a write and under load; moving a post and 50 posts of the biggest
folder to the trash and back; and a video's range requests, plain and
with `If-Range` (a browser resuming a video it holds part of), idle and
under load. Run it once per checkout (`--repo`) on the same vault to
compare them.

### Measuring

```bash
cd frontend && npm run build
FEEDVLT_E2E_PYTHON=../backend/venv/bin/python npm run perf -- --posts 20000 [--runs 5] [--json out.json]
```

`e2e/perf.js` starts the browser tests' throwaway instance (the same tmp
dir, test guard and free port as `npm run e2e`) on `make_demo.py --large N`
and prints Markdown tables:

- the index: built from nothing (cold) and rescanned with nothing changed
  (warm, `POST /api/scan`);
- the hashing worker: its first pass over every file, with four calls the
  pages make timed while it runs and once it is idle, and the pass the
  warm rescan starts;
- about 40 API calls the pages make: *uncached* right after a write, which
  drops the backend's memo caches as a sync or review does, and *cached*,
  the same call again; the median of `--runs`;
- 15 pages in Chromium: navigation to the last API response and the last
  DOM change after it (interactive), the median of 3;
- the long list pages (Storage, Unmatched, Links, Creators): the rows in
  the DOM of those the page lists, the DOM's elements, interactive, and one
  thing a user does there (sort, or type in the search box): the slowest
  input's event handlers (React's render included) and its time to the
  next paint (Event Timing, as INP reads it; headless Chromium adds some
  40-60 ms to any input, whatever the page), then the time until the page
  is quiet again; the median of 3.

`--lists-only` measures the list pages alone (no API table, no other page).
It stops the backend by its PID and deletes the tmp dir however it ends.

`scripts/bench_front.py` compares two checkouts on one vault (the front
server, `native/`): p50/p95 of the GETs the main pages make, a 256 MiB
video read alone and while four threads ask the API, and with `--dhash`
the near-match lookup of a hashing pass. Run it once per checkout, on a
free port that is never 3380 or 3389.

### Numbers

20,000 invented posts (19.5k indexed, 35.9k media files, 1.06k unmatched,
309 accounts, 50 people), on a desktop with an SSD. Before is `main` at
79b3691, after is the large-vault performance pass.

| Measure | before | after |
|---|---:|---:|
| Index, cold | 10.77 s | 6.40 s |
| Index, warm rescan | 6.84 s | 2.17 s |
| `/api/duplicates?kind=similar`, uncached | 670 ms | 83 ms |
| `/api/duplicates?kind=content`, uncached | 174 ms | 41 ms |
| `/api/duplicates?kind=copies`, uncached | 90 ms | 21 ms |
| `/api/storage`, uncached | 92 ms | 84 ms |
| `/api/sources`, uncached | 84 ms | 72 ms |
| `/api/stats?person=…` | 58 ms | 48 ms |
| `/api/new`, uncached | 44 ms | 38 ms |
| `/api/people`, `/api/authors`, uncached | 38, 40 ms | 34, 34 ms |
| `/api/posts?limit=60&offset=15000` | 32 ms | 25 ms |
| `/api/posts?…&q=moss` | 16 ms | 13 ms |
| Every other call, uncached | ≤ 18 ms | ≤ 15 ms |
| Every call, cached (except stats) | ≤ 29 ms | ≤ 24 ms |

| Page, interactive | before | after |
|---|---:|---:|
| Feed | 193 ms | 192 ms |
| Feed, search | 331 ms | 317 ms |
| Review | 159 ms | 139 ms |
| Creators | 285 ms | 276 ms |
| Person | 199 ms | 188 ms |
| Storage | 277 ms | 212 ms |
| Stats | 106 ms | 114 ms |
| Duplicates | 204 ms | 129 ms |
| Trash | 127 ms | 149 ms |
| Tags | 100 ms | 94 ms |
| Collections | 104 ms | 94 ms |
| Collection | 111 ms | 105 ms |
| Links | 141 ms | 131 ms |
| Unmatched | 165 ms | 160 ms |
| Jobs | 110 ms | 94 ms |

The first `similar` after the pictures change still compares them all
(about 370 ms here); later ones reuse the pairs.

### Hashing

Hashing never blocked a request or a scan: it is a background thread that
starts once the scan is done and commits in short batches. What it cost the
dashboard was Python's one-thread-at-a-time lock: while its threads
decoded pictures (the dHash phase, most of the first pass), every request
waited for that lock each time it read a row. `perf.js` times four calls
back to back while the first pass runs. Before is `main` at 739d9da, after
is the background-hashing pass. Same vault as above.

| Measure | before | after |
|---|---:|---:|
| `/api/posts?limit=60` while hashing, median (idle: 3 ms) | 17 ms | 4 ms |
| `/api/posts?limit=60` while hashing, slowest | 33 ms | 20 ms |
| `/api/duplicates?kind=content` while hashing, slowest (idle: 4 ms) | 634 ms | 100 ms |
| `/api/stats` while hashing, median (idle: 21 ms) | 25 ms | 22 ms |
| Pass after a rescan that changed nothing | 1.40 s | 0.69 s |
| First pass, dashboard idle (36k files) | 21.1 s | 17.4 s |
| of which the dHash phase | 14.7 s | 9.4 s |
| First pass, the dashboard asking without pause | 13.8 s | 20.5 s |

- The worker waits before each file while a request is being answered (at
  most a second per file, so a dashboard that never stops asking slows
  the pass down without stopping it: the last row). Finding which videos to
  measure, which compares every picture with every other at the loosest
  threshold (1.8 s here, after every scan that brings new pictures), waits
  the same way between buckets of pictures.
- Each phase stats its files first and keeps only the new or changed ones
  (by size and mtime), so a pass that has nothing to do opens no file, and
  the Duplicates page's "Fingerprinting pictures 1,200 / 7,500" counts
  only what is left.
- The picture threads each take the next file when free; they used to take
  four at a time and wait for the slowest (an ffmpeg frame) before the
  next four.

The slowest calls left during a pass are the first ones after each of the
worker's commits (every 10 s), which drop the memo caches as any write
does. "Dashboard idle" is a script that runs `hashing.run_pass` on a copy
of the vault with nothing else running.

### The long list pages

Storage's creator table, Unmatched, Links and Creators' grids rendered
every row at once. They now render the rows near the viewport
(`frontend/src/lib/windowing.js`, about 200 lines, no dependency: the
page still scrolls as a whole, so a list library built around a box of
its own would not fit, and the grids need a column count read from the
CSS). A list shorter than 120 rows renders whole, as before. Same vault;
before is `main` at 4f5a549:

| List page | rows in the DOM | DOM elements | interactive | interaction | handlers | input to paint |
|---|---:|---:|---:|---|---:|---:|
| Storage, before | 309 of 309 | 12,120 | 225 ms | sort by posts, twice | 34 ms | 216 ms |
| Storage, after | 22 of 309 | 2,303 | 195 ms | the same | 13 ms | 112 ms |
| Unmatched, before | 1,064 of 1,064 | 5,673 | 172 ms | no search box | | |
| Unmatched, after | 18 of 1,064 | 268 | 130 ms | type "img_001" in its search | 33 ms | 144 ms |
| Links, before | 305 of 305 | 5,768 | 113 ms | type "link 1" in its search | 9 ms | 72 ms |
| Links, after | 18 of 305 | 805 | 118 ms | the same | 2 ms | 64 ms |
| Creators, before | 262 of 262 | 5,044 | 328 ms | type "ma" in its filter, clear it | 39 ms | 104 ms |
| Creators, after | 53 of 262 | 1,206 | 294 ms | the same | 22 ms | 80 ms |

Storage's sort was the slow one: 34 ms of React, then some 180 ms of
style, layout and paint over 12k elements. Links was fine already (its
search goes to the backend), and is windowed for the vaults whose links
run to thousands. Creators' interactive is its five API calls, not its
cards. The APIs return every row still: `/api/unmatched` is 5 ms and
242 KiB for 1,064 files, `/api/links` 4 ms, so paging them would add
round trips for nothing; the search boxes filter what is loaded
(Storage, Unmatched, Creators) or ask the backend (Links).

What a windowed list keeps:

- **Search instead of Ctrl+F.** The browser's find bar sees the rendered
  rows only. Every windowed page has a search box over all its rows:
  Storage's creator table and Unmatched got one (path and reason), Links
  and Creators had theirs.
- **Keyboard focus.** The line holding focus is always rendered, so focus
  never falls to `<body>` when its row scrolls away; Tab and Shift+Tab go
  row to row past the viewport (the lines just beyond it are rendered,
  and the browser scrolls each focused one into view). Leaving for a
  dialog keeps the row: the dialog gives focus back (`restoreFocus`).
- **Unsaved edits.** The link being edited on Links is always rendered:
  its form holds the edits `lib/unsaved.js` guards.
- **A grid's whole-line rows.** Links is a grid of cards (three to a line
  at 1440 wide) in which a site's heading and the form of the link being
  edited take a whole line. The window works out which line each row is
  on (`rowLines`: a whole-line row is a line of its own, the cards
  between fill lines of the column count), so headings, an open form and
  the spacers land where the browser lays them out.
- **Links to one row.** Links' "saved already" and Creators' `?source=`
  (a failed sync's notification) scroll to their row with
  `scrollTo(index)`: straight to about where it is, then centred once it
  is rendered and measured.
- **Entry animations** play on the first rows only: rows mounted while
  scrolling come in as they are.

### Long sessions

```bash
cd frontend && npm run build
FEEDVLT_E2E_PYTHON=../backend/venv/bin/python npm run perf:long -- [--minutes 5] [--every 15] [--page review|post] [--reduced-motion] [--json out.json]
```

`e2e/longsession.js` leaves a page open with a video playing on loop, as a
user leaves Review running: the browser tests' throwaway instance, its demo
videos swapped for a 2 s WebM the browser records itself (canvas and
MediaRecorder: no ffmpeg, nothing downloaded), then every `--every` seconds,
after a forced garbage collection, the JS heap, DOM nodes, listeners and
`<video>` elements, the main thread's work (script, style, layout, as % of
the time), the frames drawn and the slowest one, and the backend's memory,
open files and threads (`/proc`). It exits 1 when the heap grows by more
than `--max-heap-mb` (8), the nodes or listeners by more than 10 %, or the
backend's open files by more than 20. `--reduced-motion` stops the
backdrop's rain, to see what it costs.

Review on its videos, headless Chromium at 1440×900, 8 minutes:

| | before | after |
|---|---:|---:|
| backend open files | +8 a minute, without end | flat (17) |
| frames drawn a second | 27 | 41 |
| slowest frame | 83 to 217 ms | 50 ms |
| main thread: script | 7.2 % | 4.2 % |
| DOM nodes | 1672 | 1036 |
| JS heap growth | +0.34 MB | +0.47 MB (noise: flat) |

What it found:

- **Open files.** Each request runs in a thread of its own, with its own
  SQLite connection (`db.connect`). A connection is in a reference cycle,
  so the end of its thread did not close it: only the garbage collector
  did, when it got to it, and the jobs poll alone left two files open
  (database and WAL) every 15 s, towards the process's limit. A holder
  without a cycle now closes it with the thread (`db._ClosedWithThread`).
- **The backdrop's rain** drew each glyph from one of ~600 small canvases
  (each a DOM node and a texture) and built a string key per cell per
  frame; it now blits from one atlas canvas. It skips every other frame on
  a screen over 100 Hz, and draws nothing while something is fullscreen.
- **The status dot's pulse** animated a `box-shadow`, restyled and
  repainted on the main thread every frame for as long as the app was
  open; it is now a cross-fade of two glows (opacity, on the compositor).
- **Polls**: an idle jobs answer like the last one no longer re-renders the
  whole app (once a minute still, for the "2m ago" texts); Duplicates' status
  poll stops in a hidden tab and skips identical answers.
- **Videos** (`components/Video.jsx`) empty their `src` when they leave the
  page, so a removed one (Review's previous post, its preloads) frees its
  decoder and buffers at once rather than at the next collection; Review
  keeps the full posts of the last 30 places behind it, not all of them.

### Regression tests

`backend/tests/test_perf.py` runs in the backend suite without timing
anything:

- the hot requests run the same number of SQL statements on an archive
  four times as large, and a feed page of 10 posts the same as one of 200;
- a page of post summaries read in batch equals what one post at a time
  gave;
- the content-duplicate query's plan uses its index (migration 22) and does
  not scan `media_hash`;
- similar pairs are computed once for the same pictures;
- a hashing pass after a rescan that changed nothing opens no file and
  announces nothing to do; one rewritten picture is read once per phase;
  an interrupted pass keeps what it read and the next reads only the rest;
- the hashing worker reads no file while a request is being answered (the
  app counts each request once), one slow file holds up only its own
  thread, and finding the videos to measure pauses as often as its
  buckets say;
- instaloader's parser goes over a folder's names a fixed number of times,
  and its name index matches what its old pattern matched.
- requests answered in threads of their own (as the server does) leave no
  database file open once their thread is gone, garbage collector off.

`frontend/e2e/lists.spec.js` (desktop project) gives each list page
thousands of invented rows (the real answer plus `page.route`, nothing
written) and counts what is in the DOM: fewer than 120 rows, while the
last row is reached by scrolling, the search finds any row, sorting covers
them all, Tab walks past the first viewport, focus stays on a row scrolled
away, an edit in progress survives scrolling, and a 409 or `?source=`
brings a row that was never rendered into view, lit. On `main` each test
fails at its first count. On Links it also checks the grid: what is
rendered far down starts a line of three cards, a spacer, a form opened
there and each site's heading take the whole line.
`frontend/scripts/windowing.test.js` (`npm test`) checks the window's
arithmetic: which lines render for a scroll position, that the spacers
add up to the rows they stand for, and which line each row of a grid is
on when some rows take a whole line.

## CI

`.github/workflows/ci.yml`, on every pull request (Ubuntu 22.04, Python
3.12, Node 20). The `changes` job maps the changed paths to the jobs they
can affect (`.github/scripts/ci-changes.sh`, which lists what reads what):
a change to `docs/` runs nothing, a UI change skips `backend`, `mcp` and
`bundle`, a backend test file runs `backend` alone. A path the script does
not know, or a change to CI itself, runs every job; so does running the
workflow by hand (Actions → CI → Run workflow). A new push to a pull
request cancels its run in progress.

A push to `main` runs no test (the pull request ran them). When it changes
`native/` or a dependency list, the `cache` job rebuilds what pull requests
restore: the native build (tested), pip's and npm's caches. Pull requests
may only restore caches saved on `main` or on themselves.

The native part comes from `.github/actions/native`: restored from the
cache when `native/`'s sources and the Rust version are those of a tested
build, else built (and, in `backend`, tested with `cargo test` and saved).

| Job | Runs |
|---|---|
| `backend` | `pip install -r backend/requirements-dev.txt`, the native part, then `python -m pytest -q -n auto --basetemp=/dev/shm/feedvlt-tests backend/tests` |
| `frontend` | `npm ci`, `npm run lint`, `npm test`, `npm run build` |
| `bundle` | `npm ci`, `./bundle.sh` (PyInstaller, `packaging/feedvlt.spec`), then `scripts/smoke_test.sh ./dist/feedvlt`: the binary started on a demo vault in a temp dir, with its own `HOME` and no downloader on its `PATH`. The release workflow runs the same two before it publishes |
| `e2e shard 1/6` … `6/6` | Builds the UI, installs Chromium's headless shell, then `npm run e2e -- $(node e2e/shards.js <n>)` with `FEEDVLT_E2E_PYTHON` set and `TMPDIR=/dev/shm` (the instance in RAM). Chromium's download is cached. Each shard has its own runner and instance; one failing does not stop the others. On failure, the Playwright report, traces and the backend log are uploaded as `playwright-report-shard-<n>` |
| `e2e` | The one e2e result for the PR: green if every shard passed, or if the change could not affect them |
| `cache` | On `main` only, see above |

In CI, Playwright retries a failed test once; locally it does not.
