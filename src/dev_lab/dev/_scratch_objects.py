"""WHAT THE REPOS HOLD: every git question :mod:`dev_lab.dev._scratch_verdict` asks, local and bounded.

A question about held objects is LOCAL: an object a partial clone lacks is absent, never fetched
(:data:`~dev_lab.dev.gitenv.LOCAL_ONLY`; 2026-12-29: a discard asked fifteen repos for one unheld blob, each clone with
an unreachable promisor started a fetch, and the door stood ten minutes with no word). It is BOUNDED too: a git that
does not answer within :data:`PROBE_S` raises :class:`GitUnanswered`, naming the repo and the doors.

The repos are asked AT ONCE, a thread each: the wait is git's process start (1 to 3 s each on a workstation that scans
every new process), so asking them in turn took most of a 54 s discard at almost no CPU.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from subprocess import TimeoutExpired
from typing import Final

from lab_commons import home

from dev_lab.dev.bounded import run_bounded
from dev_lab.dev.gitenv import LOCAL_ONLY, unlocated

__all__ = ['HISTORY_S', 'PROBE_S', 'GitUnanswered', 'blobs', 'git', 'known', 'reachable', 'sure']

#: How long one git question may take before the door refuses by name.
PROBE_S: Final = 60.0
#: How long listing a whole history's objects may take: millions of them in the largest family repo.
HISTORY_S: Final = 300.0


class GitUnanswered(ValueError):
    """Git did not answer a question a discard rests on, so nothing may be deleted on it."""


def _run(repo: Path, *args: str, feed: str | None = None, bound: float | None = None) -> tuple[int, str]:
    limit = PROBE_S if bound is None else bound
    try:
        done = run_bounded(
            ['git', '-C', str(repo), *args],
            feed=feed, text=True, encoding='utf-8', timeout=limit, env={**unlocated(), **LOCAL_ONLY},
        )  # fmt: skip
    except TimeoutExpired:
        msg = (
            f'git -C {repo} {args[0]} did not answer within {limit:g} s, so what that repo holds is unknown and '
            f'nothing is deleted on it. Door: look at that repo (a held lock, an unreachable disk), then discard '
            f'again; a finished script or note leaves --as spent-helper, which asks no repo'
        )
        raise GitUnanswered(msg) from None
    return done.returncode, done.stdout


def git(repo: Path, *args: str) -> str:
    """What ``git -C <repo> <args>`` says, stripped; ``''`` when it fails."""
    code, out = _run(repo, *args)
    return out.strip() if code == 0 else ''


def sure(repo: Path, *args: str) -> str:
    """:func:`git` for a question whose empty answer ADMITS a delete: a failure raises, never reads as empty."""
    code, out = _run(repo, *args)
    if code:
        msg = (
            f'git {" ".join(args)} failed in it (exit {code}), so what it holds is unknown: a partial clone may lack '
            f'the objects; run it there and repair the cause'
        )
        raise GitUnanswered(msg)
    return out.strip()


def _known_repos(entry: Path) -> list[Path]:
    """The repos whose objects a copy may match: the checkout holding *entry*, and the machine's ``[repos]``."""
    own = git(entry.parent, 'rev-parse', '--show-toplevel')
    try:
        declared: list[str] = [str(path) for path in home.repos().values()]
    except OSError, ValueError:  # an unreadable machine file declares no sibling
        declared = []
    named: list[str] = [*([own] if own else []), *declared]
    return [path for path in dict.fromkeys(Path(name) for name in named) if path.is_dir()]


def blobs(files: list[Path], cwd: Path, *flags: str) -> list[str]:
    """The blob id of each of *files* as git would store it in *cwd*'s repo; ``''`` for each when git cannot say."""
    # absolute: git resolves a relative path against -C *cwd*, not the caller's cwd that named *files*
    paths = '\n'.join(str(path.resolve()) for path in files) + '\n'
    code, out = _run(cwd, 'hash-object', *flags, '--stdin-paths', feed=paths)
    found = out.split()
    return found if code == 0 and len(found) == len(files) else [''] * len(files)


def known(entry: Path, files: list[Path]) -> frozenset[Path]:
    """The *files* whose bytes (as git would store them, or raw) are a blob a known repo holds locally.

    Raises:
        GitUnanswered: a repo did not answer in time and no other holds every file.

    """
    if not files:
        return frozenset()
    with ThreadPoolExecutor(3) as pool:
        stored = pool.submit(blobs, files, entry.parent)
        raw = pool.submit(blobs, files, entry.parent, '--no-filters')
        repos = pool.submit(_known_repos, entry).result()
    pairs = list(zip(stored.result(), raw.result(), strict=True))
    wanted = '\n'.join(sorted({sha for pair in pairs for sha in pair if sha})) + '\n'

    def ask(repo: Path) -> str | GitUnanswered:
        try:
            return _run(repo, 'cat-file', '--batch-check=%(objectname) %(objecttype)', feed=wanted)[1]
        except GitUnanswered as late:
            return late

    with ThreadPoolExecutor(max(1, len(repos))) as pool:
        answers = list(pool.map(ask, repos))
    said = [answer for answer in answers if isinstance(answer, str)]
    held = {line.split()[0] for answer in said for line in answer.splitlines() if line.endswith(' blob')}
    found = frozenset(path for path, pair in zip(files, pairs, strict=True) if held.intersection(pair))
    late = next((answer for answer in answers if isinstance(answer, GitUnanswered)), None)
    if late is not None and len(found) < len(files):
        raise late
    return found


def reachable(repo: Path, refs: tuple[str, ...]) -> frozenset[str]:
    """Every object id in the history of *refs* that *repo* can list locally (a partial clone lists what it has)."""
    code, out = _run(
        repo, 'rev-list', '--objects', '--no-object-names', '--missing=allow-promisor', *refs, bound=HISTORY_S
    )
    return frozenset(out.split()) if code == 0 else frozenset()
