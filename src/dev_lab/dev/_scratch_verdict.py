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
``spent-helper``), ``dependency-clone`` (PROPOSED 2026-12-12: a git clone of a third-party upstream an aborted
build-tool fetch left behind -- admitted only for a top-level entry that is its own repo whose ``origin`` is not a
remote of the enclosing checkout and shares no commit with it, with no local commit absent from its remote-tracking
refs, no untracked or modified file and no stash: a pristine clone of someone else's repository holding no work of
ours),
``regenerable`` (a finished analysis's output re-derivable from tracked commits by a named
command, such as a checker's report at named SHAs -- refused on code and owned-shaped files, which are work, not
output -- a file whose bytes ARE a blob of a known repo (this checkout, or a ``[repos]`` checkout of the machine file)
fits whatever its shape, so a before-snapshot of tracked files leaves as ``regenerable``, #2001). ``promoted`` removes
what is left once the content lives at its owner. Each misfit names what its reason requires and why each file fails
it (:func:`misfits`); a linked worktree is no scratch entry at all: its door is ``worktrees --remove``
(:func:`worktree_misfit`).

Why per entry: the door was ``scratch clear --yes``, a bulk delete with no named target, and Claude Code's auto-mode
classifier refused it as destructive even when the user asked. A delete naming its one target and its reason is
explicit and judged, not blind.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from lab_commons import home, launch

from dev_lab.dev.codeplace import CODE_SUFFIXES
from dev_lab.dev.gitenv import LOCAL_ONLY, unlocated
from dev_lab.dev.taskhead import task_refs

__all__ = [
    'CLASSES',
    'DISCARD_DOOR',
    'REASONS',
    'copy_door',
    'door',
    'file_misfits',
    'held_files',
    'misfits',
    'suggest',
    'worktree_misfit',
]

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
    'regenerable': (
        'a finished analysis output re-derivable from tracked commits by a named command, or a copy whose every file '
        'is a git object of a known repo'
    ),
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
#: The agent-written helpers ``landed`` admits beside proven copies in the same entry: a script, a sed program, a note.
_HELPER_SUFFIXES: Final = frozenset({'.py', '.sed', '.txt'})


def _files(entry: Path) -> list[Path]:
    if entry.is_symlink() or entry.is_junction():
        return []
    if not entry.is_dir():
        return [entry]
    return [path for path in entry.rglob('*') if path.is_file() and not path.is_symlink()]


def _cache(path: Path, entry: Path) -> bool:
    return path.suffix == '.pyc' or bool(_CACHE_DIRS.intersection(path.relative_to(entry.parent).parts))


#: Why a file fails each content-judged reason (``spent-helper`` and ``regenerable`` say more, :func:`_why`).
_FAILS: Final = {
    'pycache': 'not an interpreter or tool cache',
    'run-output': 'not a captured stream (*.out, *.err)',
    'regenerable-forge-dump': 'its name is no forge dump (pr-, issue-, verdict-, checks-<n>.json|txt|md|log)',
    'empty': 'a file holding bytes',
}
_OWNED_WHY: Final = 'a test, package or project manifest: owned-shaped work'
_UNKNOWN: Final = 'its content matches no git object of a known repo'


def _why(reason: str, path: Path, entry: Path, known: frozenset[Path]) -> str | None:
    """Why *path* (under *entry*) fails *reason*, or ``None`` when it fits; *known* files are git objects."""
    if reason == 'pycache':
        fits = _cache(path, entry)
    elif reason == 'run-output':
        fits = path.suffix.casefold() in _RUN_SUFFIXES
    elif reason == 'regenerable-forge-dump':
        fits = bool(_FORGE.match(path.name))
    elif reason == 'empty':
        fits = path.stat().st_size == 0
    elif reason == 'spent-helper':
        if '.git' in path.relative_to(entry).parts:
            return 'inside a git repo: a throwaway repo leaves as repro-repo'
        return _OWNED_WHY if _OWNED.match(path.name) else None
    elif reason == 'regenerable':
        if path in known:
            return None
        if _OWNED.match(path.name):
            return f'{_OWNED_WHY}, and {_UNKNOWN}'
        return f'code, and {_UNKNOWN}' if path.suffix.casefold() in CODE_SUFFIXES else None
    else:
        fits = reason == 'promoted'
    return None if fits else _FAILS.get(reason, 'not admitted')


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


def _known_repos(entry: Path) -> list[Path]:
    """The repos whose objects a regenerable copy may match: the checkout holding *entry*, and the machine's [repos]."""
    own = _git(entry.parent, 'rev-parse', '--show-toplevel')
    try:
        declared: list[str] = [str(path) for path in home.repos().values()]
    except OSError, ValueError:  # an unreadable machine file declares no sibling
        declared = []
    named: list[str] = [*([own] if own else []), *declared]
    return [Path(path) for path in dict.fromkeys(named) if Path(path).is_dir()]


def _blobs(files: list[Path], cwd: Path, *flags: str) -> list[str]:
    # absolute: git resolves a relative path against -C *cwd*, not the caller's cwd that named *files*
    paths = '\n'.join(str(path.resolve()) for path in files) + '\n'
    done = launch.run(
        ['git', '-C', str(cwd), 'hash-object', *flags, '--stdin-paths'],
        input=paths, capture_output=True, text=True, encoding='utf-8', check=False,
    )  # fmt: skip
    found = done.stdout.split()
    return found if done.returncode == 0 and len(found) == len(files) else [''] * len(files)


def _known(entry: Path, files: list[Path]) -> frozenset[Path]:
    """The *files* whose bytes (as git would store them, or raw) are a blob of a known repo."""
    if not files:
        return frozenset()
    shas = list(zip(_blobs(files, entry.parent), _blobs(files, entry.parent, '--no-filters'), strict=True))
    wanted = sorted({sha for pair in shas for sha in pair if sha})
    held: set[str] = set()
    for repo in _known_repos(entry):
        done = launch.run(
            ['git', '-C', str(repo), 'cat-file', '--batch-check=%(objectname) %(objecttype)'],
            input='\n'.join(wanted) + '\n', capture_output=True, text=True, encoding='utf-8', check=False,
            env={**unlocated(), **LOCAL_ONLY},
        )  # fmt: skip
        held |= {line.split()[0] for line in done.stdout.splitlines() if line.endswith(' blob')}
    return frozenset(path for path, pair in zip(files, shas, strict=True) if held.intersection(pair))


def _worktree_door(name: str) -> str:
    return (
        f'python -m dev_lab.dev.worktrees --remove {name} (at once for the session that made it; another live '
        "session's waits for it)"
    )


def worktree_misfit(entry: Path) -> str | None:
    """The door of *entry* when it is a LINKED worktree (a ``.git`` file): no discard reason removes one; else None."""
    if not (entry / '.git').is_file():
        return None
    return (
        f'{entry.name}/ is a linked worktree: git holds its record, so no discard reason removes it. '
        f'Door: {_worktree_door(entry.name)}'
    )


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


def landed_refs(repo: Path) -> tuple[str, ...]:
    """The refs whose history proves a copy landed: ``HEAD``, and its task's integration branch, local and origin."""
    held = task_refs(_git(repo, 'branch', '--show-current'))
    return ('HEAD', *(ref for ref in held if _git(repo, 'rev-parse', '--verify', '--quiet', ref)))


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
    reachable = frozenset(listed.stdout.split()) if listed.returncode == 0 else frozenset[str]()
    ids = _blobs(files, repo)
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


def file_misfits(entry: Path, reason: str) -> dict[Path, str]:
    """Each file of *entry* a per-file *reason* does not admit, with why; ``{}`` when all fit."""
    files = _files(entry)
    known = _known(entry, files) if reason == 'regenerable' else frozenset[Path]()
    return {p: why for p in files if (why := _why(reason, p, entry, known)) is not None}


def misfits(entry: Path, reason: str) -> list[str]:
    """Each file of *entry* that contradicts *reason*, as ``<path> (<why>)`` (``[]`` when it fits)."""
    if reason == 'landed':
        return landed_misfits(entry)
    if reason == 'repro-repo':
        return [f'{entry.name}/ ({why})'] if (why := repro_repo_misfit(entry)) else []
    if reason == 'dependency-clone':
        return [f'{entry.name}/ ({why})'] if (why := dependency_clone_misfit(entry)) else []
    return sorted(f'{p.relative_to(entry.parent).as_posix()} ({why})' for p, why in file_misfits(entry, reason).items())


def held_files(entries: list[Path]) -> frozenset[Path]:
    """The files of *entries*, siblings in one scratch, that a known repo holds: each repo is asked once for all."""
    return _known(entries[0], [path for entry in entries for path in _files(entry)]) if entries else frozenset()


def suggest(entry: Path, held: frozenset[Path] | None = None) -> str:
    """*entry*'s suggested class: ``discard:<reason>`` or one of :data:`CLASSES`.

    *held* is :func:`held_files` of the entries a caller judges together; without it the repos are asked for this one.
    """
    files = _files(entry)
    for reason in ('pycache', 'run-output', 'regenerable-forge-dump', 'empty'):
        if not misfits(entry, reason) and (files or reason == 'empty'):
            return f'discard:{reason}'
    if files and (_known(entry, files) if held is None else held).issuperset(
        files
    ):  # git holds every file: a spent source snapshot
        return 'discard:regenerable'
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


def copy_door(rel: str, entry: Path, *, deep: bool) -> str:
    """NO-BACKUP-COPIES' door for a copy in scratch entry *rel*: a worktree's removal, a repro repo's, or its class."""
    if (entry / '.git').is_file():
        return f'a linked worktree: {_worktree_door(entry.name)}'
    if not deep and not repro_repo_misfit(entry):
        return f'{DISCARD_DOOR} {rel} --as repro-repo (a throwaway repo built to reproduce a test)'
    if not deep and not dependency_clone_misfit(entry):
        return f'{DISCARD_DOOR} {rel} --as dependency-clone (PROPOSED: a pristine clone of a third-party upstream)'
    return door(rel, entry)
