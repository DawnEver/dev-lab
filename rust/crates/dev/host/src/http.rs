//! The loopback API: `GET /health` and `POST /stop`, each behind `Authorization: Bearer <per-user token>`.
//!
//! Plain HTTP/1.0 over `std::net`, no framework: the host's cold start is the hook budget's to spend, not a
//! runtime's. A request without the token is answered 401 and judged nothing.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::time::{Duration, Instant};

use serde_json::json;

use crate::HOST;

/// What one request asks, read from the stream.
#[derive(Debug, PartialEq, Eq)]
pub struct Request {
    pub method: String,
    pub path: String,
    pub authorization: String,
}

/// Parse the request line and headers from *stream* (the body, if any, is ignored).
pub fn read_request(stream: impl Read) -> Option<Request> {
    let mut reader = BufReader::new(stream);
    let mut line = String::new();
    reader.read_line(&mut line).ok()?;
    let mut words = line.split_whitespace();
    let (method, path) = (words.next()?.to_owned(), words.next()?.to_owned());
    let mut authorization = String::new();
    loop {
        let mut header = String::new();
        if reader.read_line(&mut header).ok()? == 0 || header.trim().is_empty() {
            break;
        }
        if let Some((key, value)) = header.split_once(':')
            && key.trim().eq_ignore_ascii_case("authorization")
        {
            authorization = value.trim().to_owned();
        }
    }
    Some(Request { method, path, authorization })
}

/// Constant-time equality, so the token is not timed out of the comparison.
pub fn same(a: &str, b: &str) -> bool {
    a.len() == b.len() && a.bytes().zip(b.bytes()).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

/// Write one response.
pub fn respond(stream: &mut impl Write, status: u16, body: &str) -> std::io::Result<()> {
    let reason = match status {
        200 => "OK",
        401 => "Unauthorized",
        _ => "Not Found",
    };
    write!(
        stream,
        "HTTP/1.0 {status} {reason}\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    )
}

/// Bind the loopback *port*, or the refusal naming who holds it.
pub fn bind(port: u16) -> Result<TcpListener, String> {
    TcpListener::bind((HOST, port)).map_err(|e| {
        format!("cannot listen on {HOST}:{port} ({e}): another devlab-host (or another user's) holds it -- run devlab-host status")
    })
}

/// One client request to the host; the status and body, or why nothing answered.
pub fn ask(port: u16, method: &str, path: &str, token: &str) -> Result<(u16, String), String> {
    let mut stream = TcpStream::connect_timeout(&(std::net::Ipv4Addr::LOCALHOST, port).into(), Duration::from_secs(1))
        .map_err(|e| format!("nothing answers on {HOST}:{port} ({e})"))?;
    stream.set_read_timeout(Some(Duration::from_secs(2))).ok();
    write!(stream, "{method} {path} HTTP/1.0\r\nHost: {HOST}\r\nAuthorization: Bearer {token}\r\nContent-Length: 0\r\n\r\n")
        .map_err(|e| e.to_string())?;
    let mut text = String::new();
    stream.read_to_string(&mut text).map_err(|e| e.to_string())?;
    let status = text.split_whitespace().nth(1).and_then(|s| s.parse().ok()).unwrap_or(0);
    let body = text.split_once("\r\n\r\n").map_or("", |(_, b)| b).to_owned();
    Ok((status, body))
}

/// The `/health` body: version, uptime, pid and every child's state.
pub fn health(began: Instant, children: &[crate::supervise::ChildState]) -> String {
    json!({
        "version": crate::VERSION,
        "pid": std::process::id(),
        "uptime_s": began.elapsed().as_secs_f64(),
        "children": children,
    })
    .to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_bearer() {
        let raw = b"GET /health HTTP/1.0\r\nHost: x\r\nauthorization: Bearer abc\r\n\r\n";
        let req = read_request(&raw[..]).unwrap();
        assert_eq!(req, Request { method: "GET".into(), path: "/health".into(), authorization: "Bearer abc".into() });
    }

    #[test]
    fn same_is_exact() {
        assert!(same("Bearer abc", "Bearer abc"));
        assert!(!same("Bearer abc", "Bearer abd"));
        assert!(!same("Bearer ab", "Bearer abc"));
    }

    #[test]
    fn responds_with_length() {
        let mut out = Vec::new();
        respond(&mut out, 401, "{}").unwrap();
        let text = String::from_utf8(out).unwrap();
        assert!(text.starts_with("HTTP/1.0 401 Unauthorized") && text.contains("Content-Length: 2") && text.ends_with("{}"));
    }
}
