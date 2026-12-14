"""PROPOSED-BEFORE-COMMIT at the landing: a head adding a new name lands only once a user receipt covers it.

dev-lab #1985 carried two PROPOSED rule IDs and the merge decision landed it the moment it went green: nothing in the
landing path read the PROPOSED mark. The landing gate (:func:`dev_lab.dev.forgelanding.landing_walls`) now asks
:func:`proposed_walls` at both doors -- the merge decision and break-glass, which never waives it (a wave waives the
tests, not the user's say on vocabulary).

THE NEW NAMES are found mechanically, never by reading prose: a name the head's tree holds and its merge base with
the PR base does not --

* a rule ID: a ``## <ID>`` heading of a tracked ``refusals.md``, or a row ID of a tracked ``_rule_rows*.py``;
* a CLI verb: an ``add_parser('<verb>'`` under ``src/``.

THE DECLARATION (PROPOSED) is a ``Proposed: <NAME>`` commit trailer on a commit of the head since that merge base,
one name per line. A new name no trailer declares is refused as undeclared.

THE RECEIPT is the one the ruling door already writes: a user-ruling row of the head task's journal
(:data:`dev_lab.dev.taskjournal.USER_RULING`, written by ``task decide ... --reason "<their words>"``) naming the
name as a whole word. A declared name no such row names is refused, pending, naming it and that door. An unreadable
journal is no receipt.

THE SCOPE (user ruling D227): a receipt covers only user-visible vocabulary -- verbs, flags, rule IDs, trailers,
config keys, terms. A private implementation name needs none, so a ``Proposed:`` trailer naming one is refused as
over-marking (:func:`private`): a name with a leading-underscore segment (``_cargo_failures.Tap``), a dotted path
whose leading segments are a module of the head's ``src/`` (``pkg.mod.Tap``), or a bare identifier the head's
``src/`` defines as a Python name and holds as no verb (``reach_mem_gb``). Its door: drop the trailer.
"""

from __future__ import annotations

import re
import shutil
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev import taskledger
from dev_lab.dev._frozen_since import ledger_journal
from dev_lab.dev.forgegates import Wall
from dev_lab.dev.taskjournal import USER_RULING, scan
from dev_lab.dev.taskledger import slug_on

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_lab.dev.forgework import PullRequest

__all__ = ['PROPOSED', 'declared', 'new_names', 'private', 'proposed_walls']

PROPOSED: Final = 'PROPOSED-BEFORE-COMMIT'
_GIT: Final = shutil.which('git') or 'git'
_TRAILER: Final = re.compile(r'^Proposed:[ \t]*(\S+)[ \t]*$', re.MULTILINE)
_DOTTED: Final = re.compile(r'[A-Za-z_]\w*(\.[A-Za-z_]\w*)+')
_IDENT: Final = re.compile(r'[a-z_][a-z0-9]*(_[a-z0-9]+)+')
_ID: Final = '[A-Z][A-Z0-9]*(-[A-Z0-9]+)+'
#: Where a name is declared: (the POSIX ERE ``git grep`` reads its line with, the pathspec holding it); the name is
#: the line's first group.
_SOURCES: Final = (
    (f'^## ({_ID})[[:space:]]*$', '*refusals.md'),
    (f"^[[:space:]]+'({_ID})',$", '*_rule_rows*.py'),
    ("add_parser\\('([a-z][a-z0-9_-]*)'", 'src/*.py'),
)


def _git(root: Path, *args: str) -> tuple[int, str]:
    done = _door.run(
        [_GIT, '-C', str(root), *args],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
        timeout=60,
    )
    return done.returncode, done.stdout


def _names(root: Path, commit: str) -> set[str]:
    """Every rule ID and CLI verb *commit*'s tree declares (three ``git grep`` reads; none found: empty)."""
    found: set[str] = set()
    for pattern, spec in _SOURCES:
        code, lines = _git(root, 'grep', '-h', '-E', pattern, commit, '--', spec)
        python = re.compile(pattern.replace('[[:space:]]', r'\s'))
        found.update(m[1] for line in (lines.splitlines() if code == 0 else ()) if (m := python.search(line)))
    return found


def new_names(root: Path, since: str, head: str) -> list[str]:
    """The rule IDs and CLI verbs *head* declares and *since* does not, sorted."""
    return sorted(_names(root, head) - _names(root, since))


def declared(root: Path, since: str, head: str) -> set[str]:
    """The names a ``Proposed: <NAME>`` trailer declares on the commits ``since..head``."""
    return set(_TRAILER.findall(_git(root, 'log', '--format=%B', f'{since}..{head}')[1]))


def _is_module(root: Path, head: str, parts: list[str]) -> bool:
    """Whether some leading run of *parts* names a module or package of *head*'s ``src/``."""
    for n in range(len(parts) - 1, 0, -1):
        stem = '/'.join(parts[:n])
        for spec in (f'src/{stem}.py', f'src/{stem}/__init__.py', f'src/*/{stem}.py', f'src/*/{stem}/__init__.py'):
            if _git(root, 'ls-files', '--with-tree', head, '--error-unmatch', '--', spec)[0] == 0:
                return True
    return False


def _defines(root: Path, head: str, name: str) -> bool:
    """Whether *head*'s ``src/`` defines *name* as a Python name (a def, a class, an assignment)."""
    pattern = (
        f'^[[:space:]]*((async[[:space:]]+)?def|class)[[:space:]]+{name}([^A-Za-z0-9_]|$)'
        f'|^[[:space:]]*{name}[[:space:]]*(:|=[^=])'
    )
    return _git(root, 'grep', '-q', '-E', pattern, head, '--', 'src/*.py')[0] == 0


def private(root: Path, head: str, name: str) -> bool:
    """Whether *name* is a private implementation name of *head*'s tree, which no receipt covers (D227)."""
    if any(part.startswith('_') for part in name.split('.')):
        return True
    if _DOTTED.fullmatch(name):
        return _is_module(root, head, name.split('.'))
    return bool(_IDENT.fullmatch(name)) and name not in _names(root, head) and _defines(root, head, name)


def _ledger_journal(slug: str) -> str:
    return ledger_journal(taskledger.ledger(), slug)


def _receipted(names: list[str], slug: str | None, journal: Callable[[str], str]) -> set[str]:
    """The *names* a user-ruling row of task *slug*'s journal names."""
    try:
        rulings = [text for _, _, text in scan(journal(slug)).decisions if USER_RULING.match(text)] if slug else []
    except OSError:
        return set()
    return {
        name for name in names if any(re.search(rf'(?<![\w-]){re.escape(name)}(?![\w-])', text) for text in rulings)
    }


def proposed_walls(
    root: Path, pull: PullRequest, head: str = '', *, journal: Callable[[str], str] = _ledger_journal
) -> list[Wall]:
    """:data:`PROPOSED` for *pull*'s new names undeclared, and for its declared names no user receipt covers."""
    head = head or pull.head_sha
    code, since = _git(root, 'merge-base', f'origin/{pull.base}', head)
    if code != 0:
        return []
    trailers, slug = declared(root, since.strip(), head), slug_on(pull.head)
    walls: list[Wall] = []
    if over := sorted(name for name in trailers if private(root, head, name)):
        walls.append(
            Wall(
                PROPOSED,
                f'#{pull.number} head {head[:12]} marks {", ".join(over)} PROPOSED with a `Proposed:` trailer, but a '
                'private implementation name (a leading-underscore segment, a module internal, an internal Python '
                'name) is no vocabulary: a receipt covers only verbs, flags, rule IDs, trailers, config keys and '
                'terms (D227)',
                'drop the trailer (git commit --amend on the unpushed commit; a pushed one is reworded on the lane '
                'before it reaches the integration branch); a private name needs no receipt and carries no PROPOSED '
                'mark',
            )
        )
    added = new_names(root, since.strip(), head)
    if undeclared := [name for name in added if name not in trailers]:
        walls.append(
            Wall(
                PROPOSED,
                f'#{pull.number} head {head[:12]} adds {", ".join(undeclared)}, which no `Proposed: <NAME>` commit '
                f'trailer declares: a new rule ID or verb waits as PROPOSED for the user`s receipt',
                'commit with one `Proposed: <NAME>` trailer line per name (git commit --allow-empty works), push; it '
                'then waits for the receipt',
            )
        )
    pending = [name for name in added if name in trailers]
    if pending := [name for name in pending if name not in _receipted(pending, slug, journal)]:
        task = f' --task {slug}' if slug else ' --task <task>'
        walls.append(
            Wall(
                PROPOSED,
                f'#{pull.number} head {head[:12]} declares PROPOSED {", ".join(pending)} and no user ruling in the '
                f'journal of task {slug or "(none: the head names no pr/<task>/...)"} names it: '
                'it waits for the receipt',
                f'present it to the user; their ruling naming each is the receipt: python -m dev_lab.dev.task{task} '
                f'decide "<ruling naming {pending[0]}>" --reason "<the user`s words>"; the merge decision re-reads it '
                f'next tick',
            )
        )
    return walls


# ORIGINAL: 2026-12-14, PROPOSED-BEFORE-COMMIT enforced at the landing gate (dev-lab #1985 landed unreceipted names)
__provenance__ = ('original',)
