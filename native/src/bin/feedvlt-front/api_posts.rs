//! /api/posts, /api/posts/summary, /api/posts/<platform>/<post_id> and
//! /api/stats, as backend/db.py answers them (list_posts, post_summary,
//! get_post with trash.post_size, stats): the same SQL, the same shapes.
//! The filters this side does not read exactly as Python would (odd
//! numbers; search text beyond ASCII when the backend's Unicode database
//! is not pyuni.rs's) are refused here (Bail), and the backend answers those.

use rusqlite::types::Value;
use rusqlite::{params_from_iter, Row};

use crate::api::Query;
use crate::api_db::{col, ApiDb, Bail, Reader, R};
use crate::api_json::{loads, obj, J};

// ---------------------------------------------------------------------------
// SQL, as in db.py
// ---------------------------------------------------------------------------

const FROM: &str = "FROM posts p LEFT JOIN decisions d ON d.post_id = p.id";
const POSTS: &str = "FROM posts p";
const TAGGED: &str = "FROM (SELECT DISTINCT post_id FROM post_tags) t CROSS JOIN posts p ON p.id = t.post_id \
                      LEFT JOIN decisions d ON d.post_id = p.id";
// The columns of p.* that summary() reads, and the decision (db._SELECT).
pub(crate) const SELECT: &str = "SELECT p.id, p.platform, p.post_id, p.url, p.kind, p.author_id, p.author_handle, \
                      p.author_name, p.posted_at, p.saved_at, p.text, p.likes, p.comments, p.views, p.missing, \
                      d.decision AS decision, p.location, p.album, p.hashtags, p.tool, p.tool_version, p.meta_path \
                      FROM posts p LEFT JOIN decisions d ON d.post_id = p.id";

pub(crate) const PERSON_ACCOUNTS: &str = "
    SELECT platform, author_id FROM person_accounts WHERE person_id = ?
    UNION SELECT a.platform, a.alias_id FROM account_aliases a JOIN person_accounts pa
      ON pa.platform = a.platform AND pa.author_id = a.author_id WHERE pa.person_id = ?
    UNION SELECT a.platform, a.author_id FROM account_aliases a JOIN person_accounts pa
      ON pa.platform = a.platform AND pa.author_id = a.alias_id WHERE pa.person_id = ?";

pub const NEW: &str = "p.first_seen > COALESCE((SELECT MIN(at) FROM (SELECT at FROM seen_at WHERE id = 1 \
     UNION ALL SELECT at FROM seen_marks WHERE at < (SELECT at FROM seen_at WHERE id = 1))), \
     9223372036854775807) \
     AND p.first_seen > COALESCE((SELECT s.at FROM seen_marks s \
     WHERE s.platform = p.platform AND s.author_id = p.author_id), \
     (SELECT at FROM seen_at WHERE id = 1), 9223372036854775807) \
     AND NOT EXISTS (SELECT 1 FROM decisions sd WHERE sd.post_id = p.id)";

/// db._flagged("muted_people", "muted_accounts"): db.MUTED.
pub const MUTED: &str = "
    SELECT platform, author_id FROM muted_accounts
    UNION SELECT a.platform, a.alias_id FROM account_aliases a JOIN muted_accounts m
      ON m.platform = a.platform AND m.author_id = a.author_id
    UNION SELECT a.platform, a.author_id FROM account_aliases a JOIN muted_accounts m
      ON m.platform = a.platform AND m.author_id = a.alias_id
    UNION SELECT pa.platform, pa.author_id FROM person_accounts pa JOIN muted_people m ON m.person_id = pa.person_id
    UNION SELECT a.platform, a.alias_id FROM account_aliases a JOIN person_accounts pa
      ON pa.platform = a.platform AND pa.author_id = a.author_id JOIN muted_people m ON m.person_id = pa.person_id
    UNION SELECT a.platform, a.author_id FROM account_aliases a JOIN person_accounts pa
      ON pa.platform = a.platform AND pa.author_id = a.alias_id JOIN muted_people m ON m.person_id = pa.person_id";

fn new_unmuted() -> String {
    format!("{NEW} AND (p.author_id IS NULL OR (p.platform, p.author_id) NOT IN ({MUTED}))")
}

const NOTIFIED: &str = "p.first_seen BETWEEN (SELECT seen_from FROM notifications WHERE id = ?) \
     AND (SELECT seen_to FROM notifications WHERE id = ?) \
     AND substr(p.meta_path, 1, length((SELECT folder FROM notifications WHERE id = ?)) + 1) \
     = (SELECT folder FROM notifications WHERE id = ?) || '/'";

// ---------------------------------------------------------------------------
// Parameters, as app._post_filters reads them
// ---------------------------------------------------------------------------

#[derive(Default, Debug)]
pub struct Filters {
    q: Option<String>,
    platform: Option<String>,
    author: Option<String>,
    kind: Option<String>,
    review: Option<&'static str>,
    tags: Vec<String>,
    untagged: bool,
    person: Option<i64>,
    new: bool,
    collection: Option<i64>,
    notification: Option<i64>,
}

/// app._person_arg: an id, None when absent or empty, -1 (nobody) when it
/// cannot be one.
pub fn person_arg(q: &Query, name: &str) -> Option<i64> {
    let v = q.get(name)?;
    if v.is_empty() {
        return None;
    }
    Some(if v.len() < 16 && v.bytes().all(|c| c.is_ascii_digit()) {
        v.parse().unwrap()
    } else {
        -1
    })
}

/// Python's str.isspace() (str.split, str.strip, the regexes' \s).
pub fn py_space(c: char) -> bool {
    if c.is_ascii() {
        matches!(c, '\t' | '\n' | '\u{b}' | '\u{c}' | '\r' | '\u{1c}'..='\u{1f}' | ' ')
    } else {
        crate::pyuni::SPACE.contains(&c)
    }
}

/// Python's str.isalnum() of one character.
fn py_alnum(c: char) -> bool {
    if c.is_ascii() {
        return c.is_ascii_alphanumeric();
    }
    let c = c as u32;
    let t = crate::pyuni::ALNUM;
    let i = t.partition_point(|&(_, hi)| hi < c);
    i < t.len() && t[i].0 <= c
}

/// str.split().
pub fn py_split(s: &str) -> Vec<&str> {
    s.split(py_space).filter(|w| !w.is_empty()).collect()
}

/// str.strip().
pub fn py_strip(s: &str) -> &str {
    s.trim_matches(py_space)
}

/// ``unicode``: Python's Unicode database is the one of pyuni.rs (the
/// backend said so), so search text beyond ASCII reads the same here.
pub fn filters(q: &Query, unicode: bool) -> R<Filters> {
    let text = q.get("q").unwrap_or("");
    // Beyond ASCII, str.isalnum() follows Python's Unicode database: only
    // read here when it is pyuni.rs's.
    if !unicode && !text.is_ascii() {
        return Err(Bail);
    }
    let text = py_strip(text);
    let opt = |name: &str| q.get(name).filter(|v| !v.is_empty()).map(str::to_string);
    let mut tags = vec![];
    for t in q.get_all("tag") {
        if !unicode && t.chars().any(|c| !c.is_ascii() && py_space(c)) {
            return Err(Bail);
        }
        let words = py_split(t);
        if !words.is_empty() {
            tags.push(words.join(" "));
        }
    }
    Ok(Filters {
        q: (!text.is_empty()).then(|| text.to_string()),
        platform: opt("platform"),
        author: opt("author"),
        kind: opt("kind"),
        review: match q.get("review") {
            Some("unreviewed") => Some("unreviewed"),
            Some("kept") => Some("kept"),
            _ => None,
        },
        tags,
        untagged: q.get("untagged") == Some("1"),
        person: person_arg(q, "person"),
        new: q.get("new") == Some("1"),
        collection: person_arg(q, "collection"),
        notification: person_arg(q, "notification"),
    })
}

/// app._int_arg, for the plain integers a page sends; Bail on the forms
/// Python's int() reads and this does not (spaces, underscores, other digits).
pub fn int_arg(q: &Query, name: &str, default: i64, lo: i64, hi: i64) -> R<i64> {
    let Some(v) = q.get(name) else { return Ok(default) };
    let digits = v.strip_prefix(['+', '-']).unwrap_or(v);
    let v: i64 = if v.is_empty() {
        default // int("") fails: the default
    } else if !digits.is_empty() && digits.bytes().all(|c| c.is_ascii_digit()) {
        if digits.trim_start_matches('0').len() > 18 {
            if v.starts_with('-') {
                i64::MIN
            } else {
                i64::MAX
            }
        } else {
            let n: i64 = digits.trim_start_matches('0').parse().unwrap_or(0);
            if v.starts_with('-') {
                -n
            } else {
                n
            }
        }
    } else if v
        .chars()
        .all(|c| c.is_ascii_graphic() && !c.is_ascii_digit() && c != '_')
    {
        default // no digit at all: not a number for Python either
    } else {
        return Err(Bail);
    };
    Ok(v.clamp(lo, hi))
}

// ---------------------------------------------------------------------------
// The search box (db.parse_search, db.fts_query), plain ASCII only
// ---------------------------------------------------------------------------

/// db._TAG_TERM's letters, re.IGNORECASE: "tag:" (only ASCII folds to them).
fn is_tag(c: &[char]) -> bool {
    c.len() >= 4
        && c[0].eq_ignore_ascii_case(&'t')
        && c[1].eq_ignore_ascii_case(&'a')
        && c[2].eq_ignore_ascii_case(&'g')
        && c[3] == ':'
}

/// db._IS_NEW's letters, re.IGNORECASE: Python's re also takes İ and ı for
/// i, and ſ for s.
fn is_is_new(c: &[char]) -> bool {
    c.len() >= 6
        && matches!(c[0], 'i' | 'I' | '\u{130}' | '\u{131}')
        && matches!(c[1], 's' | 'S' | '\u{17f}')
        && c[2] == ':'
        && c[3].eq_ignore_ascii_case(&'n')
        && c[4].eq_ignore_ascii_case(&'e')
        && c[5].eq_ignore_ascii_case(&'w')
}

/// The text's characters and their byte offsets (one more: the end).
fn chars_of(q: &str) -> (Vec<char>, Vec<usize>) {
    let (mut cs, mut at) = (vec![], vec![]);
    for (i, c) in q.char_indices() {
        cs.push(c);
        at.push(i);
    }
    at.push(q.len());
    (cs, at)
}

/// db.parse_search: (the words left, [tag names]). _TAG_TERM is
/// ``(?<!\S)tag:(?:"([^"]*)"?|(\S*))``, ignoring case.
fn parse_search(q: &str) -> (String, Vec<String>) {
    let (c, at) = chars_of(q);
    let (mut out, mut tags) = (String::new(), vec![]);
    let (mut i, mut copied) = (0, 0);
    while i < c.len() {
        if (i == 0 || py_space(c[i - 1])) && is_tag(&c[i..]) {
            let mut j = i + 4;
            let name;
            if j < c.len() && c[j] == '"' {
                match (j + 1..c.len()).find(|&k| c[k] == '"') {
                    Some(k) => {
                        name = &q[at[j + 1]..at[k]];
                        j = k + 1;
                    }
                    None => {
                        name = &q[at[j + 1]..];
                        j = c.len();
                    }
                }
            } else {
                let mut e = j;
                while e < c.len() && !py_space(c[e]) {
                    e += 1;
                }
                name = &q[at[j]..at[e]];
                j = e;
            }
            let name = py_split(name).join(" ");
            if !name.is_empty() {
                tags.push(name);
            }
            out.push_str(&q[copied..at[i]]);
            out.push(' ');
            copied = at[j];
            i = j;
            continue;
        }
        i += 1;
    }
    out.push_str(&q[copied..]);
    (py_strip(&out).to_string(), tags)
}

/// db._IS_NEW (``(?<!\S)is:new(?!\S)``, ignoring case): the byte spans.
fn is_new_spans(q: &str) -> Vec<(usize, usize)> {
    let (c, at) = chars_of(q);
    let mut spans = vec![];
    let mut i = 0;
    while i + 6 <= c.len() {
        if (i == 0 || py_space(c[i - 1])) && is_is_new(&c[i..]) && (i + 6 == c.len() || py_space(c[i + 6])) {
            spans.push((at[i], at[i + 6]));
            i += 6;
        } else {
            i += 1;
        }
    }
    spans
}

/// db.fts_query: each run of str.isalnum() characters (and _) a quoted
/// term, the last one a prefix.
fn fts_query(q: &str) -> Option<String> {
    let cleaned: String = q.chars().map(|c| if py_alnum(c) || c == '_' { c } else { ' ' }).collect();
    let words: Vec<&str> = cleaned.split(' ').filter(|w| !w.is_empty()).collect();
    if words.is_empty() {
        return None;
    }
    let mut terms: Vec<String> = words.iter().map(|w| format!("\"{w}\"")).collect();
    terms.last_mut().unwrap().push('*');
    Some(terms.join(" AND "))
}

// ---------------------------------------------------------------------------
// db.post_filter
// ---------------------------------------------------------------------------

pub struct Clause {
    pub sql: String,
    pub args: Vec<Value>,
}

impl Clause {
    fn key(&self) -> String {
        format!("{}|{:?}", self.sql, self.args)
    }
}

/// db.post_filter: None when the search text can match nothing.
fn post_filter(f: &Filters) -> Option<Clause> {
    let (mut wh, mut args): (Vec<String>, Vec<Value>) = (vec![], vec![]);
    let mut tags = f.tags.clone();
    let mut new = f.new;
    let mut q = f.q.clone().unwrap_or_default();
    if !q.is_empty() {
        let (rest, more) = parse_search(&q);
        tags.extend(more);
        let spans = is_new_spans(&rest);
        new = new || !spans.is_empty();
        let mut out = String::new();
        let mut at = 0;
        for (s, e) in spans {
            out.push_str(&rest[at..s]);
            out.push(' ');
            at = e;
        }
        out.push_str(&rest[at..]);
        q = py_strip(&out).to_string();
    }
    if !q.is_empty() {
        let m = fts_query(&q)?;
        wh.push("p.n IN (SELECT rowid FROM posts_fts WHERE posts_fts MATCH ?)".into());
        args.push(Value::Text(m));
    }
    let col = if q.is_empty() { "p.id" } else { "+p.id" };
    // {fold(t): t}.values(): the first spelling's place, the last one's text.
    let mut uniq: Vec<(String, String)> = vec![];
    for t in tags {
        let k = t.to_ascii_lowercase();
        match uniq.iter_mut().find(|(f, _)| *f == k) {
            Some(slot) => slot.1 = t,
            None => uniq.push((k, t)),
        }
    }
    for (_, name) in uniq {
        wh.push(format!(
            "{col} IN (SELECT pt.post_id FROM post_tags pt JOIN tags t ON t.id = pt.tag_id WHERE t.name = ?)"
        ));
        args.push(Value::Text(name));
    }
    if f.untagged {
        wh.push("NOT EXISTS (SELECT 1 FROM post_tags pt WHERE pt.post_id = p.id)".into());
    }
    if let Some(c) = f.collection {
        wh.push(format!(
            "{col} IN (SELECT post_id FROM collection_posts WHERE collection_id = ?)"
        ));
        args.push(Value::Integer(c));
    }
    if new {
        wh.push(if f.author.is_some() || f.person.is_some() {
            NEW.to_string()
        } else {
            new_unmuted()
        });
    }
    if let Some(n) = f.notification {
        wh.push(NOTIFIED.into());
        args.extend(std::iter::repeat(Value::Integer(n)).take(4));
    }
    if let Some(p) = &f.platform {
        wh.push("p.platform = ?".into());
        args.push(Value::Text(p.clone()));
    }
    if let Some(a) = &f.author {
        wh.push(
            "(p.author_id = ? OR (p.platform, p.author_id) IN (\
             SELECT platform, alias_id FROM account_aliases WHERE author_id = ? \
             UNION SELECT platform, author_id FROM account_aliases WHERE alias_id = ? \
             UNION SELECT s.platform, s.alias_id FROM account_aliases s JOIN account_aliases t \
             ON t.platform = s.platform AND t.author_id = s.author_id WHERE t.alias_id = ?))"
                .into(),
        );
        args.extend(std::iter::repeat(Value::Text(a.clone())).take(4));
    }
    if let Some(p) = f.person {
        wh.push(format!(
            "p.n IN (SELECT pp.n FROM ({PERSON_ACCOUNTS}) pa \
             JOIN posts pp ON pp.platform = pa.platform AND pp.author_id = pa.author_id)"
        ));
        args.extend(std::iter::repeat(Value::Integer(p)).take(3));
    }
    if let Some(k) = &f.kind {
        wh.push("p.kind = ?".into());
        args.push(Value::Text(k.clone()));
    }
    match f.review {
        Some("unreviewed") => wh.push("d.post_id IS NULL".into()),
        Some("kept") => wh.push("d.decision = 'keep'".into()),
        _ => {}
    }
    let sql = if wh.is_empty() {
        String::new()
    } else {
        format!("WHERE {}", wh.join(" AND "))
    };
    Some(Clause { sql, args })
}

fn count(r: &Reader<'_>, sql: &str, args: &[Value]) -> R<i64> {
    let n: Option<i64> = r.query_row(sql, params_from_iter(args.iter()), |row| row.get(0))?;
    n.ok_or(Bail)
}

// ---------------------------------------------------------------------------
// Summaries (db.summary, db.summaries, db._cover_of)
// ---------------------------------------------------------------------------

/// What a cover depends on beyond the database: whether ffmpeg can make a
/// video's thumbnail (thumbs.have_ffmpeg), as the backend last said.
#[derive(Clone, Copy)]
pub struct Env {
    pub ffmpeg: Option<bool>,
    /// The backend's Unicode database is pyuni.rs's (search text beyond ASCII).
    pub unicode: bool,
}

/// The first media row of a post: (id, kind, poster_path, width, height).
pub(crate) struct First {
    id: i64,
    kind: Option<String>,
    poster: bool,
    width: Option<i64>,
    height: Option<i64>,
    duration: J,
}

pub(crate) fn first_of(row: &Row, at: usize) -> R<First> {
    Ok(First {
        id: col::int(row, at)?.ok_or(Bail)?,
        kind: col::text(row, at + 1)?,
        poster: col::truth(row, at + 2)?,
        width: col::int(row, at + 3)?,
        height: col::int(row, at + 4)?,
        duration: duration(row, at + 1, at + 5)?,
    })
}

/// db._duration: a video's length in seconds (a float), None for an image
/// or while not known (NULL, or 0 once probed).
fn duration(row: &Row, kind: usize, seconds: usize) -> R<J> {
    if col::text(row, kind)?.as_deref() != Some("video") {
        return Ok(J::Null);
    }
    Ok(match row.get_ref(seconds)? {
        rusqlite::types::ValueRef::Null => J::Null,
        rusqlite::types::ValueRef::Integer(n) => {
            if n > 0 {
                J::Float(n as f64)
            } else {
                J::Null
            }
        }
        rusqlite::types::ValueRef::Real(x) => {
            if x != 0.0 && x > 0.0 {
                J::Float(x)
            } else {
                J::Null
            }
        }
        _ => return Err(Bail),
    })
}

pub(crate) fn cover_of(m: Option<&First>, env: Env) -> R<J> {
    let Some(m) = m else { return Ok(J::Null) };
    let (w, h) = match (m.width, m.height) {
        (Some(w), Some(h)) if w != 0 && h != 0 && w > 0 && h > 0 => (J::Int(w), J::Int(h)),
        _ => (J::Null, J::Null),
    };
    Ok(if m.kind.as_deref() == Some("video") {
        if m.poster || env.ffmpeg.ok_or(Bail)? {
            obj([
                ("kind", "video".into()),
                ("url", format!("/media/{}/thumb", m.id).into()),
                ("poster", true.into()),
                ("width", w),
                ("height", h),
                ("duration", m.duration.clone()),
            ])
        } else {
            obj([
                ("kind", "video".into()),
                ("url", format!("/media/{}", m.id).into()),
                ("poster", false.into()),
                ("width", w),
                ("height", h),
                ("duration", m.duration.clone()),
            ])
        }
    } else {
        obj([
            ("kind", "image".into()),
            ("url", format!("/media/{}/thumb", m.id).into()),
            ("width", w),
            ("height", h),
            ("duration", m.duration.clone()),
        ])
    })
}

/// A post row of SELECT above, as summary() makes it.
fn summary(row: &Row, tags: Vec<J>, counts: (J, J), cover: J) -> R<J> {
    Ok(obj([
        ("id", col::any(row, 0)?),
        ("platform", col::any(row, 1)?),
        ("post_id", col::any(row, 2)?),
        ("url", col::any(row, 3)?),
        ("kind", col::any(row, 4)?),
        (
            "author",
            obj([
                ("id", col::any(row, 5)?),
                ("handle", col::any(row, 6)?),
                ("name", col::any(row, 7)?),
            ]),
        ),
        ("posted_at", col::any(row, 8)?),
        ("saved_at", col::any(row, 9)?),
        ("text", col::any(row, 10)?),
        (
            "stats",
            obj([
                ("likes", col::any(row, 11)?),
                ("comments", col::any(row, 12)?),
                ("views", col::any(row, 13)?),
            ]),
        ),
        ("media_count", counts.0),
        ("bytes", counts.1),
        ("cover", cover),
        ("missing", col::truth(row, 14)?.into()),
        ("decision", col::any(row, 15)?),
        ("tags", J::Arr(tags)),
    ]))
}

fn marks(n: usize) -> String {
    vec!["?"; n].join(", ")
}

/// db.summaries: every row's summary in a fixed number of queries.
pub(crate) fn summaries(r: &Reader<'_>, sql: &str, args: &[Value], env: Env) -> R<Vec<J>> {
    let mut stmt = r.prepare(sql)?;
    let mut rows = stmt.query(params_from_iter(args.iter()))?;
    // The rows are read whole first, as fetchall() does.
    let mut raw = vec![];
    while let Some(row) = rows.next()? {
        let id = col::text(row, 0)?.ok_or(Bail)?;
        raw.push((id, summary(row, vec![], (J::Null, J::Null), J::Null)?));
    }
    drop(rows);
    drop(stmt);
    let ids: Vec<&str> = raw.iter().map(|(id, _)| id.as_str()).collect();
    let mut tags: std::collections::HashMap<String, Vec<J>> = Default::default();
    let mut counts: std::collections::HashMap<String, (J, J)> = Default::default();
    let mut firsts: std::collections::HashMap<String, First> = Default::default();
    if !ids.is_empty() {
        let m = marks(ids.len());
        let mut st = r.prepare(&format!(
            "SELECT pt.post_id, t.name FROM post_tags pt JOIN tags t ON t.id = pt.tag_id \
             WHERE pt.post_id IN ({m}) ORDER BY t.name COLLATE NOCASE"
        ))?;
        let mut q = st.query(params_from_iter(ids.iter()))?;
        while let Some(row) = q.next()? {
            tags.entry(col::text(row, 0)?.ok_or(Bail)?)
                .or_default()
                .push(col::any(row, 1)?);
        }
        drop(q);
        let mut st = r.prepare(&format!(
            "SELECT post_id, COUNT(*), COALESCE(SUM(CASE WHEN missing = 0 THEN size END), 0) FROM media \
             WHERE post_id IN ({m}) GROUP BY post_id"
        ))?;
        let mut q = st.query(params_from_iter(ids.iter()))?;
        while let Some(row) = q.next()? {
            counts.insert(col::text(row, 0)?.ok_or(Bail)?, (col::any(row, 1)?, col::any(row, 2)?));
        }
        drop(q);
        let mut st = r.prepare(&format!(
            "SELECT f.post_id, f.id, f.kind, f.poster_path, h.width, h.height, h.duration FROM (\
             SELECT post_id, id, kind, poster_path, path, \
             ROW_NUMBER() OVER (PARTITION BY post_id ORDER BY idx, missing, size, id) AS n \
             FROM media WHERE post_id IN ({m})) f \
             LEFT JOIN media_hash h ON h.path = f.path WHERE f.n = 1"
        ))?;
        let mut q = st.query(params_from_iter(ids.iter()))?;
        while let Some(row) = q.next()? {
            // A dict: the last row of a post stands (there is one).
            firsts.insert(col::text(row, 0)?.ok_or(Bail)?, first_of(row, 1)?);
        }
    }
    let mut out = Vec::with_capacity(raw.len());
    for (id, mut s) in raw {
        s.set("tags", J::Arr(tags.remove(&id).unwrap_or_default()));
        let (n, b) = counts.remove(&id).unwrap_or((J::Int(0), J::Int(0)));
        s.set("media_count", n);
        s.set("bytes", b);
        s.set("cover", cover_of(firsts.get(&id), env)?);
        out.push(s);
    }
    Ok(out)
}

// ---------------------------------------------------------------------------
// The routes
// ---------------------------------------------------------------------------

/// GET /api/posts.
pub fn list_posts(db: &ApiDb, r: &Reader<'_>, q: &Query, env: Env) -> R<J> {
    let f = filters(q, env.unicode)?;
    let sort = if q.get("sort").unwrap_or("posted") == "saved" {
        "saved"
    } else {
        "posted"
    };
    let order = if q.get("order") == Some("asc") { "asc" } else { "desc" };
    let offset = int_arg(q, "offset", 0, 0, 1_000_000_000)?;
    let limit = int_arg(q, "limit", 60, 1, 200)?;
    let Some(clause) = post_filter(&f) else {
        return Ok(obj([("total", J::Int(0)), ("posts", J::Arr(vec![]))]));
    };
    let direction = if order == "asc" { "ASC" } else { "DESC" };
    let (first, second) = if sort == "saved" {
        ("saved_at", "posted_at")
    } else {
        ("posted_at", "saved_at")
    };
    let plus = if clause.sql.contains("p.first_seen") { "+" } else { "" };
    let order_by = format!("{plus}p.{first} {direction}, p.{second} {direction}, p.id {direction}");
    let total = if f.untagged
        && !(f.q.is_some()
            || f.platform.is_some()
            || f.author.is_some()
            || f.kind.is_some()
            || f.person.is_some()
            || f.new
            || f.notification.is_some())
    {
        let bare = Filters {
            review: f.review,
            tags: f.tags.clone(),
            collection: f.collection,
            ..Default::default()
        };
        let c = post_filter(&bare).ok_or(Bail)?;
        let key = format!("untagged-count|{:?}|{}", f.review, c.key());
        *db.memo(r, &key, |r| {
            let every = count(
                r,
                &format!(
                    "SELECT COUNT(*) {} {}",
                    if f.review.is_some() { FROM } else { POSTS },
                    c.sql
                ),
                &c.args,
            )?;
            Ok(every - count(r, &format!("SELECT COUNT(*) {TAGGED} {}", c.sql), &c.args)?)
        })?
    } else {
        let frm = if f.review.is_some() { FROM } else { POSTS };
        let key = format!("count|{frm}|{}", clause.key());
        *db.memo(r, &key, |r| {
            count(r, &format!("SELECT COUNT(*) {frm} {}", clause.sql), &clause.args)
        })?
    };
    let mut args = clause.args.clone();
    args.push(Value::Integer(limit));
    args.push(Value::Integer(offset));
    let posts = summaries(
        r,
        &format!("{SELECT} {} ORDER BY {order_by} LIMIT ? OFFSET ?", clause.sql),
        &args,
        env,
    )?;
    Ok(obj([("total", J::Int(total)), ("posts", J::Arr(posts))]))
}

/// GET /api/posts/summary.
pub fn posts_summary(db: &ApiDb, r: &Reader<'_>, q: &Query, env: Env) -> R<J> {
    let f = filters(q, env.unicode)?;
    let Some(c) = post_filter(&f) else {
        return Ok(obj([("posts", J::Int(0)), ("media", J::Int(0)), ("bytes", J::Int(0))]));
    };
    let key = format!("summary|{}", c.key());
    let v = db.memo(r, &key, |r| {
        let posts = count(r, &format!("SELECT COUNT(*) {FROM} {}", c.sql), &c.args)?;
        let (media, size) = r.query_row(
            &format!("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM media WHERE missing = 0 AND post_id IN (SELECT p.id {FROM} {})", c.sql),
            params_from_iter(c.args.iter()),
            |row| Ok((col::any(row, 0), col::any(row, 1))),
        )?;
        Ok(obj([("posts", J::Int(posts)), ("media", media?), ("bytes", size?)]))
    })?;
    Ok((*v).clone())
}

/// GET /api/posts/<platform>/<post_id>: Ok(None) when there is no such post.
pub fn get_post(r: &Reader<'_>, platform: &str, post_id: &str, env: Env) -> R<Option<J>> {
    let mut stmt = r.prepare(&format!("{SELECT} WHERE p.platform = ? AND p.post_id = ?"))?;
    let mut rows = stmt.query([platform, post_id])?;
    let Some(row) = rows.next()? else { return Ok(None) };
    let id = col::text(row, 0)?.ok_or(Bail)?;
    // summary(conn, row): the media count, the cover and the tags read for this one.
    let counts = r.query_row(
        "SELECT COUNT(*), COALESCE(SUM(CASE WHEN missing = 0 THEN size END), 0) FROM media WHERE post_id = ?",
        [&id],
        |m| Ok((col::any(m, 0), col::any(m, 1))),
    )?;
    let counts = (counts.0?, counts.1?);
    let first = {
        let mut st = r.prepare(
            "SELECT m.id, m.kind, m.poster_path, h.width, h.height, h.duration FROM media m \
             LEFT JOIN media_hash h ON h.path = m.path WHERE m.post_id = ? ORDER BY m.idx LIMIT 1",
        )?;
        let mut q = st.query([&id])?;
        match q.next()? {
            Some(m) => Some(first_of(m, 0)?),
            None => None,
        }
    };
    let tags = {
        let mut st = r.prepare(
            "SELECT t.name FROM post_tags pt JOIN tags t ON t.id = pt.tag_id \
             WHERE pt.post_id = ? ORDER BY t.name COLLATE NOCASE",
        )?;
        let mut q = st.query([&id])?;
        let mut out = vec![];
        while let Some(t) = q.next()? {
            out.push(col::any(t, 0)?);
        }
        out
    };
    let mut out = summary(row, tags, counts, cover_of(first.as_ref(), env)?)?;
    let mut media = vec![];
    {
        let mut st = r.prepare(
            "SELECT m.id, m.idx, m.kind, m.poster_path, m.size, m.missing, h.duration FROM media m \
             LEFT JOIN media_hash h ON h.path = m.path WHERE m.post_id = ? ORDER BY m.idx",
        )?;
        let mut q = st.query([&id])?;
        while let Some(m) = q.next()? {
            let mid = col::int(m, 0)?.ok_or(Bail)?;
            media.push(obj([
                ("id", J::Int(mid)),
                ("idx", col::any(m, 1)?),
                ("kind", col::any(m, 2)?),
                ("url", format!("/media/{mid}").into()),
                (
                    "poster_url",
                    if col::truth(m, 3)? {
                        format!("/media/{mid}/poster").into()
                    } else {
                        J::Null
                    },
                ),
                ("thumb_url", format!("/media/{mid}/thumb").into()),
                ("size", col::any(m, 4)?),
                ("missing", col::truth(m, 5)?.into()),
                ("duration", duration(m, 2, 6)?),
            ]));
        }
    }
    out.set("media", J::Arr(media));
    out.set("location", col::any(row, 16)?);
    out.set("album", col::any(row, 17)?);
    let hashtags = col::text(row, 18)?
        .filter(|t| !t.is_empty())
        .unwrap_or_else(|| "[]".into());
    out.set("hashtags", strings(loads(&hashtags)?)?);
    let mut collections = vec![];
    {
        let mut st = r.prepare(
            "SELECT c.id, c.name FROM collection_posts cp JOIN collections c ON c.id = cp.collection_id \
             WHERE cp.post_id = ? ORDER BY c.name COLLATE NOCASE",
        )?;
        let mut q = st.query([&id])?;
        while let Some(c) = q.next()? {
            collections.push(obj([("id", col::any(c, 0)?), ("name", col::any(c, 1)?)]));
        }
    }
    out.set("collections", J::Arr(collections));
    out.set(
        "source",
        obj([
            ("tool", col::any(row, 19)?),
            ("version", col::any(row, 20)?),
            ("meta_path", col::any(row, 21)?),
        ]),
    );
    drop(rows);
    drop(stmt);
    out.set("disk", post_size(r, &id)?);
    Ok(Some(out))
}

/// A JSON list of strings, as stored: anything else is the backend's.
fn strings(v: J) -> R<J> {
    match &v {
        J::Arr(items) if items.iter().all(|i| matches!(i, J::Str(_))) => Ok(v),
        _ => Err(Bail),
    }
}

const SIDE_SUFFIXES: [&str; 3] = [".txt", "_location.txt", "_comments.json"]; // trash._SIDE_SUFFIXES

/// trash.post_size: the files a delete would move that exist now (lstat).
fn post_size(r: &Reader<'_>, id: &str) -> R<J> {
    let (meta, sides) = r.query_row("SELECT meta_path, side_files FROM posts WHERE id = ?", [id], |row| {
        Ok((col::text(row, 0), col::text(row, 1)))
    })?;
    let (meta, sides) = (meta?.ok_or(Bail)?, sides?.ok_or(Bail)?);
    let mut files: Vec<String> = vec![];
    {
        let mut st = r.prepare("SELECT path, poster_path FROM media WHERE post_id = ? ORDER BY idx")?;
        let mut q = st.query([id])?;
        while let Some(m) = q.next()? {
            files.push(col::text(m, 0)?.ok_or(Bail)?);
            if col::truth(m, 1)? {
                files.push(col::text(m, 1)?.ok_or(Bail)?);
            }
        }
    }
    files.push(meta.clone());
    let J::Arr(sides) = strings(loads(&sides)?)? else {
        return Err(Bail);
    };
    for s in sides {
        let J::Str(s) = s else { return Err(Bail) };
        files.push(s);
    }
    for ext in [".json.xz", ".json"] {
        if let Some(base) = meta.strip_suffix(ext) {
            for s in SIDE_SUFFIXES {
                files.push(format!("{base}{s}"));
            }
            break;
        }
    }
    let mut seen = std::collections::HashSet::new();
    let (mut n, mut size) = (0i64, 0i64);
    for path in files {
        if path.contains('\0') {
            return Err(Bail); // os.lstat raises ValueError
        }
        if !seen.insert(path.clone()) {
            continue;
        }
        if let Ok(m) = std::fs::symlink_metadata(&path) {
            n += 1;
            size += std::os::unix::fs::MetadataExt::size(&m) as i64;
        }
    }
    Ok(obj([("files", J::Int(n)), ("bytes", J::Int(size))]))
}

/// GET /api/stats (db.stats).
pub fn stats(db: &ApiDb, r: &Reader<'_>, person: Option<i64>) -> R<J> {
    let v = db.memo(r, &format!("stats|{person:?}"), |r| stats_of(r, person))?;
    Ok((*v).clone())
}

fn one(r: &Reader<'_>, sql: &str, args: &[Value]) -> R<J> {
    let v = r.query_row(sql, params_from_iter(args.iter()), |row| Ok(col::any(row, 0)))?;
    v
}

fn by(r: &Reader<'_>, sql: &str, args: &[Value]) -> R<J> {
    let mut st = r.prepare(sql)?;
    let mut q = st.query(params_from_iter(args.iter()))?;
    let mut out: Vec<(String, J)> = vec![];
    while let Some(row) = q.next()? {
        let k = col::text(row, 0)?.ok_or(Bail)?;
        let v = col::any(row, 1)?;
        match out.iter_mut().find(|(x, _)| *x == k) {
            Some(slot) => slot.1 = v,
            None => out.push((k, v)),
        }
    }
    Ok(J::Obj(out))
}

fn stats_of(r: &Reader<'_>, person: Option<i64>) -> R<J> {
    let Some(person) = person else {
        return Ok(obj([
            ("posts", one(r, "SELECT COUNT(*) FROM posts", &[])?),
            ("media", one(r, "SELECT COUNT(*) FROM media", &[])?),
            (
                "authors",
                one(
                    r,
                    "SELECT COUNT(DISTINCT platform || ':' || author_id) FROM posts WHERE author_id IS NOT NULL",
                    &[],
                )?,
            ),
            (
                "bytes",
                one(r, "SELECT COALESCE(SUM(size), 0) FROM media WHERE missing = 0", &[])?,
            ),
            ("missing", one(r, "SELECT COUNT(*) FROM posts WHERE missing = 1", &[])?),
            (
                "kept",
                one(
                    r,
                    "SELECT COUNT(*) FROM decisions d JOIN posts p ON p.id = d.post_id WHERE d.decision = 'keep'",
                    &[],
                )?,
            ),
            (
                "unreviewed",
                one(
                    r,
                    "SELECT COUNT(*) FROM posts p LEFT JOIN decisions d ON d.post_id = p.id WHERE d.post_id IS NULL",
                    &[],
                )?,
            ),
            ("unmatched", one(r, "SELECT COUNT(*) FROM unmatched", &[])?),
            (
                "by_platform",
                by(r, "SELECT platform, COUNT(*) FROM posts GROUP BY platform", &[])?,
            ),
            ("by_kind", by(r, "SELECT kind, COUNT(*) FROM posts GROUP BY kind", &[])?),
        ]));
    };
    let c = post_filter(&Filters {
        person: Some(person),
        ..Default::default()
    })
    .ok_or(Bail)?;
    let (clause, a) = (&c.sql, &c.args[..]);
    let wh = clause.replacen("WHERE", "AND", 1);
    let posts = format!("SELECT p.id {FROM} {clause}");
    Ok(obj([
        ("posts", one(r, &format!("SELECT COUNT(*) {FROM} {clause}"), a)?),
        (
            "media",
            one(r, &format!("SELECT COUNT(*) FROM media WHERE post_id IN ({posts})"), a)?,
        ),
        (
            "authors",
            one(
                r,
                &format!(
                    "SELECT COUNT(DISTINCT p.platform || ':' || p.author_id) {FROM} WHERE p.author_id IS NOT NULL {wh}"
                ),
                a,
            )?,
        ),
        (
            "bytes",
            one(
                r,
                &format!("SELECT COALESCE(SUM(size), 0) FROM media WHERE missing = 0 AND post_id IN ({posts})"),
                a,
            )?,
        ),
        (
            "missing",
            one(r, &format!("SELECT COUNT(*) {FROM} WHERE p.missing = 1 {wh}"), a)?,
        ),
        (
            "kept",
            one(r, &format!("SELECT COUNT(*) {FROM} WHERE d.decision = 'keep' {wh}"), a)?,
        ),
        (
            "unreviewed",
            one(r, &format!("SELECT COUNT(*) {FROM} WHERE d.post_id IS NULL {wh}"), a)?,
        ),
        ("unmatched", one(r, "SELECT COUNT(*) FROM unmatched", &[])?),
        (
            "by_platform",
            by(r, &format!("SELECT p.platform, COUNT(*) {FROM} {clause} GROUP BY 1"), a)?,
        ),
        (
            "by_kind",
            by(r, &format!("SELECT p.kind, COUNT(*) {FROM} {clause} GROUP BY 1"), a)?,
        ),
    ]))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn search_text_as_parse_search_reads_it() {
        let cases: [(&str, &str, &[&str]); 8] = [
            ("cats tag:pets", "cats", &["pets"]),
            ("tag:\"two  words\" dogs", "dogs", &["two words"]),
            ("TAG:x tag:\"open", "", &["x", "open"]),
            ("atag:x", "atag:x", &[]),
            ("tag: z", "z", &[]),
            ("tag:\"a\"tag:b", "tag:b", &["a"]),
            ("a tag:b c tag:d", "a   c", &["b", "d"]),
            ("tag:\"\" q", "q", &[]),
        ];
        for (q, rest, tags) in cases {
            let (r, t) = parse_search(q);
            assert_eq!(
                (r.as_str(), t.iter().map(String::as_str).collect::<Vec<_>>()),
                (rest, tags.to_vec()),
                "{q}"
            );
        }
        assert_eq!(fts_query("a-b c"), Some("\"a\" AND \"b\" AND \"c\"*".into()));
        assert_eq!(fts_query("--"), None);
        assert_eq!(is_new_spans("is:new x IS:NEW is:newer"), vec![(0, 6), (9, 15)]);
    }

    #[test]
    fn search_text_beyond_ascii_as_python_reads_it() {
        assert_eq!(fts_query("café 李小龙"), Some("\"café\" AND \"李小龙\"*".into()));
        assert_eq!(fts_query("x² Ⅻ"), Some("\"x²\" AND \"Ⅻ\"*".into()));
        assert_eq!(fts_query("tea🌿sea"), Some("\"tea\" AND \"sea\"*".into()));
        // A combining accent is not alphanumeric for Python: it splits.
        assert_eq!(fts_query("e\u{301}t"), Some("\"e\" AND \"t\"*".into()));
        assert_eq!(fts_query("🌿 ·"), None);
        let (r, t) = parse_search("\u{a0}tag:été\u{3000}x tag:\"a\u{2003} b\"");
        assert_eq!((r.as_str(), t), ("x", vec!["été".to_string(), "a b".to_string()]));
        assert_eq!(parse_search("étag:x").1, Vec::<String>::new());
        let q = "İS:NEW a ıſ:new\u{85}iſ:NEW\u{200b}";
        assert_eq!(is_new_spans(q).len(), 2);
        assert!(py_space('\u{1c}') && py_space('\u{3000}') && !py_space('\u{200b}'));
        assert_eq!(py_strip("\u{a0} x \u{2029}"), "x");
    }
}
