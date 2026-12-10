"""FeedVault's Rust part (native/, built by cargo): two files, found in the
bundle when frozen (packaging/feedvault.spec), else in native/target/release.

- ``feedvault-front``: the server on the public port (start_front). It
  serves the media files itself and hands every other request to the Flask
  app, which listens on a loopback port of its own. It reads the library
  the backend has open from its stdin (publish), and what the trash holds
  (trash.on_usage), and exits when the backend does (its stdin closes).
- ``libfeedvault_native.so``: the dHash near-match lookup of duplicates.py
  (near_pairs, stars), loaded with ctypes. ctypes lets go of Python's lock
  for the call: the request threads run while it compares.

There is no fallback to a Python version: a FeedVault without its native
part does not start (NotBuilt says how to build it).
"""
import ctypes
import json
import os
import subprocess
import threading

import config

FRONT = "feedvault-front"
LIBRARY = "libfeedvault_native.so"


class NotBuilt(RuntimeError):
    pass


def folder():
    return config.bundled("native") if config.FROZEN else os.path.join(config.REPO_DIR, "native", "target", "release")


def path(name):
    found = os.path.join(folder(), name)
    if not os.path.isfile(found):
        how = ("this FeedVault build is incomplete; build it again with ./bundle.sh" if config.FROZEN else
               "build it with `cargo build --release` in native/ (./run.sh and ./bundle.sh do it)")
        raise NotBuilt(f"FeedVault's native part is missing ({found}): {how}")
    return found


# ---------------------------------------------------------------------------
# dHash near matches
# ---------------------------------------------------------------------------

_lib = None
_lib_lock = threading.Lock()
PAUSE = ctypes.CFUNCTYPE(None)


def _library():
    global _lib
    with _lib_lock:
        if _lib is None:
            lib = ctypes.CDLL(path(LIBRARY))
            u32p, i64p, sizep = ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_int64), ctypes.POINTER(ctypes.c_size_t)
            lib.fv_near_pairs.argtypes = [ctypes.POINTER(ctypes.c_uint64), ctypes.c_size_t, ctypes.c_uint32, PAUSE,
                                          ctypes.POINTER(u32p), sizep]
            lib.fv_near_pairs.restype = ctypes.c_int32
            lib.fv_stars.argtypes = [i64p, i64p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_size_t,
                                     ctypes.POINTER(i64p), sizep]
            lib.fv_stars.restype = ctypes.c_int32
            lib.fv_free_u32.argtypes = [u32p, ctypes.c_size_t]
            lib.fv_free_u32.restype = None
            lib.fv_free_i64.argtypes = [i64p, ctypes.c_size_t]
            lib.fv_free_i64.restype = None
            _lib = lib
        return _lib


def near_pairs(values, threshold, pause=None):
    """Index pairs (i, j), i < j, of 64-bit values at most ``threshold`` bits
    apart, as a set. ``pause()`` is called every duplicates.PAUSE_EVERY
    buckets of each band, as the Python version did."""
    lib = _library()
    n = len(values)
    arr = (ctypes.c_uint64 * n)(*values)
    out, out_len = ctypes.POINTER(ctypes.c_uint32)(), ctypes.c_size_t()
    callback = PAUSE(pause) if pause is not None else PAUSE()
    if lib.fv_near_pairs(arr, n, threshold, callback, ctypes.byref(out), ctypes.byref(out_len)) != 0:
        raise ValueError("near_pairs: bad input")
    try:
        flat = out[:out_len.value]
    finally:
        lib.fv_free_u32(out, out_len.value)
    it = iter(flat)
    return set(zip(it, it))


def stars(links):
    """duplicates._stars: [(a, b, bits apart)] of post ids (any sortable
    values) to [(centre, {member: bits from centre})], in the order the
    greedy split makes them."""
    lib = _library()
    n = len(links)
    # Post ids are text: each goes as its rank among them, so ties still
    # go to the smaller id.
    ids = sorted({p for link in links for p in link[:2]})
    rank = {p: k for k, p in enumerate(ids)}
    a = (ctypes.c_int64 * n)(*(rank[link[0]] for link in links))
    b = (ctypes.c_int64 * n)(*(rank[link[1]] for link in links))
    d = (ctypes.c_uint32 * n)(*(link[2] for link in links))
    out, out_len = ctypes.POINTER(ctypes.c_int64)(), ctypes.c_size_t()
    if lib.fv_stars(a, b, d, n, ctypes.byref(out), ctypes.byref(out_len)) != 0:
        raise ValueError("stars: bad input")
    try:
        flat = out[:out_len.value]
    finally:
        lib.fv_free_i64(out, out_len.value)
    groups, k = [], 0
    while k < len(flat):
        centre, size = flat[k], flat[k + 1]
        members = flat[k + 2:k + 2 + 2 * size]
        groups.append((ids[centre], {ids[q]: bits for q, bits in zip(members[::2], members[1::2])}))
        k += 2 + 2 * size
    return groups


# ---------------------------------------------------------------------------
# The front server
# ---------------------------------------------------------------------------

# How often the front's idea of ffmpeg is checked against thumbs.have_ffmpeg()
# (seconds): an ffmpeg installed (or removed) while FeedVault runs changes a
# video's cover URL, here as in the backend, without a restart.
FFMPEG_POLL = 5


class Front:
    """The running feedvault-front: its process and the pipe to its stdin."""

    def __init__(self, proc):
        self.proc = proc
        self.lock = threading.Lock()
        self.stopping = False
        self.on_trash = None
        self.stopped = threading.Event()
        self.ffmpeg = None                     # as last published

    def publish(self, state):
        line = json.dumps(state) + "\n"
        with self.lock:
            self.ffmpeg = state.get("ffmpeg")
            try:
                self.proc.stdin.write(line.encode())
                self.proc.stdin.flush()
            except (BrokenPipeError, ValueError, OSError):
                pass                           # it is gone: watch() ends the backend

    def tell(self, message):
        """A message beside the library (publish): what the trash holds
        (trash.on_usage, api_storage.rs)."""
        line = json.dumps(message) + "\n"
        with self.lock:
            try:
                self.proc.stdin.write(line.encode())
                self.proc.stdin.flush()
            except (BrokenPipeError, ValueError, OSError):
                pass                           # it is gone: watch() ends the backend

    def follow_ffmpeg(self):
        """Publish the library again whenever thumbs.have_ffmpeg() no longer
        says what the front was told (a cheap check: the configured path, or
        a look along PATH), until the front stops."""
        import thumbs
        while not self.stopped.wait(FFMPEG_POLL):
            try:
                if thumbs.have_ffmpeg() != self.ffmpeg:
                    self.publish(library_state())
            except Exception as e:             # a config being written, say: next time
                print(f"[front] checking for ffmpeg: {e}")

    def stop(self):
        self.stopping = True
        self.stopped.set()
        if self.on_trash is not None:
            import trash
            trash.on_usage(None, self.on_trash)
        try:
            self.proc.stdin.close()            # its cue to exit
        except OSError:
            pass
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def library_state():
    """What the front needs of the open library: its database, media roots
    and data folder (for cached thumbnails), whether ffmpeg makes a
    video's thumbnail (a grid cover's URL depends on it: db._cover_of), and
    the version of Python's Unicode database (str.isalnum, db.fts_query:
    the front reads search text beyond ASCII only when its own table,
    scripts/gen_pyunicode.py, is of that version)."""
    import unicodedata

    import db                                  # it imports this module's importers
    import thumbs
    cfg = config.load()
    return {"db": db._path, "roots": list(cfg["media_roots"]), "data": cfg["data_directory"],
            "ffmpeg": thumbs.have_ffmpeg(), "unicode": unicodedata.unidata_version}


def start_front(listener, upstream_port, on_exit):
    """Start feedvault-front on ``listener`` (a bound, listening socket,
    which it takes over) in front of the Flask app on ``upstream_port``.
    ``on_exit(code)`` is called if it stops on its own. The library it
    serves follows config writes and db.init (config.library_changed)."""
    exe = path(FRONT)
    if config.FROZEN and not os.access(exe, os.X_OK):
        os.chmod(exe, 0o700)                   # the bundle's own folder: extracted without the bit
    fd = listener.fileno()
    proc = subprocess.Popen([exe, "--listen-fd", str(fd), "--upstream", str(upstream_port)],
                            stdin=subprocess.PIPE, pass_fds=(fd,))
    front = Front(proc)
    front.publish(library_state())
    config.on_library_change(lambda: front.publish(library_state()))
    # What the trash holds, for /api/storage (trash.usage, api_storage.rs).
    import trash                               # it imports db, which imports this module's importers
    front.on_trash = lambda state: front.tell({"trash": state})
    trash.on_usage(front.on_trash)
    threading.Thread(target=front.follow_ffmpeg, name="front-ffmpeg", daemon=True).start()

    def watch():
        code = proc.wait()
        front.stopped.set()
        if not front.stopping:
            on_exit(code)

    threading.Thread(target=watch, name="front-watch", daemon=True).start()
    return front
