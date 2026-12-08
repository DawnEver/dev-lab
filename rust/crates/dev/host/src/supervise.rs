//! Supervision: one thread per declared child, started at once, restarted on any exit with exponential backoff.

use std::fs::OpenOptions;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde::Serialize;

use crate::{ChildSpec, Config, dated_log};

const POLL: Duration = Duration::from_millis(100);

/// One child's state as `/health` reports it.
#[derive(Debug, Clone, Serialize)]
pub struct ChildState {
    pub name: String,
    /// `starting`, `running`, `backoff` (waiting `delay_ms` before the next start) or `stopped`.
    pub state: &'static str,
    pub pid: Option<u32>,
    pub restarts: u32,
    pub last_exit: Option<String>,
    pub delay_ms: u64,
    pub since_s: f64,
    pub log: String,
    #[serde(skip)]
    pub changed: Option<Instant>,
}

/// Every child's shared state and the stop flag.
#[derive(Clone)]
pub struct Supervisor {
    pub states: Arc<Mutex<Vec<ChildState>>>,
    pub stop: Arc<AtomicBool>,
}

impl Supervisor {
    /// Start one supervising thread per child of *config*; returns at once.
    pub fn start(config: &Config) -> Self {
        let states = config
            .children
            .iter()
            .map(|c| ChildState {
                name: c.name.clone(),
                state: "starting",
                pid: None,
                restarts: 0,
                last_exit: None,
                delay_ms: 0,
                since_s: 0.0,
                log: String::new(),
                changed: Some(Instant::now()),
            })
            .collect();
        let me = Self { states: Arc::new(Mutex::new(states)), stop: Arc::new(AtomicBool::new(false)) };
        for (at, spec) in config.children.iter().enumerate() {
            let (me, spec, config) = (me.clone(), spec.clone(), config.clone());
            thread::spawn(move || me.run(at, &spec, &config));
        }
        me
    }

    /// A snapshot of every child, `since_s` filled.
    pub fn snapshot(&self) -> Vec<ChildState> {
        let states = self.states.lock().unwrap_or_else(|p| p.into_inner());
        states
            .iter()
            .map(|s| ChildState { since_s: s.changed.map_or(0.0, |t| t.elapsed().as_secs_f64()), ..s.clone() })
            .collect()
    }

    fn set(&self, at: usize, edit: impl FnOnce(&mut ChildState)) {
        let mut states = self.states.lock().unwrap_or_else(|p| p.into_inner());
        edit(&mut states[at]);
        states[at].changed = Some(Instant::now());
    }

    fn stopping(&self) -> bool {
        self.stop.load(Ordering::SeqCst)
    }

    fn run(&self, at: usize, spec: &ChildSpec, config: &Config) {
        let mut delay = config.backoff_initial_ms;
        while !self.stopping() {
            let began = Instant::now();
            let outcome = match spawn(spec, config) {
                Ok((child, log)) => {
                    self.set(at, |s| {
                        s.state = "running";
                        s.pid = Some(child.id());
                        s.log = log;
                    });
                    self.watch(child)
                }
                Err(why) => why,
            };
            if self.stopping() {
                self.set(at, |s| {
                    s.state = "stopped";
                    s.pid = None;
                });
                return;
            }
            if began.elapsed() >= Duration::from_millis(config.stable_after_ms) {
                delay = config.backoff_initial_ms;
            }
            self.set(at, |s| {
                s.state = "backoff";
                s.pid = None;
                s.restarts += 1;
                s.last_exit = Some(outcome);
                s.delay_ms = delay;
            });
            let until = Instant::now() + Duration::from_millis(delay);
            while Instant::now() < until && !self.stopping() {
                thread::sleep(POLL);
            }
            delay = (delay.saturating_mul(2)).min(config.backoff_max_ms);
        }
    }

    /// Wait for *child* to exit (killing it on stop); how it ended.
    fn watch(&self, mut child: Child) -> String {
        loop {
            match child.try_wait() {
                Ok(Some(status)) => return status.code().map_or_else(|| status.to_string(), |c| format!("exit {c}")),
                Ok(None) if self.stopping() => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return "stopped".into();
                }
                Ok(None) => thread::sleep(POLL),
                Err(e) => return format!("lost ({e})"),
            }
        }
    }
}

/// Start *spec* with its output appended to today's dated log; the child and the log path.
fn spawn(spec: &ChildSpec, config: &Config) -> Result<(Child, String), String> {
    let path = dated_log(config, &spec.name).map_err(|e| format!("no dated log ({e})"))?;
    let open = || OpenOptions::new().create(true).append(true).open(&path);
    let out = open().map_err(|e| format!("cannot open {} ({e})", path.display()))?;
    let err = open().map_err(|e| format!("cannot open {} ({e})", path.display()))?;
    let child = Command::new(&spec.argv[0])
        .args(&spec.argv[1..])
        .current_dir(&spec.cwd)
        .stdin(Stdio::null())
        .stdout(out)
        .stderr(err)
        .spawn()
        .map_err(|e| format!("cannot start {} ({e})", spec.argv[0]))?;
    Ok((child, path.display().to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn config(argv: Vec<String>) -> Config {
        Config {
            port: 0,
            token_file: PathBuf::new(),
            log_base: std::env::temp_dir().join(format!("devlab-host-sup-{}", std::process::id())),
            utc_offset_s: 0,
            backoff_initial_ms: 50,
            backoff_max_ms: 200,
            stable_after_ms: 60_000,
            children: vec![ChildSpec { name: "quick".into(), argv, cwd: std::env::temp_dir() }],
            policy: crate::policy::PolicyConfig::default(),
            forge: None,
        }
    }

    fn quick_exit() -> Vec<String> {
        if cfg!(windows) { vec!["cmd".into(), "/c".into(), "exit 3".into()] } else { vec!["sh".into(), "-c".into(), "exit 3".into()] }
    }

    #[test]
    fn a_crashing_child_restarts_with_growing_backoff() {
        let sup = Supervisor::start(&config(quick_exit()));
        let began = Instant::now();
        while sup.snapshot()[0].restarts < 4 && began.elapsed() < Duration::from_secs(20) {
            thread::sleep(POLL);
        }
        let seen = sup.snapshot().remove(0);
        sup.stop.store(true, Ordering::SeqCst);
        assert!(seen.restarts >= 4, "{seen:?}");
        assert_eq!(seen.last_exit.as_deref(), Some("exit 3"));
        assert!(seen.delay_ms <= 200 && seen.delay_ms >= 50, "{seen:?}");
    }

    #[test]
    fn an_unstartable_child_is_named() {
        let sup = Supervisor::start(&config(vec!["no-such-program-devlab-host".into()]));
        let began = Instant::now();
        while sup.snapshot()[0].restarts < 1 && began.elapsed() < Duration::from_secs(10) {
            thread::sleep(POLL);
        }
        let seen = sup.snapshot().remove(0);
        sup.stop.store(true, Ordering::SeqCst);
        assert!(seen.last_exit.unwrap_or_default().starts_with("cannot start"));
    }
}
