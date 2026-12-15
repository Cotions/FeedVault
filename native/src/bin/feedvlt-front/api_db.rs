//! The database side of the native API: read-only connections to the
//! library's SQLite file, and a cache that can never serve an answer older
//! than the last write to what it read.
//!
//! The cache works as the backend's db._memo does (#310): each value is
//! stored with the tables its statements read (SQLite's authorizer reports
//! them as they are prepared, nested memos' included) and those tables'
//! write counts (table_versions, bumped by triggers on every insert, update
//! or delete, from any connection or process). A value is served again
//! while none of them changed: a review decision no longer drops the
//! account list. A value that read a table not counted (the FTS index, a
//! database before migration 38) carries ``PRAGMA data_version`` instead,
//! which any commit by another connection changes.
//!
//! Both are read before the read transaction begins, on a connection of
//! their own that never writes: a commit landing in between can only make
//! a cached value newer than its label, never older.

use std::any::Any;
use std::collections::{BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

use rusqlite::hooks::{AuthAction, AuthContext, Authorization};
use rusqlite::{Connection, OpenFlags};

use crate::api_json::Unsupported;

/// Why a request is handed to the backend after all: a case this side does
/// not reproduce, or an error (the backend then answers, or reports, it).
#[derive(Debug)]
pub struct Bail;

impl From<rusqlite::Error> for Bail {
    fn from(_: rusqlite::Error) -> Bail {
        Bail
    }
}

impl From<Unsupported> for Bail {
    fn from(_: Unsupported) -> Bail {
        Bail
    }
}

pub type R<T> = Result<T, Bail>;

const CACHE_MAX: usize = 128; // db.CACHE_MAX
const IDLE_MAX: usize = 16;
/// A table read outside the main database (db.UNVERSIONED): never counted.
const UNVERSIONED: &str = " unversioned";

type Cached = Arc<dyn Any + Send + Sync>;
/// The tables a memo is computing reads, innermost memo last.
type Reads = Arc<Mutex<Vec<BTreeSet<String>>>>;
type Counts = Arc<HashMap<String, i64>>;

/// What a cached value is valid for (db._label).
#[derive(PartialEq, Debug)]
enum Label {
    Counts(Vec<i64>),
    Any(i64),
}

fn label(tables: &[String], gen: i64, counts: &HashMap<String, i64>) -> Label {
    let mut out = Vec::with_capacity(tables.len());
    for t in tables {
        match counts.get(t) {
            Some(v) => out.push(*v),
            None => return Label::Any(gen),
        }
    }
    Label::Counts(out)
}

struct Entry {
    key: String,
    /// Sorted, each once.
    tables: Arc<Vec<String>>,
    label: Label,
    value: Cached,
}

struct Pooled {
    conn: Connection,
    reads: Reads,
}

struct Watch {
    db: PathBuf,
    conn: Connection,
    /// The counts as of a data_version.
    counts: Option<(i64, Counts)>,
}

#[derive(Default)]
pub struct ApiDb {
    idle: Mutex<Vec<(PathBuf, Pooled)>>,
    watch: Mutex<Option<Watch>>,
    /// Oldest first.
    cache: Mutex<Vec<Entry>>,
    /// The database the cache is for.
    cache_db: Mutex<Option<PathBuf>>,
}

fn open(db: &Path) -> R<Connection> {
    let c = Connection::open_with_flags(db, OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX)?;
    c.busy_timeout(std::time::Duration::from_secs(5))?;
    Ok(c)
}

/// A pooled connection: its authorizer adds each table a statement reads
/// to the innermost memo computing, if any (db._Reads).
fn open_pooled(db: &Path) -> R<Pooled> {
    let conn = open(db)?;
    let reads: Reads = Arc::default();
    let seen = reads.clone();
    conn.authorizer(Some(move |ctx: AuthContext<'_>| {
        if let AuthAction::Read { table_name, .. } = ctx.action {
            if !table_name.is_empty() {
                if let Some(top) = seen.lock().unwrap().last_mut() {
                    let name = match ctx.database_name {
                        Some("main") | None => table_name,
                        _ => UNVERSIONED,
                    };
                    if !top.contains(name) {
                        top.insert(name.to_string());
                    }
                }
            }
        }
        Authorization::Allow
    }));
    Ok(Pooled { conn, reads })
}

/// A connection taken from the pool for one request, on a read transaction
/// of its own; given back when dropped.
pub struct Reader<'a> {
    owner: &'a ApiDb,
    db: PathBuf,
    conn: Option<Pooled>,
    /// The data_version and table counts read just before the transaction began.
    version: i64,
    counts: Counts,
}

impl std::ops::Deref for Reader<'_> {
    type Target = Connection;
    fn deref(&self) -> &Connection {
        &self.conn.as_ref().unwrap().conn
    }
}

impl Drop for Reader<'_> {
    fn drop(&mut self) {
        let Some(p) = self.conn.take() else { return };
        p.reads.lock().unwrap().clear();
        if p.conn.execute_batch("ROLLBACK").is_err() && !p.conn.is_autocommit() {
            return; // stuck in a transaction: not reused
        }
        let mut idle = self.owner.idle.lock().unwrap();
        if idle.len() < IDLE_MAX {
            idle.push((std::mem::take(&mut self.db), p));
        }
    }
}

impl Reader<'_> {
    fn reads(&self) -> &Reads {
        &self.conn.as_ref().unwrap().reads
    }
}

impl ApiDb {
    /// Forgets the connections and the cache: another library, or another
    /// configuration (the cover rules follow ffmpeg's presence).
    pub fn clear(&self) {
        self.idle.lock().unwrap().clear();
        *self.watch.lock().unwrap() = None;
        self.cache.lock().unwrap().clear();
    }

    /// db._snapshot: (data_version, {table: write count}), the counts read
    /// again only when the data_version moved, and after it.
    fn snapshot(&self, db: &Path) -> R<(i64, Counts)> {
        let mut watch = self.watch.lock().unwrap();
        if watch.as_ref().map(|w| w.db.as_path()) != Some(db) {
            *watch = Some(Watch {
                db: db.to_path_buf(),
                conn: open(db)?,
                counts: None,
            });
        }
        let w = watch.as_mut().unwrap();
        let gen: i64 = w.conn.query_row("PRAGMA data_version", [], |r| r.get(0))?;
        if let Some((g, c)) = &w.counts {
            if *g == gen {
                return Ok((gen, c.clone()));
            }
        }
        let mut counts = HashMap::new();
        // Not there (a database before migration 38): nothing is counted.
        if let Ok(mut st) = w.conn.prepare("SELECT name, v FROM table_versions") {
            let mut q = st.query([])?;
            while let Some(row) = q.next()? {
                counts.insert(row.get::<_, String>(0)?, row.get::<_, i64>(1)?);
            }
        }
        let counts = Arc::new(counts);
        w.counts = Some((gen, counts.clone()));
        Ok((gen, counts))
    }

    /// A pooled connection to ``db`` with a read transaction begun.
    pub fn reader(&self, db: &Path) -> R<Reader<'_>> {
        let found = {
            let mut idle = self.idle.lock().unwrap();
            idle.iter().position(|(p, _)| p == db).map(|i| idle.swap_remove(i).1)
        };
        let p = match found {
            Some(c) => c,
            None => open_pooled(db)?,
        };
        let (version, counts) = self.snapshot(db)?;
        p.conn.execute_batch("BEGIN")?;
        // A read transaction starts at its first read: make it now, so the
        // snapshot is no older than the version above.
        p.conn
            .query_row("SELECT 1 FROM sqlite_master LIMIT 1", [], |_| Ok(()))
            .or_else(|e| match e {
                rusqlite::Error::QueryReturnedNoRows => Ok(()),
                e => Err(e),
            })?;
        Ok(Reader {
            owner: self,
            db: db.to_path_buf(),
            conn: Some(p),
            version,
            counts,
        })
    }

    /// ``compute(reader)``, cached under ``key`` until a table it read is
    /// written to (db._memo). Memos called inside ``compute`` add their
    /// tables to its own.
    pub fn memo<T: Any + Send + Sync>(
        &self,
        r: &Reader<'_>,
        key: &str,
        compute: impl FnOnce(&Reader<'_>) -> R<T>,
    ) -> R<Arc<T>> {
        {
            let mut cache_db = self.cache_db.lock().unwrap();
            if cache_db.as_deref() != Some(r.db.as_path()) {
                self.cache.lock().unwrap().clear();
                *cache_db = Some(r.db.clone());
            }
        }
        let hit = {
            let cache = self.cache.lock().unwrap();
            cache
                .iter()
                .find(|e| e.key == key)
                .filter(|e| e.label == label(&e.tables, r.version, &r.counts))
                .and_then(|e| Some((e.tables.clone(), e.value.clone().downcast::<T>().ok()?)))
        };
        if let Some((tables, value)) = hit {
            if let Some(top) = r.reads().lock().unwrap().last_mut() {
                top.extend(tables.iter().cloned());
            }
            return Ok(value);
        }
        r.reads().lock().unwrap().push(BTreeSet::new());
        let result = compute(r);
        let read = {
            let mut reads = r.reads().lock().unwrap();
            let read = reads.pop().unwrap_or_default();
            if let Some(top) = reads.last_mut() {
                top.extend(read.iter().cloned());
            }
            read
        };
        let value = Arc::new(result?);
        let tables: Vec<String> = read.into_iter().collect();
        let entry = Entry {
            key: key.to_string(),
            label: label(&tables, r.version, &r.counts),
            tables: Arc::new(tables),
            value: value.clone() as Cached,
        };
        let mut cache = self.cache.lock().unwrap();
        cache.retain(|e| e.key != key);
        while cache.len() >= CACHE_MAX {
            cache.remove(0);
        }
        cache.push(entry);
        Ok(value)
    }
}

/// One row's columns, read as the backend's Python reads them.
pub mod col {
    use super::{Bail, R};
    use crate::api_json::J;
    use rusqlite::types::ValueRef;
    use rusqlite::Row;

    /// Any value, as Python's sqlite3 gives it (a BLOB is bytes, which
    /// jsonify refuses: the backend answers that).
    pub fn any(row: &Row, i: usize) -> R<J> {
        Ok(match row.get_ref(i)? {
            ValueRef::Null => J::Null,
            ValueRef::Integer(n) => J::Int(n),
            ValueRef::Real(x) => J::Float(x),
            ValueRef::Text(t) => J::Str(std::str::from_utf8(t).map_err(|_| Bail)?.to_string()),
            ValueRef::Blob(_) => return Err(Bail),
        })
    }

    /// A value the backend adds or compares as a whole number (or None).
    pub fn int(row: &Row, i: usize) -> R<Option<i64>> {
        match row.get_ref(i)? {
            ValueRef::Null => Ok(None),
            ValueRef::Integer(n) => Ok(Some(n)),
            _ => Err(Bail),
        }
    }

    /// A text value (or None).
    pub fn text(row: &Row, i: usize) -> R<Option<String>> {
        match row.get_ref(i)? {
            ValueRef::Null => Ok(None),
            ValueRef::Text(t) => Ok(Some(std::str::from_utf8(t).map_err(|_| Bail)?.to_string())),
            _ => Err(Bail),
        }
    }

    /// Python's truth value of a column (bool(row[i])), for the numbers it holds.
    pub fn truth(row: &Row, i: usize) -> R<bool> {
        Ok(match row.get_ref(i)? {
            ValueRef::Null => false,
            ValueRef::Integer(n) => n != 0,
            ValueRef::Real(x) => x != 0.0,
            ValueRef::Text(t) => !t.is_empty(),
            ValueRef::Blob(b) => !b.is_empty(),
        })
    }
}

#[cfg(test)]
mod tests {
    /// The bundled SQLite has the fix for CVE-2025-6965 (3.50.2).
    #[test]
    fn bundled_sqlite_is_patched() {
        let c = rusqlite::Connection::open_in_memory().unwrap();
        let v: String = c.query_row("SELECT sqlite_version()", [], |r| r.get(0)).unwrap();
        let parts: Vec<u32> = v.split('.').map(|p| p.parse().unwrap()).collect();
        assert!(parts >= vec![3, 50, 2], "bundled SQLite {v}");
    }
}
