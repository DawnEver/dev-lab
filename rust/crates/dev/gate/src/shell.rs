//! What the shell will EXECUTE in one command line: the port of `executedTexts` and its helpers in
//! `src/dev_lab/dev/agenthooks/deny-commands.cjs`, whose comments carry the measured reasons for each shape.
//!
//! A shell SEGMENT is the line split on `; && || | & ( ) \n` outside quotes; INTERPRETER CODE is a `-c` script or a
//! heredoc body an interpreter consumes; a heredoc body a sink consumes is data and dropped.

use std::collections::HashSet;

/// One executed text: a shell command position, or interpreter source.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Text {
    Segment(String),
    Code(String),
}

const WRAPPERS: &[&str] = &[
    "timeout", "nohup", "time", "env", "nice", "ionice", "stdbuf", "command", "exec", "sudo",
    "doas", "xargs",
];
const KEYWORDS: &[&str] = &[
    "if", "then", "elif", "else", "do", "while", "until", "!", "{",
];
const INTERPRETER_NAMES: &[&str] = &[
    "node", "sh", "bash", "zsh", "dash", "ksh", "ruby", "perl", "rscript",
];
const SHELL_NAMES: &[&str] = &["sh", "bash", "zsh", "dash", "ksh"];

/// The last path word of *word*, lowercased, without `.exe`.
fn base_name(word: &str) -> String {
    let base = word
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or(word)
        .to_ascii_lowercase();
    base.strip_suffix(".exe")
        .map_or(base.clone(), str::to_owned)
}

fn is_interpreter(word: &str) -> bool {
    let base = base_name(word);
    INTERPRETER_NAMES.contains(&base.as_str())
        || base.strip_prefix("python").is_some_and(|rest| {
            rest.chars()
                .all(|c| c.is_alphanumeric() || c == '_' || c == '.')
        })
}

fn is_shell(word: &str) -> bool {
    SHELL_NAMES.contains(&base_name(word).as_str())
}

/// Split *line* at the operators that start a new command; an operator inside quotes or escaped is text.
pub fn segments(line: &str) -> Vec<String> {
    let chars: Vec<char> = line.chars().collect();
    let mut out = Vec::new();
    let mut current = String::new();
    let mut quote: Option<char> = None;
    let mut i = 0;
    while i < chars.len() {
        let ch = chars[i];
        if let Some(q) = quote {
            current.push(ch);
            if ch == '\\' && q == '"' && i + 1 < chars.len() {
                i += 1;
                current.push(chars[i]);
            } else if ch == q {
                quote = None;
            }
        } else if ch == '\\' && i + 1 < chars.len() {
            current.push(ch);
            i += 1;
            current.push(chars[i]);
        } else if ch == '"' || ch == '\'' {
            quote = Some(ch);
            current.push(ch);
        } else if (ch == '|' || ch == '&') && chars.get(i + 1) == Some(&ch) {
            out.push(std::mem::take(&mut current));
            i += 1;
        } else if ";|&()\n".contains(ch) {
            out.push(std::mem::take(&mut current));
        } else {
            current.push(ch);
        }
        i += 1;
    }
    out.push(current);
    out
}

/// The length of the leading `VAR=value ` assignments of *text* (JS `ENV_PREFIX`), 0 when none.
fn env_prefix_len(text: &str) -> usize {
    let b = text.as_bytes();
    let mut end = 0;
    let mut at = 0;
    loop {
        if at >= b.len() || !(b[at].is_ascii_alphabetic() || b[at] == b'_') {
            return end;
        }
        while at < b.len() && (b[at].is_ascii_alphanumeric() || b[at] == b'_') {
            at += 1;
        }
        if at >= b.len() || b[at] != b'=' {
            return end;
        }
        at += 1;
        // JS tries "..." then '...' then \S*; a quote that does not close falls back to \S*.
        let quoted = match b.get(at) {
            Some(&q @ (b'"' | b'\'')) => text[at + 1..]
                .find(q as char)
                .map(|close| at + 1 + close + 1),
            _ => None,
        };
        at = quoted.unwrap_or_else(|| {
            at + text[at..]
                .find(char::is_whitespace)
                .unwrap_or(text.len() - at)
        });
        let spaces = text[at..].len() - text[at..].trim_start().len();
        if spaces == 0 {
            return end;
        }
        at += spaces;
        end = at;
    }
}

fn strip_env(text: &str) -> &str {
    &text[env_prefix_len(text)..]
}

fn unquote(word: &str) -> &str {
    let word = word.strip_prefix(['"', '\'']).unwrap_or(word);
    word.strip_suffix(['"', '\'']).unwrap_or(word)
}

/// The command word of a segment, env assignments and surrounding quotes dropped.
pub fn command_word(segment: &str) -> String {
    unquote(
        strip_env(segment.trim_start())
            .split_whitespace()
            .next()
            .unwrap_or(""),
    )
    .to_owned()
}

/// JS `WRAPPER_ARG`: `^(?:-|\d+(?:\.\d+)?[smhd]?$)`.
fn is_wrapper_arg(token: &str) -> bool {
    if token.starts_with('-') {
        return true;
    }
    let number = token.strip_suffix(['s', 'm', 'h', 'd']).unwrap_or(token);
    let mut parts = number.splitn(2, '.');
    let whole = parts.next().unwrap_or("");
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit());
    digits(whole) && parts.next().is_none_or(digits)
}

/// Every command position in one segment: the text at each wrapper, then at the command it runs.
pub fn command_positions(segment: &str) -> Vec<String> {
    let mut out = Vec::new();
    let raw = segment.trim();
    if env_prefix_len(raw) > 0 {
        out.push(raw.to_owned());
    }
    let mut text = strip_env(segment.trim_start()).trim().to_owned();
    let mut seen = HashSet::new();
    while !text.is_empty() && seen.insert(text.clone()) {
        out.push(text.clone());
        let tokens: Vec<&str> = text.split_whitespace().collect();
        let head = unquote(tokens[0]);
        let uv = base_name(head);
        let mut i = if WRAPPERS.iter().any(|w| w.eq_ignore_ascii_case(head))
            || KEYWORDS.contains(&tokens[0])
            || uv == "uvx"
        {
            1
        } else if uv == "uv" && tokens.get(1) == Some(&"run") {
            2
        } else {
            break;
        };
        while i < tokens.len() && is_wrapper_arg(tokens[i]) {
            i += 1;
        }
        let rest = tokens[i.min(tokens.len())..].join(" ");
        text = strip_env(&rest).trim().to_owned();
    }
    out
}

/// A heredoc opener `<<[-] [quote]NAME[quote]` at *at*: (delimiter, end of the opener).
fn heredoc_opener(cmd: &str, at: usize) -> Option<(String, usize)> {
    let b = cmd.as_bytes();
    let mut i = at + 2;
    if b.get(i) == Some(&b'-') {
        i += 1;
    }
    while i < b.len() && b[i].is_ascii_whitespace() {
        i += 1;
    }
    let quote = match b.get(i) {
        Some(&q @ (b'"' | b'\'')) => {
            i += 1;
            Some(q)
        }
        _ => None,
    };
    let start = i;
    if i >= b.len() || !(b[i].is_ascii_alphabetic() || b[i] == b'_') {
        return None;
    }
    while i < b.len() && (b[i].is_ascii_alphanumeric() || b[i] == b'_') {
        i += 1;
    }
    let name = cmd[start..i].to_owned();
    if let Some(q) = quote {
        if b.get(i) != Some(&q) {
            return None;
        }
        i += 1;
    }
    Some((name, i))
}

/// The shell text without heredoc bodies, the executed bodies, and the bodies a shell consumes.
pub fn split_heredocs(cmd: &str) -> (String, Vec<String>, Vec<String>) {
    let (mut executed, mut shell_bodies, mut rest) = (Vec::new(), Vec::new(), String::new());
    let mut index = 0;
    let mut search = 0;
    while let Some(found) = cmd[search..].find("<<") {
        let at = search + found;
        let Some((delimiter, opener_end)) = heredoc_opener(cmd, at) else {
            search = at + 2;
            continue;
        };
        let Some(nl) = cmd[opener_end..].find('\n') else {
            break;
        };
        let body_start = opener_end + nl;
        let tail = &cmd[body_start + 1..];
        let mut end = None;
        let mut offset = 0;
        for line in tail.split_inclusive('\n') {
            if line
                .trim_end_matches(['\n', '\r'])
                .trim_matches([' ', '\t'])
                == delimiter
            {
                end = Some(offset);
                break;
            }
            offset += line.len();
        }
        let body = end.map_or(tail, |e| &tail[..e]);
        let body_end = end.map_or(cmd.len(), |e| {
            let line = &tail[e..];
            body_start
                + 1
                + e
                + (line.len() - line.trim_start_matches([' ', '\t']).len())
                + delimiter.len()
        });
        let opening_line = cmd[index..opener_end].rsplit('\n').next().unwrap_or("");
        let opening = segments(opening_line)
            .pop()
            .unwrap_or_else(|| opening_line.to_owned());
        let consumers: Vec<String> = command_positions(&opening)
            .iter()
            .map(|p| command_word(p))
            .collect();
        if consumers.iter().any(|w| is_interpreter(w)) {
            executed.push(body.to_owned());
            if consumers.iter().any(|w| is_shell(w)) {
                shell_bodies.push(body.to_owned());
            }
        }
        rest.push_str(&cmd[index..body_start]);
        index = body_end.min(cmd.len());
        search = index;
    }
    rest.push_str(&cmd[index..]);
    (rest, executed, shell_bodies)
}

fn word_at(line: &str, start: usize) -> (String, usize) {
    let end = line[start..]
        .find(char::is_whitespace)
        .map_or(line.len(), |e| start + e);
    (line[start..end].to_owned(), end)
}

/// The `-c <script>` payloads of *line*.
pub fn inline_scripts(line: &str) -> Vec<String> {
    let mut out = Vec::new();
    let b = line.as_bytes();
    let mut i = 0;
    while let Some(found) = line[i..].find("-c") {
        let at = i + found;
        i = at + 2;
        if at > 0 && !b[at - 1].is_ascii_whitespace() {
            continue;
        }
        let ws = line[i..].len() - line[i..].trim_start().len();
        if ws == 0 || i + ws >= line.len() {
            continue;
        }
        let start = i + ws;
        let (script, next) = match b[start] {
            b'"' => {
                let mut j = start + 1;
                let mut closed = None;
                while j < b.len() {
                    match b[j] {
                        b'\\' => j += 2,
                        b'"' => {
                            closed = Some(j);
                            break;
                        }
                        _ => j += 1,
                    }
                }
                closed.map_or_else(
                    || word_at(line, start),
                    |c| (line[start + 1..c].to_owned(), c + 1),
                )
            }
            b'\'' => line[start + 1..].find('\'').map_or_else(
                || word_at(line, start),
                |c| (line[start + 1..start + 1 + c].to_owned(), start + c + 2),
            ),
            _ => word_at(line, start),
        };
        out.push(script);
        i = next;
    }
    out
}

/// Interpreter source with the content of its string literals blanked, quotes and newlines kept.
pub fn without_strings(code: &str) -> String {
    let c: Vec<char> = code.chars().collect();
    let starts = |i: usize, q: &[char]| c.len() >= i + q.len() && c[i..i + q.len()] == *q;
    let mut out = String::with_capacity(code.len());
    let mut i = 0;
    while i < c.len() {
        let quote: Vec<char> = if starts(i, &['"'; 3]) {
            vec!['"'; 3]
        } else if starts(i, &['\''; 3]) {
            vec!['\''; 3]
        } else if "'\"`".contains(c[i]) {
            vec![c[i]]
        } else {
            out.push(c[i]);
            i += 1;
            continue;
        };
        let triple = quote.len() == 3;
        out.extend(&quote);
        i += quote.len();
        while i < c.len() && !starts(i, &quote) {
            if c[i] == '\\' && i + 1 < c.len() {
                out.push(if c[i + 1] == '\n' { '\n' } else { ' ' });
                out.push(' ');
                i += 2;
                continue;
            }
            if c[i] == '\n' && !triple && quote[0] != '`' {
                break;
            }
            out.push(if c[i] == '\n' { '\n' } else { ' ' });
            i += 1;
        }
        if starts(i, &quote) {
            out.extend(&quote);
            i += quote.len();
        }
    }
    out
}

/// Everything the shell will execute in *cmd*.
pub fn executed_texts(cmd: &str) -> Vec<Text> {
    let (rest, executed, shell_bodies) = split_heredocs(cmd);
    let mut out = Vec::new();
    for segment in segments(&rest) {
        let positions = command_positions(&segment);
        let shell = positions.iter().any(|p| is_shell(&command_word(p)));
        out.extend(positions.into_iter().map(Text::Segment));
        for script in inline_scripts(&segment) {
            out.push(Text::Code(script.clone()));
            if shell {
                out.extend(executed_texts(&script));
            }
        }
    }
    out.extend(executed.into_iter().map(Text::Code));
    for body in shell_bodies {
        out.extend(executed_texts(&body));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn segs(cmd: &str) -> Vec<String> {
        executed_texts(cmd)
            .into_iter()
            .filter_map(|t| {
                if let Text::Segment(s) = t {
                    Some(s)
                } else {
                    None
                }
            })
            .collect()
    }

    #[test]
    fn operators_split_but_quoted_ones_are_text() {
        assert_eq!(segments("a && b | c; d"), vec!["a ", " b ", " c", " d"]);
        assert_eq!(
            segments(r#"grep -rn "a\|uv run" f"#),
            vec![r#"grep -rn "a\|uv run" f"#]
        );
    }

    #[test]
    fn wrappers_open_a_second_command_position() {
        assert_eq!(
            segs("timeout 900 uv sync"),
            vec!["timeout 900 uv sync", "uv sync"]
        );
        assert_eq!(
            segs("uv run pytest -q"),
            vec!["uv run pytest -q", "pytest -q"]
        );
        assert_eq!(segs("FOO=1 git push"), vec!["FOO=1 git push", "git push"]);
        assert!(segs("for r in a; do git merge x; done").contains(&"git merge x".to_owned()));
    }

    #[test]
    fn an_interpreter_heredoc_is_code_and_a_sink_heredoc_is_dropped() {
        let run = executed_texts("python - <<PY\nimport pytest; pytest.main([])\nPY");
        assert!(run.contains(&Text::Code("import pytest; pytest.main([])\n".to_owned())));
        let sink = executed_texts("cat > f <<'EOF'\nuv sync\nEOF");
        assert!(!sink.iter().any(|t| matches!(t, Text::Code(_))));
        assert!(
            !segs("cat > f <<'EOF'\nuv sync\nEOF")
                .iter()
                .any(|s| s.contains("uv sync"))
        );
    }

    #[test]
    fn a_shell_c_script_is_split_in_its_own_right() {
        assert!(
            segs(r#"bash -c "cd x && uv run python y""#).contains(&"uv run python y".to_owned())
        );
    }

    #[test]
    fn string_literals_are_blanked() {
        assert_eq!(
            without_strings("x('rmtree(')\nrmtree(p)"),
            "x('       ')\nrmtree(p)"
        );
    }
}
