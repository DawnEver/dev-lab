"""THE ONE READER of the task ledger, and of which task a checkout works on: its branch's (user ruling 2026-11-23).

* the ledger, :func:`ledger` -- ONE per machine, for every repo, at ONE family default derived on every host: the
  machine home's ``repos`` part, ``<machine home>/repos/tasks`` (:data:`LEDGER_DIR`; inside the declared write roots,
  never a checkout's sibling, never temp). It is a clone of the family layer's ``[tasks] remote`` (the one place the
  remote is stated, rendered into the machine file). A task lives at ``<ledger>/<slug>/`` and a closed one under
  ``<ledger>/archive/<YYYY-MM-DD>/<slug>/`` (:mod:`dev_lab.dev.task` close moves it); its identity on the forge is
  the issue labeled ``task:<slug>``. No checkout holds a ledger;
* a task, :func:`task_in` -- ``<slug>/TASK.md`` there, frontmatter ``status: open`` and the ``authority`` the user's
  task-open minted. Its id is ``<slug>@<authority>``, so a task closed and reopened under the same slug is a new id;
* a task's PUBLIC ALIAS, :func:`alias_of` -- an optional neutral name (frontmatter ``public_alias: <name>``) its heads
  carry on a repo whose remote is public, ``pr/<alias>/<feature>``, so a public branch never spells a private slug;
  :func:`slug_named` resolves a head's name, slug or alias, to the task's slug;
* the task a checkout works on, :func:`task_of` -- DERIVED FROM ITS BRANCH and nothing else: the current HEAD of
  the checkout at a cwd, ``pr/<slug>/<feature>`` (:func:`head_for`) or the local lane ``lane/<slug>/<feature>``,
  names task ``<slug>``, which must be open in the ledger. There is NO binding store: the retired per-session
  records under ``<machine home>/state/sessions/`` are never read (the one-time
  ``python -m dev_lab.dev.task migrate <checkout>`` deletes them).

THE RETIRED STORE, a checkout's own ``.claude`` ``tasks`` directory (:data:`RETIRED_STORE`), is never read as a
ledger: while one with content is left in the checkout at a cwd (or its main checkout), :func:`task_of` refuses by
name with the one-time migration (:func:`refuse_retired_store`). The path is built from its parts at runtime, the
one registration ``tests/test_arch_no_checkout_task_ledger.py`` admits.

A task keeps ONE branch, ``pr/<slug>/integration`` (D558): a land never ends it, the branch continues from the landed
tip. A task never publishes a bare ``pr/<slug>``: git keeps a ref and the refs below it apart (``refs/heads/pr/<slug>``
is a file, ``refs/heads/pr/<slug>/integration`` needs it to be a directory).
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Final

from lab_commons import config as machineconfig
from lab_commons import launch
from lab_commons.home import part

__all__ = [
    'ALIAS_KEY',
    'DOOR',
    'INTEGRATION_FEATURE',
    'LANE_PREFIX',
    'LEDGER_DIR',
    'LEDGER_TABLE',
    'PREFIX',
    'RETIRED_STORE',
    'LedgerUnresolvedError',
    'alias_of',
    'branch_of',
    'head_advice',
    'head_for',
    'ledger',
    'migrate_door',
    'refuse_retired_store',
    'retired_stores',
    'roles_of',
    'slug_named',
    'slug_of',
    'slug_on',
    'task_in',
    'task_of',
    'under',
]

#: The family table stating the ledger's remote once: ``[tasks] remote = "<url>"``.
LEDGER_TABLE: Final = 'tasks'
#: The ledger's directory below the machine home's ``repos`` part.
LEDGER_DIR: Final = 'tasks'
_SLUG: Final = r'[a-z0-9]+(?:-[a-z0-9]+)*'
#: The namespace a task's PR heads live under: ``pr/<slug>/<feature>``.
PREFIX: Final = 'pr/'
#: The namespace of a task's LOCAL fan-out lanes, ``lane/<slug>/<feature>``: never pushed (D103), still its task's.
LANE_PREFIX: Final = 'lane/'
#: The feature name of a task's ONE integration branch, ``pr/<slug>/integration`` (D558): seats commit there directly.
INTEGRATION_FEATURE: Final = 'integration'
#: The one door to working on a task, named by every refusal that finds none.
DOOR: Final = (
    'work on the task`s one integration branch pr/<slug>/integration of a task open in the task ledger (D558: '
    '`git switch pr/<slug>/integration`, created from origin/integrate/main when absent, or a worktree on it); '
    'a new task is opened by the user: `/task open <slug>` in their prompt, then '
    '`python -m dev_lab.dev.task open <slug> "<goal>"`'
)
#: The retired per-checkout task store's parts below a checkout -- refused by name, never read.
RETIRED_STORE: Final = ('.claude', 'tasks')


class LedgerUnresolvedError(LookupError):
    """The machine's task ledger is not a git clone at its derived path."""


def ledger() -> Path:
    """THE ONE RESOLVER: this machine's task ledger, ``<machine home>/repos/tasks`` -- a clone of ``[tasks] remote``.

    Raises:
        LedgerUnresolvedError: the path is not a git clone; the refusal names the clone that makes it one.

    """
    found = part('repos') / LEDGER_DIR
    if (found / '.git').exists():
        return found
    table = machineconfig.machine().get(LEDGER_TABLE)
    remote = table.get('remote') if isinstance(table, dict) else None
    source = remote if isinstance(remote, str) and remote else f'<the family [{LEDGER_TABLE}] remote>'
    msg = f'the task ledger {found.as_posix()} is not a git clone.\nDoor: git clone {source} {found.as_posix()}'
    raise LedgerUnresolvedError(msg)


def _checkout(cwd: Path) -> Path | None:
    """The tree holding *cwd* (nearest ancestor with ``.git``): a linked worktree is its own checkout."""
    start = Path(cwd).resolve()
    return next((p for p in (start, *start.parents) if (p / '.git').exists()), None)


def retired_stores(cwd: Path) -> list[Path]:
    """The retired per-checkout store with content at the tree committing from *cwd*.

    Never its main checkout's: that is another session's state (#1051).
    """
    root = _checkout(cwd)
    stores = [] if root is None else [root.joinpath(*RETIRED_STORE)]
    return [s for s in stores if s.is_dir() and any(p.is_file() for p in s.rglob('*'))]


def migrate_door(checkout: Path) -> str:
    """The one-time migration of *checkout*'s retired store into the ledger."""
    return (
        f'python -m dev_lab.dev.task migrate {checkout.as_posix()} (--dry-run lists it first; it copies every task '
        f'into the ledger and commits there), then the checkout owner runs '
        f'`git -C {checkout.as_posix()} rm -r {"/".join(RETIRED_STORE)}`'
    )


def refuse_retired_store(cwd: Path) -> None:
    """Raise :class:`LedgerUnresolvedError` naming the migration while a retired store is left at *cwd*."""
    if stores := retired_stores(cwd):
        old = stores[0]
        msg = (
            f'{old.as_posix()} is the retired per-checkout task store; the one ledger is {LEDGER_DIR} under the '
            f'machine home.\nDoor: {migrate_door(old.parent.parent)}'
        )
        raise LedgerUnresolvedError(msg)


#: The frontmatter key naming a task's public alias.
ALIAS_KEY: Final = 'public_alias'


def _fields(tasks: Path, slug: str) -> dict[str, str] | None:
    """Task *slug*'s frontmatter in the ledger directory *tasks*, values stripped; ``None`` when it has no TASK.md."""
    try:
        head = (tasks / slug / 'TASK.md').read_text(encoding='utf-8').split('---')[1]
    except OSError, IndexError:
        return None
    pairs = (line.split(':', 1) for line in head.splitlines() if ':' in line)
    return {key.strip(): value.strip().strip('"\'') for key, value in pairs}


def roles_of(tasks: Path, task: str) -> frozenset[str]:
    """The roles the OPEN task *task* (``<slug>@<authority>``) holds by its TASK.md ``roles:`` field (D207).

    The field is written only by ``task roles`` under the user's ``roles`` grant (:mod:`dev_lab.dev.taskbatch`); a
    task closed and reopened under its slug is a new id, so a field naming another authority grants nothing.
    """
    slug, _, authority = task.partition('@')
    try:
        if task_in(tasks, slug) != f'{slug}@{authority}':
            return frozenset()
    except ValueError:
        return frozenset()
    raw = (_fields(tasks, slug) or {}).get('roles', '')
    return frozenset(one.strip().strip('"\'') for one in raw.strip('[]').split(',') if one.strip())


def task_in(tasks: Path, slug: str) -> str:
    """The id ``<slug>@<authority>`` of the OPEN task *slug* in the ledger directory *tasks*; ValueError otherwise."""
    if not re.fullmatch(_SLUG, slug):
        msg = f'{slug!r} is not a task slug'
        raise ValueError(msg)
    fields = _fields(tasks, slug)
    if fields is None:
        msg = f'no task {slug} in the ledger {tasks.as_posix()}'
        raise ValueError(msg)
    authority, status = fields.get('authority', '').strip(), fields.get('status', '').strip()
    if status != 'open' or not authority:
        msg = f'task {slug} is not open with a user authority (status {status or "none"})'
        raise ValueError(msg)
    return f'{slug}@{authority}'


def alias_of(tasks: Path, slug: str) -> str | None:
    """The public alias task *slug* declares (``public_alias:``) in the ledger directory *tasks*, else ``None``."""
    alias = (_fields(tasks, slug) or {}).get(ALIAS_KEY, '')
    return alias if re.fullmatch(_SLUG, alias) else None


def slug_named(tasks: Path, name: str) -> str:
    """The slug of the task a head names by *name*, its slug or the public alias of an OPEN task.

    A task folder of that name wins, then the open task whose alias it is, else *name* itself (:func:`task_in` then
    refuses it).
    """
    if _fields(tasks, name) is not None or not tasks.is_dir():
        return name
    for folder in sorted(tasks.iterdir()):
        fields = _fields(tasks, folder.name) if folder.is_dir() else None
        if fields and fields.get('status') == 'open' and fields.get(ALIAS_KEY) == name:
            return folder.name
    return name


def slug_of(task: str) -> str:
    """The slug of task id ``<slug>@<authority>``."""
    return task.split('@', 1)[0]


def slug_on(branch: str | None) -> str | None:
    """The task slug a branch ``pr/<slug>/<feature>`` or ``lane/<slug>/<feature>`` names, else ``None``.

    The task's one integration branch is ``pr/<slug>/integration`` (D558, :data:`INTEGRATION_FEATURE`); another
    feature head, and a local lane (:data:`LANE_PREFIX`, D103), still names its task so it is folded into that branch.
    """
    prefix = next((p for p in (PREFIX, LANE_PREFIX) if branch and branch.startswith(p)), None)
    if not branch or prefix is None:
        return None
    slug, _, feature = branch[len(prefix) :].partition('/')
    return slug if feature and re.fullmatch(_SLUG, slug) else None


def branch_of(cwd: Path) -> str | None:
    """The branch checked out at *cwd* (its worktree's HEAD), or ``None`` when detached or not in git."""
    try:
        done = launch.run(
            [shutil.which('git') or 'git', 'symbolic-ref', '--quiet', '--short', 'HEAD'],
            cwd=cwd, capture_output=True, text=True, encoding='utf-8', check=False,
        )  # fmt: skip
    except OSError:
        return None
    return done.stdout.strip() or None if done.returncode == 0 else None


def task_of(cwd: Path) -> str | None:
    """The id of the task the checkout at *cwd* works on -- its branch's -- or ``None`` on no task branch.

    Raises:
        ValueError: the branch names a task that is not open in the ledger.
        LedgerUnresolvedError: the branch names a task and no ledger resolves (:func:`ledger`), or a retired
            per-checkout store is left (:func:`refuse_retired_store`).

    """
    return task_on(cwd, branch_of(cwd))


def task_on(cwd: Path, branch: str | None) -> str | None:
    """The id of the open task *branch* names, read from the checkout at *cwd*, or ``None`` when it names none.

    Raises:
        ValueError: *branch* names a task that is not open in the ledger.
        LedgerUnresolvedError: as :func:`task_of`.

    """
    slug = slug_on(branch)
    if slug is None:
        return None
    refuse_retired_store(cwd)
    tasks = ledger()
    return task_in(tasks, slug_named(tasks, slug))


def head_for(slug: str, feature: str) -> str:
    """The PR head a checkout working on task *slug* publishes *feature* on."""
    return f'{PREFIX}{slug}/{feature}'


def under(branch: str, slug: str) -> bool:
    """Whether *branch* is one of task *slug*'s heads, ``pr/<slug>/<feature>`` (never the bare ``pr/<slug>``)."""
    prefix = f'{PREFIX}{slug}/'
    return branch.startswith(prefix) and len(branch) > len(prefix)


def head_advice(head: str, slug: str) -> str | None:
    """What a PR head should be called for a checkout working on *slug*, or ``None`` when it already is."""
    if under(head, slug):
        return None
    return (
        f'this checkout works on task {slug}: its PR heads are {head_for(slug, "<feature>")} -- '
        f'`git branch -m {head} {head_for(slug, head.rsplit("/", 1)[-1])}`'
    )
