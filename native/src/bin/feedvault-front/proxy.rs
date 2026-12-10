//! Everything the front does not serve itself goes to the Flask app on its
//! loopback port, as it came: the method, the path and query, the headers
//! (Host included: the backend's own Host check still decides) and the body,
//! streamed both ways. The answer comes back as the backend made it: its
//! status, ETag, 304s, gzip and streamed bodies untouched. Only the
//! hop-by-hop headers of each connection are left to each side.

use bytes::Bytes;
use http_body_util::{combinators::BoxBody, BodyExt, Full};
use hyper::body::Incoming;
use hyper::header::{HeaderMap, HeaderName, CONNECTION};
use hyper::{Request, Response, StatusCode, Uri};
use hyper_util::client::legacy::{connect::HttpConnector, Client};
use hyper_util::rt::TokioExecutor;

pub type BoxError = Box<dyn std::error::Error + Send + Sync>;
pub type Body = BoxBody<Bytes, BoxError>;
pub type Resp = Response<Body>;

pub struct Proxy {
    client: Client<HttpConnector, Incoming>,
    authority: String,
}

const HOP_BY_HOP: [&str; 9] = [
    "connection",
    "keep-alive",
    "proxy-connection",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
];

/// Drops the hop-by-hop headers, and those the Connection header names.
fn strip_hop_by_hop(headers: &mut HeaderMap) {
    let named: Vec<HeaderName> = headers
        .get_all(CONNECTION)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .filter_map(|n| HeaderName::from_bytes(n.trim().as_bytes()).ok())
        .collect();
    for n in named {
        headers.remove(n);
    }
    for n in HOP_BY_HOP {
        headers.remove(n);
    }
}

pub fn text(status: StatusCode, msg: &'static str) -> Resp {
    Response::builder()
        .status(status)
        .header("content-type", "text/plain; charset=utf-8")
        .body(Full::new(Bytes::from_static(msg.as_bytes())).map_err(|e| match e {}).boxed())
        .unwrap()
}

impl Proxy {
    pub fn new(port: u16) -> Proxy {
        let mut connector = HttpConnector::new();
        connector.set_nodelay(true);
        let client = Client::builder(TokioExecutor::new())
            // The request's own Host goes on, or none when it had none:
            // the backend refuses a foreign or missing one itself.
            .set_host(false)
            // Each idle connection holds one of Werkzeug's threads.
            .pool_max_idle_per_host(16)
            .pool_idle_timeout(std::time::Duration::from_secs(20))
            .build(connector);
        Proxy { client, authority: format!("127.0.0.1:{port}") }
    }

    pub async fn forward(&self, req: Request<Incoming>) -> Resp {
        let (mut parts, body) = req.into_parts();
        let path = parts.uri.path_and_query().map(|p| p.as_str()).unwrap_or("/");
        parts.uri = match Uri::builder().scheme("http").authority(self.authority.as_str()).path_and_query(path).build() {
            Ok(u) => u,
            Err(_) => return text(StatusCode::BAD_REQUEST, "bad request target"),
        };
        parts.version = hyper::Version::HTTP_11;
        strip_hop_by_hop(&mut parts.headers);
        // hyper answers a client's 100-continue itself as the body is read.
        parts.headers.remove(hyper::header::EXPECT);
        match self.client.request(Request::from_parts(parts, body)).await {
            Ok(resp) => {
                let (mut parts, body) = resp.into_parts();
                strip_hop_by_hop(&mut parts.headers);
                Response::from_parts(parts, body.map_err(|e| Box::new(e) as BoxError).boxed())
            }
            Err(e) => {
                eprintln!("[front] backend unreachable: {e}");
                text(StatusCode::BAD_GATEWAY, "FeedVault's backend did not answer")
            }
        }
    }
}
