"""PROPOSED-BEFORE-COMMIT at the landing: a head adding a new name lands only once a user receipt covers it.

dev-lab #1985 carried two PROPOSED rule IDs and the merge decision landed it the moment it went green: nothing in the
landing path read the PROPOSED mark. The landing gate (:func:`dev_lab.dev.forgelanding.landing_walls`) now asks
:func:`proposed_walls` at the merge decision; break-glass waives it with every gate but a security finding (user
ruling D172: a wave the user opened is already the user's say).

THE NEW NAMES are found mechanically, never by reading prose: a name the head's tree holds and its merge base with
the PR base does not --

* a rule ID: a ``## <ID>`` heading of a tracked ``refusals.md``, or a row ID of a tracked ``_rule_rows*.py``;
* a CLI verb: an ``add_parser('<verb>'`` under ``src/``.

THE DECLARATION (PROPOSED) is a ``Proposed: <NAME>`` commit trailer on a commit of the head since that merge base,
one name per line. A new name no trailer declares is refused as undeclared.

THE RECEIPT is the one the ruling door already writes: a user-ruling row of the head task's journal
(:data:`dev_lab.dev.taskjournal.USER_RULING`, written by ``task decide ... --reason "<their words>"``) naming the
name as a whole word. A declared name no such row names is refused, pending, naming it and that door. An unreadable
journal is no receipt; a host with no task ledger (a CI runner) cannot read receipts at all, and says so as a wall
whose door is to land from a host that holds the ledger -- never an error, never a pass.

THE SCOPE (user ruling D227): a receipt covers only user-visible vocabulary -- verbs, flags, rule IDs, trailers,
config keys, terms. A private implementation name needs none (:func:`private`): a name with a leading-underscore
segment (``_cargo_failures.Tap``), a dotted path whose leading segments are a module of the tree's ``src/``
(``pkg.mod.Tap``), or a bare identifier the tree's ``src/`` defines as a Python name and holds as no verb
(``reach_mem_gb``). The landing IGNORES a ``Proposed:`` trailer naming one -- a pushed commit cannot be reworded
(amend and reset are refused family-wide), so a refusal there would have no door. The over-marking is refused
where its door still exists: the ``proposed-private-trailer`` commit-msg row (``python -m
dev_lab.dev.proposedwall --commit-msg-file F``, judged against ``HEAD``), whose door is to drop that trailer line
and commit again.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import taskledger
from dev_lab.dev._frozen_since import ledger_journal
from dev_lab.dev.forgegates import Wall
from dev_lab.dev.taskjournal import USER_RULING, scan
from dev_lab.dev.taskledger import slug_on

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_lab.dev.forgework import PullRequest

__all__ = ['PROPOSED', 'declared', 'main', 'new_names', 'over_marked', 'private', 'proposed_walls']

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
    """Whether *name* is a private implementation name of *head*'s tree, which no receipt covers (D227).

    A trailer may name several members of one module at once (``pkg._mod.a/b/Tap``): any private member is private.
    """
    if '/' in name:
        head_path, *rest = name.split('/')
        stem = head_path.rpartition('.')[0]
        return any(private(root, head, part) for part in (head_path, *(f'{stem}.{r}' if stem else r for r in rest)))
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
    slug = slug_on(pull.head)
    trailers = {name for name in declared(root, since.strip(), head) if not private(root, head, name)}
    walls: list[Wall] = []
    if not (added := new_names(root, since.strip(), head)):
        return []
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
    try:
        receipted = _receipted(pending, slug, journal)
    except taskledger.LedgerUnresolvedError as exc:
        walls.append(
            Wall(
                PROPOSED,
                f'#{pull.number} head {head[:12]} declares PROPOSED {", ".join(pending)}; the user receipts cannot be '
                f'read on this host: its task ledger is unresolved ({exc}), so the receipt is unjudged, not passed',
                f'land it from a door that holds the task ledger: python -m dev_lab.dev.forge land {pull.number}',
            )
        )
        return walls
    if pending := [name for name in pending if name not in receipted]:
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


def over_marked(root: Path, message: str, head: str = 'HEAD') -> list[str]:
    """The names a ``Proposed:`` trailer of *message* marks that are private in *head*'s tree, sorted (D227)."""
    return sorted(name for name in set(_TRAILER.findall(message)) if private(root, head, name))


def main(argv: Sequence[str] | None = None) -> int:
    """The commit-msg row: 1 when the message marks a private name PROPOSED, naming D227 and the door; else 0."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.proposedwall', description=over_marked.__doc__)
    parser.add_argument('--commit-msg-file', type=Path, required=True, help='the commit-msg hook argument')
    args = parser.parse_args(argv)
    message = args.commit_msg_file.read_text(encoding='utf-8', errors='replace')
    if not (over := over_marked(Path.cwd(), message)):
        return 0
    emit(
        f'[proposed] refused: {PROPOSED}: the message marks {", ".join(over)} PROPOSED, but a private implementation '
        'name (a leading-underscore segment, a module internal, an internal Python name) is no vocabulary: a receipt '
        'covers only verbs, flags, rule IDs, trailers, config keys and terms (D227). Door: drop that `Proposed:` '
        'trailer line and commit again.'
    )
    return 1


if __name__ == '__main__':
    sys.exit(main())


# ORIGINAL: 2026-12-14, PROPOSED-BEFORE-COMMIT enforced at the landing gate (dev-lab #1985 landed unreceipted names)
__provenance__ = ('original',)
