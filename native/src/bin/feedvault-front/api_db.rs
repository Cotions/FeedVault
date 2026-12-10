//! The database side of the native API: read-only connections to the
//! library's SQLite file, and a cache that can never serve an answer older
//! than the last write.
//!
//! The cache works as the backend's db._memo does: each value is stored
//! with the database's ``PRAGMA data_version`` as read before its read
//! transaction began, on a connection of its own that never writes. SQLite
//! changes that number whenever another connection (the backend's, in any
//! thread or process) commits, so a value is served again only while
//! nothing was written since. A commit landing between the read of the
//! version and the start of the transaction can only make a cached value
//! newer than its label, never older.

use std::any::Any;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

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

type Cached = Arc<dyn Any + Send + Sync>;

#[derive(Default)]
pub struct ApiDb {
    idle: Mutex<Vec<(PathBuf, Connection)>>,
    watch: Mutex<Option<(PathBuf, Connection)>>,
    /// key -> (data_version, value), oldest first.
    cache: Mutex<Vec<(String, i64, Cached)>>,
    /// The database the cache is for.
    cache_db: Mutex<Option<PathBuf>>,
}

fn open(db: &Path) -> R<Connection> {
    let c = Connection::open_with_flags(db, OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX)?;
    c.busy_timeout(std::time::Duration::from_secs(5))?;
    Ok(c)
}

/// A connection taken from the pool for one request, on a read transaction
/// of its own; given back when dropped.
pub struct Reader<'a> {
    owner: &'a ApiDb,
    db: PathBuf,
    conn: Option<Connection>,
    /// The data_version read just before the transaction began.
    pub version: i64,
}

impl std::ops::Deref for Reader<'_> {
    type Target = Connection;
    fn deref(&self) -> &Connection {
        self.conn.as_ref().unwrap()
    }
}

impl Drop for Reader<'_> {
    fn drop(&mut self) {
        let Some(conn) = self.conn.take() else { return };
        if conn.execute_batch("ROLLBACK").is_err() && !conn.is_autocommit() {
            return; // stuck in a transaction: not reused
        }
        let mut idle = self.owner.idle.lock().unwrap();
        if idle.len() < IDLE_MAX {
            idle.push((std::mem::take(&mut self.db), conn));
        }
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

    fn data_version(&self, db: &Path) -> R<i64> {
        let mut watch = self.watch.lock().unwrap();
        if watch.as_ref().map(|(p, _)| p.as_path()) != Some(db) {
            *watch = Some((db.to_path_buf(), open(db)?));
        }
        let conn = &watch.as_ref().unwrap().1;
        Ok(conn.query_row("PRAGMA data_version", [], |r| r.get(0))?)
    }

    /// A pooled connection to ``db`` with a read transaction begun.
    pub fn reader(&self, db: &Path) -> R<Reader<'_>> {
        let found = {
            let mut idle = self.idle.lock().unwrap();
            idle.iter().position(|(p, _)| p == db).map(|i| idle.swap_remove(i).1)
        };
        let conn = match found {
            Some(c) => c,
            None => open(db)?,
        };
        let version = self.data_version(db)?;
        conn.execute_batch("BEGIN")?;
        // A read transaction starts at its first read: make it now, so the
        // snapshot is no older than the version above.
        conn.query_row("SELECT 1 FROM sqlite_master LIMIT 1", [], |_| Ok(()))
            .or_else(|e| match e {
                rusqlite::Error::QueryReturnedNoRows => Ok(()),
                e => Err(e),
            })?;
        Ok(Reader {
            owner: self,
            db: db.to_path_buf(),
            conn: Some(conn),
            version,
        })
    }

    /// ``compute(reader)``, cached under ``key`` until the next write.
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
        {
            let cache = self.cache.lock().unwrap();
            if let Some((_, v, val)) = cache.iter().find(|(k, _, _)| k == key) {
                if *v == r.version {
                    if let Ok(val) = val.clone().downcast::<T>() {
                        return Ok(val);
                    }
                }
            }
        }
        let value = Arc::new(compute(r)?);
        let mut cache = self.cache.lock().unwrap();
        cache.retain(|(k, _, _)| k != key);
        while cache.len() >= CACHE_MAX {
            cache.remove(0);
        }
        cache.push((key.to_string(), r.version, value.clone() as Cached));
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
