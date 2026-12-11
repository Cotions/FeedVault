//! The read-only API routes the pages ask most, answered here straight from
//! SQLite (api_posts.rs, api_accounts.rs) instead of waiting for Python's
//! lock: GET /api/posts, /api/posts/summary, /api/posts/<platform>/<id>,
//! /api/stats, /api/authors, /api/new, /api/people, /api/tags,
//! /api/collections and /api/collections/<id> (api_people.rs), and
//! /api/storage (api_storage.rs).
//!
//! The answer is the one app.py gives, byte for byte: the same JSON
//! (api_json.rs), the same ETag (the SHA-1 of the body, weak), 304 for a
//! matching If-None-Match, gzip from 1024 bytes for a client that takes it
//! (zlib's own output at level 1, as Python's gzip.compress makes it), and
//! the same headers (no-cache, Vary, the frame rules).
//!
//! Anything this side is not sure of goes to the backend as before:
//! another method, a request the backend's checks would refuse (a foreign
//! Host or Origin, no X-FeedVault), a header beyond If-None-Match and a
//! plain Accept-Encoding, odd parameters (api_posts::filters), and any
//! error. The cache never outlives a write (api_db.rs).

use std::sync::Arc;

use bytes::Bytes;
use http_body_util::{BodyExt, Full};
use hyper::body::Incoming;
use hyper::header::HeaderValue;
use hyper::{Method, Request, Response, StatusCode};

use crate::api_db::{ApiDb, Bail, R};
use crate::api_json::{dumps, obj, J};
use crate::api_posts::Env;
use crate::proxy::Resp;
use crate::werk;
use crate::{Library, Shared};

const GZIP_MIN: usize = 1024; // app.GZIP_MIN
const GZIP_LEVEL: u32 = 1; // app.GZIP_LEVEL

/// The query string as Werkzeug's request.args reads it.
pub struct Query(Vec<(String, String)>);

impl Query {
    /// The first value of ``name`` (request.args.get).
    pub fn get(&self, name: &str) -> Option<&str> {
        self.0.iter().find(|(k, _)| k == name).map(|(_, v)| v.as_str())
    }

    /// Every value of ``name`` (request.args.getlist).
    pub fn get_all<'a>(&'a self, name: &'a str) -> impl Iterator<Item = &'a str> + 'a {
        self.0.iter().filter(move |(k, _)| k == name).map(|(_, v)| v.as_str())
    }
}

fn hex(c: u8) -> Option<u8> {
    match c {
        b'0'..=b'9' => Some(c - b'0'),
        b'a'..=b'f' => Some(c - b'a' + 10),
        b'A'..=b'F' => Some(c - b'A' + 10),
        _ => None,
    }
}

/// %XX and (in a query) + decoded; None for a malformed escape or text
/// that is not UTF-8 (Werkzeug's replacement characters: the backend's).
fn unquote(s: &str, plus: bool) -> Option<String> {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        match b[i] {
            b'%' => {
                let (h, l) = (hex(*b.get(i + 1)?)?, hex(*b.get(i + 2)?)?);
                out.push(h << 4 | l);
                i += 3;
            }
            b'+' if plus => {
                out.push(b' ');
                i += 1;
            }
            c => {
                out.push(c);
                i += 1;
            }
        }
    }
    String::from_utf8(out).ok()
}

/// urllib.parse.parse_qsl(keep_blank_values=True), for plain queries.
fn parse_query(q: Option<&str>) -> Option<Query> {
    let mut out = vec![];
    for part in q.unwrap_or("").split('&') {
        if part.is_empty() {
            continue;
        }
        let (k, v) = part.split_once('=').unwrap_or((part, ""));
        out.push((unquote(k, true)?, unquote(v, true)?));
    }
    Some(Query(out))
}

enum Route {
    Posts,
    Summary,
    Post(String, String),
    Stats,
    Authors,
    New,
    People,
    Tags,
    Collections,
    Collection(i64),
    Storage,
}

fn route(path: &str) -> Option<Route> {
    Some(match path {
        "/api/posts" => Route::Posts,
        "/api/posts/summary" => Route::Summary,
        "/api/stats" => Route::Stats,
        "/api/authors" => Route::Authors,
        "/api/new" => Route::New,
        "/api/people" => Route::People,
        "/api/tags" => Route::Tags,
        "/api/collections" => Route::Collections,
        "/api/storage" => Route::Storage,
        _ if path.starts_with("/api/collections/") => {
            // <int:cid>: ASCII digits only here (Werkzeug's \d takes any
            // decimal digit), and a number SQLite can hold.
            let id = path.strip_prefix("/api/collections/")?;
            let digits = id.trim_start_matches('0');
            if id.is_empty() || !id.bytes().all(|c| c.is_ascii_digit()) || digits.len() > 15 {
                return None;
            }
            Route::Collection(digits.parse().unwrap_or(0))
        }
        _ => {
            // /api/posts/<platform>/<post_id>: two segments, neither empty
            // nor an escaped slash (Werkzeug would route that elsewhere).
            let rest = path.strip_prefix("/api/posts/")?;
            let (p, id) = rest.split_once('/')?;
            if p.is_empty() || id.is_empty() || id.contains('/') {
                return None;
            }
            let (p, id) = (unquote(p, false)?, unquote(id, false)?);
            if p.contains('/') || id.contains('/') {
                return None;
            }
            Route::Post(p, id)
        }
    })
}

/// One request header as text, when there is at most one.
fn one<'a>(req: &'a Request<Incoming>, name: &str) -> Result<Option<&'a str>, ()> {
    let mut it = req.headers().get_all(name).iter();
    match (it.next(), it.next()) {
        (None, _) => Ok(None),
        (Some(v), None) => v.to_str().map(Some).map_err(|_| ()),
        _ => Err(()),
    }
}

/// request.accept_encodings["gzip"] > 0, for a plain Accept-Encoding
/// (names and q values); None for anything else.
fn takes_gzip(value: Option<&str>) -> Option<bool> {
    let Some(value) = value else { return Some(false) };
    let mut best: Option<(f64, bool)> = None; // (q, specific) of the match taken
    for item in value.split(',') {
        let item = item.trim_matches([' ', '\t']);
        if item.is_empty() {
            continue;
        }
        let mut parts = item.split(';');
        let name = parts.next()?.trim_matches([' ', '\t']);
        if name.is_empty()
            || !name
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'*')
        {
            return None;
        }
        let mut q = 1.0;
        for p in parts {
            let (k, v) = p.trim_matches([' ', '\t']).split_once('=')?;
            if k != "q" {
                return None;
            }
            // Werkzeug's _q_value_re: 0(.ddd)? or 1(.000)?
            let ok = match v.split_once('.') {
                None => v == "0" || v == "1",
                Some((i, f)) => {
                    (i == "0" || i == "1")
                        && f.len() <= 3
                        && f.bytes().all(|c| c.is_ascii_digit())
                        && (i == "0" || f.bytes().all(|c| c == b'0'))
                }
            };
            if !ok {
                return None;
            }
            q = v.parse().ok()?;
        }
        // Werkzeug sorts by (specific, q), highest first and stably, and
        // takes the first match: a gzip item's best q, else a *'s.
        if name == "*" || name.eq_ignore_ascii_case("gzip") {
            let cand = (name != "*", q);
            if best.map_or(true, |b| (cand.0, cand.1) > (b.1, b.0)) {
                best = Some((cand.1, cand.0));
            }
        }
    }
    Some(best.map_or(false, |(q, _)| q > 0.0))
}

/// What the request asks beyond the route, when this side can answer it:
/// (If-None-Match, gzip).
fn asked(req: &Request<Incoming>) -> Option<(Option<String>, bool)> {
    if req.method() != Method::GET {
        return None;
    }
    // An absolute-form target: its authority is the Host the backend
    // reads (proxy::target_host), so the backend decides.
    if crate::proxy::target_host(req.uri()).is_some() {
        return None;
    }
    let host = one(req, "host").ok()??;
    if !werk::ALLOWED_HOSTS.contains(&werk::host_only(host).as_str()) {
        return None;
    }
    // Present and not empty, once (app._origin_guard).
    if one(req, "x-feedvault").ok()?.map_or(true, str::is_empty) {
        return None;
    }
    if werk::foreign_origin(one(req, "origin").ok()?, one(req, "sec-fetch-site").ok()?) {
        return None;
    }
    let h = req.headers();
    for name in [
        "if-match",
        "if-unmodified-since",
        "if-modified-since",
        "if-range",
        "range",
        "content-length",
        "transfer-encoding",
    ] {
        if h.contains_key(name) {
            return None;
        }
    }
    let inm = one(req, "if-none-match").ok()?.map(str::to_string);
    let gzip = takes_gzip(one(req, "accept-encoding").ok()?)?;
    Some((inm, gzip))
}

/// The handler's answer: a JSON body and its status (200, or the 404 of a
/// post that is not there).
fn answer(api: &ApiDb, lib: &Library, route: &Route, query: &Query) -> R<(StatusCode, J)> {
    let db = lib.db.as_deref().ok_or(Bail)?;
    let r = api.reader(db)?;
    let env = Env {
        ffmpeg: lib.ffmpeg,
        unicode: lib.unicode.as_deref() == Some(crate::pyuni::VERSION),
    };
    let ok = |j: J| Ok((StatusCode::OK, j));
    match route {
        Route::Posts => ok(crate::api_posts::list_posts(api, &r, query, env)?),
        Route::Summary => ok(crate::api_posts::posts_summary(api, &r, query, env)?),
        Route::Stats => ok(crate::api_posts::stats(
            api,
            &r,
            crate::api_posts::person_arg(query, "person"),
        )?),
        Route::Authors => ok(crate::api_accounts::authors(api, &r)?),
        Route::New => ok(crate::api_accounts::new_posts(api, &r)?),
        Route::People => ok(crate::api_people::people(api, &r, query)?),
        Route::Tags => ok(crate::api_people::tags(api, &r)?),
        Route::Collections => ok(crate::api_people::collections(api, &r, env)?),
        Route::Storage => ok(crate::api_storage::storage(api, &r, lib, query, env)?),
        Route::Collection(cid) => match crate::api_people::collection(&r, *cid, query, env)? {
            Some(j) => ok(j),
            None => Ok((
                StatusCode::NOT_FOUND,
                obj([("ok", J::Bool(false)), ("error", "no such collection".into())]),
            )),
        },
        Route::Post(p, id) => match crate::api_posts::get_post(&r, p, id, env)? {
            Some(mut j) => {
                let person = crate::api_accounts::author_person(api, &r, &j)?;
                j.set("person", person);
                ok(j)
            }
            None => Ok((
                StatusCode::NOT_FOUND,
                obj([("ok", J::Bool(false)), ("error", "not found".into())]),
            )),
        },
    }
}

/// gzip.compress(data, compresslevel=1, mtime=0): zlib's gzip stream.
fn gzip(data: &[u8]) -> Option<Vec<u8>> {
    use flate2::{Compress, Compression, FlushCompress, Status};
    let mut c = Compress::new_gzip(Compression::new(GZIP_LEVEL), 15);
    let mut out = Vec::with_capacity(data.len() / 4 + 64);
    loop {
        out.reserve(64 * 1024);
        let before = c.total_in() as usize;
        match c.compress_vec(&data[before..], &mut out, FlushCompress::Finish).ok()? {
            Status::StreamEnd => return Some(out),
            Status::Ok | Status::BufError => continue,
        }
    }
}

fn hv(s: &str) -> Option<HeaderValue> {
    HeaderValue::from_str(s).ok()
}

/// The response app.py's after_request hooks make of a JSON body.
fn respond(status: StatusCode, body: Vec<u8>, inm: Option<&str>, takes_gzip: bool) -> Option<Resp> {
    let mut b = Response::builder()
        .header("x-frame-options", "DENY")
        .header("content-security-policy", "frame-ancestors 'none'; font-src 'self'");
    if status == StatusCode::OK {
        let tag = sha1_smol::Sha1::from(&body).digest().to_string();
        b = b
            .header("cache-control", "no-cache")
            .header("etag", hv(&format!("W/\"{tag}\""))?);
        let wanted = werk::parse_etags(inm);
        if wanted.any() && wanted.contains_weak(&tag) {
            return b
                .status(StatusCode::NOT_MODIFIED)
                .body(Full::new(Bytes::new()).map_err(|e| match e {}).boxed())
                .ok();
        }
    }
    b = b
        .status(status)
        .header("content-type", "application/json")
        .header("vary", "Accept-Encoding");
    let body = if takes_gzip && body.len() >= GZIP_MIN {
        b = b.header("content-encoding", "gzip");
        gzip(&body)?
    } else {
        body
    };
    b.header("content-length", body.len().to_string())
        .body(Full::new(Bytes::from(body)).map_err(|e| match e {}).boxed())
        .ok()
}

/// The response for ``req`` when this side answers it, else None.
pub async fn try_serve(shared: &Arc<Shared>, lib: &Arc<Library>, req: &Request<Incoming>) -> Option<Resp> {
    let route = route(req.uri().path())?;
    let (inm, gz) = asked(req)?;
    let query = parse_query(req.uri().query())?;
    let (shared2, lib2) = (shared.clone(), lib.clone());
    let (status, body) = tokio::task::spawn_blocking(move || {
        let (status, j) = answer(&shared2.api, &lib2, &route, &query).ok()?;
        Some((status, dumps(&j).ok()?))
    })
    .await
    .ok()??;
    respond(status, body, inm.as_deref(), gz)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accept_encoding_as_werkzeug_reads_it() {
        for (v, want) in [
            (None, Some(false)),
            (Some("gzip"), Some(true)),
            (Some("gzip, deflate, br"), Some(true)),
            (Some("gzip;q=0"), Some(false)),
            (Some("*"), Some(true)),
            (Some("*;q=0, gzip"), Some(true)),
            (Some("gzip;q=0, *"), Some(false)),
            (Some("identity"), Some(false)),
            (Some("GZIP;q=0.5"), Some(true)),
            (Some("gzip;level=1"), None),
            (Some("gzip;q=2"), None),
        ] {
            assert_eq!(takes_gzip(v), want, "{v:?}");
        }
    }

    #[test]
    fn queries_as_parse_qsl_reads_them() {
        let q = parse_query(Some("a=1&tag=x+y&tag=%C3%A9&&b&c=")).unwrap();
        assert_eq!(q.get("a"), Some("1"));
        assert_eq!(q.get_all("tag").collect::<Vec<_>>(), vec!["x y", "é"]);
        assert_eq!((q.get("b"), q.get("c"), q.get("d")), (Some(""), Some(""), None));
        assert!(parse_query(Some("a=%ZZ")).is_none());
        assert!(parse_query(Some("a=%FF")).is_none());
    }

    #[test]
    fn gzip_as_python_makes_it() {
        // gzip.compress(b"hello hello hello", compresslevel=1, mtime=0) on zlib 1.3.
        let out = gzip(b"hello hello hello").unwrap();
        assert_eq!(&out[..10], &[0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 4, 3]);
    }
}
