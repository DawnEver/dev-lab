//! The PreToolUse policy, in-process (stage 1): the gate's decision ([`devlab_gate::decide`]) over the checkout's
//! `deny-rules.json`, compiled once per file version and held.
//!
//! One decision, one owner each, exactly as `devlab-gate`: a call no row fires on is ALLOWED here, with no other
//! process; a call some row fires on is handed to the resident engine (the hook service child's `/hook/PreToolUse?engine-only=1`,
//! which runs `deny-commands.cjs` and its Python questions in-process) for the verdict's words -- doors, bypass,
//! asks. FAIL CLOSED: unreadable rules, a pattern that does not compile, an engine that does not answer and a crash
//! each DENY naming the cause and the door; only the kit's own repair invocations pass a broken guard.

use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime};

use devlab_gate::{Decision, Rule, decide, load};
use fancy_regex::Regex;
use serde::Deserialize;
use serde_json::{Value, json};

/// The policy's declaration, rendered by `dev_lab.dev.devlabhost` (Python declares, Rust executes).
#[derive(Debug, Clone, Default, Deserialize)]
pub struct PolicyConfig {
    /// The rules' path relative to a checkout (`.claude/hooks/deny-rules.json`).
    pub rules_rel: String,
    /// The resident engine's loopback port (the hook service child).
    pub engine_port: u16,
    /// How long a fired call waits for the engine to accept (it may still be warming).
    pub engine_wait_ms: u64,
    /// The engine's own budget for one verdict.
    pub engine_timeout_ms: u64,
    /// The kit's repair invocations (`_guard_repair.REPAIR_PATTERN`, a JS regex): they pass a broken guard.
    pub repair_pattern: String,
    /// The repair sequence a broken guard names (`_guard_repair.REPAIR_SEQUENCE`).
    pub repair_door: String,
    /// The door that starts the host, named when the engine is unreachable.
    pub host_door: String,
}

/// The policy's answer to one call.
#[derive(Debug, PartialEq, Eq)]
pub enum Verdict {
    /// The call runs; nothing is said.
    Allow,
    /// Refused, the reason naming its door.
    Deny(String),
    /// The engine's own answer, relayed as it said it (empty: allowed).
    Engine(String),
}

impl Verdict {
    /// The HTTP hook body Claude Code reads.
    pub fn body(&self) -> String {
        match self {
            Self::Allow => String::new(),
            Self::Deny(reason) => deny_body(reason),
            Self::Engine(said) => said.clone(),
        }
    }
}

/// A PreToolUse deny answer carrying *reason*.
pub fn deny_body(reason: &str) -> String {
    json!({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": reason}})
    .to_string()
}

type Compiled = (SystemTime, u64, Arc<Vec<Rule>>);

/// The policy: its declaration, the repair pattern and every checkout's compiled rules.
pub struct Policy {
    config: PolicyConfig,
    repair: Regex,
    rules: Mutex<HashMap<PathBuf, Compiled>>,
}

/// The checkout *cwd* belongs to: the nearest directory at or above it holding a `.git` (an HTTP row has no env).
fn checkout(cwd: &Path) -> PathBuf {
    cwd.ancestors().find(|at| at.join(".git").exists()).unwrap_or(cwd).to_path_buf()
}

impl Policy {
    /// The policy of *config*.
    ///
    /// # Errors
    /// The declared repair pattern does not compile (the host then refuses to start, naming it).
    pub fn new(config: PolicyConfig) -> Result<Self, String> {
        let repair = Regex::new(&devlab_gate::ascii_classes(&config.repair_pattern))
            .map_err(|e| format!("the declared repair pattern does not compile ({e})"))?;
        Ok(Self { config, repair, rules: Mutex::new(HashMap::new()) })
    }

    /// *path*'s rows, compiled once per file version (mtime and length).
    fn rules(&self, path: &Path) -> Result<Arc<Vec<Rule>>, String> {
        let meta = std::fs::metadata(path).map_err(|e| format!("no rules at {} ({e})", path.display()))?;
        let stamp = (meta.modified().unwrap_or(SystemTime::UNIX_EPOCH), meta.len());
        if let Some((at, len, rules)) = self.rules.lock().map_err(|_| "the rules cache was poisoned")?.get(path)
            && (*at, *len) == stamp
        {
            return Ok(Arc::clone(rules));
        }
        let text = std::fs::read_to_string(path).map_err(|e| format!("no rules at {} ({e})", path.display()))?;
        let rules = Arc::new(load(&text)?);
        self.rules
            .lock()
            .map_err(|_| "the rules cache was poisoned")?
            .insert(path.to_path_buf(), (stamp.0, stamp.1, Arc::clone(&rules)));
        Ok(rules)
    }

    /// A broken guard's answer to *payload*: the kit's repair invocations pass, everything else is refused.
    fn broken(&self, payload: &Value, why: &str) -> Verdict {
        let cmd = payload.pointer("/tool_input/command").and_then(Value::as_str).unwrap_or("").trim();
        if self.repair.is_match(cmd).unwrap_or(false) {
            return Verdict::Allow;
        }
        Verdict::Deny(format!("agent-guard (devlab-host): {why} -- refused (fail closed); repair: {}", self.config.repair_door))
    }

    /// The verdict on one PreToolUse *body*, carrying *authorization* to the engine when a row fires.
    pub fn judge(&self, body: &[u8], authorization: &str) -> Verdict {
        let Ok(payload) = serde_json::from_slice::<Value>(body) else {
            return Verdict::Deny(format!(
                "devlab-host: the PreToolUse payload is no JSON, so nothing could judge it -- refused (fail closed); door: {}",
                self.config.host_door
            ));
        };
        let cwd = PathBuf::from(payload.get("cwd").and_then(Value::as_str).unwrap_or("."));
        let rules_path = checkout(&cwd).join(&self.config.rules_rel);
        let rules = match self.rules(&rules_path) {
            Ok(rules) => rules,
            Err(why) => return self.broken(&payload, &why),
        };
        match decide(&payload, &rules, &rules_path) {
            Decision::Pass => Verdict::Allow,
            Decision::Refuse(why) => self.broken(&payload, &why),
            Decision::Engine(row) => match self.engine(body, authorization) {
                Ok(said) => Verdict::Engine(said),
                Err(why) => self.broken(&payload, &format!("row {row} fired and the engine did not answer ({why})")),
            },
        }
    }

    /// Hand *body* to the resident engine and return its answer.
    fn engine(&self, body: &[u8], authorization: &str) -> Result<String, String> {
        let addr = (std::net::Ipv4Addr::LOCALHOST, self.config.engine_port).into();
        let until = Instant::now() + Duration::from_millis(self.config.engine_wait_ms);
        let mut stream = loop {
            match TcpStream::connect_timeout(&addr, Duration::from_millis(250)) {
                Ok(stream) => break stream,
                Err(e) if Instant::now() >= until => {
                    return Err(format!(
                        "nothing answers on 127.0.0.1:{} ({e}); see the hookserve child in `python -m dev_lab.dev.devlabhost status`",
                        self.config.engine_port
                    ));
                }
                Err(_) => std::thread::sleep(Duration::from_millis(50)),
            }
        };
        stream.set_read_timeout(Some(Duration::from_millis(self.config.engine_timeout_ms))).ok();
        let mut request = format!(
            "POST /hook/PreToolUse?engine-only=1 HTTP/1.0
Host: 127.0.0.1
Authorization: {authorization}
Content-Type: application/json
Content-Length: {}

",
            body.len()
        )
        .into_bytes();
        request.extend_from_slice(body);
        stream.write_all(&request).map_err(|e| format!("the engine did not take the payload ({e})"))?;
        let mut text = String::new();
        stream.read_to_string(&mut text).map_err(|e| format!("the engine's answer was lost ({e})"))?;
        let status = text.split_whitespace().nth(1).unwrap_or("");
        if status != "200" {
            return Err(format!("the engine answered status {status:?}"));
        }
        Ok(text.split_once("\r\n\r\n").map_or("", |(_, b)| b).to_owned())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;

    fn config(engine_port: u16) -> PolicyConfig {
        PolicyConfig {
            rules_rel: ".claude/hooks/deny-rules.json".into(),
            engine_port,
            engine_wait_ms: 200,
            engine_timeout_ms: 2000,
            repair_pattern: r"^python +-m dev_lab\.dev\.agent_guard(?: [^\n\r]*)?$".into(),
            repair_door: "REPAIR".into(),
            host_door: "HOSTDOOR".into(),
        }
    }

    fn checkout_with(name: &str, rules: &str) -> PathBuf {
        let root = std::env::temp_dir().join(format!("devlab-host-policy-{}-{name}", std::process::id()));
        std::fs::create_dir_all(root.join(".git")).unwrap();
        std::fs::create_dir_all(root.join(".claude/hooks")).unwrap();
        std::fs::write(root.join(".claude/hooks/deny-rules.json"), rules).unwrap();
        // the session's hooks are live, so HOOKS-LIVE-OR-LOUD has nothing to say
        std::fs::create_dir_all(root.join(".git/dev-lab-hooks-live")).unwrap();
        std::fs::write(root.join(".git/dev-lab-hooks-live/s1.json"), "{}").unwrap();
        root
    }

    fn call(root: &Path, cmd: &str) -> Vec<u8> {
        json!({"tool_name": "Bash", "session_id": "s1", "cwd": root.join("sub"), "tool_input": {"command": cmd}})
            .to_string()
            .into_bytes()
    }

    const STASH: &str = r#"[{"name": "STASH", "pattern": "git\\s+stash", "reason": "x"}]"#;

    #[test]
    fn a_call_no_row_fires_on_is_allowed_in_process() {
        let root = checkout_with("allow", STASH);
        let p = Policy::new(config(1)).unwrap();
        assert_eq!(p.judge(&call(&root, "git status"), "Bearer t"), Verdict::Allow);
    }

    #[test]
    fn a_fired_row_is_relayed_from_the_engine() {
        let root = checkout_with("engine", STASH);
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let server = std::thread::spawn(move || {
            let (mut s, _) = listener.accept().unwrap();
            s.set_read_timeout(Some(Duration::from_millis(300))).unwrap();
            let mut buf = Vec::new();
            let _ = s.read_to_end(&mut buf); // HTTP/1.0: the client keeps its half open for the answer; read to timeout
            let head = String::from_utf8_lossy(&buf).to_string();
            let said = deny_body("STASH door");
            write!(s, "HTTP/1.0 200 OK\r\nContent-Length: {}\r\n\r\n{said}", said.len()).unwrap();
            head
        });
        let p = Policy::new(config(port)).unwrap();
        let v = p.judge(&call(&root, "git stash"), "Bearer t");
        assert_eq!(v, Verdict::Engine(deny_body("STASH door")));
        let head = server.join().unwrap();
        assert!(head.starts_with("POST /hook/PreToolUse?engine-only=1 ") && head.contains("Authorization: Bearer t"));
    }

    #[test]
    fn an_engine_that_does_not_answer_denies_naming_it() {
        let root = checkout_with("down", STASH);
        let port = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port(); // freed: nothing listens
        let p = Policy::new(config(port)).unwrap();
        let Verdict::Deny(why) = p.judge(&call(&root, "git stash"), "Bearer t") else { panic!("not denied") };
        assert!(why.contains("row STASH fired") && why.contains("REPAIR") && why.contains("fail closed"));
    }

    #[test]
    fn broken_rules_deny_except_the_repair() {
        let root = checkout_with("broken", r#"[{"name": "BAD", "pattern": "(", "reason": "x"}]"#);
        let p = Policy::new(config(1)).unwrap();
        let Verdict::Deny(why) = p.judge(&call(&root, "ls"), "Bearer t") else { panic!("not denied") };
        assert!(why.contains("BAD") && why.contains("REPAIR"));
        assert_eq!(p.judge(&call(&root, "python -m dev_lab.dev.agent_guard --install"), "Bearer t"), Verdict::Allow);
        let gone = checkout_with("gone", "[]");
        std::fs::remove_file(gone.join(".claude/hooks/deny-rules.json")).unwrap();
        assert!(matches!(p.judge(&call(&gone, "ls"), "Bearer t"), Verdict::Deny(w) if w.contains("no rules")));
    }

    #[test]
    fn a_payload_that_is_no_json_is_denied() {
        let p = Policy::new(config(1)).unwrap();
        assert!(matches!(p.judge(b"nope", "Bearer t"), Verdict::Deny(w) if w.contains("HOSTDOOR")));
    }

    #[test]
    fn edited_rules_are_recompiled() {
        let root = checkout_with("edit", "[]");
        let p = Policy::new(config(1)).unwrap();
        assert_eq!(p.judge(&call(&root, "git stash"), "Bearer t"), Verdict::Allow);
        std::fs::write(root.join(".claude/hooks/deny-rules.json"), r#"[{"name": "BAD", "pattern": "(", "reason": "xx"}]"#).unwrap();
        assert!(matches!(p.judge(&call(&root, "ls"), "Bearer t"), Verdict::Deny(_)));
    }
}
