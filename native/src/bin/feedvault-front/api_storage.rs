//! GET /api/storage (and ?person=<id>), as backend/app.py (get_storage) and
//! backend/db.py (storage, _storage, _storage_decided, _largest) answer it:
//! disk use by account, kind and year from the summaries kept by triggers
//! (storage_sums, storage_decided: migration 40), each account's kept and
//! unreviewed bytes, the largest files, and what the trash holds.
//!
//! The trash total is the backend's (trash.usage): it counts manifests it
//! keeps parsed and entries it measured, in its own memory. It tells this
//! side each total it finds (trash.on_usage), with the signature (mtime_ns,
//! size, inode) of every manifest it read, by which alone it reads them
//! again. A request is answered here only while those manifests are the
//! same on disk and the roots are the library's; otherwise the backend
//! answers it (and tells the new total). The other change to a total, a
//! measure taken by a Trash request, is sent before that request's answer,
//! and forgotten here once the answer comes (main.rs): the next request
//! goes to the backend unless a newer total arrived since.

use std::collections::HashMap;
use std::os::unix::fs::MetadataExt;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use rusqlite::params_from_iter;
use rusqlite::types::Value;

use crate::api::Query;
use crate::api_accounts::{accounts, Accounts};
use crate::api_db::{col, ApiDb, Bail, Reader, R};
use crate::api_json::{obj, J};
use crate::api_posts::{person_arg, Env, PERSON_ACCOUNTS};
use crate::Library;

const LARGEST: i64 = 100; // db.LARGEST

type Key = (String, String);
/// (mtime_ns, size, inode), as os.stat gives them.
type Sig = (i128, u64, u64);

// ---------------------------------------------------------------------------
// The trash total, as the backend last said
// ---------------------------------------------------------------------------

struct Trash {
    roots: Vec<String>,
    manifests: Vec<(PathBuf, Option<Sig>)>,
    files: i64,
    bytes: i64,
}

static TRASH: Mutex<Option<Arc<Trash>>> = Mutex::new(None);

fn parse_trash(v: &serde_json::Value) -> Option<Trash> {
    let roots = v
        .get("roots")?
        .as_array()?
        .iter()
        .map(|r| r.as_str().map(str::to_string))
        .collect::<Option<Vec<_>>>()?;
    let mut manifests = vec![];
    for m in v.get("manifests")?.as_array()? {
        let m = m.as_array()?;
        let [path, sig] = &m[..] else { return None };
        let path = PathBuf::from(path.as_str()?);
        let sig = match sig {
            serde_json::Value::Null => None,
            s => {
                let s = s.as_array()?;
                let [t, n, ino] = &s[..] else { return None };
                Some((i128::from(t.as_i64()?), n.as_u64()?, ino.as_u64()?))
            }
        };
        manifests.push((path, sig));
    }
    Some(Trash {
        roots,
        manifests,
        files: v.get("files")?.as_i64()?,
        bytes: v.get("bytes")?.as_i64()?,
    })
}

/// A line from the backend about the trash ({"trash": {roots, manifests,
/// files, bytes}}): taken (true), or not one (false). One it cannot read
/// leaves no total: the backend answers until the next.
pub fn trash_message(line: &str) -> bool {
    let Ok(v) = serde_json::from_str::<serde_json::Value>(line) else {
        return false;
    };
    let Some(t) = v.get("trash") else { return false };
    *TRASH.lock().unwrap() = parse_trash(t).map(Arc::new);
    true
}

/// Forget the total: another library, or a Trash request answered (it may
/// have measured an entry).
pub fn forget_trash() {
    *TRASH.lock().unwrap() = None;
}

fn sig_of(path: &PathBuf) -> Option<Sig> {
    let m = std::fs::metadata(path).ok()?;
    Some((
        i128::from(m.mtime()) * 1_000_000_000 + i128::from(m.mtime_nsec()),
        m.size(),
        m.ino(),
    ))
}

/// {"files", "bytes"} of the trash, when what the backend said still holds.
fn trash_now(lib: &Library) -> R<J> {
    let t = TRASH.lock().unwrap().clone().ok_or(Bail)?;
    if t.roots.len() != lib.roots.len()
        || t.roots.iter().zip(&lib.roots).any(|(a, b)| b.to_str() != Some(a.as_str()))
    {
        return Err(Bail);
    }
    for (path, sig) in &t.manifests {
        if sig_of(path) != *sig {
            return Err(Bail);
        }
    }
    Ok(obj([("files", J::Int(t.files)), ("bytes", J::Int(t.bytes))]))
}

// ---------------------------------------------------------------------------
// db.storage
// ---------------------------------------------------------------------------

/// db._person_accounts: a summary's rows of ``person``'s accounts, or all.
fn person_accounts(person: Option<i64>) -> (String, Vec<Value>) {
    match person {
        None => (String::new(), vec![]),
        Some(p) => (
            format!("WHERE (platform, author_id) IN ({PERSON_ACCOUNTS})"),
            vec![Value::Integer(p); 3],
        ),
    }
}

/// The account a summary row's (platform, id) counts for: its alias's, when
/// that is an account (as _storage and _storage_decided map it).
fn account_of(acc: &Accounts, key: Key) -> Key {
    match acc.alias.get(&key) {
        Some(to) if acc.by_key.contains_key(&(key.0.clone(), to.clone())) => (key.0, to.clone()),
        _ => key,
    }
}

fn add(t: &mut [i64; 3], posts: i64, media: i64, size: i64) -> R<()> {
    t[0] = t[0].checked_add(posts).ok_or(Bail)?;
    t[1] = t[1].checked_add(media).ok_or(Bail)?;
    t[2] = t[2].checked_add(size).ok_or(Bail)?;
    Ok(())
}

fn sums(t: &[i64; 3]) -> [(&'static str, J); 3] {
    [("posts", J::Int(t[0])), ("media", J::Int(t[1])), ("bytes", J::Int(t[2]))]
}

/// db._storage: (totals, by_author as (account, bytes, row), by_kind, by_year).
struct Sizes {
    totals: J,
    by_author: Vec<(Key, i64, J)>,
    by_kind: J,
    by_year: J,
}

fn sizes(db: &ApiDb, r: &Reader<'_>, person: Option<i64>) -> R<Sizes> {
    let (wh, args) = person_accounts(person);
    let acc = accounts(db, r)?;
    let mut totals = [0i64; 3];
    let (mut by_kind, mut by_year): (Vec<(String, [i64; 3])>, Vec<(Option<i64>, [i64; 3])>) = (vec![], vec![]);
    let mut by_author: Vec<(Key, [i64; 3])> = vec![];
    let mut at: HashMap<Key, usize> = HashMap::new();
    let mut last: Option<(Key, usize)> = None;
    let mut st = r.prepare(&format!(
        "SELECT platform, author_id, kind, year, posts, media, bytes FROM storage_sums {wh}
         ORDER BY platform, author_id, kind, year"
    ))?;
    let mut q = st.query(params_from_iter(args.iter()))?;
    while let Some(row) = q.next()? {
        let platform = col::text(row, 0)?.ok_or(Bail)?;
        let aid = col::text(row, 1)?;
        let kind = col::text(row, 2)?.ok_or(Bail)?;
        let year = col::int(row, 3)?;
        let posts = col::int(row, 4)?.ok_or(Bail)?;
        let media = col::int(row, 5)?.ok_or(Bail)?;
        let size = col::int(row, 6)?.ok_or(Bail)?;
        add(&mut totals, posts, media, size)?;
        let k = match by_kind.iter().position(|(k, _)| *k == kind) {
            Some(i) => i,
            None => {
                by_kind.push((kind, [0; 3]));
                by_kind.len() - 1
            }
        };
        add(&mut by_kind[k].1, posts, media, size)?;
        let y = match by_year.iter().position(|(y, _)| *y == year) {
            Some(i) => i,
            None => {
                by_year.push((year, [0; 3]));
                by_year.len() - 1
            }
        };
        add(&mut by_year[y].1, posts, media, size)?;
        let Some(aid) = aid else { continue };
        let key = (platform, aid);
        // The rows come account by account.
        let i = match &last {
            Some((k, i)) if *k == key => *i,
            _ => {
                let canon = account_of(&acc, key.clone());
                let i = *at.entry(canon.clone()).or_insert_with(|| {
                    by_author.push((canon, [0; 3]));
                    by_author.len() - 1
                });
                last = Some((key, i));
                i
            }
        };
        add(&mut by_author[i].1, posts, media, size)?;
    }
    let by_size = |rows: &mut Vec<(J, i64)>| rows.sort_by(|a, b| b.1.cmp(&a.1));
    let mut kinds: Vec<(J, i64)> = by_kind
        .into_iter()
        .map(|(k, t)| {
            let [p, m, b] = sums(&t);
            (obj([("kind", J::Str(k)), p, m, b]), t[2])
        })
        .collect();
    by_size(&mut kinds);
    by_year.sort_by_key(|(y, _)| (y.is_none(), y.unwrap_or(0)));
    let years = by_year
        .into_iter()
        .map(|(y, t)| {
            let [p, m, b] = sums(&t);
            obj([("year", y.into()), p, m, b])
        })
        .collect();
    let mut authors = vec![];
    for (key, t) in by_author {
        let a = acc.by_key.get(&key).ok_or(Bail)?; // names[key]: a KeyError there
        let [p, m, b] = sums(&t);
        let row = obj([
            ("platform", J::Str(key.0.clone())),
            ("id", J::Str(key.1.clone())),
            ("handle", a.handle.clone().into()),
            ("name", a.name.clone().into()),
            ("aliases", J::Arr(a.aliases.iter().map(|x| J::Str(x.clone())).collect())),
            ("person", a.person.as_ref().map_or(J::Null, |p| p.json())),
            p,
            m,
            b,
        ]);
        authors.push((key, t[2], row));
    }
    authors.sort_by(|a, b| b.1.cmp(&a.1));
    let [p, m, b] = sums(&totals);
    Ok(Sizes {
        totals: obj([p, m, b]),
        by_author: authors,
        by_kind: J::Arr(kinds.into_iter().map(|(j, _)| j).collect()),
        by_year: J::Arr(years),
    })
}

/// db._storage_decided: {account: [(decision, bytes)]}, of the posts that
/// have a decision.
fn decided(db: &ApiDb, r: &Reader<'_>, person: Option<i64>) -> R<HashMap<Key, Vec<(String, i64)>>> {
    let (wh, args) = person_accounts(person);
    let acc = accounts(db, r)?;
    let mut out: HashMap<Key, Vec<(String, i64)>> = HashMap::new();
    let mut st = r.prepare(&format!(
        "SELECT platform, author_id, decision, bytes FROM storage_decided {wh}"
    ))?;
    let mut q = st.query(params_from_iter(args.iter()))?;
    while let Some(row) = q.next()? {
        let key = (col::text(row, 0)?.ok_or(Bail)?, col::text(row, 1)?.ok_or(Bail)?);
        let decision = col::text(row, 2)?.ok_or(Bail)?;
        let size = col::int(row, 3)?.ok_or(Bail)?;
        let by = out.entry(account_of(&acc, key)).or_default();
        match by.iter_mut().find(|(d, _)| *d == decision) {
            Some(slot) => slot.1 = slot.1.checked_add(size).ok_or(Bail)?,
            None => by.push((decision, size)),
        }
    }
    Ok(out)
}

/// db._largest: the LARGEST media not missing, biggest first.
fn largest(r: &Reader<'_>, person: Option<i64>, env: Env) -> R<J> {
    let (clause, mut args) = match person {
        None => (String::new(), vec![]),
        Some(p) => (
            format!(
                "AND p.n IN (SELECT pp.n FROM ({PERSON_ACCOUNTS}) pa \
                 JOIN posts pp ON pp.platform = pa.platform AND pp.author_id = pa.author_id)"
            ),
            vec![Value::Integer(p); 3],
        ),
    };
    args.push(Value::Integer(LARGEST));
    let mut st = r.prepare(&format!(
        "SELECT m.id, m.post_id, m.kind, m.size, m.poster_path,
                p.platform, p.post_id AS short_id, p.author_id, p.author_handle
         FROM media m JOIN posts p ON p.id = m.post_id
         WHERE m.missing = 0 AND m.size IS NOT NULL {clause}
         ORDER BY m.size DESC LIMIT ?"
    ))?;
    let mut q = st.query(params_from_iter(args.iter()))?;
    let mut out = vec![];
    while let Some(row) = q.next()? {
        let id = col::int(row, 0)?.ok_or(Bail)?;
        let kind = col::any(row, 2)?;
        let thumb = kind != J::Str("video".into()) || col::truth(row, 4)? || env.ffmpeg.ok_or(Bail)?;
        out.push(obj([
            ("media_id", J::Int(id)),
            ("post", col::any(row, 1)?),
            ("platform", col::any(row, 5)?),
            ("post_id", col::any(row, 6)?),
            ("author", obj([("id", col::any(row, 7)?), ("handle", col::any(row, 8)?)])),
            ("kind", kind),
            ("bytes", col::any(row, 3)?),
            (
                "thumb_url",
                if thumb {
                    J::Str(format!("/media/{id}/thumb"))
                } else {
                    J::Null
                },
            ),
        ]));
    }
    Ok(J::Arr(out))
}

/// db.storage: the three parts cached apart (a decision leaves the sizes),
/// and the whole.
fn storage_of(db: &ApiDb, r: &Reader<'_>, person: Option<i64>, env: Env) -> R<J> {
    let base = db.memo(r, &format!("storage-sizes|{person:?}"), |r| sizes(db, r, person))?;
    let dec = db.memo(r, &format!("storage-decided|{person:?}"), |r| decided(db, r, person))?;
    let big = db.memo(r, &format!("storage-largest|{person:?}"), |r| largest(r, person, env))?;
    let mut by_author = Vec::with_capacity(base.by_author.len());
    for (key, size, row) in &base.by_author {
        let d = dec.get(key).map_or(&[][..], |v| &v[..]);
        let kept = d.iter().find(|(k, _)| k == "keep").map_or(0, |(_, b)| *b);
        let mut all = 0i64;
        for (_, b) in d {
            all = all.checked_add(*b).ok_or(Bail)?;
        }
        let mut row = row.clone();
        row.set("kept_bytes", J::Int(kept));
        row.set("unreviewed_bytes", J::Int(size.checked_sub(all).ok_or(Bail)?));
        by_author.push(row);
    }
    Ok(obj([
        ("totals", base.totals.clone()),
        ("by_author", J::Arr(by_author)),
        ("by_kind", base.by_kind.clone()),
        ("by_year", base.by_year.clone()),
        ("largest", (*big).clone()),
    ]))
}

/// GET /api/storage: db.storage plus the trash total (app.get_storage).
pub fn storage(db: &ApiDb, r: &Reader<'_>, lib: &Library, q: &Query, env: Env) -> R<J> {
    let trash = trash_now(lib)?;
    let person = person_arg(q, "person");
    let v = db.memo(r, &format!("storage|{person:?}"), |r| storage_of(db, r, person, env))?;
    let mut out = (*v).clone();
    out.set("trash", trash);
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn trash_messages() {
        let line = r#"{"trash": {"roots": ["/a"], "manifests": [["/a/.feedvault-trash/.manifest.jsonl", [1700000000123456789, 10, 42]], ["/b/m", null]], "files": 3, "bytes": 99}}"#;
        let t = parse_trash(&serde_json::from_str::<serde_json::Value>(line).unwrap()["trash"]).unwrap();
        assert_eq!(t.roots, vec!["/a".to_string()]);
        assert_eq!(t.manifests[0].1, Some((1700000000123456789, 10, 42)));
        assert_eq!(t.manifests[1].1, None);
        assert_eq!((t.files, t.bytes), (3, 99));
        assert!(parse_trash(&serde_json::json!({"roots": [], "manifests": [], "files": 1.5, "bytes": 0})).is_none());
        assert!(!trash_message(r#"{"db": "/x", "roots": []}"#));
        assert!(!trash_message("not json"));
    }

    #[test]
    fn the_trash_total_holds_while_its_manifests_do() {
        let dir = std::env::temp_dir().join(format!("fv-storage-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("manifest");
        std::fs::write(&path, b"{}\n").unwrap();
        let sig = sig_of(&path).unwrap();
        let lib = Library { roots: vec![dir.clone()], ..Default::default() };
        let set = |sig: Option<Sig>, roots: Vec<String>| {
            *TRASH.lock().unwrap() = Some(Arc::new(Trash {
                roots,
                manifests: vec![(path.clone(), sig), (dir.join("gone"), None)],
                files: 2,
                bytes: 5,
            }))
        };
        let root = dir.to_str().unwrap().to_string();
        set(Some(sig), vec![root.clone()]);
        assert_eq!(trash_now(&lib).unwrap(), obj([("files", J::Int(2)), ("bytes", J::Int(5))]));
        set(Some((sig.0, sig.1 + 1, sig.2)), vec![root.clone()]);
        assert!(trash_now(&lib).is_err());
        set(Some(sig), vec![]);
        assert!(trash_now(&lib).is_err());
        set(None, vec![root]);
        assert!(trash_now(&lib).is_err());
        forget_trash();
        assert!(trash_now(&lib).is_err());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
