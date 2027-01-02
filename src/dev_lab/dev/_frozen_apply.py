"""``frozen apply`` writes ONLY the rows its draft names; ``frozen repair`` restores an apply that wrote more.

The draft record (:data:`dev_lab.dev.frozen.DRAFT_NAME`) holds a freeze-file SNAPSHOT taken when its first file was
drafted. The freeze file moves on meanwhile (other rows re-pinned, added or removed by other landings), so writing
that snapshot whole sets unrelated pins to stale objects and drops rows added since. Apply therefore builds the new
freeze file from the CURRENT one, re-pinning only the rows of the drafted files to the object ids the draft digested
(the bytes apply writes, so the consent approves exactly those bytes); every other line stays byte-identical.

Each drafted row records its BASE (the pin it was drafted against). A row whose current pin is neither its base nor
the drafted pin moved under the draft: apply refuses naming it (door: withdraw and re-draft, then re-request), since
a directory's drafted tree was built from that base and a file's change was judged against it.

``frozen repair [--at <commit>]`` (PROPOSED, awaiting the user's review) answers an apply that already wrote the
whole snapshot: every row the apply commit (default: the last commit changing the freeze file) did not name -- a row
names a path the commit changed -- is restored to its line before that commit, and each restored row is reported.
It refuses, naming each, a restored pin the working tree's object no longer matches.
"""

from __future__ import annotations

import base64
import re
import tomllib
from typing import TYPE_CHECKING, Any, Final

from dev_lab.dev._frozen_since import git_or_none

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['apply', 'base_of', 'on_task_branch', 'passed', 'repair', 'set_row']

#: Said when ``apply`` wrote a draft no receipt covers, on a task's branch.
UNRECEIPTED: Final = (
    'written UNRECEIPTED (integrator D205): the promotion to main waits for the user on what replaces or drops '
    'something and tells them the rest (`python -m dev_lab.dev.frozen unreceipted` lists them)\n{rows}\n'
)
#: A branch of a task, ``pr/<task>/<name>``: it reaches main only through integration and the promotion.
_TASK_BRANCH: Final = re.compile(r'pr/[a-z0-9]+(?:-[a-z0-9]+)*/.+')


def _line(row: str) -> re.Pattern[str]:
    return re.compile(rf'^"{re.escape(row)}"\s*=[^\n]*$', re.MULTILINE)


def set_row(text: str, row: str, value: str | None) -> str:
    """*text* (a freeze file) with *row*'s line set to ``"<row>" = <value>`` (a TOML value), or removed (``None``)."""
    pattern = _line(row)
    if value is None:
        return pattern.sub('', text).replace('\n\n\n', '\n\n') if pattern.search(text) else text
    line = f'"{row}" = {value}'
    return pattern.sub(lambda _m: line, text, count=1) if pattern.search(text) else f'{text.rstrip()}\n{line}\n'


def _values(text: str) -> dict[str, str]:
    """Each ``[frozen]`` row of *text* to its raw TOML value as written."""
    keys = tomllib.loads(text).get('frozen', {})
    found: dict[str, str] = {}
    for row in keys:
        hit = _line(row).search(text)
        found[row] = hit.group(0).split('=', 1)[1].strip() if hit else repr(keys[row])
    return found


def base_of(text: str, path: str) -> tuple[str, str | None]:
    """The row of *text* covering *path* (the longest frozen row it lies in, else *path*) and its pin, if any."""
    from dev_lab.dev import frozen  # noqa: PLC0415 -- frozen owns the parse

    rows = frozen.parse(text).frozen
    row = next((r for r in sorted(rows, key=len, reverse=True) if path == r or path.startswith(f'{r}/')), path)
    return row, rows.get(row)


def passed(current: str, draft: dict[str, Any]) -> tuple[str, list[str]]:
    """*current* with only the rows of *draft*'s files re-pinned to the draft's pins: ``(text, problems)``."""
    from dev_lab.dev import frozen  # noqa: PLC0415

    snapshot, bases = frozen.parse(draft['freeze']).frozen, draft.get('bases')
    if bases is None:
        door = f'`{frozen.python_of()} -m dev_lab.dev.frozen withdraw <file>` each, then draft them again'
        return current, [f'the draft records no base pins (drafted before apply wrote only its rows): {door}']
    now = frozen.parse(current).frozen
    text, problems = current, list[str]()
    for row in sorted(bases):
        new, base, held = snapshot.get(row), bases[row], now.get(row)  # no pin: the row goes
        if held not in {base, new}:
            problems.append(
                f'{row} moved under the draft (drafted against {str(base)[:12]}, now {str(held)[:12]}): the request '
                f'is stale -- door: `{frozen.python_of()} -m dev_lab.dev.frozen withdraw <file>` each drafted file '
                'under it, draft it again over the current pin, then `request` again'
            )
        text = set_row(text, row, None if new is None else f'"{new}"')
    before, after = _values(current), _values(text)
    if moved := sorted(r for r in {*before, *after} - {*bases} if before.get(r) != after.get(r)):
        problems.append(f'apply would change rows the draft does not name: {", ".join(moved)}')
    frozen.parse(text)
    return text, problems


def on_task_branch(root: Path) -> bool:
    """Whether *root* has a task's branch ``pr/<task>/<name>`` checked out: what it writes still meets the promotion."""
    found = git_or_none(root, 'symbolic-ref', '--quiet', '--short', 'HEAD')
    return _TASK_BRANCH.fullmatch(found.decode().strip() if found else '') is not None


def apply(root: Path) -> tuple[list[str], list[str]]:
    """Write the drafted files and re-pin only their rows: ``(problems, unreceipted)``, nothing written on a problem.

    On a task's branch no receipt is asked (user ruling 2026-12-24, integrator D205, toolchain D279): what none covers
    is named in *unreceipted*, and ``integrate promote`` refuses it until the user confirmed it. Anywhere else a
    receipt must cover every row first.
    """
    from dev_lab.dev import frozen  # noqa: PLC0415

    draft = frozen.drafted(root)
    if draft is None:
        where = f'{frozen.CONSENT_BASE}/<yy>/<mm>/<dd>/{frozen.CONSENT_KIND}/{frozen.DRAFT_NAME}'
        return [
            f'no draft ({where}): run `{frozen.python_of()} -m dev_lab.dev.frozen draft <file> --from <path>` first'
        ], []
    held = frozen.root_freeze(root)
    text, problems = passed(held or frozen.FIRST_FREEZE, draft)
    names = ', '.join(sorted(draft['files']))
    door = f'`{frozen.python_of()} -m dev_lab.dev.frozen withdraw <file>`'
    if problems:
        return [*problems, f'drafted: {names}'], []
    receipt = root / frozen.RECEIPT_FILE
    placed = receipt.read_bytes() if receipt.is_file() else None
    current = frozen.parse(held) if held is not None else None
    unreceipted = frozen.consent_problems(frozen.repo_name(root), current, frozen.parse(text), placed)
    if unreceipted and not on_task_branch(root):
        elsewhere = (
            f'asked because {root.as_posix()} is on no task`s branch: on pr/<task>/<name> it is written without a '
            'receipt, and the user confirms it at the promotion (git switch it there; a merge under way ends first)'
        )
        part = f'drafted: {names} -- withdraw one with {door} if it is not part of this receipt'
        return [elsewhere, *unreceipted, part], []
    for path, data in sorted(draft['files'].items()):
        target = root / path
        if data is None:
            target.unlink(missing_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(data))
    (root / frozen.FREEZE_FILE).write_bytes(text.encode('utf-8'))
    frozen.drop_draft(root)
    return [], unreceipted


def repair(root: Path, at: str | None = None) -> tuple[list[str], list[str]]:
    """Restore every row the apply commit *at* did not name to its line before it: ``(restored, problems)``."""
    from dev_lab.dev import frozen  # noqa: PLC0415
    from dev_lab.dev._frozen_since import git_or_none  # noqa: PLC0415

    name = frozen.FREEZE_FILE
    found = at or (git_or_none(root, 'log', '-1', '--format=%H', '--', name) or b'').decode().strip()
    before = git_or_none(root, 'show', f'{found}^:{name}') if found else None
    held = frozen.root_freeze(root)
    if before is None or held is None:
        return [], [f'no apply commit with a parent holding {name} ({found or "none found"}): pass `--at <commit>`']
    listed = git_or_none(root, 'diff-tree', '--no-commit-id', '--name-only', '-r', '-z', found) or b''
    touched = [p for p in listed.decode('utf-8').split('\0') if p and p not in {name, frozen.RECEIPT_FILE}]
    old, now = _values(before.decode('utf-8')), _values(held)
    named = {r for r in {*old, *now} if any(p == r or p.startswith(f'{r}/') for p in touched)}
    text, restored, problems = held, list[str](), list[str]()
    for row in sorted(r for r in {*old, *now} - named if old.get(r) != now.get(r)):
        value = old.get(row)
        oid = tomllib.loads(f'v = {value}')['v'] if value else None
        if isinstance(oid, str) and oid != frozen.SELF and (got := frozen.worktree_object(root, row)) and got[1] != oid:
            problems.append(f'{row}: the tree holds {got[1][:12]}, not the pin {oid[:12]} before {found[:12]}')
            continue
        text = set_row(text, row, value)
        restored.append(f'{row}: {now.get(row, "(absent)")} -> {value or "(absent)"}')
    if problems:
        return [], [*problems, 'the files moved since that apply: re-pin them through `draft` and `request` instead']
    frozen.parse(text)
    (root / name).write_bytes(text.encode('utf-8'))
    return restored, []
