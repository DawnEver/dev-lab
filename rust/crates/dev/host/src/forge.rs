//! The FORGE relay (stage 2, opt-in): `GET /forge/...` handed to the `forge` child, the machine's ONE forge reader.
//!
//! The child (`python -m dev_lab.dev.forgefeedhost serve`) is the machine hearer and serves each session's events by
//! long-poll; the host adds the stable port, the token and the supervision. A child that does not accept (it is
//! restarting) is answered `503` naming the door, and a subscriber retries within its own wait: a restart is the
//! host's to heal, never a reason for a session to read the forge itself.

use std::io::{Read, Write};
use std::net::TcpStream;
use std::time::Duration;

use serde::Deserialize;

/// The relay's declaration (`dev_lab.dev.devlabhost`, `--forge`).
#[derive(Debug, Clone, Deserialize)]
pub struct ForgeConfig {
    /// The forge child's loopback port.
    pub port: u16,
    /// The longest long-poll the child holds; the relay waits this plus a margin.
    pub wait_max_ms: u64,
}

/// The margin the relay waits past the child's longest hold.
const MARGIN: Duration = Duration::from_secs(15);

/// The raw HTTP answer to relay for `GET <path>` carrying *authorization*: the child's own, or a `503` naming why.
pub fn relay(config: &ForgeConfig, path: &str, authorization: &str) -> Vec<u8> {
    match ask(config, path, authorization) {
        Ok(raw) if raw.starts_with(b"HTTP/") => raw,
        Ok(_) => unavailable("the forge child answered no HTTP"),
        Err(why) => unavailable(&why),
    }
}

fn ask(config: &ForgeConfig, path: &str, authorization: &str) -> Result<Vec<u8>, String> {
    let addr = (std::net::Ipv4Addr::LOCALHOST, config.port).into();
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_millis(500))
        .map_err(|e| format!("the forge child does not accept on 127.0.0.1:{} ({e}); it is restarting", config.port))?;
    stream.set_read_timeout(Some(Duration::from_millis(config.wait_max_ms) + MARGIN)).ok();
    write!(stream, "GET {path} HTTP/1.0\r\nHost: 127.0.0.1\r\nAuthorization: {authorization}\r\n\r\n")
        .map_err(|e| format!("the forge child did not take the request ({e})"))?;
    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).map_err(|e| format!("the forge child's answer was lost ({e})"))?;
    Ok(raw)
}

/// A `503` whose body names *why* and the door.
pub fn unavailable(why: &str) -> Vec<u8> {
    let body = serde_json::json!({
        "error": format!("{why} -- retry within your wait; door: python -m dev_lab.dev.devlabhost status"),
    })
    .to_string();
    format!(
        "HTTP/1.0 503 Service Unavailable\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    )
    .into_bytes()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;

    #[test]
    fn a_child_answer_is_relayed_with_the_token() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let child = std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let (mut head, mut buf) = (Vec::new(), [0u8; 512]);
            while !head.windows(4).any(|w| w == b"\r\n\r\n") {
                let n = stream.read(&mut buf).unwrap();
                head.extend_from_slice(&buf[..n]);
            }
            stream.write_all(b"HTTP/1.0 200 OK\r\nContent-Length: 12\r\n\r\n{\"lines\":[]}").unwrap();
            stream.shutdown(std::net::Shutdown::Write).unwrap();
            String::from_utf8_lossy(&head).into_owned()
        });
        let raw = relay(&ForgeConfig { port, wait_max_ms: 1000 }, "/forge/events?session=s&wait=0", "Bearer t");
        assert!(raw.ends_with(b"{\"lines\":[]}"));
        let head = child.join().unwrap();
        assert!(head.starts_with("GET /forge/events?session=s&wait=0 HTTP/1.0") && head.contains("Authorization: Bearer t"));
    }

    #[test]
    fn a_child_that_does_not_accept_is_a_503_naming_the_door() {
        let port = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port();
        let text = String::from_utf8(relay(&ForgeConfig { port, wait_max_ms: 1000 }, "/forge/events", "Bearer t")).unwrap();
        assert!(text.starts_with("HTTP/1.0 503 ") && text.contains("restarting") && text.contains("devlabhost status"));
    }
}
