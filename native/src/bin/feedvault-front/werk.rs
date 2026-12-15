//! What the backend's Flask and Werkzeug do with a file response, done the
//! same way here so a file served by the front has the same headers.
//!
//! Each helper answers None when it meets a case it does not reproduce
//! exactly (a header it would have to guess about): the request then goes
//! to the backend, which answers it as before. So a narrow helper costs
//! speed on a rare request, never a different answer.

use std::time::{Duration, SystemTime, UNIX_EPOCH};

pub const ALLOWED_HOSTS: [&str; 3] = ["localhost", "127.0.0.1", "[::1]"];

/// app._host_only.
pub fn host_only(host: &str) -> String {
    let host = host.trim().to_lowercase();
    if host.starts_with('[') {
        return format!("{}]", host.split(']').next().unwrap_or(""));
    }
    match host.rfind(':') {
        Some(i) => host[..i].to_string(),
        None => host,
    }
}

/// app._foreign_origin, from the request's Origin and Sec-Fetch-Site.
pub fn foreign_origin(origin: Option<&str>, fetch_site: Option<&str>) -> bool {
    if let Some(origin) = origin {
        let (scheme, host) = match origin.find("://") {
            Some(i) => (&origin[..i], &origin[i + 3..]),
            None => (origin, ""),
        };
        if scheme != "http" || !ALLOWED_HOSTS.contains(&host_only(host).as_str()) {
            return true;
        }
    }
    !matches!(fetch_site, None | Some("same-origin") | Some("none"))
}

/// Python's repr() of a float, for the shapes an mtime has (Werkzeug's ETag
/// holds os.stat's st_mtime as Python prints it).
pub fn py_float_repr(x: f64) -> Option<String> {
    if !x.is_finite() || x < 0.0 || (x != 0.0 && !(1e-4..1e16).contains(&x)) {
        return None; // scientific notation in Python: not reproduced
    }
    let s = format!("{x}");
    Some(if s.contains('.') { s } else { s + ".0" })
}

/// st_mtime as Python computes it: seconds + nanoseconds * 1e-9, in a double.
pub fn st_mtime(sec: i64, nsec: i64) -> f64 {
    sec as f64 + nsec as f64 * 1e-9
}

/// zlib.adler32.
pub fn adler32(data: &[u8]) -> u32 {
    let (mut a, mut b) = (1u32, 0u32);
    for chunk in data.chunks(5552) {
        for &x in chunk {
            a += x as u32;
            b += a;
        }
        a %= 65521;
        b %= 65521;
    }
    (b << 16) | a
}

/// email.utils.formatdate(t, usegmt=True) of a whole number of seconds.
pub fn http_date(secs: i64) -> Option<String> {
    // httpdate panics from the year 10000 on (an mtime can be set there).
    if !(0..253_402_300_800).contains(&secs) {
        return None;
    }
    Some(httpdate::fmt_http_date(UNIX_EPOCH + Duration::from_secs(secs as u64)))
}

/// An If-Modified-Since date, in seconds: only the IMF-fixdate form (what a
/// browser sends back from Last-Modified). Another form: None.
pub fn parse_imf_date(value: &str) -> Option<i64> {
    let t = httpdate::parse_http_date(value).ok()?;
    if httpdate::fmt_http_date(t) != value {
        return None;
    }
    Some(t.duration_since(UNIX_EPOCH).ok()?.as_secs() as i64)
}

pub fn now_secs() -> i64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0)
}

const TOKEN_CHARS: &[u8] = b"!#$%&'*+-.0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ^_`abcdefghijklmnopqrstuvwxyz|~";

/// werkzeug.http.quote_header_value.
fn quote_header_value(v: &str) -> String {
    if v.is_empty() {
        return "\"\"".into();
    }
    if v.bytes().all(|c| TOKEN_CHARS.contains(&c)) {
        return v.into();
    }
    format!("\"{}\"", v.replace('\\', "\\\\").replace('"', "\\\""))
}

/// urllib.parse.quote(s, safe="!#$&+-.^_`|~").
fn url_quote(s: &str) -> String {
    let mut out = String::new();
    for &c in s.as_bytes() {
        if c.is_ascii_alphanumeric() || b"_.-~!#$&+^`|".contains(&c) {
            out.push(c as char);
        } else {
            out.push_str(&format!("%{c:02X}"));
        }
    }
    out
}

/// send_file's Content-Disposition for ``name``.
pub fn content_disposition(attachment: bool, name: &str) -> String {
    use unicode_normalization::UnicodeNormalization;
    let kind = if attachment { "attachment" } else { "inline" };
    if name.is_ascii() {
        return format!("{kind}; filename={}", quote_header_value(name));
    }
    let simple: String = name.nfkd().filter(|c| c.is_ascii()).collect();
    format!("{kind}; filename={}; filename*=UTF-8''{}", quote_header_value(&simple), url_quote(name))
}

/// os.path.splitext(path)[1][1:].lower(), for an ASCII extension; None when
/// it is not ASCII (Python's lower() of it is not reproduced).
pub fn extension(path: &str) -> Option<String> {
    let sep = path.rfind('/').map(|i| i as isize).unwrap_or(-1);
    let dot = match path.rfind('.') {
        Some(d) if d as isize > sep => d,
        _ => return Some(String::new()),
    };
    // Leading dots of the name do not start an extension.
    let name_start = (sep + 1) as usize;
    if path[name_start..dot].bytes().all(|c| c == b'.') {
        return Some(String::new());
    }
    let ext = &path[dot + 1..];
    ext.is_ascii().then(|| ext.to_ascii_lowercase())
}

/// app._TYPES.
pub fn type_of_ext(ext: &str) -> Option<&'static str> {
    Some(match ext {
        "jpg" | "jpeg" => "image/jpeg",
        "png" => "image/png",
        "webp" => "image/webp",
        "gif" => "image/gif",
        "heic" => "image/heic",
        "avif" => "image/avif",
        "mp4" | "m4v" => "video/mp4",
        "mov" => "video/quicktime",
        "webm" => "video/webm",
        "mkv" => "video/x-matroska",
        "m4a" => "audio/mp4",
        "mp3" => "audio/mpeg",
        "opus" | "ogg" | "oga" => "audio/ogg",
        "wav" => "audio/wav",
        "flac" => "audio/flac",
        "aac" => "audio/aac",
        _ => return None,
    })
}

/// app._sniff, from a file's first 12 bytes.
pub fn sniff(head: &[u8]) -> Option<&'static str> {
    let magic: [(&[u8], &str); 4] =
        [(b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG", "image/png"), (b"RIFF", "image/webp"), (b"GIF8", "image/gif")];
    for (m, t) in magic {
        if head.starts_with(m) && (t != "image/webp" || head.get(8..12) == Some(b"WEBP")) {
            return Some(t);
        }
    }
    None
}

/// werkzeug.http.parse_etags: (star, strong, weak).
pub struct ETags {
    pub star: bool,
    pub strong: Vec<String>,
    pub weak: Vec<String>,
}

impl ETags {
    pub fn any(&self) -> bool {
        self.star || !self.strong.is_empty() || !self.weak.is_empty()
    }
    pub fn contains_weak(&self, tag: &str) -> bool {
        self.star || self.strong.iter().any(|t| t == tag) || self.weak.iter().any(|t| t == tag)
    }
}

/// One match of Werkzeug's _etag_re at ``pos``: (weak, tag, end).
fn etag_at(v: &[u8], pos: usize) -> Option<(bool, String, usize)> {
    let mut p = pos;
    while p < v.len() && (v[p] == b' ' || v[p] == b'\t') {
        p += 1;
    }
    let tail = |mut q: usize| {
        while q < v.len() && (v[q] == b' ' || v[q] == b'\t') {
            q += 1;
        }
        if q == v.len() {
            Some(q)
        } else if v[q] == b',' {
            Some(q + 1)
        } else {
            None
        }
    };
    let body = |q: usize| -> Option<(String, usize)> {
        if q < v.len() && v[q] == b'"' {
            let close = v[q + 1..].iter().position(|&c| c == b'"')? + q + 1;
            let end = tail(close + 1)?;
            return Some((String::from_utf8_lossy(&v[q + 1..close]).into_owned(), end));
        }
        let mut e = q;
        while e < v.len() && !matches!(v[e], b'"' | b' ' | b'\t' | b',') {
            e += 1;
        }
        if e == q {
            return None;
        }
        Some((String::from_utf8_lossy(&v[q..e]).into_owned(), tail(e)?))
    };
    if v.len() >= p + 2 && (v[p] == b'W' || v[p] == b'w') && v[p + 1] == b'/' {
        if let Some((tag, end)) = body(p + 2) {
            return Some((true, tag, end));
        }
    }
    body(p).map(|(tag, end)| (false, tag, end))
}

pub fn parse_etags(value: Option<&str>) -> ETags {
    let mut out = ETags { star: false, strong: vec![], weak: vec![] };
    let Some(value) = value.filter(|v| !v.is_empty()) else { return out };
    if value == "*" {
        out.star = true;
        return out;
    }
    let v = value.as_bytes();
    let mut pos = 0;
    loop {
        match etag_at(v, pos) {
            Some((weak, tag, end)) => {
                if weak {
                    out.weak.push(tag)
                } else {
                    out.strong.push(tag)
                }
                pos = end;
            }
            None => match v[pos.min(v.len())..].iter().position(|&c| c == b',') {
                Some(i) => pos = pos + i + 1,
                None => break,
            },
        }
    }
    out
}

/// Whether a Range request's If-Range still matches the file, as Werkzeug's
/// is_resource_modified(ignore_if_range=False) has it (send_file then
/// answers the range; else the whole file): an entity tag (quoted, W/
/// dropped) compared as text with the file's, or an IMF-fixdate the
/// Last-Modified is not after, If-None-Match (weak comparison) deciding
/// instead when there is one. None for any other form (the backend's).
/// ``etag``: the file's, unquoted; ``if_none_match``: the request's.
pub fn if_range_unchanged(value: &str, if_none_match: Option<&str>, last_modified: i64, etag: &str) -> Option<bool> {
    let tag = value.strip_prefix("W/").or_else(|| value.strip_prefix("w/")).unwrap_or(value);
    if let Some(inner) = tag.strip_prefix('"').and_then(|t| t.strip_suffix('"')) {
        // Only tags of send_file's own alphabet: nothing Python could read as a date.
        if inner.is_empty() || !inner.bytes().all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c)) {
            return None;
        }
        return Some(inner == etag);
    }
    let date = parse_imf_date(value)?;
    let inm = parse_etags(if_none_match);
    Some(if inm.any() { inm.contains_weak(etag) } else { last_modified <= date })
}

/// A Range header Werkzeug would satisfy, as (start, stop): only one
/// range of the simple forms ``bytes=A-B``, ``bytes=A-`` and ``bytes=-N``.
/// None for anything else (a 416, several ranges, spaces): the backend's.
pub fn simple_range(value: &str, length: u64) -> Option<(u64, u64)> {
    let spec = value.strip_prefix("bytes=")?;
    let digits = |s: &str| -> Option<u64> {
        if s.is_empty() || !s.bytes().all(|c| c.is_ascii_digit()) {
            return None;
        }
        s.parse().ok()
    };
    let (start, end) = if let Some(n) = spec.strip_prefix('-') {
        let n = digits(n)?;
        if n == 0 || n > length {
            return None;
        }
        (length - n, length)
    } else {
        let (a, b) = spec.split_once('-')?;
        let a = digits(a)?;
        let end = if b.is_empty() { length } else { digits(b)?.checked_add(1)? };
        if a >= end {
            return None;
        }
        (a, end)
    };
    if start >= end || start >= length {
        return None;
    }
    Some((start, end.min(length)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn floats_print_as_python() {
        assert_eq!(py_float_repr(1700000000.0).unwrap(), "1700000000.0");
        assert_eq!(py_float_repr(1700000000.25).unwrap(), "1700000000.25");
        assert_eq!(py_float_repr(st_mtime(1733000000, 123456789)).unwrap(), "1733000000.1234567");
        assert!(py_float_repr(1e-5).is_none());
    }

    #[test]
    fn adler_is_zlibs() {
        assert_eq!(adler32(b"Wikipedia"), 0x11E60398);
        assert_eq!(adler32(b""), 1);
    }

    #[test]
    fn hosts_and_origins() {
        assert_eq!(host_only("LocalHost:3380"), "localhost");
        assert_eq!(host_only("[::1]:80"), "[::1]");
        assert!(!foreign_origin(Some("http://127.0.0.1:5"), Some("same-origin")));
        assert!(foreign_origin(Some("https://localhost"), None));
        assert!(foreign_origin(None, Some("cross-site")));
        assert!(!foreign_origin(None, None));
    }

    #[test]
    fn etags_parse_as_werkzeug() {
        let e = parse_etags(Some("W/\"a\", \"b\" , c,,  \"d"));
        assert_eq!(e.weak, vec!["a"]);
        assert_eq!(e.strong, vec!["b", "c"]);
        assert!(parse_etags(Some("*")).star);
    }

    #[test]
    fn ranges() {
        assert_eq!(simple_range("bytes=0-", 10), Some((0, 10)));
        assert_eq!(simple_range("bytes=2-4", 10), Some((2, 5)));
        assert_eq!(simple_range("bytes=2-40", 10), Some((2, 10)));
        assert_eq!(simple_range("bytes=-3", 10), Some((7, 10)));
        assert_eq!(simple_range("bytes=-0", 10), None);
        assert_eq!(simple_range("bytes=10-", 10), None);
        assert_eq!(simple_range("bytes=0-1,3-4", 10), None);
        assert_eq!(simple_range("bytes= 0-1", 10), None);
    }

    #[test]
    fn if_range_as_werkzeug() {
        let lm = 1_700_000_000;
        let date = "Tue, 14 Nov 2023 22:13:20 GMT"; // lm
        assert_eq!(if_range_unchanged("\"1.5-3-9\"", None, lm, "1.5-3-9"), Some(true));
        assert_eq!(if_range_unchanged("W/\"1.5-3-9\"", None, lm, "1.5-3-9"), Some(true));
        assert_eq!(if_range_unchanged("\"1.5-3-8\"", None, lm, "1.5-3-9"), Some(false));
        assert_eq!(if_range_unchanged(date, None, lm, "e"), Some(true));
        assert_eq!(if_range_unchanged(date, None, lm + 1, "e"), Some(false));
        assert_eq!(if_range_unchanged(date, Some("\"x\""), lm, "e"), Some(false));
        assert_eq!(if_range_unchanged(date, Some("W/\"e\""), lm + 1, "e"), Some(true));
        for odd in ["", "\"\"", "1.5-3-9", "\"a b\"", "\"a,b\"", "Tue, 14 Nov 2023 22:13:20 +0000"] {
            assert_eq!(if_range_unchanged(odd, None, lm, "1.5-3-9"), None, "{odd}");
        }
    }

    #[test]
    fn dates_past_year_9999_are_not_printed() {
        assert_eq!(http_date(0).unwrap(), "Thu, 01 Jan 1970 00:00:00 GMT");
        assert_eq!(http_date(253_402_300_799).unwrap(), "Fri, 31 Dec 9999 23:59:59 GMT");
        assert_eq!(http_date(253_402_300_800), None);
        assert_eq!(http_date(i64::MAX), None);
        assert_eq!(http_date(-1), None);
    }

    #[test]
    fn extensions() {
        assert_eq!(extension("/a/b.MP4").unwrap(), "mp4");
        assert_eq!(extension("/a/.jpg").unwrap(), "");
        assert_eq!(extension("/a.b/c").unwrap(), "");
        assert_eq!(extension("/a/..x.png").unwrap(), "png");
    }
}
