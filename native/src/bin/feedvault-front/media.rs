//! /media/<id>, /media/<id>/poster and /media/<id>/thumb (when the cached
//! thumbnail is up to date), served from here as app.py's serve_media,
//! serve_poster and serve_thumb serve them: the same row, the same checks,
//! the same headers. Any other case returns None and goes to the backend.
//!
//! The checks, as in app._send and app._sources_in_roots:
//! - only a path the scanner recorded (the URL carries a row id);
//! - opened once (O_NONBLOCK: a FIFO cannot hang it), then everything is
//!   decided on what was opened: a regular file, which, by the path the
//!   kernel gives for the descriptor (/proc/self/fd/N) with symlinks
//!   resolved, is inside a media root and not in its trash
//!   (scanner.in_roots). A symlink that leads elsewhere, or a file swapped
//!   for one after the lookup, is never served.
//! - a thumbnail's sources (the file, its poster) must be inside the roots
//!   too; the thumbnail itself is FeedVault's own file, in its data folder.
//! - not for another site's page (app._foreign_origin), nor for a Host that
//!   is not this machine: those go to the backend, which refuses them.

use std::ffi::OsStr;
use std::fs::File;
use std::io::SeekFrom;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{FileExt, MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use bytes::{Bytes, BytesMut};
use http_body_util::{BodyExt, Empty};
use hyper::body::{Frame, Incoming};
use hyper::header::HeaderValue;
use hyper::{HeaderMap, Method, Request, Response, StatusCode};
use rusqlite::{Connection, OpenFlags, OptionalExtension};
use tokio::io::{AsyncReadExt, AsyncSeekExt};

use crate::proxy::{BoxError, Resp};
use crate::werk;
use crate::{Library, Shared};

const TRASH_NAME: &str = ".feedvault-trash"; // scanner.TRASH_NAME
const MAX_AGE: i64 = 3600; // send_file(max_age=3600)
const CHUNK: usize = 512 * 1024; // app.MEDIA_CHUNK

/// Read-only connections to the library's database, reused.
#[derive(Default)]
pub struct Pool {
    idle: Mutex<Vec<(PathBuf, Connection)>>,
}

impl Pool {
    pub fn clear(&self) {
        self.idle.lock().unwrap().clear();
    }

    fn row(&self, db: &Path, id: i64) -> Option<MediaRow> {
        let found = {
            let mut idle = self.idle.lock().unwrap();
            idle.iter().position(|(p, _)| p == db).map(|i| idle.swap_remove(i).1)
        };
        let conn = match found {
            Some(c) => c,
            None => {
                let c = Connection::open_with_flags(
                    db,
                    OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
                )
                .ok()?;
                c.busy_timeout(std::time::Duration::from_secs(5)).ok()?;
                c
            }
        };
        let row = conn
            .query_row("SELECT path, poster_path FROM media WHERE id = ?", [id], |r| {
                Ok(MediaRow { path: r.get(0)?, poster: r.get(1)? })
            })
            .optional();
        let mut idle = self.idle.lock().unwrap();
        if idle.len() < 16 {
            idle.push((db.to_path_buf(), conn));
        }
        row.ok().flatten()
    }
}

struct MediaRow {
    path: Option<String>,
    poster: Option<String>,
}

#[derive(Clone, Copy)]
enum Route {
    Media(i64),
    Poster(i64),
    Thumb(i64),
}

/// The routes served here, from the raw path: an id as Werkzeug's int
/// converter reads it (ASCII digits), without leading zeros, below 2**63.
fn route(path: &str) -> Option<Route> {
    let rest = path.strip_prefix("/media/")?;
    let (id, tail) = match rest.find('/') {
        Some(i) => (&rest[..i], &rest[i..]),
        None => (rest, ""),
    };
    if id.is_empty() || id.len() > 19 || !id.bytes().all(|c| c.is_ascii_digit()) || (id.len() > 1 && id.starts_with('0')) {
        return None;
    }
    let id: i64 = id.parse().ok()?;
    match tail {
        "" => Some(Route::Media(id)),
        "/poster" => Some(Route::Poster(id)),
        "/thumb" => Some(Route::Thumb(id)),
        _ => None,
    }
}

/// One request header as text, when there is exactly one; Err when it is
/// repeated or not plain text (the backend decides those).
fn one<'a>(h: &'a HeaderMap, name: &str) -> Result<Option<&'a str>, ()> {
    let mut it = h.get_all(name).iter();
    match (it.next(), it.next()) {
        (None, _) => Ok(None),
        (Some(v), None) => v.to_str().map(Some).map_err(|_| ()),
        _ => Err(()),
    }
}

/// What the request asks beyond the file, when this side can answer it.
struct Asked {
    head: bool,
    range: Option<String>,
    if_range: Option<String>,
    if_none_match: Option<String>,
    if_modified_since: Option<i64>,
}

fn asked(req: &Request<Incoming>) -> Option<Asked> {
    let head = match *req.method() {
        Method::GET => false,
        Method::HEAD => true,
        _ => return None,
    };
    // An absolute-form target: its authority is the Host the backend
    // reads (proxy::target_host), so the backend decides.
    if crate::proxy::target_host(req.uri()).is_some() {
        return None;
    }
    let h = req.headers();
    let host = one(h, "host").ok()??;
    if !werk::ALLOWED_HOSTS.contains(&werk::host_only(host).as_str()) {
        return None;
    }
    if werk::foreign_origin(one(h, "origin").ok()?, one(h, "sec-fetch-site").ok()?) {
        return None;
    }
    // If-Range is answered here (werk::if_range_unchanged): a browser
    // resuming a video it holds part of sends it with every range.
    for name in ["if-match", "if-unmodified-since"] {
        if h.contains_key(name) {
            return None;
        }
    }
    let ims = match one(h, "if-modified-since").ok()? {
        Some(v) => Some(werk::parse_imf_date(v)?),
        None => None,
    };
    Some(Asked {
        head,
        range: one(h, "range").ok()?.map(str::to_string),
        if_range: one(h, "if-range").ok()?.map(str::to_string),
        if_none_match: one(h, "if-none-match").ok()?.map(str::to_string),
        if_modified_since: ims,
    })
}

/// scanner.in_roots: ``real`` (resolved already) inside one of the roots,
/// resolved, and not in that root's trash. Byte for byte, as Python's str
/// comparison of the same paths.
fn in_roots(real: &Path, roots: &[PathBuf]) -> bool {
    let real = real.as_os_str().as_bytes();
    for root in roots {
        let Ok(r) = std::fs::canonicalize(root) else { continue };
        let r = r.as_os_str().as_bytes();
        let mut base = r.strip_suffix(b"/").unwrap_or(r).to_vec();
        base.push(b'/');
        if real.starts_with(&base) {
            let mut trash = r.to_vec();
            if !trash.ends_with(b"/") {
                trash.push(b'/');
            }
            trash.extend_from_slice(TRASH_NAME.as_bytes());
            trash.push(b'/');
            return !real.starts_with(&trash);
        }
    }
    false
}

/// in_roots of a recorded path (realpath'd as os.path.realpath does for an
/// existing one); None when it cannot be resolved (the backend decides).
fn path_in_roots(path: &str, roots: &[PathBuf]) -> Option<bool> {
    let real = std::fs::canonicalize(path).ok()?;
    Some(in_roots(&real, roots))
}

/// A file opened and checked, with what its headers are made of.
struct Opened {
    file: File,
    size: u64,
    mtime: f64,
    mimetype: Option<&'static str>,
    name: String,
    etag: String,
}

/// app._send up to send_file: None for every case it answers otherwise.
fn open_checked(path: &str, sniff: bool, roots: Option<&[PathBuf]>) -> Option<Opened> {
    if path.is_empty() || path.contains('\0') {
        return None;
    }
    let file = std::fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NONBLOCK | libc::O_CLOEXEC)
        .open(path)
        .ok()?;
    let meta = file.metadata().ok()?;
    if !meta.file_type().is_file() {
        return None;
    }
    if let Some(roots) = roots {
        let fd = std::os::fd::AsRawFd::as_raw_fd(&file);
        let link = std::fs::read_link(format!("/proc/self/fd/{fd}")).ok()?;
        let real = std::fs::canonicalize(&link).ok()?;
        if !in_roots(&real, roots) {
            return None;
        }
    }
    let ext = werk::extension(path)?;
    let mimetype = if sniff && path.ends_with(".image") {
        let mut head = [0u8; 12];
        let mut got = 0;
        while got < head.len() {
            match file.read_at(&mut head[got..], got as u64) {
                Ok(0) => break,
                Ok(n) => got += n,
                Err(_) => return None,
            }
        }
        werk::sniff(&head[..got])
    } else {
        werk::type_of_ext(&ext)
    };
    let mtime = werk::st_mtime(meta.mtime(), meta.mtime_nsec());
    let etag = format!("{}-{}-{}", werk::py_float_repr(mtime)?, meta.size(), werk::adler32(path.as_bytes()));
    let name = Path::new(path).file_name().and_then(OsStr::to_str).unwrap_or("").to_string();
    Some(Opened { file, size: meta.size(), mtime, mimetype, name, etag })
}

/// thumbs._fresh: the thumbnail's mtime at least its source's (as floats,
/// as Python compares them).
fn fresh(out: &Path, src: &str) -> bool {
    let m = |p: &Path| std::fs::metadata(p).ok().map(|m| werk::st_mtime(m.mtime(), m.mtime_nsec()));
    matches!((m(out), m(Path::new(src))), (Some(a), Some(b)) if a >= b)
}

/// thumbs._cache_path.
fn thumb_path(data: &Path, media_path: &str) -> PathBuf {
    let key = sha1_smol::Sha1::from(media_path.as_bytes()).digest().to_string();
    data.join("thumbs").join(&key[..2]).join(format!("{key}.jpg"))
}

fn lookup(shared: &Shared, lib: &Library, route: Route) -> Option<Opened> {
    let db = lib.db.as_deref()?;
    match route {
        Route::Media(id) => {
            let row = shared.pool.row(db, id)?;
            open_checked(row.path.as_deref()?, false, Some(&lib.roots))
        }
        Route::Poster(id) => {
            let row = shared.pool.row(db, id)?;
            open_checked(row.poster.as_deref()?, true, Some(&lib.roots))
        }
        Route::Thumb(id) => {
            // Only one already made and up to date: making one is the backend's.
            let row = shared.pool.row(db, id)?;
            let path = row.path.as_deref().filter(|p| !p.is_empty())?;
            let poster = row.poster.as_deref().filter(|p| !p.is_empty());
            for p in std::iter::once(path).chain(poster) {
                if !path_in_roots(p, &lib.roots)? {
                    return None;
                }
            }
            let out = thumb_path(lib.data.as_deref()?, path);
            if !fresh(&out, poster.unwrap_or(path)) {
                return None;
            }
            open_checked(out.to_str()?, false, None)
        }
    }
}

fn hv(s: &str) -> Option<HeaderValue> {
    HeaderValue::from_str(s).ok()
}

/// The response send_file(conditional=True, max_age=3600) and app's
/// after_request make of ``f``, for what the request asks.
async fn respond(f: Opened, ask: Asked) -> Option<Resp> {
    let attachment = f.mimetype.is_none();
    let mut h = HeaderMap::new();
    h.insert("content-type", hv(f.mimetype.unwrap_or("application/octet-stream"))?);
    h.insert("content-disposition", hv(&werk::content_disposition(attachment, &f.name))?);
    let last_modified = f.mtime.floor() as i64;
    h.insert("last-modified", hv(&werk::http_date(last_modified)?)?);
    h.insert("cache-control", HeaderValue::from_static("public, max-age=3600"));
    h.insert("expires", hv(&werk::http_date(werk::now_secs() + MAX_AGE)?)?);
    h.insert("etag", hv(&format!("\"{}\"", f.etag))?);
    h.insert("accept-ranges", HeaderValue::from_static("bytes"));
    h.insert("x-content-type-options", HeaderValue::from_static("nosniff"));
    h.insert(
        "content-security-policy",
        HeaderValue::from_static("sandbox; default-src 'none'; frame-ancestors 'none'"),
    );
    h.insert("cross-origin-resource-policy", HeaderValue::from_static("same-origin"));
    h.insert("x-frame-options", HeaderValue::from_static("DENY"));

    // Werkzeug: a satisfiable range is a 206 whatever the validators say,
    // unless an If-Range no longer matches (then the whole file); else
    // If-None-Match (weak comparison) or If-Modified-Since may make it a 304.
    let range_applies = match (&ask.range, &ask.if_range) {
        (Some(_), Some(v)) if f.size > 0 => {
            werk::if_range_unchanged(v, ask.if_none_match.as_deref(), last_modified, &f.etag)?
        }
        _ => true,
    };
    let range = match (&ask.range, f.size) {
        (Some(r), size) if size > 0 && range_applies => Some(werk::simple_range(r, size)?),
        _ => None,
    };
    let (status, start, len) = match range {
        Some((start, stop)) => {
            h.insert("content-range", hv(&format!("bytes {}-{}/{}", start, stop - 1, f.size))?);
            (StatusCode::PARTIAL_CONTENT, start, stop - start)
        }
        None => {
            let mut unmodified = matches!(ask.if_modified_since, Some(ims) if last_modified <= ims);
            let inm = werk::parse_etags(ask.if_none_match.as_deref());
            if inm.any() {
                unmodified = inm.contains_weak(&f.etag);
            }
            if unmodified {
                for name in ["content-type", "content-length", "last-modified", "content-range"] {
                    h.remove(name);
                }
                let mut resp = Response::new(Empty::<Bytes>::new().map_err(|e| match e {}).boxed());
                *resp.status_mut() = StatusCode::NOT_MODIFIED;
                *resp.headers_mut() = h;
                return Some(resp);
            }
            (StatusCode::OK, 0, f.size)
        }
    };
    h.insert("content-length", hv(&len.to_string())?);
    let body = if ask.head || len == 0 {
        Empty::<Bytes>::new().map_err(|e| match e {}).boxed()
    } else {
        file_body(tokio::fs::File::from_std(f.file), start, len).await?
    };
    let mut resp = Response::new(body);
    *resp.status_mut() = status;
    *resp.headers_mut() = h;
    Some(resp)
}

/// ``len`` bytes from ``start``, read CHUNK at a time as the client takes them.
async fn file_body(mut file: tokio::fs::File, start: u64, len: u64) -> Option<crate::proxy::Body> {
    if start > 0 {
        file.seek(SeekFrom::Start(start)).await.ok()?;
    }
    let (tx, rx) = tokio::sync::mpsc::channel::<Result<Frame<Bytes>, BoxError>>(2);
    tokio::spawn(async move {
        let mut left = len;
        while left > 0 {
            let want = left.min(CHUNK as u64) as usize;
            let mut buf = BytesMut::zeroed(want);
            let mut got = 0;
            while got < want {
                match file.read(&mut buf[got..]).await {
                    Ok(0) => break,
                    Ok(n) => got += n,
                    Err(e) => {
                        let _ = tx.send(Err(Box::new(e))).await;
                        return;
                    }
                }
            }
            if got == 0 {
                // Shorter than it was: the client sees the length fall short.
                let _ = tx.send(Err("file shrank while it was sent".into())).await;
                return;
            }
            buf.truncate(got);
            left -= got as u64;
            if tx.send(Ok(Frame::data(buf.freeze()))).await.is_err() {
                return; // the client went away
            }
        }
    });
    Some(BodyExt::boxed(Chunks { rx }))
}

/// The reader task's chunks, as a response body.
struct Chunks {
    rx: tokio::sync::mpsc::Receiver<Result<Frame<Bytes>, BoxError>>,
}

impl hyper::body::Body for Chunks {
    type Data = Bytes;
    type Error = BoxError;
    fn poll_frame(
        mut self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
    ) -> std::task::Poll<Option<Result<Frame<Bytes>, BoxError>>> {
        self.rx.poll_recv(cx)
    }
}

/// The response for ``req`` when this side serves it, else None.
pub async fn try_serve(shared: &Arc<Shared>, lib: &Arc<Library>, req: &Request<Incoming>) -> Option<Resp> {
    let route = route(req.uri().path())?;
    let ask = asked(req)?;
    let (shared2, lib2) = (shared.clone(), lib.clone());
    let opened = tokio::task::spawn_blocking(move || lookup(&shared2, &lib2, route)).await.ok()??;
    respond(opened, ask).await
}
