//! /api/authors and /api/new, as backend/db.py (accounts, authors) and
//! backend/news.py (summary) answer them: every account as indexed,
//! folder-name aliases merged into the account they stand for, with its
//! handles, names, person and Don't sync flag; and the new posts by person
//! and by account.

use std::collections::{HashMap, HashSet};
use std::sync::Arc;

use crate::api_db::{col, ApiDb, Bail, Reader, R};
use crate::api_json::{obj, J};
use crate::api_posts::{MUTED, NEW};

type Key = (String, String);

/// A dict of {value: [first, last]} in insertion order (db._seen's tables).
#[derive(Default, Clone)]
struct Spans(Vec<(String, [Option<i64>; 2])>);

impl Spans {
    fn get(&self, v: &str) -> Option<&[Option<i64>; 2]> {
        self.0.iter().find(|(k, _)| k == v).map(|(_, s)| s)
    }

    /// db._seen.
    fn seen(&mut self, value: Option<&str>, first: Option<i64>, last: Option<i64>) {
        let Some(value) = value else { return };
        let span = match self.0.iter_mut().position(|(k, _)| k == value) {
            Some(i) => &mut self.0[i].1,
            None => {
                self.0.push((value.to_string(), [first, last]));
                &mut self.0.last_mut().unwrap().1
            }
        };
        if let Some(f) = first {
            if span[0].map_or(true, |s| f < s) {
                span[0] = Some(f);
            }
        }
        if let Some(l) = last {
            if span[1].map_or(true, |s| l > s) {
                span[1] = Some(l);
            }
        }
    }

    /// db._spans: [{key, first, last}], the most recent first.
    fn listed(&self, key: &str) -> J {
        let mut rows: Vec<&(String, [Option<i64>; 2])> = self.0.iter().collect();
        rows.sort_by(|a, b| {
            let ka = (a.1[1].is_none(), -(a.1[1].unwrap_or(0) as i128), &a.0);
            let kb = (b.1[1].is_none(), -(b.1[1].unwrap_or(0) as i128), &b.0);
            ka.cmp(&kb)
        });
        J::Arr(
            rows.into_iter()
                .map(|(v, s)| obj([(key, J::Str(v.clone())), ("first", s[0].into()), ("last", s[1].into())]))
                .collect(),
        )
    }
}

/// Python's str.lower(), for comparing handles.
fn lower(s: &str) -> String {
    if s.is_ascii() {
        s.to_ascii_lowercase()
    } else {
        s.to_lowercase()
    }
}

struct Hist {
    count: i64,
    newest: Option<i64>,
    handle: Option<String>,
    name: Option<String>,
    handles: Spans,
    names: Spans,
    top: Option<(bool, i64)>,
    named: i64,
}

/// db._history: per account as indexed, in the query's order.
///
/// account_names holds the GROUP BY over posts (by platform, author_id,
/// handle and name) that this read before, kept by triggers on posts
/// (db._migrate_39): a few hundred rows instead of every post. A database
/// before migration 39 has no such table: the statement fails and the
/// backend answers (it migrates the library before the front serves it).
fn history(r: &Reader<'_>) -> R<(Vec<Key>, HashMap<Key, Hist>)> {
    let mut order = vec![];
    let mut out: HashMap<Key, Hist> = HashMap::new();
    let mut st = r.prepare(
        "SELECT platform, author_id, handle, name, n, first, last, named
         FROM account_names ORDER BY 1, 2, 3, 4",
    )?;
    let mut q = st.query([])?;
    while let Some(row) = q.next()? {
        let key = (col::text(row, 0)?.ok_or(Bail)?, col::text(row, 1)?.ok_or(Bail)?);
        let (handle, name) = (col::text(row, 2)?, col::text(row, 3)?);
        let n = col::int(row, 4)?.ok_or(Bail)?;
        let (first, last) = (col::int(row, 5)?, col::int(row, 6)?);
        let named = col::int(row, 7)?.ok_or(Bail)?;
        let a = out.entry(key.clone()).or_insert_with(|| {
            order.push(key.clone());
            Hist {
                count: 0,
                newest: None,
                handle: None,
                name: None,
                handles: Spans::default(),
                names: Spans::default(),
                top: None,
                named: 0,
            }
        });
        a.count += n;
        a.named += named;
        let top = (last.is_some(), last.unwrap_or(0));
        if a.top.map_or(true, |t| top > t) {
            a.top = Some(top);
            a.newest = last;
            a.handle = handle.clone();
            a.name = name.clone();
        }
        a.handles.seen(handle.as_deref(), first, last);
        a.names.seen(name.as_deref(), first, last);
    }
    for key in &order {
        let a = out.get_mut(key).unwrap();
        let same: Vec<&(String, [Option<i64>; 2])> = a.handles.0.iter().filter(|(h, _)| lower(h) == key.1).collect();
        if !same.is_empty() && a.named == a.count {
            // max() by (last or 0, handle): the first of the largest.
            let mut best = same[0];
            for h in &same[1..] {
                if (h.1[1].unwrap_or(0), &h.0) > (best.1[1].unwrap_or(0), &best.0) {
                    best = h;
                }
            }
            a.handle = Some(best.0.clone());
        }
    }
    Ok((order, out))
}

/// db._alias_map: {(platform, alias id): author id}, for ids still indexed
/// (an account_names row is there while the id has a post).
pub fn aliases(r: &Reader<'_>) -> R<HashMap<Key, String>> {
    let mut out = HashMap::new();
    let mut st = r.prepare(
        "SELECT platform, alias_id, author_id FROM account_aliases a
         WHERE EXISTS (SELECT 1 FROM account_names p WHERE p.platform = a.platform AND p.author_id = a.author_id)",
    )?;
    let mut q = st.query([])?;
    while let Some(row) = q.next()? {
        out.insert(
            (col::text(row, 0)?.ok_or(Bail)?, col::text(row, 1)?.ok_or(Bail)?),
            col::text(row, 2)?.ok_or(Bail)?,
        );
    }
    Ok(out)
}

#[derive(Clone)]
pub struct Person {
    id: i64,
    name: J,
}

impl Person {
    /// {id, name}, as an account row holds its person.
    pub(crate) fn json(&self) -> J {
        obj([("id", J::Int(self.id)), ("name", self.name.clone())])
    }
}

pub struct Account {
    pub(crate) platform: String,
    pub(crate) id: String,
    pub(crate) handle: Option<String>,
    pub(crate) name: Option<String>,
    pub(crate) count: i64,
    pub(crate) bytes: i64,
    pub(crate) newest: Option<i64>,
    pub(crate) aliases: Vec<String>,
    pub(crate) person: Option<Person>,
    handles: Spans,
    names: Spans,
    no_sync: bool,
}

/// db._accounts(sizes=True): in insertion order, with an index by key.
pub struct Accounts {
    order: Vec<Key>,
    pub(crate) by_key: HashMap<Key, Account>,
    pub(crate) alias: HashMap<Key, String>,
}

fn profile_url(platform: &str, handle: Option<&str>) -> J {
    let Some(h) = handle.filter(|h| !h.is_empty()) else {
        return J::Null;
    };
    match platform {
        "instagram" => format!("https://www.instagram.com/{h}/").into(),
        "twitter" => format!("https://x.com/{h}").into(),
        "tiktok" => format!("https://www.tiktok.com/@{h}").into(),
        "youtube" => format!("https://www.youtube.com/@{h}").into(),
        _ => J::Null,
    }
}

impl Account {
    /// What people.text() reads of an account: its handle, name, id,
    /// aliases, and every handle and name it had (the empty ones left out).
    pub(crate) fn search_words(&self) -> Vec<String> {
        let mut out: Vec<String> = vec![];
        out.extend(self.handle.clone());
        out.extend(self.name.clone());
        out.push(self.id.clone());
        out.extend(self.aliases.iter().cloned());
        out.extend(self.handles.0.iter().map(|(h, _)| h.clone()));
        out.extend(self.names.0.iter().map(|(n, _)| n.clone()));
        out.retain(|w| !w.is_empty());
        out
    }

    pub(crate) fn json(&self) -> J {
        obj([
            ("platform", J::Str(self.platform.clone())),
            ("id", J::Str(self.id.clone())),
            ("handle", self.handle.clone().into()),
            ("name", self.name.clone().into()),
            ("count", J::Int(self.count)),
            ("bytes", J::Int(self.bytes)),
            ("newest", self.newest.into()),
            (
                "aliases",
                J::Arr(self.aliases.iter().map(|a| J::Str(a.clone())).collect()),
            ),
            (
                "person",
                match &self.person {
                    Some(p) => obj([("id", J::Int(p.id)), ("name", p.name.clone())]),
                    None => J::Null,
                },
            ),
            ("handles", self.handles.listed("handle")),
            ("names", self.names.listed("name")),
            ("no_sync", J::Bool(self.no_sync)),
            ("url", profile_url(&self.platform, self.handle.as_deref())),
        ])
    }
}

fn compute_accounts(r: &Reader<'_>) -> R<Accounts> {
    let (horder, hist) = history(r)?;
    let alias = aliases(r)?;
    let mut people: HashMap<Key, Person> = HashMap::new();
    {
        let mut st = r.prepare(
            "SELECT pa.platform, pa.author_id, p.id, p.name FROM person_accounts pa JOIN people p ON p.id = pa.person_id",
        )?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            people.insert(
                (col::text(row, 0)?.ok_or(Bail)?, col::text(row, 1)?.ok_or(Bail)?),
                Person {
                    id: col::int(row, 2)?.ok_or(Bail)?,
                    name: col::any(row, 3)?,
                },
            );
        }
    }
    // db._account_bytes: kept by triggers on posts and media (account_bytes).
    let mut size: HashMap<Key, Option<i64>> = HashMap::new();
    {
        let mut st = r.prepare("SELECT platform, author_id, bytes FROM account_bytes")?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            size.insert(
                (col::text(row, 0)?.ok_or(Bail)?, col::text(row, 1)?.ok_or(Bail)?),
                col::int(row, 2)?,
            );
        }
    }
    let mut order: Vec<Key> = vec![];
    let mut out: HashMap<Key, Account> = HashMap::new();
    // Own ids first (a stable sort on "is an alias").
    let keys = horder
        .iter()
        .filter(|k| !alias.contains_key(*k))
        .chain(horder.iter().filter(|k| alias.contains_key(*k)));
    for key in keys {
        let h = &hist[key];
        let canon = match alias.get(key) {
            Some(to) if hist.contains_key(&(key.0.clone(), to.clone())) => (key.0.clone(), to.clone()),
            _ => key.clone(),
        };
        let a = out.entry(canon.clone()).or_insert_with(|| {
            order.push(canon.clone());
            Account {
                platform: canon.0.clone(),
                id: canon.1.clone(),
                handle: h.handle.clone(),
                name: h.name.clone(),
                count: 0,
                bytes: 0,
                newest: None,
                aliases: vec![],
                person: None,
                handles: Spans::default(),
                names: Spans::default(),
                no_sync: false,
            }
        });
        if *key != canon {
            a.aliases.push(key.1.clone());
        }
        a.count += h.count;
        a.bytes += size.get(key).copied().flatten().unwrap_or(0);
        if let Some(n) = h.newest {
            if a.newest.map_or(true, |x| n > x) {
                a.newest = Some(n);
            }
        }
        if a.person.is_none() {
            a.person = people.get(key).cloned();
        }
        for (v, s) in &h.handles.0 {
            a.handles.seen(Some(v), s[0], s[1]);
        }
        for (v, s) in &h.names.0 {
            a.names.seen(Some(v), s[0], s[1]);
        }
    }
    // Handles known besides the posts': id files, and accepted renames.
    let mut renamed: Vec<(Key, String, Option<i64>)> = vec![];
    {
        let mut st = r.prepare(
            "SELECT platform, author_id, handle, at, at, 0 FROM account_files
             UNION ALL SELECT platform, author_id, old, NULL, at, 0 FROM handle_renames
             UNION ALL SELECT platform, author_id, new, at, at, 1 FROM handle_renames ORDER BY 4",
        )?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            let platform = col::text(row, 0)?.ok_or(Bail)?;
            let aid = col::text(row, 1)?.ok_or(Bail)?;
            let handle = col::text(row, 2)?.ok_or(Bail)?;
            let (first, last) = (col::int(row, 3)?, col::int(row, 4)?);
            let new = col::truth(row, 5)?;
            let to = alias.get(&(platform.clone(), aid.clone())).cloned().unwrap_or(aid);
            let key = (platform, to);
            let Some(a) = out.get_mut(&key) else { continue };
            let lh = lower(&handle);
            let handle = a
                .handles
                .0
                .iter()
                .find(|(h, _)| lower(h) == lh)
                .map(|(h, _)| h.clone())
                .unwrap_or(handle);
            a.handles.seen(Some(&handle), first, last);
            if new {
                match renamed.iter_mut().find(|(k, _, _)| *k == key) {
                    Some(slot) => {
                        slot.1 = handle;
                        slot.2 = first;
                    }
                    None => renamed.push((key, handle, first)),
                }
            }
        }
    }
    for (key, handle, at) in renamed {
        let a = out.get_mut(&key).unwrap();
        let at = at.ok_or(Bail)?;
        let current = a
            .handle
            .as_deref()
            .and_then(|h| a.handles.get(h))
            .and_then(|s| s[1])
            .unwrap_or(0);
        if at >= current {
            a.handle = Some(handle);
        }
    }
    {
        let mut st = r.prepare("SELECT platform, author_id FROM no_sync_accounts")?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            let platform = col::text(row, 0)?.ok_or(Bail)?;
            let aid = col::text(row, 1)?.ok_or(Bail)?;
            let via = (
                platform.clone(),
                alias
                    .get(&(platform.clone(), aid.clone()))
                    .cloned()
                    .unwrap_or(aid.clone()),
            );
            let key = if out.contains_key(&via) { via } else { (platform, aid) };
            if let Some(a) = out.get_mut(&key) {
                a.no_sync = true;
            }
        }
    }
    for a in out.values_mut() {
        if a.handle.as_deref().map_or(true, str::is_empty) {
            a.handle = a.handles.0.first().map(|(h, _)| h.clone());
        }
    }
    Ok(Accounts {
        order,
        by_key: out,
        alias,
    })
}

/// app.get_post's ``person``: the person the post's author account (an
/// alias read as its account, people.canonical) is linked to, {id, name},
/// or null; null too for a post without an author id.
pub fn author_person(db: &ApiDb, r: &Reader<'_>, post: &J) -> R<J> {
    let field = |o: &J, key: &str| match o {
        J::Obj(pairs) => pairs.iter().find(|(k, _)| k == key).map(|(_, v)| v.clone()),
        _ => None,
    };
    let platform = match field(post, "platform") {
        Some(J::Str(p)) => p,
        _ => return Ok(J::Null),
    };
    let author = match field(post, "author").and_then(|a| field(&a, "id")) {
        Some(J::Str(id)) if !id.is_empty() => id,
        _ => return Ok(J::Null),
    };
    let all = accounts(db, r)?;
    let key = (platform.clone(), author);
    let key = match all.alias.get(&key) {
        Some(target) => (platform, target.clone()),
        None => key,
    };
    Ok(all
        .by_key
        .get(&key)
        .and_then(|a| a.person.as_ref())
        .map_or(J::Null, |p| p.json()))
}

/// db.accounts(), cached until the next write.
pub fn accounts(db: &ApiDb, r: &Reader<'_>) -> R<Arc<Accounts>> {
    db.memo(r, "accounts", compute_accounts)
}

/// GET /api/authors: every account, most posts first.
pub fn authors(db: &ApiDb, r: &Reader<'_>) -> R<J> {
    let v = db.memo(r, "authors", |r| {
        let acc = accounts(db, r)?;
        let mut rows: Vec<&Account> = acc.order.iter().map(|k| &acc.by_key[k]).collect();
        rows.sort_by(|a, b| {
            (-(a.count as i128), a.handle.as_deref().unwrap_or(""))
                .cmp(&(-(b.count as i128), b.handle.as_deref().unwrap_or("")))
        });
        Ok(J::Arr(rows.into_iter().map(Account::json).collect()))
    })?;
    Ok((*v).clone())
}

/// GET /api/new (news.summary).
pub fn new_posts(db: &ApiDb, r: &Reader<'_>) -> R<J> {
    let v = db.memo(r, "news-summary", |r| news_summary(db, r))?;
    Ok((*v).clone())
}

fn news_summary(db: &ApiDb, r: &Reader<'_>) -> R<J> {
    let since = r
        .query_row("SELECT at FROM seen_at WHERE id = 1", [], |row| Ok(col::any(row, 0)))
        .map_or_else(
            |e| match e {
                rusqlite::Error::QueryReturnedNoRows => Ok(J::Null),
                e => Err(Bail::from(e)),
            },
            |v| v,
        )?;
    let mut silenced: HashSet<(String, String)> = HashSet::new();
    {
        let mut st = r.prepare(MUTED)?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            silenced.insert((col::text(row, 0)?.ok_or(Bail)?, col::text(row, 1)?.ok_or(Bail)?));
        }
    }
    // news.muted(): as muted.
    let mut quiet_people: Vec<i64> = vec![];
    {
        let mut st = r.prepare("SELECT person_id FROM muted_people ORDER BY person_id")?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            quiet_people.push(col::int(row, 0)?.ok_or(Bail)?);
        }
    }
    let mut muted_accounts = vec![];
    {
        let mut st = r.prepare("SELECT platform, author_id FROM muted_accounts ORDER BY platform, author_id")?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            muted_accounts.push(obj([("platform", col::any(row, 0)?), ("id", col::any(row, 1)?)]));
        }
    }
    let who = obj([
        ("people", J::Arr(quiet_people.iter().map(|p| J::Int(*p)).collect())),
        ("accounts", J::Arr(muted_accounts)),
    ]);
    let mut rows = vec![];
    {
        let mut st = r.prepare(&format!(
            "SELECT p.platform, p.author_id, COUNT(*), MAX(p.first_seen) FROM posts p WHERE {NEW} GROUP BY 1, 2"
        ))?;
        let mut q = st.query([])?;
        while let Some(row) = q.next()? {
            rows.push((
                col::text(row, 0)?.ok_or(Bail)?,
                col::text(row, 1)?,
                col::int(row, 2)?.ok_or(Bail)?,
                col::int(row, 3)?.ok_or(Bail)?,
            ));
        }
    }
    let acc = accounts(db, r)?;
    struct Row {
        json: J,
        count: i64,
        until: i64,
        sort: String,
    }
    let mut count = 0i64;
    let (mut by_account, mut by_person): (Vec<(Key, Row)>, Vec<(i64, Row)>) = (vec![], vec![]);
    for (platform, aid, n, until) in rows {
        let quiet = match &aid {
            None => false,
            Some(a) => silenced.contains(&(platform.clone(), a.clone())),
        };
        if !quiet {
            count += n;
        }
        let Some(aid) = aid else { continue };
        let to = acc
            .alias
            .get(&(platform.clone(), aid.clone()))
            .cloned()
            .unwrap_or(aid.clone());
        let Some(a) = acc
            .by_key
            .get(&(platform.clone(), to))
            .or_else(|| acc.by_key.get(&(platform.clone(), aid)))
        else {
            continue;
        };
        let key = (a.platform.clone(), a.id.clone());
        let ai = match by_account.iter().position(|(k, _)| *k == key) {
            Some(i) => i,
            None => {
                by_account.push((
                    key.clone(),
                    Row {
                        json: obj([
                            ("platform", J::Str(a.platform.clone())),
                            ("id", J::Str(a.id.clone())),
                            ("handle", a.handle.clone().into()),
                            ("person", a.person.as_ref().map(|p| p.id).into()),
                            ("muted", J::Bool(silenced.contains(&key))),
                        ]),
                        count: 0,
                        until: 0,
                        sort: a.handle.clone().unwrap_or_default(),
                    },
                ));
                by_account.len() - 1
            }
        };
        let row = &mut by_account[ai].1;
        row.count += n;
        row.until = row.until.max(until);
        if let Some(p) = &a.person {
            let pi = match by_person.iter().position(|(k, _)| *k == p.id) {
                Some(i) => i,
                None => {
                    let sort = match &p.name {
                        J::Str(s) => s.clone(),
                        J::Null => String::new(),
                        _ => return Err(Bail),
                    };
                    by_person.push((
                        p.id,
                        Row {
                            json: obj([
                                ("id", J::Int(p.id)),
                                ("name", p.name.clone()),
                                ("muted", J::Bool(quiet_people.contains(&p.id))),
                            ]),
                            count: 0,
                            until: 0,
                            sort,
                        },
                    ));
                    by_person.len() - 1
                }
            };
            let row = &mut by_person[pi].1;
            row.count += n;
            row.until = row.until.max(until);
        }
    }
    let listed = |mut rows: Vec<Row>| {
        rows.sort_by(|a, b| (-(a.count as i128), &a.sort).cmp(&(-(b.count as i128), &b.sort)));
        J::Arr(
            rows.into_iter()
                .map(|mut r| {
                    r.json.set("count", J::Int(r.count));
                    r.json.set("until", J::Int(r.until));
                    r.json
                })
                .collect(),
        )
    };
    Ok(obj([
        ("count", J::Int(count)),
        ("since", since),
        ("by_person", listed(by_person.into_iter().map(|(_, r)| r).collect())),
        ("by_account", listed(by_account.into_iter().map(|(_, r)| r).collect())),
        ("muted", who),
    ]))
}
