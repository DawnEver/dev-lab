//! `devlab-gate pre-tool-use <deny-rules.json>`: the PreToolUse hook (stdin: the payload).
//! `devlab-gate judge <deny-rules.json>`: the same decision printed (`pass` or `engine: <row>`), running nothing.
//!
//! Exit 0: the call runs (or the engine's own answer was relayed). Exit 2 with one stderr line: the gate refused
//! because it could not judge (rules unreadable, a pattern broken, the engine not startable, a crash) -- fail closed.

use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode, Stdio};

use devlab_gate::{Decision, REPAIR, decide, load};

const USAGE: &str = "usage: devlab-gate pre-tool-use|judge <path to .claude/hooks/deny-rules.json>";

fn refused(why: &str) -> ExitCode {
    eprintln!("devlab-gate: {why} -- refused (fail closed); repair: {REPAIR}");
    ExitCode::from(2)
}

/// Hand the payload to the installed engine beside the rules and relay its answer and exit code.
fn engine(rules: &Path, payload: &[u8]) -> ExitCode {
    let script = rules.with_file_name("deny-commands.cjs");
    let child = Command::new("node")
        .arg(&script)
        .arg(rules)
        .stdin(Stdio::piped())
        .stdout(Stdio::inherit())
        .stderr(Stdio::inherit())
        .spawn();
    let mut child = match child {
        Ok(child) => child,
        Err(e) => {
            return refused(&format!(
                "a row fired and the engine {} could not start ({e})",
                script.display()
            ));
        }
    };
    if let Some(mut stdin) = child.stdin.take()
        && let Err(e) = stdin.write_all(payload)
    {
        return refused(&format!("the engine did not take the payload ({e})"));
    }
    match child.wait() {
        Ok(status) => ExitCode::from(u8::try_from(status.code().unwrap_or(1)).unwrap_or(1)),
        Err(e) => refused(&format!("the engine was lost ({e})")),
    }
}

fn run(verb: &str, rules_path: &Path) -> ExitCode {
    let mut payload = Vec::new();
    if let Err(e) = std::io::stdin().read_to_end(&mut payload) {
        return refused(&format!("stdin unreadable ({e})"));
    }
    let Ok(value) = serde_json::from_slice::<serde_json::Value>(&payload) else {
        return ExitCode::SUCCESS; // no payload to judge: the engine passes the same input
    };
    let rules = match std::fs::read_to_string(rules_path)
        .map_err(|e| format!("no rules at {} ({e})", rules_path.display()))
        .and_then(|t| load(&t))
    {
        Ok(rules) => rules,
        Err(why) => return refused(&why),
    };
    let decision = decide(&value, &rules, rules_path);
    match (verb, decision) {
        ("judge", Decision::Pass) => println!("pass"),
        ("judge", Decision::Engine(row)) => println!("engine: {row}"),
        (_, Decision::Refuse(why)) => return refused(&why),
        (_, Decision::Pass) => {}
        (_, Decision::Engine(_)) => return engine(rules_path, &payload),
    }
    ExitCode::SUCCESS
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (verb, rules) = match args.as_slice() {
        [verb, rules] if verb == "pre-tool-use" || verb == "judge" => {
            (verb.clone(), PathBuf::from(rules))
        }
        _ => {
            eprintln!("{USAGE}");
            return ExitCode::from(2);
        }
    };
    std::panic::set_hook(Box::new(|_| {}));
    match std::panic::catch_unwind(|| run(&verb, &rules)) {
        Ok(code) => code,
        Err(cause) => {
            let said = cause
                .downcast_ref::<&str>()
                .map(|s| (*s).to_owned())
                .or_else(|| cause.downcast_ref::<String>().cloned())
                .unwrap_or_else(|| "no message".to_owned());
            refused(&format!("crashed ({said})"))
        }
    }
}
