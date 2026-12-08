//! devlab-host: the per-machine, per-user host for every agent tool (docs-src/dev/devlab-host.md, PROPOSED).
//!
//! It reads a config Python rendered (`dev_lab.dev.devlabhost`: Python declares, Rust executes) and owns two modules:
//! SUPERVISION (stage 0: starts every declared child service, restarts a crashed one with exponential backoff,
//! appends its output to the dated log tree), the POLICY (stage 1: answers PreToolUse in-process, [`policy`]) and,
//! opt-in, the FORGE relay (stage 2: each session's events from the machine's one forge reader, [`forge`]).
//! Everything is served on loopback behind the per-user bearer token the resident hook service already uses.

pub mod forge;
pub mod http;
pub mod policy;
pub mod supervise;

use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::Deserialize;

/// The host's version, reported by `/health`.
pub const VERSION: &str = env!("CARGO_PKG_VERSION");
/// Loopback only: the host never listens beyond the machine.
pub const HOST: &str = "127.0.0.1";
/// The door that renders the config and starts the host; every refusal names it.
pub const DOOR: &str = "python -m dev_lab.dev.devlabhost serve";

/// The rendered config (`~/.config/dev-lab/host.json`); every field is declared by `dev_lab.dev.devlabhost`.
#[derive(Debug, Clone, Deserialize)]
pub struct Config {
    /// The loopback port `/health` answers on.
    pub port: u16,
    /// The per-user token file (`{"token": ...}`), shared with the resident hook service.
    pub token_file: PathBuf,
    /// The dated log base: a child's output lands under `<log_base>/<yy>/<mm>/<dd>/host/<name>.log`.
    pub log_base: PathBuf,
    /// The local zone's offset from UTC at render time, in seconds (the dated tree is local, as `datedlog`'s).
    pub utc_offset_s: i64,
    /// The first restart delay; each crash in a row doubles it up to `backoff_max_ms`.
    pub backoff_initial_ms: u64,
    pub backoff_max_ms: u64,
    /// A child that ran this long before exiting is healthy again: its next delay restarts at the initial one.
    pub stable_after_ms: u64,
    pub children: Vec<ChildSpec>,
    /// The PreToolUse policy's declaration.
    pub policy: policy::PolicyConfig,
    /// The forge relay's declaration (stage 2, opt-in): absent, `/forge/...` is answered 404.
    #[serde(default)]
    pub forge: Option<forge::ForgeConfig>,
}

/// One supervised child service.
#[derive(Debug, Clone, Deserialize)]
pub struct ChildSpec {
    pub name: String,
    pub argv: Vec<String>,
    pub cwd: PathBuf,
}

/// The config at *path*, or the refusal naming why and the door.
pub fn load(path: &Path) -> Result<Config, String> {
    let text = fs::read_to_string(path)
        .map_err(|e| format!("no host config at {} ({e}) -- door: {DOOR}", path.display()))?;
    let config: Config = serde_json::from_str(&text)
        .map_err(|e| format!("the host config {} is unreadable ({e}) -- door: {DOOR}", path.display()))?;
    for child in &config.children {
        if child.name.is_empty() || child.name.contains(['/', '\\', '.']) || child.argv.is_empty() {
            return Err(format!("child {:?} needs a bare name and an argv -- door: {DOOR}", child.name));
        }
    }
    Ok(config)
}

/// The per-user token in *path*; the host never makes one (Python's `hookserve.token` does, owner-only).
pub fn token(path: &Path) -> Result<String, String> {
    let text = fs::read_to_string(path)
        .map_err(|e| format!("no per-user token at {} ({e}) -- door: {DOOR}", path.display()))?;
    let value: serde_json::Value =
        serde_json::from_str(&text).map_err(|e| format!("the token file {} is unreadable ({e})", path.display()))?;
    match value.get("token").and_then(|t| t.as_str()) {
        Some(t) if t.len() >= 32 => Ok(t.to_owned()),
        _ => Err(format!("the token file {} holds no token -- door: {DOOR}", path.display())),
    }
}

/// `(yy, mm, dd)` of the civil day *unix_s* seconds after the epoch (Howard Hinnant's days-from-civil inverse).
pub fn civil(unix_s: i64) -> (i64, u32, u32) {
    let z = unix_s.div_euclid(86_400) + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    let y = yoe + era * 400 + i64::from(m <= 2);
    (y, m, d)
}

/// Today's `<log_base>/<yy>/<mm>/<dd>/host/<name>.log` in the declared local zone; its directory created.
pub fn dated_log(config: &Config, name: &str) -> std::io::Result<PathBuf> {
    let now = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_secs() as i64);
    let (y, m, d) = civil(now + config.utc_offset_s);
    let dir = config
        .log_base
        .join(format!("{:02}", y % 100))
        .join(format!("{m:02}"))
        .join(format!("{d:02}"))
        .join("host");
    fs::create_dir_all(&dir)?;
    Ok(dir.join(format!("{name}.log")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn civil_days() {
        assert_eq!(civil(0), (1970, 1, 1));
        assert_eq!(civil(951_782_400), (2000, 2, 29));
        assert_eq!(civil(1_796_688_000), (2026, 12, 8));
        assert_eq!(civil(-86_400), (1969, 12, 31));
    }

    fn written(name: &str, text: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("devlab-host-test-{}-{name}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join(name);
        fs::write(&path, text).unwrap();
        path
    }

    #[test]
    fn token_refuses_short_and_missing() {
        assert!(token(&written("short.json", r#"{"token":"x"}"#)).is_err());
        assert!(token(Path::new("no/such/token.json")).unwrap_err().contains(DOOR));
        let good = "a".repeat(43);
        assert_eq!(token(&written("good.json", &format!(r#"{{"token":"{good}"}}"#))).unwrap(), good);
    }

    #[test]
    fn load_refuses_a_path_name() {
        let body = r#"{"port":1,"token_file":"t","log_base":"l","utc_offset_s":0,"backoff_initial_ms":1,
            "backoff_max_ms":2,"stable_after_ms":3,"children":[{"name":"../x","argv":["a"],"cwd":"."}],
            "policy":{"rules_rel":"r","engine_port":1,"engine_wait_ms":1,"engine_timeout_ms":1,"repair_pattern":"^x$",
            "repair_door":"d","host_door":"h"}}"#;
        assert!(load(&written("bad.json", body)).unwrap_err().contains("bare name"));
        let ok = body.replace("../x", "hookserve");
        assert_eq!(load(&written("ok.json", &ok)).unwrap().children[0].name, "hookserve");
    }

    #[test]
    fn dated_log_is_local_dated() {
        let base = std::env::temp_dir().join(format!("devlab-host-logs-{}", std::process::id()));
        let config = Config {
            port: 0,
            token_file: PathBuf::new(),
            log_base: base.clone(),
            utc_offset_s: 0,
            backoff_initial_ms: 1,
            backoff_max_ms: 1,
            stable_after_ms: 1,
            children: vec![],
            policy: policy::PolicyConfig::default(),
            forge: None,
        };
        let path = dated_log(&config, "hookserve").unwrap();
        assert!(path.starts_with(&base) && path.ends_with("host/hookserve.log"));
        assert!(path.parent().unwrap().is_dir());
    }
}
