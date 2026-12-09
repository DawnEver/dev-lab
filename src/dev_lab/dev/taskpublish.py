"""The task ledger PUBLISHES its own write (v1 FAM-15): a ledger commit nobody pushes is a clone drifting silently.

* :func:`publish` -- after each ledger commit, once its lock is released, fetch ``origin`` and MERGE (never
  rebase) the branch's origin tip into the clone, then push it, both through the netverb retry loop
  (:func:`dev_lab.dev.netverb.run_network_verb`).
  v1 #1 57502: a shared clone behind origin had its push ref-rejected and its writes stranded (ahead 33, behind
  90); a merge that conflicts is aborted, leaving the clone clean, and refused naming the merge door. v1 #2117: a
  push ref-rejected because another seat moved origin between the merge and the push re-fetches, re-merges and
  re-pushes, at most :data:`RACE_ATTEMPTS` rounds with a jittered :data:`RACE_BACKOFF_S` pause, never forced. The
  journals merge by UNION, so two seats appending ``O13`` at once leave it minted twice: the merge renumbers every id
  OUR side minted that origin's side also mints to the next free one, rewriting our lines' citations of it, in the
  merge commit itself, whose message says so in one line (:func:`_unique_ids`). Ours is renumbered because it is
  unpublished, so nothing outside this clone can cite it yet; origin's ids are already seen. A backlog item
  ``B<n>`` origin minted concurrently is renumbered on the local side BEFORE the merge, and two appends to one
  ``BACKLOG.md`` are merged structurally (:mod:`dev_lab.dev._task_numbers`). A failed
  publish is REPORTED by name with its door and never raised: the local write already stands;
* :func:`request` -- THE WRITE PATH NEVER WAITS ON THE NETWORK (v1, 2026-12-07: writers holding ``task.lock``
  through 6 fetch-merge-push rounds refused every other seat after 30 s; one ``withdraw`` took 600 s). A verb commits
  locally under the lock, releases it, then marks the clone PENDING and starts ONE background publisher per clone
  (``python -m dev_lab.dev.taskpublish --drain``). The publisher holds ``.git/task.publish.lock``; a second start
  while it runs finds the lock held and JOINS it -- exits at once, its commit taken by the running one, which drains
  the pending mark until none is left, so every commit of a burst leaves in one push. A failure is kept in
  ``.git/task.publish.failed`` and said by :func:`ahead_warning` on every later verb;
* :func:`main` -- ``python -m dev_lab.dev.taskpublish``, the publish door by hand and THE READER'S DOOR to origin's
  state: it joins (waits for) a running publisher, then publishes in the foreground and says the outcome; the one a
  diverged ledger clone is sent to (:func:`dev_lab.dev._netverb_diverged.diverged_door`);
* :func:`ahead_warning` -- every task verb reports local commits ahead of the branch it publishes, and how
  many that branch has the clone lacks, with the same door (which fetches and merges before the normal push);
* :func:`refresh` -- THE READ SIDE (v1, 2026-12-04: a clone 18 rulings behind origin answered D505 "not found"):
  every reader that answers from the ledger (``task rulings``, ``decide``'s numbering, ``ratify``, the
  ``User-Ruling`` trailer guard, the SessionStart rulings digest) first fetches ``origin`` through the same netverb
  loop, bounded by :data:`READ_ATTEMPTS` and :data:`READ_TIMEOUT_S`, and fast-forwards (under the ledger lock) a clean
  clone. One it cannot make fresh -- the fetch failed, a tracked change, or local commits it cannot fast-forward
  over -- is said as ``the tasks ledger is N commits behind origin`` (or ``unverified: <why>``) with the same door,
  which the reader turns into a refusal wherever it would otherwise answer "not found".

A clone with no ``origin`` remote has nowhere to publish or refresh from: all stay silent.
"""

from __future__ import annotations

import contextlib
import os
import random
import re
import subprocess
import sys
import time
from collections.abc import Generator
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev import _task_numbers
from dev_lab.dev._netverb_argv import spelled
from dev_lab.dev._task_io import GIT, NON_INTERACTIVE, TaskRefused, git, locked, refuse_if_dry
from dev_lab.dev.gitenv import unlocated
from dev_lab.dev.taskjournal import LINE, QUESTION, scan
from dev_lab.dev.taskledger import ledger

__all__ = [
    'PUBLISH_DEADLINE_S',
    'PUBLISH_TIMEOUT_S',
    'READ_ATTEMPTS',
    'READ_TIMEOUT_S',
    'REMOTE',
    'ahead_warning',
    'door',
    'drain',
    'main',
    'publish',
    'refresh',
    'request',
]

#: The remote the ledger clone publishes to.
REMOTE: Final = 'origin'
#: How many fetch-merge-push rounds a publish races a moving origin before it refuses (v1 #2117).
RACE_ATTEMPTS: Final = 6
#: The jittered pause between two rounds, in seconds: seats racing one ref must not retry in lockstep.
RACE_BACKOFF_S: Final = (0.5, 4.0)
#: A reader's fetch: at most this many tries, each bounded, so a reader never hangs on a dead remote.
READ_ATTEMPTS: Final = 2
READ_TIMEOUT_S: Final = 30.0
#: A publish's fetch: each attempt bounded, and the whole publish (its push included) under one deadline, so the door
#: can never hang silently on a dead remote, a stalled transfer or a held connection; the overrun is refused by name.
#: The push has no per-attempt bound, as the netverb door's has none: a push killed at 60 s may still be landing on
#: the forge, and its retry queued behind it (v1 2026-12-06/07: killed 3 of 3 while the door's push went at once).
PUBLISH_TIMEOUT_S: Final = 60.0
PUBLISH_DEADLINE_S: Final = 240.0
_sleep = time.sleep


#: How long the door by hand waits to join a running background publisher before it refuses naming it.
JOIN_WAIT_S: Final = PUBLISH_DEADLINE_S + 30.0


def _gitdir(root: Path) -> Path:
    return root / '.git'


def _pending(root: Path) -> Path:
    return _gitdir(root) / 'task.publish.pending'


def _publisher_lock(root: Path) -> Path:
    return _gitdir(root) / 'task.publish.lock'


def _failed(root: Path) -> Path:
    return _gitdir(root) / 'task.publish.failed'


def _spawn(root: Path) -> None:
    """Start the background publisher of *root*, detached: it outlives the verb that committed."""
    import lab_commons.launch as _door  # noqa: PLC0415 -- only a write pays for the launcher

    log = (_gitdir(root) / 'task.publish.log').open('ab')
    with log:
        _door.popen(
            [sys.executable, '-m', 'dev_lab.dev.taskpublish', '--drain', str(root)],
            outlive=True,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            cwd=str(root),
            env=unlocated(),
        )


def request(root: Path) -> None:
    """Mark *root* pending and start its background publisher: the write path returns without a network call.

    The mark is written BEFORE the start: a publisher already running re-reads it after it releases its lock
    (:func:`drain`), so a commit made while it pushes is never left behind by the start that joined it.
    """
    if not _has_origin(root):
        return
    _pending(root).write_text(f'{os.getpid()} {time.time():.3f}\n', encoding='utf-8')
    _spawn(root)


def drain(root: Path) -> str | None:
    """Publish *root* while it is pending, as THE one publisher; ``None`` when done or joined, else the last failure.

    A publisher already holding the lock is joined: this returns at once and that one takes the pending mark.
    """
    from dev_lab.dev.servelock import held  # noqa: PLC0415

    said: str | None = None
    while _pending(root).exists():
        with held(_publisher_lock(root)) as mine:
            if not mine:
                return None  # joined: the running publisher re-reads the mark after it releases
            while _pending(root).exists():
                _pending(root).unlink(missing_ok=True)  # every commit before this instant leaves in this push
                try:
                    said = publish(root)
                except TaskRefused as refused:  # its short re-lock for the merge waited out
                    said = f'[task] the ledger write committed locally but was not published: {refused}'
                if said:
                    _failed(root).write_text(said, encoding='utf-8')
                    emit(said, err=True)
                    return said  # never spun: the next write, or the door, retries
                _failed(root).unlink(missing_ok=True)
    return said


@contextlib.contextmanager
def _joined(root: Path) -> Generator[None]:
    """Hold *root*'s publisher lock, first JOINING a running publisher (waiting at most :data:`JOIN_WAIT_S`)."""
    from dev_lab.dev.servelock import held  # noqa: PLC0415

    deadline = time.monotonic() + JOIN_WAIT_S
    announced = False
    while True:
        with held(_publisher_lock(root)) as mine:
            if mine:
                yield
                return
        if not announced:
            emit(f'[task] joining the running publisher of {root.as_posix()} ({_publisher_lock(root).as_posix()})',
                 err=True)  # fmt: skip
            announced = True
        if time.monotonic() > deadline:
            msg = (
                f'the background publisher of {root.as_posix()} still holds {_publisher_lock(root).as_posix()} after '
                f'{JOIN_WAIT_S:g} s.\nDoor: read {(_gitdir(root) / "task.publish.log").as_posix()}, '
                f'then retry {door(root)}'
            )
            raise TaskRefused(msg)
        _sleep(0.2)


def door(root: Path) -> str:
    """The exact command that retries the publish of the ledger clone at *root*: :func:`main`.

    Never a bare ``git fetch``/``push`` beside it: seats on one box fetching the one clone at once race on its ref
    lock (v1 #705, ``cannot lock ref ... is at X but expected Y``), which the door's retry loop absorbs, and its
    merge waits its turn on the ledger write lock with every task verb.
    """
    del root  # the machine has one ledger: main() finds it
    return 'python -m dev_lab.dev.taskpublish'


def _has_origin(root: Path) -> bool:
    return git(root, 'remote', 'get-url', REMOTE)[0] == 0


def _origin_tip(root: Path) -> str | None:
    """The fetched origin branch the clone publishes to, if it exists."""
    code, branch = git(root, 'symbolic-ref', '--short', '-q', 'HEAD')
    upstream = f'{REMOTE}/{branch}'
    return upstream if code == 0 and git(root, 'rev-parse', '--verify', '-q', upstream)[0] == 0 else None


def _merge_door(root: Path, upstream: str) -> str:
    return f'git -C {root.as_posix()} merge {upstream}'


#: What a ledger fetch never pays for: tags, FETCH_HEAD, a forced-update walk, submodules, auto-maintenance.
NARROW_FLAGS: Final = (
    '--no-tags', '--no-write-fetch-head', '--no-show-forced-updates', '--no-recurse-submodules',
    '--no-auto-maintenance',
)  # fmt: skip


def _fetch_argv(root: Path) -> list[str]:
    """The ledger fetch: ONLY the clone's own branch into its tracking ref, never every head of origin.

    Measured 2026-12-07 on the v1 box: a bare ``git fetch origin`` of a repo with ~700 heads takes 20-30 s; the
    publish and the read side need one ref -- the one :func:`_merged` and :func:`_fast_forward` compare against.
    A detached clone has no branch to compare: it fetches origin's default refspec as before.
    """
    code, branch = git(root, 'symbolic-ref', '--short', '-q', 'HEAD')
    if code != 0 or not branch:
        return [GIT, 'fetch', '-q', *NARROW_FLAGS, REMOTE]
    return [GIT, 'fetch', '-q', *NARROW_FLAGS, REMOTE, f'+refs/heads/{branch}:refs/remotes/{REMOTE}/{branch}']


def publish(root: Path) -> str | None:
    """Merge origin into the ledger clone at *root*, then push it; ``None`` when published (or no origin), else why.

    Refused inside a dry run (:func:`dev_lab.dev._task_io.dry_run`).
    """
    refuse_if_dry(f'the ledger publish of {root.as_posix()}')
    from dev_lab.dev.netverb import Diagnosis, run_network_verb  # noqa: PLC0415 -- the retry loop, only when a write landed

    if not _has_origin(root):
        return None
    unpublished = '[task] the ledger write committed locally but was not published'
    deadline = time.monotonic() + PUBLISH_DEADLINE_S
    for attempt in range(1, RACE_ATTEMPTS + 1):
        emit(f'[task] publishing {root.as_posix()}: fetching {REMOTE} (round {attempt}/{RACE_ATTEMPTS})', err=True)
        fetched = run_network_verb(
            _fetch_argv(root),
            cwd=root,
            env=_network_env(),
            sleep=_sleep,
            timeout=PUBLISH_TIMEOUT_S,
            deadline=deadline,
        )
        if not fetched.ok:
            return f'{unpublished}: the fetch failed: {fetched.remedy}\nDoor: {door(root)}'
        with locked(root):  # only the local merge holds the ledger lock: the fetch and the push run outside it
            refused = _merged(root)
            refspec = _refspec(root)  # read under the lock: the sha the merge just left
        if refused or refspec is None:
            detached = f'{root.as_posix()} is on no branch (detached HEAD), so no refs/heads/ destination exists'
            return refused or f'{unpublished}: {detached}.' + chr(10) + f'Door: {door(root)}'
        emit(f'[task] publishing {root.as_posix()}: pushing to {REMOTE} as {refspec}', err=True)
        report = run_network_verb(
            spelled([GIT, 'push', REMOTE, refspec]),  # the netverb door's own spelling of a push
            cwd=root,
            env=_network_env(),
            sleep=_sleep,
            timeout=None,
            deadline=deadline,
        )
        if report.ok:
            return None
        if report.diagnosis is not Diagnosis.REF_REJECTED:
            return f'{unpublished}: {report.remedy}\nDoor: {door(root)}'
        if attempt < RACE_ATTEMPTS:
            _sleep(random.uniform(*RACE_BACKOFF_S))  # noqa: S311 -- a jitter, not a secret
    code, ahead = git(root, 'rev-list', '--count', 'HEAD', '--not', f'--remotes={REMOTE}')
    left = ahead if code == 0 and ahead.isdigit() else 'its'
    return (
        f'{unpublished}: {REMOTE} kept moving -- {RACE_ATTEMPTS} fetch-merge-push rounds were each ref-rejected by '
        f"another seat's push landing first; {left} local commit(s) of {root.as_posix()} stay unpublished "
        f'(never force-pushed).\nDoor: {door(root)}'
    )


def _network_env() -> dict[str, str]:
    """A ledger network step's environment: no repository locator, and every prompt closed as for local git."""
    return {**unlocated(), **NON_INTERACTIVE}


def _refspec(root: Path) -> str | None:
    """``<sha>:refs/heads/<branch>`` for the clone's HEAD, or ``None`` on a detached HEAD.

    A full destination always: git refuses a commit-object source whose destination is not a full refname.
    """
    code, branch = git(root, 'symbolic-ref', '--short', '-q', 'HEAD')
    sha_code, sha = git(root, 'rev-parse', 'HEAD')
    if code != 0 or sha_code != 0 or not branch:
        return None
    return f'{sha}:refs/heads/{branch}'


def _merged(root: Path) -> str | None:
    """Merge the fetched origin tip of the clone's branch into it; ``None`` when it holds that tip, else the refusal.

    Nothing to merge (no branch, no origin tip yet, or the tip already contained) is ``None``. A conflicting merge
    is aborted, so the clone is left as it was, and the refusal names the merge as the door.
    """
    if not (upstream := _origin_tip(root)):
        return None
    if git(root, 'merge-base', '--is-ancestor', upstream, 'HEAD')[0] == 0:
        return None
    code, base = git(root, 'merge-base', 'HEAD', upstream)
    if code == 0:
        for line in _task_numbers.renumber(root, base, upstream):
            emit(f'[task] {line}', err=True)
    code, said = git(root, 'merge', '-q', '--no-edit', upstream)
    if code == 0 or _resolved(root):
        return _unique_ids(root, upstream)
    git(root, 'merge', '--abort')
    reason = said.splitlines()[-1] if said else f'exit {code}'
    return (
        f'[task] the ledger {root.as_posix()} diverged from {upstream} and merging it conflicts ({reason}); '
        f'the local write stands, unpublished.\nDoor: {_merge_door(root, upstream)} '
        f'(resolve, commit), then {door(root)}'
    )


def _resolved(root: Path) -> bool:
    """Settle a merge whose every conflict is a ``BACKLOG.md`` (:func:`~dev_lab.dev._task_numbers.resolve_backlog`)."""
    code, said = git(root, 'diff', '--name-only', '--diff-filter=U')
    conflicted = said.splitlines() if code == 0 else []
    if not conflicted or not all(
        p.endswith('/BACKLOG.md') and _task_numbers.resolve_backlog(root, p) for p in conflicted
    ):
        return False
    return git(root, 'commit', '-q', '--no-edit')[0] == 0


def _minted(line: str) -> str | None:
    """The id journal *line* mints (``D<n>``, ``O<n> open``, ``Q<n> asked``), else ``None``."""
    if (m := LINE.match(line)) is None:
        return None
    if (tag := QUESTION.match(m[2])) is not None:
        return f'Q{tag[1]}' if tag[2] == 'asked' else None
    return f'D{m[3]}' if m[3] else f'O{m[5]}' if m[6] == 'open' else None


def _renumbered(merged: str, theirs: str) -> tuple[str, dict[str, str]]:
    """*merged* with every id our lines mint that *theirs* also mints moved to the next free one; the moves.

    Our lines are those *theirs* lacks: only they are rewritten, each citation of a moved id with it.
    """
    held = set(theirs.splitlines())
    taken = {i for line in held if (i := _minted(line))}
    lines = merged.split('\n')
    ours = [n for n, line in enumerate(lines) if line not in held]
    clashes = sorted(
        {i for n in ours if (i := _minted(lines[n])) is not None and i in taken}, key=lambda i: (i[0], int(i[1:]))
    )
    if not clashes:
        return merged, {}
    journal = scan(merged)
    free = {kind: int(journal.next_free(kind)[1:]) for kind in 'DOQ'}
    moves: dict[str, str] = {}
    for old in clashes:
        moves[old] = f'{old[0]}{free[old[0]]}'
        free[old[0]] += 1
    cite = re.compile(r'\b(' + '|'.join(map(re.escape, moves)) + r')\b')
    for n in ours:
        lines[n] = cite.sub(lambda m: moves[m[1]], lines[n])
    return '\n'.join(lines), moves


def _unique_ids(root: Path, upstream: str) -> str | None:
    """Renumber in the fresh merge commit every id our side's journals mint twice with *upstream*'s; ``None``, else why.

    The renumbering amends the merge (still local: our side is unpublished) and its message names each move.
    """
    code, changed = git(root, 'diff', '--name-only', upstream, 'HEAD', '--', '*JOURNAL.md')
    if code != 0:
        return f'[task] the ledger {root.as_posix()} merged {upstream} but its journals could not be listed ({changed})'
    said: list[str] = []
    for path in filter(None, changed.splitlines()):
        code, theirs = git(root, 'show', f'{upstream}:{path}')
        if code != 0:
            continue  # a journal origin does not hold: no id of it can clash
        file = root / path
        text, moves = _renumbered(file.read_text(encoding='utf-8'), theirs)
        if moves:
            file.write_text(text, encoding='utf-8', newline='')
            git(root, 'add', '--', path)
            said.append(f'{path.split("/")[0]} {", ".join(f"{a}->{b}" for a, b in moves.items())}')
    if not said:
        return None
    _, message = git(root, 'log', '-1', '--format=%B')
    note = f'renumbered our ids the union merge minted twice: {"; ".join(said)}'
    code, out = git(root, 'commit', '-q', '--amend', '-m', f'{message}\n\n{note}')
    if code != 0:
        return f'[task] the ledger {root.as_posix()} could not record its id renumbering ({out}).\nDoor: {door(root)}'
    emit(f'[task] {note}', err=True)
    return None


def refresh(root: Path) -> str | None:
    """Fetch origin, fast-forward the clean ledger clone at *root*; ``None`` when it holds origin's tip, else why not.

    The answer is the warning a reader names: how many commits behind origin the clone stays, or why that is
    unverified, and :func:`door`. Never merges a diverged clone nor touches a dirty one: :func:`door` does.
    """
    from dev_lab.dev.netverb import run_network_verb  # noqa: PLC0415 -- the retry loop, only when a reader runs

    if not _has_origin(root):
        return None
    fetched = run_network_verb(  # outside the ledger lock: a concurrent fetch's ref contention is retried
        _fetch_argv(root),
        cwd=root,
        env=_network_env(),
        attempts=READ_ATTEMPTS,
        timeout=READ_TIMEOUT_S,
        sleep=_sleep,
    )
    if not fetched.ok:
        why = next(iter(fetched.remedy.splitlines()), 'no answer')
        return _stale(root, f'{_behind_known(root)}unverified against {REMOTE}: the fetch failed ({why})')
    with locked(root):  # only the local fast-forward holds it
        return _fast_forward(root)


def _behind_known(root: Path) -> str:
    """``N commits behind origin/<branch> at its last fetch, and `` when the clone knows it; else ``''``."""
    code, branch = git(root, 'symbolic-ref', '--short', '-q', 'HEAD')
    counted, said = git(root, 'rev-list', '--count', f'HEAD..{REMOTE}/{branch}') if code == 0 else (1, '')
    if counted != 0 or not said.isdigit():
        return ''
    return f'{said} commit{"s" if said != "1" else ""} behind {REMOTE}/{branch} at its last fetch, and '


def _fast_forward(root: Path) -> str | None:
    """Fast-forward the fetched, clean clone at *root* to its origin tip; ``None`` when it holds it, else why not."""
    code, branch = git(root, 'symbolic-ref', '--short', '-q', 'HEAD')
    upstream = f'{REMOTE}/{branch}'
    if code != 0 or git(root, 'rev-parse', '--verify', '-q', upstream)[0] != 0:
        return None  # detached, or origin holds no such branch yet: nothing to be behind
    code, said = git(root, 'rev-list', '--count', f'HEAD..{upstream}')
    if code != 0 or not said.isdigit():
        return _stale(root, f'unverified against {upstream}: git rev-list failed ({said or code})')
    behind = int(said)
    if behind == 0:
        return None
    count = f'{behind} commit{"s" if behind != 1 else ""} behind {upstream}'
    if git(root, 'status', '--porcelain', '--untracked-files=no')[1]:
        return _stale(root, f'{count}; it holds a tracked change, so it was not moved')
    code, said = git(root, 'merge', '--ff-only', '-q', upstream)
    if code != 0:
        reason = said.splitlines()[-1] if said else f'exit {code}'
        return _stale(root, f'{count}; it holds local commits and cannot fast-forward ({reason})')
    return None


def _stale(root: Path, why: str) -> str:
    return f'[task] the tasks ledger {root.as_posix()} is {why}.\nDoor: {door(root)}'


def ahead_warning(root: Path) -> str | None:
    """The warning naming how far the ledger clone at *root* is ahead of its origin; ``None`` when in sync."""
    if not _has_origin(root):
        return None
    upstream = _origin_tip(root)
    behind = 0
    if upstream:
        code, counts = git(root, 'rev-list', '--left-right', '--count', f'HEAD...{upstream}')
        if code != 0:
            return None
        said, incoming = counts.split()
        behind = int(incoming)
    else:
        code, said = git(root, 'rev-list', '--count', 'HEAD', '--not', f'--remotes={REMOTE}')
    if code != 0 or not said.isdigit() or int(said) == 0:
        return None
    count = int(said)
    try:
        last = _failed(root).read_text(encoding='utf-8').strip().splitlines()[0]
    except OSError, IndexError:
        last = ''
    why = f' -- the last background publish failed: {last}' if last else ''
    relation = f'ahead and {behind} behind {upstream}' if behind else f'ahead of {upstream or REMOTE}'
    return (
        f'[task] the ledger {root.as_posix()} is {count} commit{"s" if count != 1 else ""} {relation}: '
        f'its writes are unpublished{why}.\nDoor: {door(root)}'
    )


def main(argv: list[str] | None = None) -> int:
    """``python -m dev_lab.dev.taskpublish``: join a running publisher, then publish this machine's ledger (0), else 2.

    ``--drain <root>`` is the background publisher :func:`request` starts (:func:`drain`).
    """
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ['--drain']:
        return 2 if drain(Path(args[1]) if len(args) > 1 else ledger()) else 0
    root = ledger()
    try:
        with _joined(root):  # a running background publish finishes first: never two pushes of one clone at once
            _pending(root).unlink(missing_ok=True)
            said = publish(root)  # it takes the ledger lock only for its local merge
        if not said:
            _failed(root).unlink(missing_ok=True)
    except TaskRefused as refused:
        said = str(refused)
    if said:
        emit(said, err=True)
        return 2
    emit(f'[task] the ledger {root.as_posix()} is published', err=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
