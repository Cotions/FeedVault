"""Paths and the user's config file.

The config lives in ~/.config/feedvlt/config.json (or FEEDVLT_CONFIG), never
next to the code, so the repo holds the app only and a frozen binary works too.
"""
import errno
import json
import os
import re
import stat
import sys
import tempfile
import threading

FROZEN     = getattr(sys, "frozen", False)
BUNDLE_DIR = getattr(sys, "_MEIPASS", "")
BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
REPO_DIR   = os.path.dirname(BASE_DIR)


def bundled(name):
    """A folder that ships with the app: inside the bundle when frozen
    (packaging/feedvlt.spec's datas), in the repo when run from source."""
    return os.path.join(BUNDLE_DIR if FROZEN else REPO_DIR, name)


def restore_library_path(environ=None):
    """Give LD_LIBRARY_PATH back to the programs a frozen FeedVlt starts.
    PyInstaller's bootloader puts the bundle's folder first in it, for
    FeedVlt's own libraries, and keeps what it was in LD_LIBRARY_PATH_ORIG:
    left like that, a downloader, ffmpeg, zenity, notify-send or the browser
    would load the bundle's libssl or libz in place of the system's. This
    process has loaded its own by then. Nothing to do from source."""
    environ = os.environ if environ is None else environ
    if not FROZEN:
        return
    before = environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if before is None:
        environ.pop("LD_LIBRARY_PATH", None)
    else:
        environ["LD_LIBRARY_PATH"] = before


# On import, so before any other module can start a program.
restore_library_path()


def _port(value):
    """FEEDVLT_PORT: unset is 3380; anything but a number from 1 to 65535
    (empty too) stops FeedVlt, as it stops run.sh and Vite (#100)."""
    if value is None:
        return 3380
    if not re.fullmatch(r"[0-9]{1,5}", value) or not 1 <= int(value) <= 65535:
        raise SystemExit(f"FEEDVLT_PORT must be a port number from 1 to 65535, not {value!r}")
    return int(value)


PORT = _port(os.environ.get("FEEDVLT_PORT"))
# Release builds rewrite this line with the tag being built.
__version__ = "0.0.0-dev"

DEFAULT_DATA = os.path.join(
    os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"),
    "vlt",
    "feedvlt",
)

_lock = threading.Lock()
# Held over a whole load, edit and save of config.json (POST /api/config).
editing = threading.Lock()


def config_path():
    override = os.environ.get("FEEDVLT_CONFIG")
    if override:
        return os.path.abspath(override)
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    new_dir = os.path.join(base, "vlt", "feedvlt")
    new_path = os.path.join(new_dir, "config.json")
    if not os.path.exists(new_path):
        legacy_dir = os.path.join(base, "feedvlt")
        legacy_path = os.path.join(legacy_dir, "config.json")
        if os.path.exists(legacy_path):
            try:
                os.makedirs(os.path.dirname(new_dir), exist_ok=True)
                if not os.path.exists(new_dir):
                    os.replace(legacy_dir, new_dir)
                else:
                    os.replace(legacy_path, new_path)
            except OSError:
                return legacy_path
    return new_path


def static_dir():
    """Bundled UI when frozen, freshly built UI when running from source."""
    for candidate in (
        os.path.join(BUNDLE_DIR, "static") if FROZEN else "",
        os.path.join(REPO_DIR, "frontend", "dist"),
    ):
        if candidate and os.path.exists(os.path.join(candidate, "index.html")):
            return candidate
    return None


# A profile is a whole separate library: its own data directory (so its own
# feedvlt.db, thumbnails, user data, archives) and its own media roots.
# One is active at a time. Everything else in the config (tool paths, the
# downloaders' settings, schedules_paused) is shared by all of them. load()
# flattens the active profile into the top level, so the rest of the code
# reads cfg["data_directory"] and cfg["media_roots"] without knowing
# profiles exist.
PROFILE_KEYS = ("data_directory", "media_roots")
DEFAULT_PROFILE = "default"
MAX_PROFILE_NAME = 60
# What load() adds for its readers; never saved.
_DERIVED = ("active_profile", "profile_name")


def read():
    """config.json as it is kept: the shared keys, ``profiles`` (a list of
    {id, name, data_directory, media_roots}) and ``active_profile``. A file
    from before profiles (flat: data_directory and media_roots at the top)
    is read as one "Default" profile; nothing is moved, and the file is
    only rewritten in the new shape when something is saved."""
    raw = {}
    path = config_path()
    if os.path.exists(path):
        with open(path) as f:
            raw = json.load(f)
    profiles = raw.get("profiles")
    profiles = [p for p in profiles if isinstance(p, dict) and isinstance(p.get("id"), str) and p["id"]] \
        if isinstance(profiles, list) else []
    if not profiles:
        default = {"id": DEFAULT_PROFILE, "name": "Default"}
        for k in PROFILE_KEYS:
            if k in raw:
                default[k] = raw[k]
        profiles = [default]
        raw["active_profile"] = DEFAULT_PROFILE
    for k in PROFILE_KEYS:
        raw.pop(k, None)
    raw["profiles"] = profiles
    return raw


def write(raw):
    """Write what read() returned (changed) back to config.json."""
    path = config_path()
    make_private_dir(os.path.dirname(path))
    with _lock:
        write_private(path, lambda f: json.dump(raw, f, indent=2))
    library_changed()


# Told after every config write and every db.init: the front server
# (native.start_front) serves the media of the library open now.
_library_listeners = []


def on_library_change(listener):
    _library_listeners.append(listener)


def library_changed():
    for listener in list(_library_listeners):
        listener()


def active(raw):
    """The active profile in ``raw`` (read()): the one ``active_profile``
    names, else the first."""
    return next((p for p in raw["profiles"] if p["id"] == raw.get("active_profile")), raw["profiles"][0])


def profile_name(p):
    name = p.get("name")
    return name if isinstance(name, str) and name.strip() else p["id"]


def profile_data(p):
    """A profile's data directory: the default one when it names none (the
    "Default" profile of a config that never set it)."""
    d = p.get("data_directory")
    return d if isinstance(d, str) and d else DEFAULT_DATA


def profile_roots(p):
    roots = p.get("media_roots")
    return [r for r in roots if isinstance(r, str)] if isinstance(roots, list) else []


def load():
    raw = read()
    prof = active(raw)
    cfg = {k: v for k, v in raw.items() if k not in ("profiles", "active_profile")}
    cfg["data_directory"] = prof.get("data_directory", DEFAULT_DATA)
    cfg["media_roots"] = prof.get("media_roots", [])
    cfg["active_profile"] = prof["id"]
    cfg["profile_name"] = profile_name(prof)
    cfg.setdefault("similar_threshold", 6)        # dHash bits that may differ, see duplicates.py
    return cfg


def save(cfg):
    """Save what load() returned (changed): data_directory and media_roots
    go to the active profile, the rest to the shared top level. The other
    profiles stay as the file has them."""
    raw = read()
    prof = active(raw)
    out = {k: v for k, v in cfg.items()
           if k not in PROFILE_KEYS and k not in _DERIVED and k not in ("profiles", "active_profile")}
    for k in PROFILE_KEYS:
        if k in cfg:
            prof[k] = cfg[k]
    out["profiles"], out["active_profile"] = raw["profiles"], prof["id"]
    write(out)


def _real(path):
    return os.path.realpath(os.path.expanduser(path))


def data_dir_owner(raw, data_dir, exclude=None):
    """The name of a profile in ``raw`` (but ``exclude``, an id) whose data
    directory is ``data_dir``, else None: two profiles on one data directory
    would share a database, which is what profiles are there to prevent."""
    want = _real(data_dir)
    for p in raw["profiles"]:
        if p["id"] != exclude and _real(profile_data(p)) == want:
            return profile_name(p)
    return None


def roots_owner(raw, roots, exclude=None):
    """(profile name, its root, the one of ``roots``) for the first of
    ``roots`` that is, holds or is inside a media root of another profile
    (not ``exclude``, an id), else None: the same files would be indexed
    into two libraries, and a delete in one would empty the other's."""
    def norm(p):
        return _real(p).rstrip(os.sep) + os.sep
    for p in raw["profiles"]:
        if p["id"] == exclude:
            continue
        for theirs in profile_roots(p):
            for ours in roots:
                a, b = norm(theirs), norm(ours)
                if a.startswith(b) or b.startswith(a):
                    return profile_name(p), theirs, ours
    return None


def make_private_dir(path):
    """Create the folder ``path`` and its missing parents, each 0700 whatever
    the umask (002 would leave them group-writable, and then refused: a
    scripts folder, a folder above it). A folder already there is left as
    it is, and so is one another process makes at the same time. Returns
    ``path``."""
    missing, p = [], os.path.abspath(path)
    while not os.path.isdir(p):
        missing.append(p)
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    for p in reversed(missing):
        try:
            os.mkdir(p, 0o700)
        except FileExistsError:
            if not os.path.isdir(p):
                raise
            continue
        # mkdir's mode is masked by the umask: one that drops the owner's bits too.
        fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            if stat.S_IMODE(os.fstat(fd).st_mode) != 0o700:
                os.fchmod(fd, 0o700)
        except OSError:
            pass                               # a file system that keeps no modes (CIFS, FUSE): its own
        finally:
            os.close(fd)
    return path


def tighten_private_dir(path):
    """``chmod go-w`` the folder ``path`` when it is ours, a real folder (not
    a symlink) and writable by group or others. Nothing else, nothing above
    it. Returns the mode it had when it was changed, else None (a file
    system that refuses it too: read-only, CIFS; the folder's refusal then
    says the chmod to run)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if st.st_uid != os.getuid() or not st.st_mode & 0o022:
            return None
        os.fchmod(fd, stat.S_IMODE(st.st_mode) & ~0o022)
        return stat.S_IMODE(st.st_mode)
    except OSError:
        return None
    finally:
        os.close(fd)


def chmod_hint(path, how="go-w", uid=None):
    """The command that fixes ``path``'s mode, its path single-quoted for a
    shell; with sudo for a folder of root's (``uid`` 0) when we are not root."""
    sudo = "sudo " if uid == 0 and os.getuid() != 0 else ""
    return sudo + "chmod " + how + " '" + path.replace("'", "'\\''") + "'"


def write_private(path, dump, private=True):
    """Write ``path`` atomically, readable by its owner only (0600): ``dump(f)``
    writes into a temp file of a unique name in its folder (mkstemp:
    O_CREAT|O_EXCL, so never through a symlink left there), fsynced, renamed
    over ``path``, then the folder fsynced. A file that was more open is
    replaced by a 0600 one. ``private=False``, for a file in a media root
    (others may read it, its file system may keep no modes: CIFS, FUSE):
    the mode of the file it replaces (0644 for a new one), a refused
    fchmod let go."""
    folder = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)[:100]}.", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            try:
                os.fchmod(f.fileno(), 0o600 if private else _mode_of(path, 0o644))
            except OSError:
                if private:
                    raise
            dump(f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    # The rename made durable. Some file systems (FUSE, CIFS, 9p) refuse to
    # fsync a folder: the file is written all the same.
    try:
        dir_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError as e:
        if e.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EACCES):
            raise


def _mode_of(path, default):
    """``path``'s permission bits (not a symlink's target's), else ``default``."""
    try:
        st = os.lstat(path)
    except OSError:
        return default
    return stat.S_IMODE(st.st_mode) & 0o777 if stat.S_ISREG(st.st_mode) else default


def clean_roots(roots):
    """Normalize a list of media roots. Returns (roots, error)."""
    if not isinstance(roots, list) or not all(isinstance(r, str) for r in roots):
        return None, "media_roots must be a list of paths"
    out = []
    for r in roots:
        r = r.strip()
        if not r:
            continue
        r = os.path.abspath(os.path.expanduser(r))
        if not os.path.isdir(r):
            return None, f"not a folder: {r}"
        if r not in out:
            out.append(r)
    # A root inside another root would index the same files twice.
    for a in out:
        for b in out:
            if a != b and b.startswith(a.rstrip(os.sep) + os.sep):
                return None, f"{b} is inside {a}; keep only one"
    return out, None


def is_executable(path):
    return os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.X_OK)


def ancestors_refused(path):
    """Why a folder above ``path`` (each one up to /, along its path as
    written and as resolved) lets someone else swap what is below it: not
    root's nor ours, or writable by group or others and not sticky. Else
    None."""
    seen, out = set(), []
    for start in (os.path.dirname(os.path.abspath(path)), os.path.realpath(os.path.dirname(path))):
        p = start
        while p not in seen:
            seen.add(p)
            out.append(p)
            up = os.path.dirname(p)
            if up == p:
                break
            p = up
    parent = os.path.dirname(os.path.abspath(path))
    for p in out:
        try:
            st = os.stat(p)
        except OSError as e:
            return f"cannot read {p}: {e.strerror or e}"
        what = f"its parent folder ({p})" if p == parent else f"a folder above it ({p})"
        if not stat.S_ISDIR(st.st_mode):
            return f"{what} is not a folder"
        if st.st_uid not in (0, os.getuid()):
            return f"{what} belongs to another user"
        # A sticky folder (/tmp) lets nobody else rename or remove what is ours.
        if st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX:
            return f"{what} is writable by group or others ({chmod_hint(p, uid=st.st_uid)})"
    return None


def tool_refused(path):
    """Why a tool's path from Settings may not run, else None: it must be an
    executable file, and the file and its folder (where the path leads, and
    the folder it is written in) root's or ours, not writable by group or
    others, and the folders above those as ancestors_refused says: someone
    else could swap the program FeedVlt runs."""
    if not is_executable(path):
        return f"not an executable file: {path}"
    real = os.path.realpath(path)
    checks = [(real, "the file"), (os.path.dirname(real), "its folder")]
    if os.path.dirname(path) != os.path.dirname(real):
        checks.append((os.path.dirname(path), "its folder"))
    for p, what in checks:
        try:
            st = os.stat(p)
        except OSError as e:
            return f"cannot read {p}: {e.strerror or e}"
        if st.st_uid not in (0, os.getuid()):
            return f"{what} ({p}) belongs to another user"
        if st.st_mode & 0o022:
            return f"{what} ({p}) is writable by group or others ({chmod_hint(p, uid=st.st_uid)})"
    return ancestors_refused(os.path.dirname(real)) or ancestors_refused(os.path.dirname(os.path.abspath(path)))


def clean_tools(tools, known):
    """Check {tool: path} from Settings: each a known tool, and a path to an
    executable file named after it (``yt-dlp``, ``yt-dlp_linux``) that
    nobody else can swap (tool_refused), or empty to use PATH again.
    Returns (tools, error)."""
    if not isinstance(tools, dict) or not all(isinstance(v, str) or v is None for v in tools.values()):
        return None, "tools must map a tool name to a path"
    out = {}
    for name, path in tools.items():
        if name not in known:
            return None, f"unknown tool: {name}"
        path = (path or "").strip()
        if not path:
            continue
        path = os.path.abspath(os.path.expanduser(path))
        if not is_executable(path):
            return None, f"{name}: not an executable file: {path}"
        if not os.path.basename(path).lower().startswith(name):
            return None, f"{name}: the file must be named {name} (or start with it): {path}"
        refused = tool_refused(path)
        if refused:
            return None, f"{name}: {refused}"
        out[name] = path
    return out, None


# Rating colors (Settings → Appearance): the border a person's card on
# Creators takes from their rating (people.py, 1 to 10: half stars). One
# color per band; a rating takes the band with the highest ``min`` at or
# below it, and one below the first band keeps the plain border, as an
# unrated person always does. Shared by every profile, as the rest of
# config.json is. Unset (or not readable: a hand-edited file), the defaults.
RATING_COLORS_DEFAULT = {"enabled": True, "bands": [
    {"min": 1, "color": "#d9534f"},            # red
    {"min": 4, "color": "#f0ad4e"},            # orange: two stars
    {"min": 6, "color": "#e6c84a"},            # yellow: three
    {"min": 8, "color": "#5cb85c"},            # green: four
    {"min": 10, "color": "#d4af37"},           # gold: five
]}
MAX_RATING_BANDS = 10
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def clean_rating_colors(value):
    """Rating colors from Settings, or (None, error): {"enabled": bool,
    "bands": [{"min", "color"}]}, 1 to 10 bands, each ``min`` a whole
    number from 1 to 10, strictly increasing, each color ``#rrggbb``
    (stored lowercase). Returns (value, None)."""
    if not isinstance(value, dict) or set(value) != {"enabled", "bands"}:
        return None, "rating_colors must be { enabled: true or false, bands: [{ min, color }] }"
    if not isinstance(value["enabled"], bool):
        return None, "rating_colors.enabled must be true or false"
    bands = value["bands"]
    if not isinstance(bands, list) or not 1 <= len(bands) <= MAX_RATING_BANDS:
        return None, f"rating_colors.bands must be a list of 1 to {MAX_RATING_BANDS} bands"
    out = []
    for b in bands:
        if not isinstance(b, dict) or set(b) != {"min", "color"}:
            return None, "each band must be { min, color }"
        low, color = b["min"], b["color"]
        if not isinstance(low, int) or isinstance(low, bool) or not 1 <= low <= 10:
            return None, "a band's min must be a whole number from 1 to 10 (half stars: 4 is two stars)"
        if out and low <= out[-1]["min"]:
            return None, "the bands' min must go up, each above the one before"
        if not isinstance(color, str) or not _COLOR.fullmatch(color):
            return None, f"a band's color must be #rrggbb, not {str(color)[:20]!r}"
        out.append({"min": low, "color": color.lower()})
    return {"enabled": value["enabled"], "bands": out}, None


def rating_colors(cfg):
    """The rating colors in use: config.json's, else the defaults."""
    saved = cfg.get("rating_colors")
    if saved is not None:
        clean, error = clean_rating_colors(saved)
        if error is None:
            return clean
    return {"enabled": RATING_COLORS_DEFAULT["enabled"], "bands": [dict(b) for b in RATING_COLORS_DEFAULT["bands"]]}


def rating_band(rating, bands):
    """The band a rating takes: the one with the highest ``min`` at or below
    it, or None (not rated, or below the first band)."""
    if rating is None:
        return None
    return next((b for b in reversed(bands) if b["min"] <= rating), None)


def db_path(cfg=None):
    cfg = cfg or load()
    return os.path.join(cfg["data_directory"], "feedvlt.db")
