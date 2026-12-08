//! `devlab-host serve <config.json>`: supervise the declared children and answer `/health` until `POST /stop`.
//! `devlab-host status <config.json>`: print the running host's `/health`; exit 1 when it does not answer.
//! `devlab-host stop <config.json>`: ask the running host to stop its children and exit.
//!
//! The config is rendered by `python -m dev_lab.dev.devlabhost` (Python declares, Rust executes).

use std::path::Path;
use std::process::ExitCode;
use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

use devlab_host::supervise::Supervisor;
use devlab_host::{DOOR, HOST, Config, http, load, token};

const USAGE: &str = "usage: devlab-host serve|status|stop <path to host.json>";

fn refused(why: &str) -> ExitCode {
    eprintln!("devlab-host: {why}");
    ExitCode::from(2)
}

fn serve(config: &Config, secret: &str) -> ExitCode {
    let began = Instant::now();
    let listener = match http::bind(config.port) {
        Ok(listener) => listener,
        Err(why) => return refused(&why),
    };
    let sup = Supervisor::start(config);
    eprintln!("devlab-host {} serving on {HOST}:{} ({} children)", devlab_host::VERSION, config.port, config.children.len());
    let want = format!("Bearer {secret}");
    for stream in listener.incoming() {
        let Ok(mut stream) = stream else { continue };
        stream.set_read_timeout(Some(Duration::from_secs(2))).ok();
        let Some(request) = http::read_request(&stream) else { continue };
        let authorized = http::same(&request.authorization, &want);
        let _ = match (authorized, request.method.as_str(), request.path.as_str()) {
            (false, _, _) => http::respond(&mut stream, 401, r#"{"error":"no or stale bearer token"}"#),
            (true, "GET", "/health") => http::respond(&mut stream, 200, &http::health(began, &sup.snapshot())),
            (true, "POST", "/stop") => {
                let _ = http::respond(&mut stream, 200, "{}");
                sup.stop.store(true, Ordering::SeqCst);
                let until = Instant::now() + Duration::from_secs(5);
                while Instant::now() < until && sup.snapshot().iter().any(|c| c.state != "stopped" && c.state != "backoff") {
                    std::thread::sleep(Duration::from_millis(50));
                }
                return ExitCode::SUCCESS;
            }
            _ => http::respond(&mut stream, 404, "{}"),
        };
    }
    ExitCode::SUCCESS
}

fn client(config: &Config, secret: &str, method: &str, path: &str) -> ExitCode {
    match http::ask(config.port, method, path, secret) {
        Ok((200, body)) => {
            println!("{body}");
            ExitCode::SUCCESS
        }
        Ok((status, body)) => {
            eprintln!("devlab-host: answered {status} {body} -- door: {DOOR}");
            ExitCode::from(1)
        }
        Err(why) => {
            eprintln!("devlab-host: NOT UP: {why} -- door: {DOOR}");
            ExitCode::from(1)
        }
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let [verb, path] = args.as_slice() else { return refused(USAGE) };
    let config = match load(Path::new(path)) {
        Ok(config) => config,
        Err(why) => return refused(&why),
    };
    let secret = match token(&config.token_file) {
        Ok(secret) => secret,
        Err(why) => return refused(&why),
    };
    match verb.as_str() {
        "serve" => serve(&config, &secret),
        "status" => client(&config, &secret, "GET", "/health"),
        "stop" => client(&config, &secret, "POST", "/stop"),
        _ => refused(USAGE),
    }
}
