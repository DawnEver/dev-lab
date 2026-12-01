"""THE REAPER: find the family's leaked processes, report each, and stop them with ``--apply``.

``python -m dev_lab.dev.reap [--apply] [--session-start]`` reads ONE process census (:mod:`lab_commons.census`) and
names every process one of the declared signatures (:mod:`dev_lab.dev._reap_rows`) matches:

* an ORPHAN -- a family hook, runner, ledger writer or monitor script whose parent is dead or recycled (the parent
  is gone from the census, or is younger than its child), older than its row's budget;
* an IDLE SESSION -- an agent session root resumed by a handoff (``claude --resume <id>``) whose transcript
  (``~/.claude/projects/**/<id>.jsonl``) has not been written for the row's budget. A session whose transcript is
  live, or cannot be found, is never idle.

Each is stopped with its WHOLE tree (:func:`lab_commons.proc.kill_process_tree`, children before the root): a
session's bridge, its MCP servers and the monitor scripts it started go with it. NEVER TOUCHED: a process with a live
parent that matches no idle session, a command line no row names, and this process's own tree -- its ancestors (the
session running the reaper) and everything under them.

The launch door (:mod:`lab_commons.launch`) makes a new leak rare; the reaper makes an old one, and what a POSIX
``SIGKILL`` leaves, visible. It runs at session start (``--session-start``: report, and stop the orphans, which are
past budget by definition; an idle session is reported only) and is the remedy every ``stoprun`` refusal names.
"""

from __future__ import annotations

import argparse
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from lab_commons.census import Process, processes
from lab_commons.log import emit
from lab_commons.proc import kill_process_tree

from dev_lab.dev._reap_rows import HOOK_ROWS, IDLE_SESSION, ORPHANS, Signature
from dev_lab.dev.harness import context

__all__ = ['DOOR', 'Finding', 'family_orphan', 'find', 'main', 'reap', 'transcript_age']


#: The door, as every refusal that sends a reader here spells it.
DOOR: Final = 'python -m dev_lab.dev.reap (report; --apply stops what it lists)'
_CMD_SHOWN: Final = 160


@dataclass(frozen=True, slots=True)
class Finding:
    """One leaked root: its process, the row that matched, and why it is reaped."""

    process: Process
    row: Signature
    why: str

    @property
    def orphan(self) -> bool:
        """Whether an orphan row matched (an idle session is reported, and stopped only on ``--apply``)."""
        return self.row is not IDLE_SESSION

    def line(self) -> str:
        """The report line: pid, row, why, and the command line."""
        return f'reap: {self.process.pid} {self.row.name} -- {self.why}: {self.process.command_line[:_CMD_SHOWN]!r}'


def transcript_age(session: str, root: Path, now: float) -> float | None:
    """Seconds since *session*'s transcript under *root* was written; ``None`` when it is not found."""
    ages = [now - path.stat().st_mtime for path in root.glob(f'*/{session}.jsonl') if path.is_file()]
    return min(ages) if ages else None


def _ancestors(table: Mapping[int, Process], me: int) -> list[int]:
    """*me* and its ancestors, nearest first."""
    chain: list[int] = []
    pid = me
    while pid in table and pid not in chain:
        chain.append(pid)
        pid = table[pid].ppid
    return chain


def _is_session(one: Process) -> bool:
    return re.split(r'[\\/]', one.executable)[-1].lower() in {'claude', 'claude.exe'}


def _parent_gone(table: Mapping[int, Process], one: Process) -> str | None:
    parent = table.get(one.ppid)
    if parent is None or one.ppid <= 1:  # POSIX hands an orphan to init (pid 1)
        return f'parent {one.ppid} is dead'
    if parent.age_s is not None and one.age_s is not None and parent.age_s < one.age_s:
        return f'parent {one.ppid} is a recycled pid'
    return None


def family_orphan(table: Mapping[int, Process], one: Process, rows: Sequence[Signature] = HOOK_ROWS) -> bool:
    """Whether *one* is a family hook process whose parent is dead or recycled, whatever its age.

    Such a process is no one's live work: a guard asking "is this tree in use" must not count it.
    """
    return any(row.pattern.search(one.command_line) for row in rows) and _parent_gone(table, one) is not None


def _orphan(table: Mapping[int, Process], one: Process, rows: Sequence[Signature]) -> Finding | None:
    row = next((row for row in rows if row.pattern.search(one.command_line)), None)
    if row is None or one.age_s is None or one.age_s <= row.budget_s:
        return None
    gone = _parent_gone(table, one)
    if gone is None:
        return None
    return Finding(one, row, f'{gone}, {one.age_s / 3600:.1f} h old (budget {row.budget_s:g} s)')


def _idle(one: Process, row: Signature, transcripts: Path, now: float) -> Finding | None:
    found = row.pattern.search(one.command_line)
    if found is None:
        return None
    age = transcript_age(found.group(1).strip('"'), transcripts, now)
    if age is None or age <= row.budget_s:
        return None
    return Finding(one, row, f'transcript idle {age / 3600:.1f} h (budget {row.budget_s:g} s)')


def _subtree(table: Mapping[int, Process], root: int) -> set[int]:
    children: dict[int, list[int]] = {}
    for one in table.values():
        children.setdefault(one.ppid, []).append(one.pid)
    seen: set[int] = set()
    stack = [root]
    while stack:
        pid = stack.pop()
        if pid not in seen:
            seen.add(pid)
            stack.extend(children.get(pid, ()))
    return seen


def find(
    census: Iterable[Process],
    *,
    me: int,
    rows: Sequence[Signature] = ORPHANS,
    idle: Signature = IDLE_SESSION,
    transcripts: Path,
    now: float,
) -> list[Finding]:
    """Every leaked ROOT in *census*: no finding sits inside another's tree, and none inside *me*'s own tree."""
    table = {one.pid: one for one in census}
    chain = _ancestors(table, me)
    sessions = [pid for pid in chain if _is_session(table[pid])]
    mine = set(chain)
    spared: set[int] = _subtree(table, sessions[-1]) if sessions else set()  # the outermost session running this reaper
    found: list[Finding] = []
    for one in table.values():
        if one.pid in spared or one.pid in mine:
            continue
        hit = _orphan(table, one, rows) or _idle(one, idle, transcripts, now)
        if hit is not None:
            found.append(hit)
    inner: set[int] = set()
    for hit in found:
        inner |= _subtree(table, hit.process.pid) - {hit.process.pid}
    return [hit for hit in found if hit.process.pid not in inner]


def reap(findings: Iterable[Finding], *, kill: Callable[[int], frozenset[int]] = kill_process_tree) -> list[str]:
    """Stop each finding's whole tree; one line per root naming how many processes it took."""
    return [f'reap: stopped {hit.process.pid} {hit.row.name} and its tree ({len(kill(hit.process.pid))} gone)'
            for hit in findings]  # fmt: skip


def _transcripts() -> Path:
    return Path(context().claude_config_dir or Path.home() / '.claude') / 'projects'


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.dev.reap [--apply] [--session-start]``; exit 0 (a report is never a failure)."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.reap', description=(__doc__ or '').splitlines()[0])
    parser.add_argument('--apply', action='store_true', help='stop every listed root and its tree')
    parser.add_argument('--session-start', action='store_true', help='the SessionStart hook: stop orphans only')
    args = parser.parse_args(argv)
    census = processes()
    if not census:
        emit('reap: the process table could not be read; nothing was judged', err=True)
        return 0
    findings = find(census, me=os.getpid(), transcripts=_transcripts(), now=time.time())
    for hit in findings:
        emit(hit.line())
    chosen = findings if args.apply else [hit for hit in findings if hit.orphan] if args.session_start else []
    for line in reap(chosen):
        emit(line)
    kept = len(findings) - len(chosen)
    if kept:
        emit(f'reap: {kept} listed and left running -- stop them with: python -m dev_lab.dev.reap --apply')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
