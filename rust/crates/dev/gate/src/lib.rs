//! devlab-gate: gates every agent action before it runs (docs-src/dev/native-speed.md section 2.2).
//!
//! Stage 1 is the PreToolUse deny check. It reads the SAME rows `agent_guard --install` renders into
//! `.claude/hooks/deny-rules.json` and decides natively whether any row FIRES on what the shell will execute
//! ([`shell::executed_texts`], the port of the engine's parser). The common call -- no row fires, the session's hooks
//! are live -- is answered here in milliseconds with no other process. A call some row fires on is handed, with the
//! same payload, to the installed engine (`deny-commands.cjs`), which owns the verdict's words: the target repo's
//! door, `{python}`, a bypass, an `asks` module. One decision, one owner each: the gate owns "no row applies", the
//! engine owns the refusal; a fired row is never judged twice.
//!
//! FAIL CLOSED: an unreadable rules file or a pattern that does not compile refuses the call naming the row and the
//! repair door (the engine fails open there; the gate does not).

pub mod shell;

use fancy_regex::Regex;
use serde::Deserialize;
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

use shell::Text;

/// The repair door a refusal of the gate itself names (the kit's install renders engine and rules).
pub const REPAIR: &str =
    "python -m dev_lab.dev.agent_guard --install (renders .claude/hooks/deny-rules.json)";

/// One row of `deny-rules.json`; the fields the engine alone reads (reason, needs, ...) are not the gate's.
#[derive(Debug, Deserialize)]
pub struct Row {
    pub name: String,
    pub pattern: String,
    #[serde(default)]
    pub matches: Option<String>,
    #[serde(default)]
    pub allow: Option<String>,
    #[serde(default)]
    pub scope: Option<String>,
    #[serde(default)]
    pub when: Option<String>,
}

/// A row with its patterns compiled the way the engine applies them.
#[derive(Debug)]
pub struct Rule {
    pub name: String,
    kind: Kind,
    at_segment: Regex,
    /// Compiled on first use: most calls carry no interpreter code, and no allow is read unless the row fired.
    at_line: Lazy,
    allow: Option<Lazy>,
    subagent_only: bool,
    background_only: bool,
}

/// A pattern compiled on first use; its compile error is kept and refuses then (fail closed).
#[derive(Debug)]
struct Lazy {
    name: String,
    source: String,
    regex: OnceLock<Result<Regex, String>>,
}

impl Lazy {
    fn new(name: &str, source: String) -> Self {
        Self {
            name: name.to_owned(),
            source,
            regex: OnceLock::new(),
        }
    }

    fn hit(&self, text: &str) -> Result<bool, String> {
        let regex = self
            .regex
            .get_or_init(|| compiled(&self.name, &self.source))
            .as_ref()
            .map_err(Clone::clone)?;
        Ok(Rule::hit(regex, text))
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Kind {
    Command,
    Argument,
    Line,
    Shell,
}

/// What the gate concluded about one call.
#[derive(Debug, PartialEq, Eq)]
pub enum Decision {
    /// No row applies: the call runs, nothing is said.
    Pass,
    /// A row applies (or something only the engine can say): the engine judges, the named cause first.
    Engine(String),
    /// The gate cannot judge (a row's pattern broken): refused, fail closed, the cause named.
    Refuse(String),
}

/// *source* (a JS regex without the `u` flag) with its ASCII classes spelled out: in JS `w` and `d` are
/// ASCII, and the Unicode tables Rust gives them by default cost most of the compile (measured: 240 ms for the rows).
pub fn ascii_classes(source: &str) -> String {
    let mut out = String::with_capacity(source.len() + 32);
    let mut chars = source.chars();
    let mut in_class = false;
    while let Some(c) = chars.next() {
        match c {
            '\\' => {
                let Some(next) = chars.next() else {
                    out.push(c);
                    break;
                };
                match (next, in_class) {
                    ('w', true) => out.push_str("0-9A-Za-z_"),
                    ('d', true) => out.push_str("0-9"),
                    ('w', false) => out.push_str("[0-9A-Za-z_]"),
                    ('W', false) => out.push_str("[^0-9A-Za-z_]"),
                    ('d', false) => out.push_str("[0-9]"),
                    ('D', false) => out.push_str("[^0-9]"),
                    _ => {
                        out.push(c);
                        out.push(next);
                    }
                }
            }
            '[' if !in_class => {
                in_class = true;
                out.push(c);
            }
            ']' if in_class => {
                in_class = false;
                out.push(c);
            }
            _ => out.push(c),
        }
    }
    out
}

fn compiled(name: &str, source: &str) -> Result<Regex, String> {
    Regex::new(&ascii_classes(source))
        .map_err(|e| format!("row {name}: its pattern does not compile ({e})"))
}

impl Rule {
    /// Compile *row*.
    ///
    /// # Errors
    /// A pattern that does not compile, naming the row.
    pub fn new(row: &Row) -> Result<Self, String> {
        let kind = match row.matches.as_deref().unwrap_or("command") {
            "command" => Kind::Command,
            "argument" => Kind::Argument,
            "line" => Kind::Line,
            "shell" => Kind::Shell,
            other => {
                return Err(format!(
                    "row {}: matches = {other:?} is no kind the gate knows",
                    row.name
                ));
            }
        };
        let p = &row.pattern;
        let (segment, line) = match kind {
            Kind::Argument | Kind::Line => (p.clone(), format!("(?m){p}")),
            Kind::Command | Kind::Shell => (format!("^(?:{p})"), format!("(?m)^[ \\t]*(?:{p})")),
        };
        Ok(Self {
            name: row.name.clone(),
            kind,
            at_segment: compiled(&row.name, if kind == Kind::Line { p } else { &segment })?,
            at_line: Lazy::new(&row.name, line),
            allow: row.allow.clone().map(|a| Lazy::new(&row.name, a)),
            subagent_only: row.scope.as_deref() == Some("subagent"),
            background_only: row.when.as_deref() == Some("background"),
        })
    }

    /// A match that could not be decided (a backtrack limit) counts as a match: the engine then judges.
    fn hit(re: &Regex, text: &str) -> bool {
        re.is_match(text).unwrap_or(true)
    }

    /// Whether the row's pattern fires on *cmd* (the engine's `fires` and its `allow`).
    ///
    /// # Errors
    /// A pattern compiled on first use does not compile, naming the row.
    pub fn fires(&self, cmd: &str, texts: &[Text]) -> Result<bool, String> {
        let fired = match self.kind {
            Kind::Line => {
                let (rest, executed, _) = shell::split_heredocs(cmd);
                Self::hit(&self.at_segment, &rest)
                    || executed.iter().any(|b| Self::hit(&self.at_segment, b))
            }
            Kind::Shell => texts
                .iter()
                .any(|t| matches!(t, Text::Segment(s) if Self::hit(&self.at_segment, s))),
            Kind::Command | Kind::Argument => {
                let mut any = false;
                for t in texts {
                    any = match t {
                        Text::Segment(s) => Self::hit(&self.at_segment, s),
                        Text::Code(c) => self.at_line.hit(&shell::without_strings(c))?,
                    };
                    if any {
                        break;
                    }
                }
                any
            }
        };
        Ok(fired
            && !self
                .allow
                .as_ref()
                .map(|a| a.hit(cmd))
                .transpose()?
                .unwrap_or(false))
    }
}

/// Every row of *text* (the rules file), compiled.
///
/// # Errors
/// The file is no JSON list of rows, or a row does not compile -- the gate then refuses (fail closed).
pub fn load(text: &str) -> Result<Vec<Rule>, String> {
    let rows: Vec<Row> =
        serde_json::from_str(text).map_err(|e| format!("the rules are no list of rows ({e})"))?;
    // Compiling the rows is most of a call (measured 2026-12-07: ~175 ms serial for 47 rows); they are independent.
    let threads = std::thread::available_parallelism()
        .map_or(4, |n| n.get())
        .min(rows.len().max(1));
    let chunk = rows.len().div_ceil(threads).max(1);
    std::thread::scope(|scope| {
        let parts: Vec<_> = rows
            .chunks(chunk)
            .map(|part| scope.spawn(move || part.iter().map(Rule::new).collect::<Vec<_>>()))
            .collect();
        parts
            .into_iter()
            .flat_map(|part| {
                part.join()
                    .unwrap_or_else(|_| vec![Err("a row's compile crashed".to_owned())])
            })
            .collect()
    })
}

/// The nearest directory at or above *dir* holding a `.git`.
fn repo_root(dir: &Path) -> Option<PathBuf> {
    dir.ancestors()
        .find(|at| at.join(".git").exists())
        .map(Path::to_path_buf)
}

/// *root*'s common git dir, following a worktree's `.git` file and its `commondir`.
fn common_git_dir(root: &Path) -> Option<PathBuf> {
    let dot = root.join(".git");
    if dot.is_dir() {
        return Some(dot);
    }
    let said = std::fs::read_to_string(&dot).ok()?;
    let dir = root.join(said.lines().find_map(|l| l.strip_prefix("gitdir:"))?.trim());
    match std::fs::read_to_string(dir.join("commondir")) {
        Ok(common) => Some(dir.join(common.trim())),
        Err(_) => Some(dir),
    }
}

/// Whether HOOKS-LIVE-OR-LOUD has something to tell *session* (no heartbeat, no `.said` mark): the engine says it.
fn hooks_not_live(session: Option<&str>, rules: &Path) -> bool {
    let Some(session) = session.filter(|s| {
        !s.is_empty()
            && s.len() <= 128
            && s.bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"_.-".contains(&c))
    }) else {
        return false;
    };
    let Some(dir) = rules
        .parent()
        .and_then(Path::parent)
        .and_then(Path::parent)
        .and_then(repo_root)
        .and_then(|root| common_git_dir(&root))
        .map(|common| common.join("dev-lab-hooks-live"))
    else {
        return false;
    };
    !(dir.join(format!("{session}.json")).exists() || dir.join(format!("{session}.said")).exists())
}

/// The gate's decision on one PreToolUse *payload* against *rules*, read from *rules_path*.
pub fn decide(payload: &Value, rules: &[Rule], rules_path: &Path) -> Decision {
    let tool = payload
        .get("tool_name")
        .and_then(Value::as_str)
        .unwrap_or("");
    if tool != "Bash" && tool != "PowerShell" {
        return Decision::Pass;
    }
    let input = payload.get("tool_input");
    let cmd = input
        .and_then(|i| i.get("command"))
        .and_then(Value::as_str)
        .unwrap_or("");
    let subagent = payload
        .get("agent_id")
        .and_then(Value::as_str)
        .is_some_and(|a| !a.is_empty());
    let background = tool == "Bash"
        && input.and_then(|i| i.get("run_in_background")) == Some(&Value::Bool(true));
    let texts = shell::executed_texts(cmd);
    for rule in rules {
        if rule.subagent_only && !subagent {
            continue;
        }
        if rule.background_only {
            // A background call is judged by the session's interpreter (its lifetime), whatever the pattern says.
            if background {
                return Decision::Engine(format!("{} (a background call)", rule.name));
            }
            continue;
        }
        match rule.fires(cmd, &texts) {
            Ok(true) => return Decision::Engine(rule.name.clone()),
            Ok(false) => {}
            Err(why) => return Decision::Refuse(why),
        }
    }
    if hooks_not_live(
        payload.get("session_id").and_then(Value::as_str),
        rules_path,
    ) {
        return Decision::Engine("HOOKS-LIVE-OR-LOUD".to_owned());
    }
    Decision::Pass
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn rules(rows: Value) -> Vec<Rule> {
        load(&rows.to_string()).expect("rows compile")
    }

    fn bash(cmd: &str) -> Value {
        json!({"tool_name": "Bash", "tool_input": {"command": cmd}})
    }

    fn decide_here(payload: &Value, rules: &[Rule]) -> Decision {
        decide(
            payload,
            rules,
            Path::new("/nonexistent/.claude/hooks/deny-rules.json"),
        )
    }

    #[test]
    fn a_command_row_fires_at_a_command_position_only() {
        let r = rules(
            json!([{"name": "UV", "pattern": "uv\\s+sync", "matches": "command", "reason": "x"}]),
        );
        assert_eq!(
            decide_here(&bash("timeout 9 uv sync"), &r),
            Decision::Engine("UV".into())
        );
        assert_eq!(decide_here(&bash("echo \"uv sync\""), &r), Decision::Pass);
        assert_eq!(
            decide_here(&bash("cat > f <<'E'\nuv sync\nE"), &r),
            Decision::Pass
        );
    }

    #[test]
    fn an_argument_row_fires_anywhere_and_allow_admits() {
        let r = rules(
            json!([{"name": "FORCE", "pattern": "--force\\b", "matches": "argument", "allow": "--force-with-lease", "reason": "x"}]),
        );
        assert_eq!(
            decide_here(&bash("git push --force"), &r),
            Decision::Engine("FORCE".into())
        );
        assert_eq!(
            decide_here(&bash("git push --force-with-lease"), &r),
            Decision::Pass
        );
    }

    #[test]
    fn scope_and_background_rows_bind_only_where_declared() {
        let r = rules(json!([
            {"name": "SUB", "pattern": "git", "scope": "subagent", "reason": "x"},
            {"name": "BG", "pattern": "^(?!timeout)", "matches": "line", "when": "background", "reason": "x"}
        ]));
        assert_eq!(decide_here(&bash("git status"), &r), Decision::Pass);
        let mut sub = bash("git status");
        sub["agent_id"] = json!("a1");
        assert_eq!(decide_here(&sub, &r), Decision::Engine("SUB".into()));
        let mut bg = bash("ls");
        bg["tool_input"]["run_in_background"] = json!(true);
        assert!(matches!(decide_here(&bg, &r), Decision::Engine(name) if name.starts_with("BG")));
    }

    #[test]
    fn a_tool_that_runs_no_command_passes() {
        let r = rules(json!([{"name": "ANY", "pattern": ".", "reason": "x"}]));
        assert_eq!(
            decide_here(&json!({"tool_name": "Read"}), &r),
            Decision::Pass
        );
    }

    #[test]
    fn js_ascii_classes_are_spelled_out() {
        assert_eq!(
            ascii_classes(r"\w+[\w.-]\d\s\.[^\d]"),
            r"[0-9A-Za-z_]+[0-9A-Za-z_.-][0-9]\s\.[^0-9]"
        );
    }

    #[test]
    fn a_broken_rules_file_fails_closed() {
        assert!(load("{").is_err());
        assert!(
            load(r#"[{"name": "BAD", "pattern": "(", "reason": "x"}]"#)
                .unwrap_err()
                .contains("BAD")
        );
    }
}
