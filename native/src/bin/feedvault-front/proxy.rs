//! Everything the front does not serve itself goes to the Flask app on its
//! loopback port, as it came: the method, the path and query, the headers
//! (Host included: the backend's own Host check still decides) and the body,
//! streamed both ways. The answer comes back as the backend made it: its
//! status, ETag, 304s, gzip and streamed bodies untouched. Only the
//! hop-by-hop headers of each connection are left to each side.

use bytes::Bytes;
use http_body_util::{combinators::BoxBody, BodyExt, Full};
use hyper::body::Incoming;
use hyper::header::{HeaderMap, HeaderName, HeaderValue, CONNECTION, HOST};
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

/// Drops the hop-by-hop headers, and on an answer those its Connection
/// header names too.
///
/// Not on a request: there the names come from the client, and the backend
/// (as when it was reached directly) must see every header it was sent.
/// `Connection: origin, sec-fetch-site` would otherwise remove what
/// app._foreign_origin decides on, and make another site's request look
/// like the dashboard's.
fn strip_hop_by_hop(headers: &mut HeaderMap, named_too: bool) {
    if named_too {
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
    }
    for n in HOP_BY_HOP {
        headers.remove(n);
    }
}

/// The request's Host as the backend would have read it, reached directly:
/// Werkzeug takes an absolute-form target's authority over the Host header
/// (RFC 9112 3.2.2), so `GET http://evil.example/api/.. ` with `Host:
/// localhost` is refused there. The target sent on is the path only, so
/// its authority goes on as the Host. None: the Host header as it is.
pub fn target_host(uri: &Uri) -> Option<&str> {
    match (uri.scheme(), uri.authority()) {
        (Some(_), Some(a)) => Some(a.as_str()),
        _ => None,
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
        let original = parts.uri.clone();
        let path = parts.uri.path_and_query().map(|p| p.as_str()).unwrap_or("/");
        parts.uri = match Uri::builder().scheme("http").authority(self.authority.as_str()).path_and_query(path).build() {
            Ok(u) => u,
            Err(_) => return text(StatusCode::BAD_REQUEST, "bad request target"),
        };
        parts.version = hyper::Version::HTTP_11;
        strip_hop_by_hop(&mut parts.headers, false);
        if let Some(host) = target_host(&original) {
            match HeaderValue::from_str(host) {
                Ok(v) => {
                    parts.headers.insert(HOST, v);
                }
                Err(_) => return text(StatusCode::BAD_REQUEST, "bad request target"),
            }
        }
        // hyper answers a client's 100-continue itself as the body is read.
        parts.headers.remove(hyper::header::EXPECT);
        match self.client.request(Request::from_parts(parts, body)).await {
            Ok(resp) => {
                let (mut parts, body) = resp.into_parts();
                strip_hop_by_hop(&mut parts.headers, true);
                Response::from_parts(parts, body.map_err(|e| Box::new(e) as BoxError).boxed())
            }
            Err(e) => {
                eprintln!("[front] backend unreachable: {e}");
                text(StatusCode::BAD_GATEWAY, "FeedVault's backend did not answer")
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_request_keeps_the_headers_its_connection_names() {
        let mut h = HeaderMap::new();
        h.insert("connection", "close, origin, sec-fetch-site, x-feedvault, host".parse().unwrap());
        for (k, v) in [("origin", "https://elsewhere.example"), ("sec-fetch-site", "cross-site"), ("x-feedvault", "1"),
                       ("host", "localhost"), ("keep-alive", "timeout=5"), ("te", "trailers"), ("upgrade", "h2c")] {
            h.insert(k, v.parse().unwrap());
        }
        strip_hop_by_hop(&mut h, false);
        for k in ["origin", "sec-fetch-site", "x-feedvault", "host"] {
            assert!(h.contains_key(k), "{k}");
        }
        for k in ["connection", "keep-alive", "te", "upgrade"] {
            assert!(!h.contains_key(k), "{k}");
        }
    }

    #[test]
    fn an_answer_loses_the_headers_its_connection_names() {
        let mut h = HeaderMap::new();
        h.insert("connection", "close, x-hop".parse().unwrap());
        h.insert("x-hop", "1".parse().unwrap());
        h.insert("etag", "\"a\"".parse().unwrap());
        strip_hop_by_hop(&mut h, true);
        assert!(!h.contains_key("x-hop") && !h.contains_key("connection") && h.contains_key("etag"));
    }

    #[test]
    fn an_absolute_target_names_the_host() {
        let u: Uri = "http://evil.example:80/api/stats".parse().unwrap();
        assert_eq!(target_host(&u), Some("evil.example:80"));
        assert_eq!(target_host(&"/api/stats".parse().unwrap()), None);
        assert_eq!(target_host(&"evil.example:443".parse().unwrap()), None); // CONNECT's form
    }
}
