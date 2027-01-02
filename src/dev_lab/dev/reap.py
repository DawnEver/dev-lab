"""THE REAPER: find the family's leaked processes, report each, and stop them with ``--apply``.

``python -m dev_lab.dev.reap [--apply]`` reads ONE process census (:mod:`lab_commons.census`) and
names every process one of the declared signatures (:mod:`dev_lab.dev._reap_rows`) matches:

* an ORPHAN -- a family hook, runner, ledger writer or monitor script whose parent is dead or recycled (the parent
  is gone from the census, or is younger than its child), older than its row's budget;
  A tree that holds a box claim anywhere is never an orphan: a deliberate job's claim is judged by the ledger;
  nor is one holding a LONG-LIVED process its launcher marked (:func:`long_lived`: the machine hearer its own lock
  names by pid and creation stamp), detached on purpose to outlive every session; the same command line no mark
  names (a stray second hearer) is an orphan like any other;
* an ORPHANED BOX HOLDER -- any process holding a box claim (not a kept or external one, which outlive their launcher
  by design) whose parent is dead or recycled: a run forked under ``timeout`` outlived its shell and holds the room
  (dev-lab #1222). It matches no family signature; USER RULING D503: ``--apply`` stops it like any orphan. A live
  claim under a live parent is never a finding;
* an IDLE SESSION -- an agent session root resumed by a handoff (``claude --resume <id>``) whose transcript
  (``~/.claude/projects/**/<id>.jsonl``) has not been written for the row's budget. A session whose transcript is
  live, or cannot be found, is never idle.

Each is stopped with its WHOLE tree (:func:`lab_commons.proc.kill_process_tree`, children before the root): a
session's bridge, its MCP servers and the monitor scripts it started go with it. NEVER TOUCHED: a process with a live
parent that matches no idle session, a command line no row names, and this process's own tree -- its ancestors (the
session running the reaper) and everything under them.
A finding whose tree runs a writing git command (push, merge, rebase, cherry-pick, commit) or sits in a checkout
holding ``index.lock`` or a merge, rebase or cherry-pick in progress is REPORTED, never stopped: a kill would leave
the checkout half-done.

The launch door (:mod:`lab_commons.launch`) makes a new leak rare; the reaper makes an old one, and what a POSIX
``SIGKILL`` leaves, visible. USER RULING D496: it runs WITH ``--apply`` automatically -- at session start and at
session stop (the machine's own hook row, :mod:`dev_lab.dev.machinehooks`: ONE kit judges the machine, for a lane's
older one stopped other sessions' live runs by rules long mended, 2027-01-02) and on every tick of
the machine hearer (:func:`sweep`, :mod:`dev_lab.dev.forgefeed`) -- and reports every stop it makes; it is also the
remedy every ``stoprun`` refusal names. It stops ONLY what is past its bound or truly orphaned (D496): a harness
background task whose parent shell exits by design is LIVE while its age is inside its own bound, read from the
census -- the ``timeout N`` its command line or an ancestor's starts with (``timeout 3000 bash land.sh``: spared
until 3000 s, whatever row's budget matches) -- or
from a box claim held anywhere in its tree, as long as the holder's own parent lives (an orphaned holder is
stopped, D503). With ``--apply`` it also
clears the checkout's git index locks a killed hook left behind (:mod:`dev_lab.dev.indexlock`).
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from lab_commons.box.demand import Refused
from lab_commons.box.ledger import holdings
from lab_commons.census import Process, processes
from lab_commons.log import emit
from lab_commons.proc import kill_process_tree
from lab_commons.quantity import parse

from dev_lab.dev import forgefeedstatus, indexlock, sessionworktrees
from dev_lab.dev._reap_rows import BOX_HOLDER, HOOK_ROWS, IDLE_SESSION, ORPHANS, Signature
from dev_lab.dev.harness import context
from dev_lab.dev.msystree import msys_parents, rejoined
from dev_lab.dev.sessionowner import owner
from dev_lab.dev.sessionwake import DEFAULT_TIMEOUT_S as AWAIT_DEFAULT_S
from dev_lab.dev.venvpath import running_interpreter

__all__ = [
    'BOUND_GRACE_S', 'BOX_HOLDER', 'DOOR', 'Finding', 'declared_bound', 'family_orphan', 'find', 'git_busy',
    'lines', 'long_lived', 'main', 'nothing_line',
    'reap', 'sweep',
    'transcript_age',
]  # fmt: skip


#: The door, as every refusal that sends a reader here spells it.
#: Named by the printing interpreter, absolute: a bare ``python`` runs whatever PATH chose (BARE-PYTHON).
DOOR: Final = f'{running_interpreter()} -m dev_lab.dev.reap (report; --apply stops what it lists)'
_CMD_SHOWN: Final = 160
#: The ``timeout [options] N[smhd]`` a command line starts with -- or a segment of its ``bash -c`` script starts with
#: (BACKGROUND-SHELL-IS-BOUNDED's ``timeout 30m bash -c '...'``, nested) -- the bound its launcher declared. It is
#: ``timeout`` or ``timeout.exe``, bare or by path, quoted when the path holds a space (Git for Windows':
#: ``"<Git for Windows>\usr\bin\timeout.exe" 50m ...``); ``-k``/``-s``/``--kill-after``/``--signal`` may take
#: their value as the next word.
_BOUND: Final = re.compile(
    r"""(?:^|(?:^|\s)-c\s+['"]?|[;&|(]\s*)(?:"(?:[^"]*[\\/])?timeout"""
    r'(?:\.exe)?"|(?:\S*[\\/])?timeout(?:\.exe)?)\s+'
    r'(?:(?:-[ks]|--kill-after|--signal)\s+\S+\s+|-\S+\s+)*'
    r'(\d+(?:\.\d*)?|\.\d+)([smhd]?)\s',
    re.IGNORECASE,
)
#: ``forgefeed await`` bounds its own wait by ``--timeout <duration>`` (quoted or not), else by its default;
#: ``--follow`` never exits, so it declares no bound (:mod:`dev_lab.dev.sessionwake`).
_AWAIT: Final = re.compile(r'-m\s+dev_lab\.dev\.forgefeed\s+await\b(.*)')
_AWAIT_TIMEOUT: Final = re.compile(r"""--timeout[ =](?:"([^"]+)"|'([^']+)'|(\d+(?:\.\d*)?\s*[a-z]+))""")
#: How long past its own declared bound a self-bounded process may run before it counts as orphaned: the launcher's
#: kill and the process's own exit take a moment.
BOUND_GRACE_S: Final = 60.0
_UNIT_S: Final = {'': 1.0, 's': 1.0, 'm': 60.0, 'h': 3600.0, 'd': 86400.0}


@dataclass(frozen=True, slots=True)
class Finding:
    """One leaked root: its process, the row that matched, and why it is reaped."""

    process: Process
    row: Signature
    why: str
    #: Why the tree is reported but never stopped (a git operation mid-way in it); empty when it may be stopped.
    kept: str = ''

    def matched(self) -> str:
        """What the row matched and why: the cause and the command line, as every line about it names them."""
        return f'{self.why}: {self._shown()}'

    def _shown(self) -> str:
        return repr(self.process.command_line[:_CMD_SHOWN])

    def line(self) -> str:
        """The report line: pid, row, why, and the command line."""
        held = f'; NOT STOPPED: {self.kept}' if self.kept else ''
        return f'reap: {self.process.pid} {self.row.name} -- {self.why}{held}: {self._shown()}'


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
    # an update renames a running client's file to ``claude.exe.old.<stamp>`` (measured 2026-12-22): its command line
    # still names what it was started as
    named = (one.executable, re.sub(r'^"([^"]*)".*|^(\S*).*', r'\1\2', one.command_line, flags=re.DOTALL))
    return any(re.split(r'[\\/]', name)[-1].lower() in {'claude', 'claude.exe'} for name in named)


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


def declared_bound(command_line: str) -> float | None:
    """The seconds *command_line* bounds itself by; ``None`` when it declares no bound.

    Read from the command line, never restated: a ``timeout N`` launcher (leading, or a segment of a ``bash -c``
    script), else a ``forgefeed await``'s own ``--timeout`` (its default when absent; ``--follow`` none).
    """
    if found := _BOUND.search(command_line):
        return float(found.group(1)) * _UNIT_S[found.group(2)]
    if (wait := _AWAIT.search(command_line)) is None or '--follow' in wait.group(1).split():
        return None
    if (given := _AWAIT_TIMEOUT.search(wait.group(1))) is None:
        return float(AWAIT_DEFAULT_S)
    try:
        return parse('--timeout', next(g for g in given.groups() if g), 'duration', positive=True)
    except ValueError:
        return None


def _span(seconds: float) -> str:
    hour = _UNIT_S['h']
    return f'{seconds / hour:g}h' if seconds >= hour and seconds % hour == 0 else f'{seconds / 60:.0f}m'


#: A git command a kill would leave half-done: an index, a ref update or a remote mid-way. Any case: Windows' PATH
#: search spells it ``git.EXE``, and a merge under that name was not seen (2026-12-31).
_GIT_WRITE: Final = re.compile(
    r'(?:^|[\\/\s"])git(?:\.exe)?"?\s+(?:-\S+\s+(?:\S+\s+)?)*(push|merge|rebase|cherry-pick|commit|am|revert|pull|switch|checkout|reset)\b'
    r'|(?:^|[\\/\s"])git-(?:remote-\S+|receive-pack|send-pack)\b',
    re.IGNORECASE,
)
#: What a checkout's git dir holds while an operation is in progress there.
_GIT_MID: Final = ('index.lock', 'MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply')


def _git_dir(cwd: str) -> Path | None:
    """The git dir of the checkout holding *cwd* (a worktree's ``.git`` file followed); ``None`` outside one."""
    if not cwd:
        return None
    start = Path(cwd)
    for at in (start, *start.parents):
        dot = at / '.git'
        try:
            if dot.is_file():
                return (at / dot.read_text(encoding='utf-8').strip().removeprefix('gitdir:').strip()).resolve()
            if dot.is_dir():
                return dot
        except OSError:
            return None
    return None


def git_busy(one: Process) -> str | None:
    """Why stopping *one* would break a git operation: a writing git command, or its checkout mid-operation."""
    if found := _GIT_WRITE.search(one.command_line):
        return f'pid {one.pid} runs git {found.group(1) or "transport"}'
    gitdir = _git_dir(one.cwd)
    mid = [name for name in _GIT_MID if gitdir is not None and (gitdir / name).exists()]
    return f'pid {one.pid} sits in {gitdir} holding {", ".join(mid)}' if mid else None


def _inside_bound(table: Mapping[int, Process], one: Process) -> float | None:
    """The ``timeout N`` bound *one* or an ancestor declares while that launcher is still inside it; else ``None``.

    The bound takes precedence over every row's budget (D496): ``timeout 50m bash scratch/x.sh`` is live for 50 min
    whichever row (scratch-monitor's 60 s included) its root or its children match.
    """
    seen: set[int] = set()
    at: Process | None = one
    while at is not None and at.pid not in seen:
        seen.add(at.pid)
        bound = declared_bound(at.command_line)
        if bound is not None and at.age_s is not None and at.age_s <= bound + BOUND_GRACE_S:
            return bound
        parent = table.get(at.ppid)
        at = parent if parent is not None and (parent.age_s or 0.0) >= (at.age_s or 0.0) else None
    return None


def _session_lives(table: Mapping[int, Process], one: Process, owner: Callable[[int], int | None]) -> int | None:
    """The live agent session the environment of *one*, or of a process under it, names as its owner; else ``None``.

    A harness backgrounds a run under a per-call shell that exits by design, so a live session's background run
    always has a dead parent (2026-12-05: four integrator landings, ``timeout 1500 python -m dev_lab.dev.forge pr
    breakglass``, were reaped as family-module orphans). While the session it names lives -- this reaper's or any
    other -- the tree is no one's leak, whatever its parent chain or budget says.

    The whole tree is asked (:mod:`dev_lab.dev.sessionowner`): Git Bash shows an outside reader none of the variables
    it was given, and the native program it runs shows them all (MEASURED 2027-01-01: 5 against 131; four proof runs
    of a live session were stopped that day under their ``bash <tree>/scratch/go.sh``).
    """
    for pid in (one.pid, *sorted(_subtree(table, one.pid) - {one.pid})):
        named = owner(pid)
        session = table.get(named) if named is not None else None
        if session is None or not _is_session(session):
            continue
        if session.age_s is None or one.age_s is None or session.age_s >= one.age_s:  # else the pid was recycled
            return session.pid
    return None


def _orphan(table: Mapping[int, Process], one: Process, rows: Sequence[Signature]) -> Finding | None:
    """A matched process past its budget whose parent is gone.

    A root that declares its own bound (``timeout 50m bash scratch/.../train.sh``) is a run the harness detached on
    purpose: its parent is dead seconds after it starts, so it is an orphan only past that bound.
    """
    row = next((row for row in rows if row.pattern.search(one.command_line)), None)
    if row is None or one.age_s is None:
        return None
    bound = declared_bound(one.command_line)
    budget = max(row.budget_s, bound + BOUND_GRACE_S if bound is not None else 0.0)
    if one.age_s <= budget or _inside_bound(table, one) is not None:
        return None
    gone = _parent_gone(table, one)
    if gone is None:
        return None
    if bound is not None and bound + BOUND_GRACE_S >= row.budget_s:
        why = f'self-bounded to {_span(bound)}, {_span(one.age_s)} elapsed (grace {BOUND_GRACE_S:g} s)'
        return Finding(one, row, f'{gone}, {why}')
    return Finding(one, row, f'{gone}, {one.age_s / 3600:.1f} h old (budget {budget:g} s)')


def _box_holder(table: Mapping[int, Process], one: Process, held: Collection[int]) -> Finding | None:
    if one.pid not in held or (gone := _parent_gone(table, one)) is None:
        return None
    return Finding(one, BOX_HOLDER, f'holds a box claim and {gone}')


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
    held: Collection[int] = (),
    claimed: Collection[int] = (),
    kept: Collection[int] = (),
    owner: Callable[[int], int | None] = lambda _pid: None,
) -> list[Finding]:
    """Every leaked ROOT in *census*: no finding sits inside another's tree, and none inside *me*'s own tree.

    *held* are the pids holding a box claim that may not outlive their launcher; *claimed* every pid holding any claim
    (:func:`_claims`): no orphan row matches a tree that contains one; nor one that contains a *kept* pid
    (:func:`long_lived`). *owner* names the session pid a process's
    environment inherited (:func:`dev_lab.dev.sessionowner.owner`): a tree whose owning session lives is never an
    orphan or a stray box holder -- a hook row excepted, whose orphan answers no one.
    """
    table = {one.pid: one for one in census}
    chain = _ancestors(table, me)
    sessions = [pid for pid in chain if _is_session(table[pid])]
    mine = set(chain)
    spared: set[int] = _subtree(table, sessions[-1]) if sessions else set()  # the outermost session running this reaper
    found: list[Finding] = []
    for one in table.values():
        if one.pid in spared or one.pid in mine:
            continue
        held_on = set(claimed) | set(kept)
        orphan = None if held_on and _subtree(table, one.pid) & held_on else _orphan(table, one, rows)
        hit = orphan or _box_holder(table, one, held) or _idle(one, idle, transcripts, now)
        if hit is not None and hit.row not in HOOK_ROWS and hit.row is not idle and _session_lives(table, one, owner):
            continue
        if hit is not None:
            found.append(hit)
    inner: set[int] = set()
    for hit in found:
        inner |= _subtree(table, hit.process.pid) - {hit.process.pid}
    return [_keep_git(table, hit) for hit in found if hit.process.pid not in inner]


def _keep_git(table: Mapping[int, Process], hit: Finding) -> Finding:
    """*hit*, marked reported-not-stopped when a git operation is mid-way anywhere in its tree."""
    busy = next(filter(None, (git_busy(table[pid]) for pid in sorted(_subtree(table, hit.process.pid)))), None)
    return replace(hit, kept=busy) if busy else hit


def reap(findings: Iterable[Finding], *, kill: Callable[[int], frozenset[int]] = kill_process_tree) -> list[str]:
    """Stop each finding's whole tree; one line per root naming how many processes it took and what it matched.

    A finding with a git operation mid-way in its tree is reported, never stopped: a kill would leave the checkout
    half-merged or its index locked.
    """
    return [f'reap: left {hit.process.pid} {hit.row.name} running -- {hit.kept}' if hit.kept
            else f'reap: stopped {hit.process.pid} {hit.row.name} and its tree ({len(kill(hit.process.pid))} gone)'
            f' -- {hit.matched()}'
            for hit in findings]  # fmt: skip


def _claims() -> tuple[set[int], set[int]]:
    """Every pid holding a box claim, and those whose claim dies with its launcher (not kept, not external)."""
    try:
        rows = holdings()
    except (OSError, sqlite3.Error, Refused) as unread:
        emit(f'reap: the box ledger could not be read, so no box holder was judged: {unread}', err=True)
        return set(), set()
    return {one.pid for one in rows}, {one.pid for one in rows if not one.kept and one.probe is None}


def long_lived() -> set[int]:
    """The pids launched detached ON PURPOSE that still run: the machine hearer its own lock names.

    The mark is the launcher's record (pid and creation stamp, :func:`dev_lab.dev.forgefeedstatus.alive`), never a
    command line: a recycled pid marks nothing, and a ``forgefeed run`` the lock does not name is a stray.
    """
    held = forgefeedstatus.read_json(forgefeedstatus.lock_path())
    return {int(str(held['pid']))} if forgefeedstatus.alive(held) else set()


def _transcripts() -> Path:
    return Path(context().claude_config_dir or Path.home() / '.claude') / 'projects'


def _found() -> tuple[list[Finding], int] | None:
    """The findings and how many processes were scanned; ``None`` when the table could not be read."""
    seen = tuple(processes())
    if not seen:
        emit('reap: the process table could not be read; nothing was judged', err=True)
        return None
    parents = msys_parents(seen)
    census = rejoined(seen, parents or {})
    claimed, held = _claims()
    if parents is None:  # a dead Windows parent proves nothing of a process Git Bash started
        emit("reap: Git Bash's process table did not answer, so only hooks were judged as orphans", err=True)
        held = set()
    found = find(
        census,
        me=os.getpid(),
        rows=ORPHANS if parents is not None else HOOK_ROWS,
        transcripts=_transcripts(),
        now=time.time(),
        held=held,
        claimed=claimed,
        kept=long_lived(),
        owner=owner,
    )
    return found, len(census)


def nothing_line(scanned: int) -> str:
    """The report of a scan that found nothing: what was scanned, so silence is never the answer."""
    return (
        f'reap: nothing to reap -- scanned {scanned} processes against {len(ORPHANS)} orphan signatures, box claims '
        f'and the idle-session bound'
    )


def sweep(*, kill: Callable[[int], frozenset[int]] = kill_process_tree) -> list[str]:
    """``--apply`` without the report of what is left: the machine hearer runs this on every tick (D496)."""
    found = _found()
    return reap(found[0] if found else (), kill=kill)


def lines(cwd: Path, *, apply: bool) -> Iterator[str]:
    """Every finding, then with *apply* what was stopped, and the locks and worktrees of *cwd*'s checkout."""
    found = _found()
    if found is None:
        return
    findings, scanned = found
    if not findings:
        yield nothing_line(scanned)
    yield from (hit.line() for hit in findings)
    chosen = findings if apply else []
    yield from reap(chosen)
    if apply:
        yield from (f'reap: {line}' for line in indexlock.clear(cwd))
    if held := sessionworktrees.stop_line(cwd):
        yield f'reap: {held}'
    if kept := len(findings) - len(chosen):
        yield f'reap: {kept} listed and left running -- {DOOR}'


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.dev.reap [--apply]``; exit 0 (a report is never a failure)."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.reap', description=(__doc__ or '').splitlines()[0])
    parser.add_argument('--apply', action='store_true', help='stop every listed root past its bound, and its tree')
    args = parser.parse_args(argv)
    for line in lines(Path.cwd(), apply=args.apply):
        emit(line)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
