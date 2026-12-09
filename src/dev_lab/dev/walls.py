"""WALLS-ARE-RECORDED: every refusal is one ledger line; a wall that named no door holds the stop until closed.

The loop this serves is ``docs-src/dev/feedback.md``.

Principle ``every-wall-teaches`` (user ruling 2026-11-13): a refusal or failure names its cause and its door; one
that does not is a mechanism gap. A gap nobody records is met again next session, so this module RECORDS:

* :func:`refused` -- THE refusal choke point: one :mod:`dev_lab.dev.metrics` refusal line (the baseline's
  count) and one ledger line (this session's wall). The agent-guard engine reaches it as ``walls refused``, the
  git hook runner calls it, and every family hook or CLI that refuses with a TEXT goes through
  :func:`refused_text`, so no refusal path writes either log on its own;
* ``walls post-tool`` -- a ``PostToolUse``/``PostToolUseFailure`` hook: a denial in a tool's error text that
  carries no family ``details:`` pointer (a classifier, a tool's own refusal) is a wall NO family emit path saw,
  recorded with no remedy and the tool that said it -- except a harness refusal dev-lab cannot change, which
  :func:`harness_exclusion` names and skips (the harness's foreground ``sleep`` block names its own door);
* ``walls stop`` -- the ``Stop``/``SubagentStop`` hook: while this session's ledger holds a wall with no remedy
  that no ``walls close`` line answers, the stop is refused ONCE, naming the walls and the gap loop and quoting each
  one's latest recorded cause, tool and time, so an ``UNNAMED-*`` wall can be traced to the call that hit it;
* ``walls close --rule R --by <sha|issue|path>`` -- the gap is closed (a row, a remedy, a test committed) or
  recorded (an issue, a memory task); the line names which;
* :func:`standby` -- the forge door's record of a standby this session posted (:mod:`dev_lab.dev.standby`): while
  the latest is newer than the checkout's last commit, the session is at rest and ``walls stop`` neither blocks nor
  nags (STANDBY-IS-RESTING, v1 ruling D218).

* :func:`bypassed` -- the audit line of a command a live ``hook-bypass`` grant of the user admitted
  (:mod:`dev_lab.dev.hookbypassdoor`): the one line that DOES hold the command, token-shaped runs masked, because the
  user's audit of what their TOTP let through needs it whole (user ruling 2026-12-03); never a wall.

A refusal line never holds the command: only a sha256 prefix of it (:data:`DIGEST_CHARS`), because a refused command is
exactly the one that may carry a token. It keeps the refusal's CAUSE line instead (:func:`cause_line`: the first line
of what the agent was shown, token- and address-shaped runs masked, capped), so a gap can be read afterwards (#825).
WHERE: ``<checkout>/output/logs/<yy>/<mm>/<dd>/walls/walls.jsonl``, the main worktree's, beside the
metrics, appended one whole line per ``O_APPEND`` write.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, TextIO

from lab_commons import launch
from lab_commons.log import emit

from dev_lab.dev import indexlock, metrics
from dev_lab.dev._walls_outcome import Outcome, outcome
from dev_lab.dev._walls_text import (
    CAUSE_CHARS,
    HARNESS_PERMISSION,
    HARNESS_REFUSAL,
    UNNAMED,
    cause_line,
    family_lines,
    hook_rule,
    is_family_refusal,
    is_refusal,
    masked,
    names_its_door,
    rule_of,
)
from dev_lab.dev.datedlog import date_parts
from dev_lab.dev.native_session import session_of
from dev_lab.dev.storage import output_path
from dev_lab.dev.venvpath import running_interpreter

__all__ = [
    'CAUSE_CHARS',
    'DIGEST_CHARS',
    'HARNESS_PERMISSION',
    'HARNESS_REFUSAL',
    'LOG_KIND',
    'RULE',
    'UNNAMED',
    'bypassed',
    'cause_line',
    'close',
    'digest',
    'harness_exclusion',
    'hook_rule',
    'ledger',
    'main',
    'names_its_door',
    'open_walls',
    'record',
    'refused',
    'refused_text',
    'resting',
    'rule_of',
    'standby',
]

RULE: Final = 'WALLS-ARE-RECORDED'
LOG_KIND: Final = 'walls'
#: Hex characters of a command's sha256 kept on a line: enough to tell two commands apart, never the command.
DIGEST_CHARS: Final = 16
#: Harness refusals dev-lab cannot change, never recorded as walls: ``(pattern, the named reason)``.
_HARNESS_EXCLUDED: Final = (
    (
        re.compile(r'(?im)^(?:<tool_use_error>)?Blocked: sleep\b.*run_in_background'),
        (
            "the harness's own foreground-sleep block: not a dev-lab mechanism, and it names its door (Monitor, "
            'run_in_background)'
        ),
    ),
)
#: The longest cause quoted per wall in the stop notice.
_QUOTE_CHARS: Final = 160
#: The most the stop hook waits on git for the last commit's time (HOOK-UNDER-FIVE-SECONDS).
_GIT_TIMEOUT_S: Final = 3.0


def ledger(root: Path, day: tuple[str, str, str] | None = None) -> Path:
    """``<output kind>/logs/<yy>/<mm>/<dd>/walls/walls.jsonl`` for *day* (today); ``'*'`` parts glob."""
    return _logs(metrics.checkout(root)).joinpath(*(day or date_parts()), LOG_KIND, f'{LOG_KIND}.jsonl')


def _logs(checkout: Path) -> Path:
    """The dated-log root of *checkout*: its ``output`` storage kind (bound or in-tree), then ``logs``."""
    return output_path(checkout, *metrics.BASE.parts)


def digest(command: str) -> str:
    """A sha256 prefix of *command*: the ledger's only trace of it."""
    return hashlib.sha256(command.encode('utf-8')).hexdigest()[:DIGEST_CHARS]


def _session(session: str | None) -> str:
    return session if session is not None else session_of()


def _append(root: Path, line: dict[str, object]) -> Path:
    target = ledger(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (json.dumps(line, sort_keys=True) + '\n').encode('utf-8'))
        os.fsync(fd)
    finally:
        os.close(fd)
    return target


def _now() -> str:
    return datetime.now(UTC).isoformat()


def harness_exclusion(text: str) -> str:
    """Why *text* is a harness refusal dev-lab cannot change and records no wall, else ``''``."""
    return next((reason for pattern, reason in _HARNESS_EXCLUDED if pattern.search(text)), '')


def record(
    root: Path,
    *,
    rule: str,
    remedy: bool,
    command: str = '',
    command_sha256: str = '',
    cause: str = '',
    session: str | None = None,
    tool: str = '',
) -> Path:
    """Append one wall *rule* (a refused *command*'s digest, its *cause* line, the *tool*) for *session*."""
    line: dict[str, object] = {
        'ts': _now(),
        'session': _session(session),
        'rule': rule or f'{UNNAMED}-REFUSAL',
        'command_sha256': command_sha256 or (digest(command) if command else ''),
        'cause': cause_line(cause),
        'remedy_present': remedy,
    }
    if tool:
        line['tool'] = tool
    return _append(root, line)


def refused(
    root: Path,
    *,
    repo: str,
    rule: str,
    reason: str,
    remedy: bool,
    command: str = '',
    command_sha256: str = '',
    cause: str = '',
    session: str | None = None,
) -> Path:
    """THE refusal choke point: the metrics refusal line and the ledger's wall, in one call; the ledger file."""
    metrics.record(metrics.REFUSAL, root=root, repo=repo, rule=rule, reason=reason)
    return record(
        root, rule=rule, remedy=remedy, command=command, command_sha256=command_sha256, cause=cause, session=session
    )


def refused_text(root: Path, text: str, *, reason: str, rule: str = '', session: str | None = None) -> Path:
    """A family refusal's *text* through :func:`refused`: its *rule* (else the first rule id it names) and remedy.

    The remedy is :func:`names_its_door` of the text the agent was shown, the same test every refusal path takes.
    """
    named = rule or rule_of(text)
    return refused(
        root,
        repo=metrics.repo_of(root),
        rule=named,
        reason=reason,
        remedy=names_its_door(text),
        cause=text,
        session=session or None,
    )


def bypassed(
    root: Path, *, rule: str, subject: str, credential: str, command: str, session: str | None = None
) -> Path:  # fmt: skip
    """Record that the user's grant *credential* (*subject*) admitted *command* past *rule*; the ledger file."""
    return _append(
        root,
        {
            'ts': _now(),
            'session': _session(session),
            'rule': rule,
            'bypassed_by': credential,
            'subject': subject,
            'command': masked(command),
        },
    )


def close(root: Path, *, rule: str, by: str, session: str | None = None) -> Path:
    """Record that *rule*'s gap is closed or recorded *by* a commit, an issue or a path; the ledger file."""
    if not by.strip():
        msg = 'a closure names what closed or recorded the gap: a commit, an issue or a path'
        raise ValueError(msg)
    return _append(root, {'ts': _now(), 'session': _session(session), 'rule': rule, 'closed_by': by.strip()})


def standby(root: Path, *, issue: str, session: str | None = None) -> Path:
    """Record that *session* posted a standby on *issue* (its URL) now; the ledger file."""
    return _append(root, {'ts': _now(), 'session': _session(session), 'standby': issue})


def _last_commit(cwd: Path) -> datetime | None:
    """The committer time of *cwd*'s HEAD, or ``None`` when no commit is readable."""
    try:
        done = launch.run(
            [shutil.which('git') or 'git', '-C', str(cwd), 'log', '-1', '--format=%cI'],
            capture_output=True, text=True, encoding='utf-8', check=False, timeout=_GIT_TIMEOUT_S,
        )  # fmt: skip
        return datetime.fromisoformat(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else None
    except OSError, subprocess.TimeoutExpired, ValueError:
        return None


def resting(root: Path, session: str) -> bool:
    """Whether *session*'s latest posted standby is newer than the last commit at *root* (STANDBY-IS-RESTING)."""
    posted = [str(line['ts']) for line in _read(root, session) if line.get('session') == session and 'standby' in line]
    if not posted:
        return False
    commit = _last_commit(root)
    return commit is None or datetime.fromisoformat(max(posted)) > commit


def _dirs(path: Path) -> list[Path]:
    try:
        return sorted(Path(entry.path) for entry in os.scandir(path) if entry.is_dir())
    except OSError:
        return []


def _ledgers(base: Path) -> list[Path]:
    """Every day's ledger under checkout *base*, oldest first: the date levels listed, one stat per day.

    Never a glob: it lists every kind's directory of every day, and measured 2026-11-17 it took 0.3-0.5 s of the Stop
    hook over five ledgers on a workstation.
    """
    days = (day for year in _dirs(_logs(base)) for month in _dirs(year) for day in _dirs(month))
    return [path for day in days if (path := day / LOG_KIND / f'{LOG_KIND}.jsonl').is_file()]


def _read(root: Path, session: str) -> list[dict[str, object]]:
    """Every ledger line of *session*, every day; a line not naming it is never parsed (the ledger only grows)."""
    found: list[dict[str, object]] = []
    for path in _ledgers(metrics.checkout(root)):
        for raw in path.read_text(encoding='utf-8', errors='replace').splitlines():
            if session not in raw:
                continue
            try:
                found.append(json.loads(raw))
            except ValueError:
                continue  # a torn tail after a crash
    return found


def open_walls(root: Path, session: str) -> tuple[str, ...]:
    """The rules of *session*'s walls with no remedy that no later closure answers, first seen first."""
    return tuple(_open_lines(root, session))


def _open_lines(root: Path, session: str) -> dict[str, dict[str, object]]:
    """Each open wall's rule and its LATEST recorded line, first seen first."""
    still: dict[str, dict[str, object]] = {}
    for line in _read(root, session):
        if line.get('session') != session:
            continue
        rule = str(line.get('rule', ''))
        if 'closed_by' in line:
            still.pop(rule, None)
        elif line.get('remedy_present') is False:
            still[rule] = line
    return still


def _quoted(rule: str, line: dict[str, object]) -> str:
    """``RULE (tool T, at TS): "cause"`` -- what was recorded, so the wall can be traced to its call."""
    cause = str(line.get('cause') or '(no text recorded)')[:_QUOTE_CHARS]
    tool = f'tool {line["tool"]}, ' if line.get('tool') else ''
    return f'{rule} ({tool}at {line.get("ts", "?")}): "{cause}"'


def _post_tool(payload: dict[str, Any]) -> None:
    """Record a door-less refusal in the call's outcome: every pattern on FAILED, the structured ones on UNKNOWN."""
    ended, texts = outcome(payload)
    if door := next((said for text in texts if (said := indexlock.remedy(text))), ''):
        emit(door)
    judge = is_refusal if ended is Outcome.FAILED else is_family_refusal
    for text in map(family_lines, texts):
        if harness_exclusion(text) or not judge(text) or names_its_door(text):
            continue
        record(
            Path(payload.get('cwd') or Path.cwd()),
            rule=rule_of(text),
            remedy=False,
            command=str((payload.get('tool_input') or {}).get('command') or ''),
            cause=text,
            session=str(payload.get('session_id') or ''),
            tool=str(payload.get('tool_name') or ''),
        )
        return


def _stop(payload: dict[str, Any]) -> dict[str, str] | None:
    if payload.get('stop_hook_active'):
        return None
    session = str(payload.get('session_id') or '')
    root = Path(payload.get('cwd') or Path.cwd())
    if resting(root, session):
        return None  # STANDBY-IS-RESTING: a posted standby newer than the last commit is a resting state
    lines = _open_lines(root, session)
    if not lines:
        return None
    found = tuple(lines)
    quoted = '; '.join(_quoted(rule, line) for rule, line in lines.items())
    return {
        'decision': 'block',
        'reason': f'{RULE}: this session hit walls that named no door: {quoted}. '
        'close the gap: add the row/remedy, or record the gap (an issue, a task); then '
        f'{running_interpreter()} -m dev_lab.dev.walls close --rule {found[0]} --by <sha|issue|path> '
        '(docs-src/dev/feedback.md).',
    }


def _hook(verb: str, stdin: TextIO | None, out: TextIO | None) -> int:
    try:
        payload = json.load(stdin or sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    if verb == 'post-tool':
        _post_tool(payload)
        return 0
    answer = _stop(payload)
    if answer is not None:
        (out.write(json.dumps(answer)) if out is not None else emit(json.dumps(answer)))
    return 0


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None, out: TextIO | None = None) -> int:
    """``python -m dev_lab.dev.walls refused|close|post-tool|stop``; the hooks always exit 0."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.walls', description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest='verb', required=True)
    one = verbs.add_parser('refused', help='record one refusal (the agent-guard engine calls this)')
    one.add_argument('--rule', required=True)
    one.add_argument('--reason', default='')
    one.add_argument('--repo', default='')
    one.add_argument('--command-sha256', default='')
    one.add_argument('--cause', default='', help="the refusal's cause line (redacted and capped on the way in)")
    one.add_argument('--remedy', action=argparse.BooleanOptionalAction, required=True)
    one.add_argument('--session', default=None)
    shut = verbs.add_parser('close', help="record that a wall's gap is closed or recorded")
    shut.add_argument('--rule', required=True)
    shut.add_argument('--by', required=True, help='the commit, issue or path that closed or recorded the gap')
    shut.add_argument('--session', default=None)
    verbs.add_parser('post-tool', help='the PostToolUse hook: record a foreign denial')
    verbs.add_parser('stop', help='the Stop hook: refuse once over a wall that named no door')
    args = parser.parse_args(argv)
    root = Path.cwd()
    if args.verb == 'refused':
        refused(
            root, repo=args.repo or metrics.repo_of(root), rule=args.rule, reason=args.reason, remedy=args.remedy,
            command_sha256=args.command_sha256, cause=args.cause, session=args.session,
        )  # fmt: skip
        return 0
    if args.verb == 'close':
        try:
            close(root, rule=args.rule, by=args.by, session=args.session)
        except ValueError as exc:
            parser.error(str(exc))
        return 0
    return _hook(args.verb, stdin, out)


if __name__ == '__main__':
    raise SystemExit(main())
