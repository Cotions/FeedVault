//! /api/people, /api/tags, /api/collections and /api/collections/<id>, as
//! backend/people.py (people, search) and backend/organize.py (tags,
//! collections, collection, collection_posts) answer them.
//!
//! A person's accounts are db.accounts' rows (api_accounts.rs), cached
//! with them until the next write. /api/people/<id> stays the backend's:
//! its links carry labels from the configuration and the routing table
//! (linklabels.py, sources.route), read afresh for each answer.

use std::collections::{HashMap, HashSet};

use rusqlite::types::Value;
use rusqlite::params_from_iter;

use crate::api::Query;
use crate::api_accounts::accounts;
use crate::api_db::{col, ApiDb, Bail, Reader, R};
use crate::api_json::{obj, J};
use crate::api_posts::{cover_of, first_of, int_arg, summaries, Env, SELECT};

const MAX_QUERY: usize = 200; // people.MAX_QUERY

/// One person as people.people() lists it, and what a search reads of it
/// (people.text, lowercase; None when a value is not text, as Python's
/// str() of it is not reproduced here).
pub struct Person {
    json: J,
    text: Option<String>,
}

/// One of a person's accounts, with what _linked sorts them by.
struct Linked {
    json: J,
    count: i64,
    platform: String,
    sort_name: String,
    bytes: i64,
    newest: Option<i64>,
    /// What people.text() reads of the account.
    words: Vec<String>,
}

fn grouped(r: &Reader<'_>, sql: &str) -> R<HashMap<i64, Vec<J>>> {
    let mut out: HashMap<i64, Vec<J>> = HashMap::new();
    let mut st = r.prepare(sql)?;
    let mut q = st.query([])?;
    while let Some(row) = q.next()? {
        out.entry(col::int(row, 0)?.ok_or(Bail)?).or_default().push(col::any(row, 1)?);
    }
    Ok(out)
}

/// people.people(): every person, by name.
fn compute_people(db: &ApiDb, r: &Reader<'_>) -> R<Vec<Person>> {
    struct Row {
        id: i64,
        name: J,
        notes: J,
        created_at: J,
        gender: J,
        country: J,
        avatar: J,
        rating: J,
    }
    let mut rows = vec![];
    {
        let mut st = r.prepare(
            "SELECT id, name, notes, created_at, gender, country, avatar, rating FROM people \
             ORDER BY name COLLATE NOCASE, id",
        )?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            rows.push(Row {
                id: col::int(row, 0)?.ok_or(Bail)?,
                name: col::any(row, 1)?,
                notes: col::any(row, 2)?,
                created_at: col::any(row, 3)?,
                gender: col::any(row, 4)?,
                country: col::any(row, 5)?,
                // row["avatar"] or None
                avatar: if col::truth(row, 6)? { col::any(row, 6)? } else { J::Null },
                rating: col::any(row, 7)?,
            });
        }
    }
    let acc = accounts(db, r)?;
    let ids: HashSet<i64> = rows.iter().map(|p| p.id).collect();
    // _linked: each person's accounts, a link and its alias once.
    let mut linked: HashMap<i64, Vec<Linked>> = HashMap::new();
    {
        let mut seen: HashSet<(i64, String, String)> = HashSet::new();
        let mut st = r.prepare("SELECT person_id, platform, author_id FROM person_accounts ORDER BY platform, author_id")?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            let pid = col::int(row, 0)?.ok_or(Bail)?;
            if !ids.contains(&pid) {
                continue;
            }
            let platform = col::text(row, 1)?.ok_or(Bail)?;
            let aid = col::text(row, 2)?.ok_or(Bail)?;
            let to = acc.alias.get(&(platform.clone(), aid.clone())).cloned().unwrap_or_else(|| aid.clone());
            if !seen.insert((pid, platform.clone(), to.clone())) {
                continue;
            }
            let l = match acc.by_key.get(&(platform.clone(), to)) {
                Some(a) => {
                    let json = a.json();
                    let words = a.search_words();
                    Linked {
                        json,
                        count: a.count,
                        platform: a.platform.clone(),
                        sort_name: a.handle.clone().filter(|h| !h.is_empty()).unwrap_or_else(|| a.id.clone()),
                        bytes: a.bytes,
                        newest: a.newest,
                        words,
                    }
                }
                None => {
                    let no_sync = r
                        .query_row(
                            "SELECT 1 FROM no_sync_accounts WHERE platform = ? AND author_id = ?",
                            [&platform, &aid],
                            |_| Ok(()),
                        )
                        .map(|_| true)
                        .or_else(|e| match e {
                            rusqlite::Error::QueryReturnedNoRows => Ok(false),
                            e => Err(e),
                        })?;
                    Linked {
                        json: obj([
                            ("platform", J::Str(platform.clone())),
                            ("id", J::Str(aid.clone())),
                            ("handle", J::Null),
                            ("name", J::Null),
                            ("count", J::Int(0)),
                            ("bytes", J::Int(0)),
                            ("newest", J::Null),
                            ("aliases", J::Arr(vec![])),
                            ("person", J::Null),
                            ("handles", J::Arr(vec![])),
                            ("names", J::Arr(vec![])),
                            ("url", J::Null),
                            ("no_sync", J::Bool(no_sync)),
                        ]),
                        count: 0,
                        platform,
                        sort_name: aid.clone(),
                        bytes: 0,
                        newest: None,
                        words: if aid.is_empty() { vec![] } else { vec![aid] },
                    }
                }
            };
            linked.entry(pid).or_default().push(l);
        }
    }
    for list in linked.values_mut() {
        // A stable sort, as list.sort.
        list.sort_by(|a, b| {
            (-(a.count as i128), &a.platform, &a.sort_name).cmp(&(-(b.count as i128), &b.platform, &b.sort_name))
        });
    }
    let mut labels = grouped(r, "SELECT person_id, label FROM person_labels ORDER BY label")?;
    let mut aliases = grouped(r, "SELECT person_id, alias FROM person_aliases ORDER BY alias")?;
    let mut off: HashSet<i64> = HashSet::new();
    {
        let mut st = r.prepare("SELECT person_id FROM no_sync_people")?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            off.insert(col::int(row, 0)?.ok_or(Bail)?);
        }
    }
    let mut out = Vec::with_capacity(rows.len());
    for p in rows {
        let accs = linked.remove(&p.id).unwrap_or_default();
        let labels = labels.remove(&p.id).unwrap_or_default();
        let aliases = aliases.remove(&p.id).unwrap_or_default();
        let platforms: std::collections::BTreeSet<&str> = accs.iter().map(|a| a.platform.as_str()).collect();
        let newest = accs.iter().filter_map(|a| a.newest).max();
        let count: i64 = accs.iter().map(|a| a.count).sum();
        let bytes: i64 = accs.iter().map(|a| a.bytes).sum();
        // people.text(): name, aliases, gender, country, labels, then each account's.
        let text = {
            let mut parts: Vec<&str> = vec![];
            let mut ok = true;
            let firsts = [&p.name].into_iter().chain(aliases.iter()).chain([&p.gender, &p.country]).chain(labels.iter());
            for v in firsts {
                match v {
                    J::Str(s) if !s.is_empty() => parts.push(s),
                    J::Str(_) | J::Null => {}
                    _ => ok = false,
                }
            }
            for a in &accs {
                parts.extend(a.words.iter().map(String::as_str));
            }
            ok.then(|| parts.join(" ").to_lowercase())
        };
        let json = obj([
            ("id", J::Int(p.id)),
            ("name", p.name),
            ("notes", p.notes),
            ("created_at", p.created_at),
            ("gender", p.gender),
            ("country", p.country),
            ("labels", J::Arr(labels)),
            ("aliases", J::Arr(aliases)),
            ("avatar", p.avatar),
            ("rating", p.rating),
            ("no_sync", J::Bool(off.contains(&p.id))),
            ("platforms", J::Arr(platforms.into_iter().map(|s| J::Str(s.to_string())).collect())),
            ("count", J::Int(count)),
            ("bytes", J::Int(bytes)),
            ("newest", newest.into()),
            ("accounts", J::Arr(accs.into_iter().map(|a| a.json).collect())),
        ]);
        out.push(Person { json, text });
    }
    Ok(out)
}

/// GET /api/people (q: only the people whose people.text() holds every
/// word). Search text beyond printable ASCII goes to the backend (Python's
/// str.lower, str.split and str.strip of it).
pub fn people(db: &ApiDb, r: &Reader<'_>, query: &Query) -> R<J> {
    let q = query.get("q").unwrap_or("");
    if !q.bytes().all(|c| (0x20..0x7f).contains(&c)) {
        return Err(Bail);
    }
    let q = q.trim_matches(' ');
    if q.len() > MAX_QUERY {
        return Err(Bail); // the backend's 400
    }
    let found = db.memo(r, "people", |r| compute_people(db, r))?;
    let lower = q.to_ascii_lowercase();
    let words: Vec<&str> = lower.split(' ').filter(|w| !w.is_empty()).collect();
    let mut out = vec![];
    for p in found.iter() {
        if !words.is_empty() {
            let text = p.text.as_deref().ok_or(Bail)?;
            if !words.iter().all(|w| text.contains(w)) {
                continue;
            }
        }
        out.push(p.json.clone());
    }
    Ok(J::Arr(out))
}

/// GET /api/tags (organize.tags).
pub fn tags(db: &ApiDb, r: &Reader<'_>) -> R<J> {
    let v = db.memo(r, "tags", |r| {
        let mut out = vec![];
        let mut st = r.prepare(
            "SELECT t.name, t.color, COUNT(p.id) AS n, COUNT(pt.post_id)
             FROM tags t
             LEFT JOIN post_tags pt ON pt.tag_id = t.id
             LEFT JOIN posts p ON p.id = pt.post_id
             GROUP BY t.id
             ORDER BY n DESC, t.name COLLATE NOCASE",
        )?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            out.push(obj([
                ("name", col::any(row, 0)?),
                ("color", col::any(row, 1)?),
                ("count", J::Int(col::int(row, 2)?.ok_or(Bail)?)),
                ("unused", J::Bool(col::int(row, 3)?.ok_or(Bail)? == 0)),
            ]));
        }
        Ok(J::Arr(out))
    })?;
    Ok((*v).clone())
}

// organize._COUNT, and the chosen cover of organize._COVER.
const COLLECTION: &str = "SELECT c.id, c.name, c.created_at, c.cover_post, \
    (SELECT COUNT(*) FROM collection_posts cp JOIN posts p ON p.id = cp.post_id WHERE cp.collection_id = c.id), \
    (SELECT p.id FROM collection_posts cp JOIN posts p ON p.id = cp.post_id \
      WHERE cp.collection_id = c.id AND cp.post_id = c.cover_post) \
    FROM collections c";

/// The first indexed post of a collection, by position (organize._COVER's
/// fallback). Bail on a tie, which SQLite breaks by the plan it picks (the
/// backend's may differ).
fn first_post(r: &Reader<'_>, cid: i64) -> R<J> {
    let mut st = r.prepare(
        "SELECT cp.position, p.id FROM collection_posts cp JOIN posts p ON p.id = cp.post_id \
         WHERE cp.collection_id = ? ORDER BY cp.position LIMIT 2",
    )?;
    let mut q = st.query([cid])?;
    let Some(row) = q.next()? else { return Ok(J::Null) };
    let (position, id): (Value, J) = (row.get(0)?, col::any(row, 1)?);
    if let Some(next) = q.next()? {
        if next.get::<_, Value>(0)? == position {
            return Err(Bail);
        }
    }
    Ok(id)
}

/// organize._collection: a row of COLLECTION as the API shows it.
fn collection_json(r: &Reader<'_>, row: &rusqlite::Row, env: Env) -> R<J> {
    let id = col::int(row, 0)?.ok_or(Bail)?;
    let chosen = col::any(row, 5)?;
    let cover_id = match chosen {
        J::Null => first_post(r, id)?,
        v => v,
    };
    let cover = match &cover_id {
        J::Str(s) if !s.is_empty() => cover(r, s, env)?,
        J::Null => J::Null,
        J::Str(_) => J::Null,
        _ => return Err(Bail),
    };
    Ok(obj([
        ("id", J::Int(id)),
        ("name", col::any(row, 1)?),
        ("count", col::any(row, 4)?),
        ("created_at", col::any(row, 2)?),
        ("cover_post", col::any(row, 3)?),
        ("cover", cover),
    ]))
}

/// db._cover: the first media item's cover (by idx; a tie goes to the backend).
fn cover(r: &Reader<'_>, post_id: &str, env: Env) -> R<J> {
    let mut st = r.prepare(
        "SELECT m.idx, m.id, m.kind, m.poster_path, h.width, h.height, h.duration FROM media m \
         LEFT JOIN media_hash h ON h.path = m.path WHERE m.post_id = ? ORDER BY m.idx LIMIT 2",
    )?;
    let mut q = st.query([post_id])?;
    let Some(row) = q.next()? else { return cover_of(None, env) };
    let idx: Value = row.get(0)?;
    let first = first_of(row, 1)?;
    if let Some(next) = q.next()? {
        if next.get::<_, Value>(0)? == idx {
            return Err(Bail);
        }
    }
    cover_of(Some(&first), env)
}

fn collection_rows(r: &Reader<'_>, wh: &str, args: &[Value], env: Env) -> R<Vec<J>> {
    let mut st = r.prepare(&format!("{COLLECTION} {wh} ORDER BY c.position, c.id"))?;
    let mut q = st.query(params_from_iter(args.iter()))?;
    let mut out = vec![];
    while let Some(row) = q.next()? {
        out.push(collection_json(r, row, env)?);
    }
    Ok(out)
}

/// GET /api/collections (organize.collections).
pub fn collections(db: &ApiDb, r: &Reader<'_>, env: Env) -> R<J> {
    let v = db.memo(r, "collections", |r| Ok(J::Arr(collection_rows(r, "", &[], env)?)))?;
    Ok((*v).clone())
}

/// GET /api/collections/<id>: None when there is no such collection.
pub fn collection(r: &Reader<'_>, cid: i64, query: &Query, env: Env) -> R<Option<J>> {
    let Some(c) = collection_rows(r, "WHERE c.id = ?", &[Value::Integer(cid)], env)?.into_iter().next() else {
        return Ok(None);
    };
    let offset = int_arg(query, "offset", 0, 0, 1_000_000_000)?;
    let limit = int_arg(query, "limit", 60, 1, 200)?;
    let total: i64 = r.query_row(
        "SELECT COUNT(*) FROM collection_posts cp JOIN posts p ON p.id = cp.post_id WHERE cp.collection_id = ?",
        [cid],
        |row| row.get(0),
    )?;
    let posts = summaries(
        r,
        &format!(
            "{SELECT} JOIN collection_posts cp ON cp.post_id = p.id \
             WHERE cp.collection_id = ? ORDER BY cp.position, p.id LIMIT ? OFFSET ?"
        ),
        &[Value::Integer(cid), Value::Integer(limit), Value::Integer(offset)],
        env,
    )?;
    Ok(Some(obj([("collection", c), ("total", J::Int(total)), ("posts", J::Arr(posts))])))
}
