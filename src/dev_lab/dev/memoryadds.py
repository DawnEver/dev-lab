"""MEMORY-SHAPE, the change half: memory is ADDED to -- never edited, deleted or moved away.

THE RULE (user rulings 2026-10-31, the four-layer plan). A memory entry is immutable once written: a
correction is a NEW entry naming the old one in ``corrects:``, and a consolidation is a NEW entry naming
its sources in ``merged_from:``. So a change touching ``**/.claude/memory/**`` may only ADD a file.
Three shapes are not narrative edits (nothing is ever renamed INTO memory: a closed task is archived in the
global tasks repo by the task door, :func:`dev_lab.dev.taskledger.ledger`, user ruling 2026-11-23):

* the one-shot four-layer migration, which removes only the volatile frontmatter fields
  (:data:`dev_lab.dev.memoryentry.VOLATILE_FIELDS`) a reader used to rewrite on every read. A change
  whose ONLY difference is those lines is that migration and nothing else;
* an approved redacting rename (REDACTING-RENAME, user ruling 2026-11-14) -- the one move WITHIN memory: an
  account-like token leaves a published entry's file name, in the same directory, one run of the name's
  ``-`` tokens replaced by ``user`` or dropped, and the entry gains an amendment note whose reason says
  ``renamed`` (:func:`dev_lab.dev.memoryentry.only_renamed_redacting`). Git reads it as ``R`` or, when the
  text changed too, as ``D`` + ``A``; both are judged as the rename (:func:`_without_redacting_renames`);
* an approved attachment deletion (ATTACHMENT-DELETE, user ruling 2026-11-24) -- an ATTACHMENT (a memory file
  that is not an entry, :func:`dev_lab.dev.memoryentry.is_attachment`) leaves memory when the same pushed range
  adds an amendment note to an entry whose reason says ``deleted`` and names it under ``.claude/memory/``, with
  the user's words (:func:`dev_lab.dev.memoryentry.deletion_approved`); without one the deletion is refused by
  name. An entry is never deleted;
* an approved root move (ROOT-MOVE, user ruling R7 2026-11-23) -- a nested scope's entry moves into the ROOT
  ``.claude/memory/`` in the same dated directory, its text byte-identical, when the same pushed range adds an
  amendment note whose reason says ``moved`` and names ``<old> -> <new>`` (the paths, or two directories ending
  ``/`` that carry a whole scope), with the user's words (:func:`dev_lab.dev.memoryentry.move_approved`). Git
  reads it as ``R`` or as ``D`` + ``A``; both are judged as the move (:func:`_without_approved_moves`);
* rem's one-shot migration (REM-MIGRATION-MOVE) -- the same byte-identical move into the root under the name rem's
  ``migrate.mjs`` gives it (:func:`dev_lab.dev.memoryentry.rem_moved`) needs no note, and rem's drop of a scoped
  copy the root holds byte-identical at the same dated path is no deletion. A root entry may cite a moved entry
  in ``merged_from:`` by its old scoped path.

A MERGED ENTRY CITES. An added entry with ``merged_from:`` names sources that are memory files of its
OWN scope existing at the base the change is judged against or added by that same change, and every
body paragraph names a source file, so each claim keeps its evidence after the sources stop being read.

WHERE IT RUNS -- ONE family hook row, at the act that PUBLISHES: ``pre-push`` judges every pushed ref's range
since its merge-base with ``origin/<integration>`` (:func:`problems_between`). Immutability starts at publication,
and the range is what this push would publish, judged net: an entry the range adds and then edits or drops is a
draft (an add, or nothing), a restore to the integration line's text is no change, and a sync's merge-base moves
past what upstream changed -- so no exemption is needed for any of them. Every route a commit can take -- a plain
commit, a merge, a rebase, a cherry-pick, a commit made with the hook off -- reaches the push, which a commit-time
row never saw. A memory blob an ``origin`` ref already holds is published there, not added by the range, and is not
judged again.

An archived task directory (a ``TASK.md`` declaring ``kind: task``) is ONE entry: the files beside its TASK.md
need no frontmatter of their own.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.lanepolicy import policy_at
from dev_lab.dev.memoryentry import (
    AMENDMENT_NOTE,
    MEMORY_DIR,
    amendment_notes,
    deletion_approved,
    is_attachment,
    is_memory,
    merged_entry_problems,
    move_approved,
    only_amended,
    only_redacted,
    only_renamed_redacting,
    only_volatile_stripped,
    rem_moved,
    scope_of,
    shape_problems,
)
from dev_lab.dev.rangebase import EMPTY_TREE, NoMergeBaseError, range_base

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    'MemoryAddsError',
    'main',
    'problems_between',
    'pushed',
]

_GIT = shutil.which('git') or 'git'
_GIT_TIMEOUT_S = 120
_ZERO = '0' * 40
_REF_LINE_FIELDS: Final = 4  # git pre-push: <local ref> <local sha> <remote ref> <remote sha>


class MemoryAddsError(RuntimeError):
    """git could not be read, so nothing could be judged."""


def _run(root: Path, *args: str) -> tuple[int, str, str]:
    done = _door.run([_GIT, '-C', str(root), *args], capture_output=True, check=False, timeout=_GIT_TIMEOUT_S)
    return done.returncode, done.stdout.decode('utf-8', 'replace'), done.stderr.decode('utf-8', 'replace').strip()


def _git(root: Path, *args: str) -> str:
    code, out, err = _run(root, *args)
    if code != 0:
        msg = f'git {" ".join(args)} failed: {err}'
        raise MemoryAddsError(msg)
    return out


def _changes(root: Path, *spec: str) -> list[tuple[str, str, str]]:
    """``(status, old, new)`` rows of ``git diff -M -C --name-status`` over *spec*."""
    fields = _git(root, 'diff', '-M', '-C', '--name-status', '-z', *spec).split('\0')
    rows: list[tuple[str, str, str]] = []
    while fields and fields[0]:
        status = fields.pop(0)
        old = fields.pop(0)
        new = fields.pop(0) if status[0] in 'RC' else old
        rows.append((status[0], old, new))
    return rows


def _without_redacting_renames(
    root: Path, old_rev: str, new_rev: str, rows: list[tuple[str, str, str]]
) -> list[tuple[str, str, str]]:
    """*rows* without the memory moves that are admitted redacting renames, as ``R`` or as ``D`` + ``A``."""

    def admitted(old: str, new: str) -> bool:
        before, after = _git(root, 'show', f'{old_rev}:{old}'), _git(root, 'show', f'{new_rev}:{new}')
        return only_renamed_redacting(old, new, before, after)

    renamed = {(old, new) for status, old, new in rows if status == 'R' and is_memory(old) and admitted(old, new)}
    gone = [old for status, old, _ in rows if status == 'D' and is_memory(old)]
    for new in (new for status, _, new in rows if status == 'A' and is_memory(new)):
        old = next((old for old in gone if admitted(old, new)), None)
        if old is not None:
            gone.remove(old)
            renamed.add((old, new))
    olds, news = {old for old, _ in renamed}, {new for _, new in renamed}
    return [
        (status, old, new)
        for status, old, new in rows
        if not ((status in 'RD' and old in olds) or (status in 'RA' and new in news))
    ]


def _without_approved_moves(
    root: Path, old_rev: str, new_rev: str, rows: list[tuple[str, str, str]]
) -> tuple[list[tuple[str, str, str]], set[str]]:
    """*rows* without the scoped entries admitted into the root, and those entries' old paths.

    A pair is admitted when its blob is identical (git normalizes line endings on add) and it is a rem migration
    move (:func:`rem_moved`) or a ROOT-MOVE an added note approves; a scoped entry whose blob the root holds at the
    same dated path in *new_rev* is rem's drop of an identical copy.
    """
    notes = _added_notes(root, old_rev, new_rev, rows)

    def blob(rev: str, path: str) -> str:
        code, out, _ = _run(root, 'rev-parse', '-q', '--verify', f'{rev}:{path}')
        return out.strip() if code == 0 else ''

    def admitted(old: str, new: str) -> bool:
        named = rem_moved(old, new) or move_approved(old, new, notes)
        return named and blob(old_rev, old) == blob(new_rev, new) != ''

    moved = {(old, new) for status, old, new in rows if status == 'R' and is_memory(old) and admitted(old, new)}
    gone = [old for status, old, _ in rows if status == 'D' and is_memory(old) and scope_of(old)]
    for new in (new for status, _, new in rows if status == 'A' and is_memory(new)):
        old = next((old for old in gone if admitted(old, new)), None)
        if old is not None:
            gone.remove(old)
            moved.add((old, new))
    dropped = {old for old in gone if admitted(old, MEMORY_DIR + old.split(MEMORY_DIR, 1)[1])}
    olds, news = {old for old, _ in moved} | dropped, {new for _, new in moved}
    kept = [
        (status, old, new)
        for status, old, new in rows
        if not ((status in 'RD' and old in olds) or (status in 'RA' and new in news))
    ]
    return kept, olds


#: SUMMARY-RETIRED (user ruling 2026-11-24): the month summary ``<yyyy>/<mm>/SUMMARY-*.md`` is a retired format, no
#: entry -- it may leave memory, deleted or moved into a dated entry (judged as that entry's add).
_RETIRED_SUMMARY: Final = re.compile(r'(?:^|/)\.claude/memory/\d{4}/\d{2}/SUMMARY-[^/]*\.md$')
_SUMMARY_DOOR: Final = (
    '; the one file that leaves memory is a retired month summary `<yyyy>/<mm>/SUMMARY-*.md` (deleted, or moved '
    'into a dated entry)'
)


def _without_retired_summaries(rows: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """*rows* with each retired month summary's deletion dropped and its move read as the add of its new entry."""
    out = []
    for status, old, new in rows:
        if status in 'DR' and _RETIRED_SUMMARY.search(old):
            if status == 'R':
                out.append(('A', new, new))
            continue
        out.append((status, old, new))
    return out


def _judge(root: Path, old_rev: str, new_rev: str, rows: list[tuple[str, str, str]]) -> tuple[str, ...]:
    rows = _without_retired_summaries(rows)
    rows, moved = _without_approved_moves(
        root, old_rev, new_rev, _without_redacting_renames(root, old_rev, new_rev, rows)
    )
    added = {new for status, _, new in rows if status in 'AC'}

    def exists(path: str) -> bool:
        """A source is at the base, or ADDED by the same change -- a merge and its sources may land together."""
        return path in added or _run(root, 'cat-file', '-e', f'{old_rev}:{path}')[0] == 0

    out = list(_unapproved_deletions(root, old_rev, new_rev, rows))
    for status, old, new in rows:
        if status in 'AC' and is_memory(new):
            text = _git(root, 'show', f'{new_rev}:{new}')
            out.extend((*shape_problems(new, text), *merged_entry_problems(new, text, exists, moved)))
        elif status == 'R' and is_memory(new) and not is_memory(old):
            out.append(
                f'{new}: nothing moves into memory, not {old}; write a new entry instead (a closed task is '
                'archived in the global tasks repo by `python -m dev_lab.dev.task close`, never in a checkout)'
            )
        elif status == 'M' and is_memory(old):
            before, after = _git(root, 'show', f'{old_rev}:{old}'), _git(root, 'show', f'{new_rev}:{new}')
            if not (
                only_volatile_stripped(before, after) or only_redacted(before, after) or only_amended(before, after)
            ):
                remedy = (
                    'a memory entry is immutable -- write a new entry with `corrects:` instead; a line that is WRONG '
                    'is corrected in place only with the user-approved note `> '
                    + AMENDMENT_NOTE.format(day='<yyyy-mm-dd>', reason='<why>', approved="<the user's words>")
                    + '` and lines replaced one-for-one, or only the missing name/description frontmatter added'
                )
                out.append(f'{old}: {remedy}')
        elif status in 'DRT' and is_memory(old) and not (status == 'D' and is_attachment(old)):
            out.append(
                f'{old}: a memory entry is never deleted or moved ({status})'
                f'{_move_door(old, new, status)}{_SUMMARY_DOOR}'
            )
    return tuple(out)


def _move_door(old: str, new: str, status: str) -> str:
    """The ROOT-MOVE door a refused move into the root could take, named; empty for any other refusal."""
    note = '> ' + AMENDMENT_NOTE.format(day='{day}', reason=f'moved {old} -> {new}', approved="<the user's words>")
    if status != 'R' or not move_approved(old, new, [note.format(day='2000-01-01')]):
        return ''
    return (
        ' -- a move into the root is admitted (ROOT-MOVE) with its text byte-identical and the user-approved note `'
        + note.format(day='<yyyy-mm-dd>')
        + '` (or one naming both memory directories) added to a memory entry in the same push'
    )


def _unapproved_deletions(root: Path, old_rev: str, new_rev: str, rows: list[tuple[str, str, str]]) -> tuple[str, ...]:
    """ATTACHMENT-DELETE: each deleted attachment no amendment note the range adds approves, refused by name."""
    deleted = [old for status, old, _ in rows if status == 'D' and is_attachment(old)]
    if not deleted:
        return ()
    notes = _added_notes(root, old_rev, new_rev, rows)
    return tuple(
        f'{old}: a memory attachment is deleted only with approval (ATTACHMENT-DELETE) -- amend an entry with the '
        'user-approved note `> '
        + AMENDMENT_NOTE.format(day='<yyyy-mm-dd>', reason='deleted <attachment> <why>', approved="<the user's words>")
        + f'` naming {old.split(MEMORY_DIR, 1)[1]} in the same push'
        for old in deleted
        if not deletion_approved(old, notes)
    )


def _added_notes(root: Path, old_rev: str, new_rev: str, rows: list[tuple[str, str, str]]) -> set[str]:
    """The amendment note lines the range ADDS to memory entries: a note the base already held approves nothing."""
    out: set[str] = set()
    for status, old, new in rows:
        if status in 'ACM' and is_memory(new) and new.endswith('.md'):
            before = _git(root, 'show', f'{old_rev}:{old}') if status == 'M' else ''
            out |= amendment_notes(_git(root, 'show', f'{new_rev}:{new}')) - amendment_notes(before)
    return out


def problems_between(root: Path, base: str, head: str) -> tuple[str, ...]:
    """What the commits of *head* since its merge-base with *base* do to memory beyond adding to it.

    A memory path *head* holds byte-identical to an ``origin`` ref is published, not this range's: never re-judged.
    """
    try:
        since = range_base(root, base, head)
    except NoMergeBaseError as error:
        return (str(error),)
    rows = _changes(root, since, head)
    published = _published(root, head, rows)
    return _judge(root, since, head, [row for row in rows if row[0] not in 'ACM' or row[2] not in published])


def _published(root: Path, head: str, rows: list[tuple[str, str, str]]) -> set[str]:
    """Memory paths whose blob in *head* is byte-identical to the one some ``origin`` ref holds.

    Such a path was judged where it was published; a range that carries it (a merge-base fallen back past an
    integration merge commit, #6602) neither adds nor edits it.
    """
    paths = sorted({new for status, _, new in rows if status in 'ACM' and is_memory(new)})
    refs = _git(root, 'for-each-ref', '--format=%(refname)', 'refs/remotes/origin').split()
    if not paths or not refs:
        return set()
    queries = [f'{rev}:{path}' for rev in (head, *refs) for path in paths]
    done = _door.run(
        [_GIT, '-C', str(root), 'cat-file', '--batch-check=%(objectname)'],
        input='\n'.join(queries).encode('utf-8'),
        capture_output=True,
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    if done.returncode != 0:
        msg = f'git cat-file --batch-check failed: {done.stderr.decode("utf-8", "replace").strip()}'
        raise MemoryAddsError(msg)
    blobs = [line.split()[0] for line in done.stdout.decode('utf-8', 'replace').splitlines()]
    ours = dict(zip(paths, blobs[: len(paths)], strict=True))
    held = {(paths[i % len(paths)], blob) for i, blob in enumerate(blobs[len(paths) :])}
    return {path for path, blob in ours.items() if (path, blob) in held}


def pushed(root: Path, ref_lines: str) -> tuple[str, ...]:
    """Git's pre-push stdin: each pushed sha judged since its merge-base with ``origin/<integration>``.

    Before the push that founds a repo, origin holds no integration ref and so no published entry: the
    whole pushed history is judged from the empty tree, where every memory path is an add.
    """
    integration = f'origin/{policy_at(root, "HEAD").integration}'
    founded = _run(root, 'rev-parse', '--verify', '-q', f'{integration}^{{commit}}')[0] == 0
    out: list[str] = []
    for line in ref_lines.splitlines():
        parts = line.split()
        if len(parts) != _REF_LINE_FIELDS or parts[1] == _ZERO:
            continue
        if founded:
            out.extend(problems_between(root, integration, parts[1]))
        else:
            out.extend(_judge(root, EMPTY_TREE, parts[1], _changes(root, EMPTY_TREE, parts[1])))
    return tuple(out)


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.memoryadds``: git's pre-push ref lines on stdin; ``1`` refuses the push."""
    del argv  # git's remote name and url; the judgment reads origin/<integration>
    root = Path(_git(Path.cwd(), 'rev-parse', '--show-toplevel').strip())
    try:
        problems = pushed(root, '' if sys.stdin.isatty() else sys.stdin.read())
    except (MemoryAddsError, ValueError) as error:
        problems = (str(error),)
    if not problems:
        return 0
    lines = [
        'memory-adds: push REFUSED -- it edits, deletes or moves memory, or adds a misshapen entry (MEMORY-SHAPE).',
        *(f'memory-adds:   {line}' for line in problems),
        (
            'memory-adds: Remedy: commit each entry back to the text origin/<integration> holds (the range is '
            'judged net, so no history is rewritten); a correction is a NEW entry with `corrects:`; an added entry '
            'declares its name and description.'
        ),
    ]
    emit('\n'.join(lines), err=True)
    return 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
