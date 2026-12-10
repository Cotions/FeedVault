//! feedvault-front: the server on FeedVault's public port.
//!
//! The Python backend (backend/app.py) starts it and stays its parent:
//!
//!     feedvault-front --listen-fd N --upstream PORT
//!
//! - fd N is the public listening socket, bound by the backend (so the port
//!   check and its message stay the backend's, and nothing races for it);
//! - PORT is the loopback port the Flask app listens on;
//! - stdin carries the library the backend has open, one JSON line each
//!   time it changes: {"db": path, "roots": [path], "data": path, "ffmpeg":
//!   bool, "unicode": Python's Unicode database version}, and what the
//!   trash holds: {"trash": {...}} (api_storage.rs); ffmpeg's presence
//!   is checked again every few seconds (native.FFMPEG_POLL). Its end
//!   (the backend exited, however it exited) ends this process too.
//!
//! The files of /media/<id>, /media/<id>/poster and a cached
//! /media/<id>/thumb are served here (media.rs), with the backend's checks
//! and headers: streaming a video no longer waits on Python's lock.
//! Everything else, and any of those this side is not sure of (an error, a
//! foreign origin, a header it does not handle), goes to the Flask app
//! unchanged (proxy.rs), which answers it as it always did.

mod api;
mod api_accounts;
mod api_db;
mod api_json;
mod api_people;
mod api_posts;
mod api_storage;
mod media;
mod proxy;
mod pyuni;
mod werk;

use std::io::BufRead;
use std::os::fd::FromRawFd;
use std::path::PathBuf;
use std::sync::{Arc, RwLock};

use hyper::server::conn::http1;
use hyper::service::service_fn;
use hyper_util::rt::{TokioIo, TokioTimer};

/// The library the backend has open, as it last said.
#[derive(Default, Clone, Debug)]
pub struct Library {
    pub db: Option<PathBuf>,
    pub roots: Vec<PathBuf>,
    pub data: Option<PathBuf>,
    /// Whether ffmpeg can make a video's thumbnail (a cover's URL depends on it).
    pub ffmpeg: Option<bool>,
    /// The version of Python's Unicode database (unicodedata.unidata_version).
    pub unicode: Option<String>,
}

pub struct Shared {
    pub library: RwLock<Arc<Library>>,
    pub pool: media::Pool,
    pub api: api_db::ApiDb,
    pub proxy: proxy::Proxy,
    /// FEEDVAULT_FRONT_TRACE=1 (tests only): each answer says which side made
    /// it, in X-FeedVault-Front.
    pub trace: bool,
}

fn parse_library(line: &str) -> Option<Library> {
    let v: serde_json::Value = serde_json::from_str(line).ok()?;
    let path = |k: &str| v.get(k).and_then(|x| x.as_str()).filter(|s| !s.is_empty()).map(PathBuf::from);
    let roots = v
        .get("roots")?
        .as_array()?
        .iter()
        .filter_map(|r| r.as_str().map(PathBuf::from))
        .collect();
    let ffmpeg = v.get("ffmpeg").and_then(|x| x.as_bool());
    let unicode = v.get("unicode").and_then(|x| x.as_str()).map(str::to_string);
    Some(Library { db: path("db"), roots, data: path("data"), ffmpeg, unicode })
}

fn usage() -> ! {
    eprintln!("usage: feedvault-front --listen-fd N --upstream PORT  (started by FeedVault's backend)");
    std::process::exit(2)
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.iter().any(|a| a == "--version") {
        println!("feedvault-front {}", env!("CARGO_PKG_VERSION"));
        return;
    }
    let mut fd: Option<i32> = None;
    let mut upstream: Option<u16> = None;
    let mut it = args.iter().skip(1);
    while let Some(a) = it.next() {
        match a.as_str() {
            "--listen-fd" => fd = it.next().and_then(|v| v.parse().ok()),
            "--upstream" => upstream = it.next().and_then(|v| v.parse().ok()),
            _ => usage(),
        }
    }
    let (Some(fd), Some(upstream)) = (fd, upstream) else { usage() };
    if fd < 3 {
        usage();
    }
    // Ctrl+C in the terminal reaches the whole group: the backend shuts down
    // (and its exit closes our stdin); this one keeps answering until then.
    unsafe {
        libc::signal(libc::SIGINT, libc::SIG_IGN);
    }

    let shared = Arc::new(Shared {
        library: RwLock::new(Arc::new(Library::default())),
        pool: media::Pool::default(),
        api: api_db::ApiDb::default(),
        proxy: proxy::Proxy::new(upstream),
        trace: std::env::var("FEEDVAULT_FRONT_TRACE").as_deref() == Ok("1"),
    });

    // The backend's messages; its exit is ours.
    {
        let shared = shared.clone();
        std::thread::spawn(move || {
            let stdin = std::io::stdin();
            for line in stdin.lock().lines() {
                let Ok(line) = line else { break };
                if api_storage::trash_message(&line) {
                    continue; // what the trash holds (/api/storage)
                }
                // One it cannot read leaves no library: the old one's
                // roots may be the ones just removed, so every request goes
                // to the backend until the next message.
                let lib = parse_library(&line).unwrap_or_else(|| {
                    eprintln!("[front] a library message it cannot read: media go to the backend");
                    Library::default()
                });
                shared.pool.clear();
                shared.api.clear();
                api_storage::forget_trash();
                *shared.library.write().unwrap() = Arc::new(lib);
            }
            std::process::exit(0);
        });
    }

    let std_listener = unsafe { std::net::TcpListener::from_raw_fd(fd) };
    if let Err(e) = std_listener.set_nonblocking(true) {
        eprintln!("[front] fd {fd} is not a listening socket: {e}");
        std::process::exit(1);
    }
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
        .max_blocking_threads(64)
        .enable_all()
        .build()
        .expect("tokio runtime");
    rt.block_on(async move {
        let listener = match tokio::net::TcpListener::from_std(std_listener) {
            Ok(l) => l,
            Err(e) => {
                eprintln!("[front] cannot listen on fd {fd}: {e}");
                std::process::exit(1);
            }
        };
        loop {
            let (stream, _) = match listener.accept().await {
                Ok(s) => s,
                Err(e) => {
                    // Out of file descriptors and the like: try again shortly.
                    eprintln!("[front] accept: {e}");
                    tokio::time::sleep(std::time::Duration::from_millis(50)).await;
                    continue;
                }
            };
            let _ = stream.set_nodelay(true);
            let shared = shared.clone();
            tokio::spawn(async move {
                let svc = service_fn(move |req| {
                    let shared = shared.clone();
                    async move { Ok::<_, std::convert::Infallible>(handle(shared, req).await) }
                });
                let _ = http1::Builder::new()
                    .timer(TokioTimer::new())
                    .keep_alive(true)
                    .serve_connection(TokioIo::new(stream), svc)
                    .await;
            });
        }
    });
}

async fn handle(shared: Arc<Shared>, req: hyper::Request<hyper::body::Incoming>) -> proxy::Resp {
    let library = shared.library.read().unwrap().clone();
    let native = match api::try_serve(&shared, &library, &req).await {
        Some(resp) => Some(resp),
        None => media::try_serve(&shared, &library, &req).await,
    };
    if let Some(mut resp) = native {
        if shared.trace {
            resp.headers_mut().insert("x-feedvault-front", "native".parse().unwrap());
        }
        return resp;
    }
    // A Trash request may measure an entry again: the trash total it sent
    // before answering is newer than any this side holds, or is still to come.
    let trash = req.uri().path().starts_with("/api/trash");
    let mut resp = shared.proxy.forward(req).await;
    if trash {
        api_storage::forget_trash();
    }
    if shared.trace {
        resp.headers_mut().insert("x-feedvault-front", "proxy".parse().unwrap());
    }
    resp
}
