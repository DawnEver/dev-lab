"""PROMOTE OR DISCARD: the suggested class of one scratch entry, and the reasons a discard may name.

PROPOSED (2026-12-08, user ruling: no holding area, no recoverable move -- MERGE-OR-DELETE / everything-in-its-place):
a scratch entry has exactly two exits. PROMOTED -- its content moved to its one owner: code into ``src/`` with tests
(``promote-src``), a finding into ``.claude/memory/<yyyy>/<mm>/<dd>/<slug>.md`` (``promote-memory``), a record into
``output/logs/<yy>/<mm>/<dd>/<kind>/`` (``promote-log``) -- or DISCARDED, one entry at a time, naming its reason
(``python -m dev_lab.dev.scratch discard <entry> --as <reason>``). No third state: nothing is parked or kept.

:func:`suggest` reads an entry's content and kind and proposes its class; the agent judges. Every discard reason
but ``promoted`` is checked against the content (:func:`misfits`), so ``--as pycache`` on an entry holding a source
file is refused: ``pycache`` (interpreter and tool caches), ``regenerable-forge-dump`` (forge text fetched again),
``run-output`` (a finished run's captured streams), ``empty`` (no file at all, or only zero-byte files),
``landed`` (spent copies of committed work, PROVEN by the tool: see :func:`landed_misfits`), ``spent-helper``
(an agent-written script or note whose step is finished and whose content has no owner -- refused on owned-shaped
work: a test file, a package ``__init__.py``, a git repo's ``.git`` (it leaves as ``repro-repo``) or a project
manifest says the content has an owner, so it is promoted), ``repro-repo``
(PROPOSED 2026-12-11: a throwaway git repo an agent built to reproduce a test -- admitted only for a top-level entry
that is its own repo with no remote, no remote-tracking ref, no alternates and no stash, so nothing it holds exists or
was meant to exist anywhere else; that its tracked content is a fixture is the caller's honesty, as for
``spent-helper``), ``regenerable`` (a finished analysis's output re-derivable from tracked commits by a named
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
from dev_lab.dev.taskhead import default_head

__all__ = ['CLASSES', 'DISCARD_DOOR', 'REASONS', 'door', 'misfits', 'suggest']

DISCARD_DOOR: Final = 'python -m dev_lab.dev.scratch discard'
#: Every reason a discard may name, with what it means.
REASONS: Final = {
    'pycache': 'interpreter or tool caches (__pycache__, *.pyc, .pytest_cache, .ruff_cache), regenerated on demand',
    'regenerable-forge-dump': 'forge text (a PR, issue, verdict or check dump) fetched again from the forge',
    'run-output': "a finished run's captured streams (*.out, *.err)",
    'empty': 'no file at all, or only zero-byte files',
    'landed': (
        'copies of committed work: every file byte-identical to a blob in the history of HEAD or of its task '
        'integration branch, beside which only agent-written helpers (.py, .sed, .txt) may sit'
    ),
    'spent-helper': 'an agent-written script or note whose step is finished and whose content has no owner',
    'regenerable': 'a finished analysis output re-derivable from tracked commits by a named command',
    'repro-repo': 'a throwaway git repo built to reproduce a test: its own repo, no remote, no stash, a fixture',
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
#: The agent-written helpers ``landed`` admits beside proven copies in the same entry: a script, a sed program, a note.
_HELPER_SUFFIXES: Final = frozenset({'.py', '.sed', '.txt'})
_TASK_BRANCH: Final = re.compile(r'^pr/([^/]+)/')


def _files(entry: Path) -> list[Path]:
    if entry.is_symlink() or entry.is_junction():
        return []
    if not entry.is_dir():
        return [entry]
    return [path for path in entry.rglob('*') if path.is_file() and not path.is_symlink()]


def _cache(path: Path, entry: Path) -> bool:
    return path.suffix == '.pyc' or bool(_CACHE_DIRS.intersection(path.relative_to(entry.parent).parts))


def _fits(reason: str, path: Path, entry: Path) -> bool:
    judges = {
        'pycache': lambda: _cache(path, entry),
        'run-output': lambda: path.suffix.casefold() in _RUN_SUFFIXES,
        'regenerable-forge-dump': lambda: bool(_FORGE.match(path.name)),
        'spent-helper': lambda: not _OWNED.match(path.name) and '.git' not in path.relative_to(entry).parts,
        'regenerable': lambda: not _OWNED.match(path.name) and path.suffix.casefold() not in CODE_SUFFIXES,
        'empty': lambda: path.stat().st_size == 0,
        'promoted': lambda: True,
    }
    return reason in judges and judges[reason]()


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


def landed_refs(repo: Path) -> tuple[str, ...]:
    """The refs whose history proves a copy landed: ``HEAD``, and its task's integration branch, local and origin."""
    found = _TASK_BRANCH.match(_git(repo, 'branch', '--show-current'))
    head = default_head(found[1]) if found else ''
    named = (f'refs/heads/{head}', f'refs/remotes/origin/{head}') if head else ()
    return ('HEAD', *(ref for ref in named if _git(repo, 'rev-parse', '--verify', '--quiet', ref)))


def _blob_ids(repo: Path, files: list[Path]) -> list[str]:
    """Each file's git blob id as git would store it (its filters applied: a CRLF checkout of an LF blob matches)."""
    done = launch.run(
        ['git', '-C', str(repo), 'hash-object', '--stdin-paths'],
        input='\n'.join(str(path) for path in files),
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )
    ids = done.stdout.split()
    return ids if done.returncode == 0 and len(ids) == len(files) else [''] * len(files)


def landed_misfits(entry: Path) -> list[str]:
    """Why each file of *entry* is not a spent copy of landed work, named file by file; ``[]`` when all are.

    THE PROOF, run by the tool, never the agent's word: a file is a LANDED COPY when it hashes (as git would
    store it) to a blob reachable from :func:`landed_refs` (``git rev-list --objects``) -- the content exists in
    committed history, so deleting the copy loses nothing. A file that is not one is admitted only as an
    agent-written HELPER: a ``.py``, ``.sed`` or ``.txt`` that is not owned-shaped (a test, a package, a manifest),
    outside any ``.git``, inside a directory entry that holds at least one proven copy (the helper that made or
    compared those copies). A lone file is admitted only as a proven copy.
    """
    files = sorted(_files(entry))
    if not files:
        return [f'{entry.name} (no file: it leaves --as empty)']
    repo = entry.parent
    refs = landed_refs(repo)
    listed = launch.run(
        ['git', '-C', str(repo), 'rev-list', '--objects', '--no-object-names', *refs],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )
    reachable = frozenset(listed.stdout.split()) if listed.returncode == 0 else frozenset()
    ids = _blob_ids(repo, files)
    copies = {path for path, blob in zip(files, ids, strict=True) if blob and blob in reachable}
    where = ', '.join(ref.removeprefix('refs/heads/').removeprefix('refs/remotes/') for ref in refs)

    def helper(path: Path) -> bool:
        inside = path.relative_to(entry).parts if entry.is_dir() else ()
        return (
            bool(copies)
            and entry.is_dir()
            and path.suffix.casefold() in _HELPER_SUFFIXES
            and not _OWNED.match(path.name)
            and '.git' not in inside
        )

    return [
        f'{path.relative_to(entry.parent).as_posix()} (byte-identical to no blob in the history of {where}'
        + ('' if copies or not entry.is_dir() else '; no file of the entry is a proven copy')
        + ')'
        for path in files
        if path not in copies and not helper(path)
    ]


def misfits(entry: Path, reason: str) -> list[str]:
    """The files of *entry* that contradict *reason* (``[]`` when it fits)."""
    if reason == 'landed':
        return landed_misfits(entry)
    if reason == 'repro-repo':
        return [f'{entry.name}/ ({why})'] if (why := repro_repo_misfit(entry)) else []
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
