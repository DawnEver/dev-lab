"""PROMOTE OR DISCARD: the suggested class of one scratch entry, and the reasons a discard may name.

PROPOSED (2026-12-08, user ruling: no holding area, no recoverable move -- MERGE-OR-DELETE / everything-in-its-place):
a scratch entry has exactly two exits. PROMOTED -- its content moved to its one owner: code into ``src/`` with tests
(``promote-src``), a finding into ``.claude/memory/<yyyy>/<mm>/<dd>/<slug>.md`` (``promote-memory``), a record into
``output/logs/<yy>/<mm>/<dd>/<kind>/`` (``promote-log``) -- or DISCARDED, one entry at a time, naming its reason
(``python -m dev_lab.dev.scratch discard <entry> --as <reason>``). No third state: nothing is parked or kept.

:func:`suggest` reads an entry's content and kind and proposes its class; the agent judges. Every discard reason
but ``promoted`` is checked against the content (:func:`misfits`), so ``--as pycache`` on an entry holding a source
file is refused: ``pycache`` (interpreter and tool caches), ``regenerable-forge-dump`` (forge text fetched again),
``run-output`` (a finished run's captured streams), ``empty`` (no file at all), ``spent-helper`` (an agent-written
script or note whose step is finished and whose content has no owner -- refused on owned-shaped work: a test file, a
package ``__init__.py``, a git repo's ``.git`` (it leaves as ``repro-repo``) or a project manifest says the
content has an owner, so it is promoted), ``repro-repo``
(PROPOSED 2026-12-11: a throwaway git repo an agent built to reproduce a test -- admitted only for a top-level entry
that is its own repo with no remote, no remote-tracking ref, no alternates and no stash, so nothing it holds exists or
was meant to exist anywhere else; that its tracked content is a fixture is the caller's honesty, as for
``spent-helper``), ``dependency-clone`` (PROPOSED 2026-12-12: a git clone of a third-party upstream an aborted
build-tool fetch left behind -- admitted only for a top-level entry that is its own repo whose ``origin`` is not a
remote of the enclosing checkout and shares no commit with it, with no local commit absent from its remote-tracking
refs, no untracked or modified file and no stash: a pristine clone of someone else's repository holding no work of
ours),
``regenerable`` (a finished analysis's output re-derivable from tracked commits by a named
command, such as a checker's report at named SHAs -- refused on code and owned-shaped files, which are work, not
output). ``promoted`` removes what is left once the content lives at its owner.

Why per entry: the door was ``scratch clear --yes``, a bulk delete with no named target, and Claude Code's auto-mode
classifier refused it as destructive even when the user asked. A delete naming its one target and its reason is
explicit and judged, not blind.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from lab_commons import launch

from dev_lab.dev.codeplace import CODE_SUFFIXES

__all__ = ['CLASSES', 'DISCARD_DOOR', 'REASONS', 'door', 'misfits', 'suggest']

DISCARD_DOOR: Final = 'python -m dev_lab.dev.scratch discard'
#: Every reason a discard may name, with what it means.
REASONS: Final = {
    'pycache': 'interpreter or tool caches (__pycache__, *.pyc, .pytest_cache, .ruff_cache), regenerated on demand',
    'regenerable-forge-dump': 'forge text (a PR, issue, verdict or check dump) fetched again from the forge',
    'run-output': "a finished run's captured streams (*.out, *.err)",
    'empty': 'no file at all',
    'spent-helper': 'an agent-written script or note whose step is finished and whose content has no owner',
    'regenerable': 'a finished analysis output re-derivable from tracked commits by a named command',
    'repro-repo': 'a throwaway git repo built to reproduce a test: its own repo, no remote, no stash, a fixture',
    'dependency-clone': 'PROPOSED: a pristine clone of a third-party upstream: origin not this repo, nothing unpushed',
    'promoted': 'its content now lives at its owner (src/ with tests, memory, output/logs)',
}
#: Each promote class and the owner it names.
CLASSES: Final = {
    'promote-src': 'src/ with tests',
    'promote-memory': '.claude/memory/<yyyy>/<mm>/<dd>/<slug>.md',
    'promote-log': 'output/logs/<yy>/<mm>/<dd>/<kind>/',
}
_CACHE_DIRS: Final = frozenset({'__pycache__', '.pytest_cache', '.ruff_cache', '.mypy_cache'})
_RUN_SUFFIXES: Final = frozenset({'.out', '.err'})
_FORGE: Final = re.compile(r'(?i)^(?:pr|issue|forge|verdict|checks?|runs?)[-_]?\d*.*\.(?:json|txt|md|log)$')
_RECORD_SUFFIXES: Final = frozenset({'.log', '.jsonl', '.csv'})
#: What says an entry is owned work rather than a spent helper: a test, a package, a project manifest.
_OWNED: Final = re.compile(r'^(?:test_.*\.py|.*_test\.py|conftest\.py|__init__\.py|pyproject\.toml|Cargo\.toml)$')


def _files(entry: Path) -> list[Path]:
    if entry.is_symlink() or entry.is_junction():
        return []
    if not entry.is_dir():
        return [entry]
    return [path for path in entry.rglob('*') if path.is_file() and not path.is_symlink()]


def _cache(path: Path, entry: Path) -> bool:
    return path.suffix == '.pyc' or bool(_CACHE_DIRS.intersection(path.relative_to(entry.parent).parts))


def _fits(reason: str, path: Path, entry: Path) -> bool:
    if reason == 'pycache':
        return _cache(path, entry)
    if reason == 'run-output':
        return path.suffix.casefold() in _RUN_SUFFIXES
    if reason == 'regenerable-forge-dump':
        return bool(_FORGE.match(path.name))
    if reason == 'spent-helper':
        return not _OWNED.match(path.name) and '.git' not in path.relative_to(entry).parts
    if reason == 'regenerable':
        return not _OWNED.match(path.name) and path.suffix.casefold() not in CODE_SUFFIXES
    return reason == 'promoted'


def _git(entry: Path, *args: str) -> str:
    done = launch.run(['git', '-C', str(entry), *args], capture_output=True, text=True, encoding='utf-8', check=False)
    return done.stdout.strip()


def repro_repo_misfit(entry: Path) -> str | None:
    """Why *entry* is not a spent repro repo (its own git repo, nothing borrowed or published), or None.

    A ``.git`` directory git does not recognize as a repository (no HEAD: a half-built repro) is admitted: no
    branch, ref or stash names anything in it, so nothing git-readable can be lost. Remote-tracking refs without a
    configured remote (a fixture's simulated ``origin``) cannot send or receive, so only a configured remote refuses.
    """
    dot = entry / '.git'
    if dot.is_dir() and not _git(entry, f'--git-dir={dot}', 'rev-parse', '--absolute-git-dir'):
        return None
    if not dot.is_dir() or Path(_git(entry, 'rev-parse', '--absolute-git-dir') or '.').resolve() != dot.resolve():
        return 'not its own git repo (no .git directory of its own)'
    if remotes := _git(entry, 'remote'):
        return f'it has a remote ({remotes.split()[0]}): it may be a clone or hold pushed work'
    if (dot / 'objects' / 'info' / 'alternates').is_file():
        return 'it borrows objects through alternates'
    if _git(entry, 'stash', 'list'):
        return 'it holds a stash'
    return None


def _own_repo_misfit(entry: Path) -> str | None:
    dot = entry / '.git'
    if not dot.is_dir() or Path(_git(entry, 'rev-parse', '--absolute-git-dir') or '.').resolve() != dot.resolve():
        return 'not its own git repo (no .git directory of its own)'
    return None


def dependency_clone_misfit(entry: Path) -> str | None:
    """Why *entry* is not a pristine clone of a third-party upstream holding no work of ours, or None.

    PROPOSED (2026-12-12). A clone of this repository is refused by its origin URL (a remote of the enclosing checkout,
    or the checkout's own path) or by its HEAD commit being present in the enclosing checkout.
    """
    if why := _own_repo_misfit(entry):
        return why
    origin = _git(entry, 'remote', 'get-url', 'origin')
    if not origin:
        return 'it has no origin remote: not a clone (a throwaway repo leaves as repro-repo)'
    keep = 'commit and push that work, or keep the entry'
    top = _git(entry.parent, 'rev-parse', '--show-toplevel')
    ours = {_git(entry.parent, 'remote', 'get-url', name) for name in _git(entry.parent, 'remote').split()}
    head = _git(entry, 'rev-parse', 'HEAD')
    local = bool(top) and Path(origin).exists() and Path(origin).resolve() == Path(top).resolve()
    shared = bool(top and head) and _git(entry.parent, 'cat-file', '-t', head) == 'commit'
    failed = (
        (origin in ours or local or shared, f'it is a clone of this repository ({origin}): {keep}'),
        ((entry / '.git/objects/info/alternates').is_file(), 'it borrows objects through alternates: keep the entry'),
        (
            bool(_git(entry, 'rev-list', '--branches', '--not', '--remotes')),
            f'it holds local commits not on its remote: {keep}',
        ),
        (
            bool(_git(entry, '--no-optional-locks', 'status', '--porcelain')),
            f'it holds untracked or modified files: {keep}',
        ),
        (bool(_git(entry, 'stash', 'list')), f'it holds a stash: {keep}'),
    )
    return next((why for bad, why in failed if bad), None)


def misfits(entry: Path, reason: str) -> list[str]:
    """The files of *entry* that contradict *reason* (``[]`` when it fits)."""
    if reason == 'repro-repo':
        return [f'{entry.name}/ ({why})'] if (why := repro_repo_misfit(entry)) else []
    if reason == 'dependency-clone':
        return [f'{entry.name}/ ({why})'] if (why := dependency_clone_misfit(entry)) else []
    return sorted(p.relative_to(entry.parent).as_posix() for p in _files(entry) if not _fits(reason, p, entry))


def suggest(entry: Path) -> str:
    """*entry*'s suggested class: ``discard:<reason>`` or one of :data:`CLASSES`."""
    files = _files(entry)
    for reason in ('pycache', 'run-output', 'regenerable-forge-dump', 'empty'):
        if not misfits(entry, reason) and (files or reason == 'empty'):
            return f'discard:{reason}'
    live = [p.suffix.casefold() for p in files if not _cache(p, entry)]
    if any(suffix in CODE_SUFFIXES for suffix in live):
        return 'promote-src'
    if any(suffix in _RECORD_SUFFIXES for suffix in live):
        return 'promote-log'
    return 'promote-memory'


def door(rel: str, entry: Path) -> str:
    """One line naming *rel*, its suggested class and its door."""
    found = suggest(entry)
    if found.startswith('discard:'):
        return f'{rel}: {found}: {DISCARD_DOOR} {rel} --as {found.removeprefix("discard:")}'
    spent = (
        f'; or, a helper whose step is done and whose content has no owner: {DISCARD_DOOR} {rel} --as spent-helper'
        if not misfits(entry, 'spent-helper')
        else ''
    )
    return f'{rel}: {found}: move its content to {CLASSES[found]}, then {DISCARD_DOOR} {rel} --as promoted{spent}'
