"""MEMORY-SHAPE, the change half: memory is ADDED to -- never edited, deleted or moved away.

THE RULE (user rulings 2026-10-31, the four-layer plan). A memory entry is immutable once written: a
correction is a NEW entry naming the old one in ``corrects:``, and a consolidation is a NEW entry naming
its sources in ``merged_from:``. So a change touching ``**/.claude/memory/**`` may only ADD a file.
These shapes are not narrative edits (nothing is ever renamed INTO memory: a closed task is archived in the
global tasks repo by the task door, :func:`dev_lab.dev.taskledger.ledger`, user ruling 2026-11-23):

* the one-shot four-layer migration, which removes only the volatile frontmatter fields
  (:data:`dev_lab.dev.memoryentry.VOLATILE_FIELDS`) a reader used to rewrite on every read. A change
  whose ONLY difference is those lines is that migration and nothing else;
* a date completion (DATE-COMPLETION, user ruling 2026-11-26): a published entry gains only the missing
  ``created:`` line, and its value is the entry's own ``<yyyy>/<mm>/<dd>/`` directory, so it repeats what the
  path said (:func:`dev_lab.dev.memoryentry.only_dated`). Any other date, key or line stays an edit;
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
* a CJK removal (CJK-REMOVAL, user ruling D195 option A, 2026-12-11) -- NO-CJK-IN-TRACKED-SOURCE covers memory, so
  an entry carrying CJK is fixed in place: the new text holds no CJK, and line by line (:func:`only_cjk_removed`)
  every removed line held CJK and pairs, in order within its hunk, with an added line containing that removed line
  minus its CJK as a character subsequence (a gloss such as ``<zh label: graded sampling>`` may stand where the CJK
  stood); added lines beyond the pairs are admitted, as memory is added to. A dropped line, a changed line without
  CJK, or a move stays refused.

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

import difflib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.cjk import find_cjk
from dev_lab.dev.lanepolicy import policy_at
from dev_lab.dev.memoryentry import (
    AMENDMENT_NOTE,
    MEMORY_DIR,
    amendment_notes,
    deletion_approved,
    is_attachment,
    is_memory,
    lf,
    merged_entry_problems,
    move_approved,
    only_amended,
    only_dated,
    only_redacted,
    only_renamed_redacting,
    only_volatile_stripped,
    shape_problems,
)
from dev_lab.dev.rangebase import EMPTY_TREE, NoMergeBaseError, range_base

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    'MemoryAddsError',
    'main',
    'only_cjk_removed',
    'problems_between',
    'pushed',
]

_GIT = shutil.which('git') or 'git'
_GIT_TIMEOUT_S = 120
_PUBLISHED_BUDGET_S = 60  # a last-resort safety per probe: its cost is bounded by distinct trees, not wall clock
_RETRY_BACKOFF_S = 5  # one retry after a timeout: a host-load hiccup is not a refusal
_ZERO = '0' * 40
_REF_LINE_FIELDS: Final = 4  # git pre-push: <local ref> <local sha> <remote ref> <remote sha>


class MemoryAddsError(RuntimeError):
    """git could not be read, so nothing could be judged."""


def _run(root: Path, *args: str) -> tuple[int, str, str]:
    try:
        done = _door.run([_GIT, '-C', str(root), *args], capture_output=True, check=False, timeout=_GIT_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        msg = (
            f'git {" ".join(args[:2])} did not finish in {_GIT_TIMEOUT_S} s, so nothing could be judged. '
            'Remedy: a slow or locked repo (a concurrent gc, an antivirus scan, a network drive) is the usual cause; '
            'retry the push once it is idle. If it recurs, the judgment itself is the defect: report '
            '`dev_lab.dev.memoryadds` with the git verb and the memory path count.'
        )
        raise MemoryAddsError(msg) from error
    return done.returncode, done.stdout.decode('utf-8', 'replace'), done.stderr.decode('utf-8', 'replace').strip()


def _git(root: Path, *args: str) -> str:
    code, out, err = _run(root, *args)
    if code != 0:
        msg = f'git {" ".join(args)} failed: {err}'
        raise MemoryAddsError(msg)
    return out


def _blob(root: Path, rev: str, path: str) -> str:
    """The text of *path* at *rev*, read by object name.

    ``git show <rev>:<path>`` also stats its argument as a file and dies ``failed to stat ... Filename too long`` on a
    long memory path in a deep worktree (measured 2026-12-09), refusing a well-formed add.
    """
    return _git(root, 'cat-file', 'blob', f'{rev}:{path}')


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
        before, after = _blob(root, old_rev, old), _blob(root, new_rev, new)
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
) -> list[tuple[str, str, str]]:
    """*rows* without the ROOT-MOVE pairs: byte-identical text, approved by a note the range adds."""
    notes = _added_notes(root, old_rev, new_rev, rows)
    if not notes:
        return rows

    def blob(rev: str, path: str) -> str:
        return _git(root, 'rev-parse', f'{rev}:{path}').strip()

    def admitted(old: str, new: str) -> bool:
        return move_approved(old, new, notes) and blob(old_rev, old) == blob(new_rev, new)

    moved = {(old, new) for status, old, new in rows if status == 'R' and is_memory(old) and admitted(old, new)}
    gone = [old for status, old, _ in rows if status == 'D' and is_memory(old)]
    for new in (new for status, _, new in rows if status == 'A' and is_memory(new)):
        old = next((old for old in gone if admitted(old, new)), None)
        if old is not None:
            gone.remove(old)
            moved.add((old, new))
    olds, news = {old for old, _ in moved}, {new for _, new in moved}
    return [
        (status, old, new)
        for status, old, new in rows
        if not ((status in 'RD' and old in olds) or (status in 'RA' and new in news))
    ]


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


def _keeps(was: str, now: str) -> bool:
    """*was* minus its CJK is a character subsequence of *now*, and *was* held CJK to remove."""
    if not find_cjk(was):
        return False
    rest = iter(now)
    return all(char in rest for char in was if not find_cjk(char))


def only_cjk_removed(old: str, new: str) -> bool:
    """CJK-REMOVAL: *new* holds no CJK and each removed line of *old* is a CJK line kept, minus its CJK, in *new*."""
    if find_cjk(new) or not find_cjk(old):
        return False
    before, after = lf(old).splitlines(), lf(new).splitlines()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if tag in {'delete', 'replace'} and not (
            i2 - i1 <= j2 - j1 and all(_keeps(before[i], after[j1 + i - i1]) for i in range(i1, i2))
        ):
            return False
    return True


def _judge(root: Path, old_rev: str, new_rev: str, rows: list[tuple[str, str, str]]) -> tuple[str, ...]:
    rows = _without_retired_summaries(rows)
    rows = _without_approved_moves(root, old_rev, new_rev, _without_redacting_renames(root, old_rev, new_rev, rows))
    added = {new for status, _, new in rows if status in 'AC'}

    def exists(path: str) -> bool:
        """A source is at the base, or ADDED by the same change -- a merge and its sources may land together."""
        return path in added or _run(root, 'cat-file', '-e', f'{old_rev}:{path}')[0] == 0

    out = list(_unapproved_deletions(root, old_rev, new_rev, rows))
    for status, old, new in rows:
        if status in 'AC' and is_memory(new):
            text = _blob(root, new_rev, new)
            out.extend((*shape_problems(new, text), *merged_entry_problems(new, text, exists)))
        elif status == 'R' and is_memory(new) and not is_memory(old):
            out.append(
                f'{new}: nothing moves into memory, not {old}; write a new entry instead (a closed task is '
                'archived in the global tasks repo by `python -m dev_lab.dev.task close`, never in a checkout)'
            )
        elif status == 'M' and is_memory(old):
            before, after = _blob(root, old_rev, old), _blob(root, new_rev, new)
            if not (
                only_volatile_stripped(before, after)
                or only_redacted(before, after)
                or only_amended(before, after)
                or only_dated(old, before, after)
                or only_cjk_removed(before, after)
            ):
                remedy = (
                    'a memory entry is immutable -- write a new entry with `corrects:` instead; a line that is WRONG '
                    'is corrected in place only with the user-approved note `> '
                    + AMENDMENT_NOTE.format(day='<yyyy-mm-dd>', reason='<why>', approved="<the user's words>")
                    + '` and lines replaced one-for-one, or only the missing name/description frontmatter added; '
                    'a missing `created:` is added alone, and only as the date of the directory holding the entry; '
                    'an edit that only removes CJK is admitted (CJK-REMOVAL): no CJK left, each changed line held CJK '
                    'and keeps its other characters in order, a gloss may stand in its place'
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
            before = _blob(root, old_rev, old) if status == 'M' else ''
            out |= amendment_notes(_blob(root, new_rev, new)) - amendment_notes(before)
    return out


def problems_between(root: Path, base: str, head: str, also: Sequence[str] = ()) -> tuple[str, ...]:
    """What the commits of *head* since its merge-base with *base* do to memory beyond adding to it.

    A memory path *head* holds byte-identical to *base* or a ref of *also* is published, not this range's: never
    re-judged. The set is FIXED -- the pre-push row passes ``origin/<trunk>`` and the pushed branch's own origin
    ref -- since every branch folds into integration (D558); origin's other refs are never read.
    """
    try:
        since = range_base(root, base, head)
    except NoMergeBaseError as error:
        return (str(error),)
    rows = _changes(root, since, head)
    published = _published(root, head, rows, list(dict.fromkeys((base, *also))))
    return _judge(root, since, head, [row for row in rows if row[0] not in 'ACM' or row[2] not in published])


def _published(root: Path, head: str, rows: list[tuple[str, str, str]], refs: list[str]) -> set[str]:
    """Memory paths whose blob in *head* is byte-identical to the one some ref of *refs* holds.

    Such a path was judged where it was published; a range that carries it (a merge-base fallen back past an
    integration merge commit, #6602) neither adds nor edits it. ONE ``cat-file --batch-check`` answers
    (1 + refs) x paths probes, refs being at most three (MEASURED 2026-12-08: probing every origin ref, 705 refs x 28
    paths overran its budget and blocked a whole task's push).
    """
    paths = sorted({new for status, _, new in rows if status in 'ACM' and is_memory(new)})
    if not paths or not refs:
        return set()
    emit(f'memoryadds: checking {len(paths)} memory paths against {len(refs)} published refs', err=True, flush=True)
    revs = [head, *refs]
    answers = _batch_check(root, [f'{rev}:{path}' for rev in revs for path in paths], (len(paths), len(refs)))
    ours = answers[: len(paths)]
    theirs = answers[len(paths) :]
    return {
        path
        for at, path in enumerate(paths)
        if _held(ours[at]) and any(theirs[k * len(paths) + at] == ours[at] for k in range(len(refs)))
    }


def _held(answer: str) -> bool:
    return not answer.endswith(' missing')


def _batch_check(root: Path, probes: list[str], cost: tuple[int, int]) -> list[str]:
    """One ``cat-file --batch-check`` answering *probes*; a timeout is retried once, then refused with its door."""
    if not probes:
        return []
    command = [_GIT, '-C', str(root), 'cat-file', '--batch-check=%(objectname)']
    data = ''.join(f'{probe}\n' for probe in probes).encode('utf-8')
    for attempt in range(2):
        started = time.monotonic()
        try:
            done = _door.run(command, input=data, capture_output=True, check=False, timeout=_PUBLISHED_BUDGET_S)
            break
        except subprocess.TimeoutExpired as error:
            if attempt == 0:
                emit(f'memoryadds: published probe timed out; retrying in {_RETRY_BACKOFF_S} s', err=True, flush=True)
                time.sleep(_RETRY_BACKOFF_S)
                continue
            msg = (
                f'PUBLISHED-PROBE-OVER-BUDGET: {len(probes)} probes for {cost[0]} memory paths against {cost[1]} '
                f'published refs did not finish in {_PUBLISHED_BUDGET_S} s, twice '
                f'(last attempt {time.monotonic() - started:.0f} s), so nothing could be judged. The probe is one '
                'cat-file over at most three refs, independent of how many refs origin holds, so the object store '
                'is what is slow: a concurrent gc or repack, an antivirus scan, or a pack never repacked. Door: '
                'rerun the push once `git count-objects -v` shows no gc running; if it recurs on an idle host, run '
                '`git maintenance run --task=gc` in this checkout, then report `dev_lab.dev.memoryadds` with these '
                'counts.'
            )
            raise MemoryAddsError(msg) from error
    else:  # the second timeout raises above, so every finished loop broke with *done*
        msg = 'memoryadds: published probe loop ended without an answer'
        raise MemoryAddsError(msg)
    if done.returncode != 0:
        msg = f'git cat-file --batch-check failed: {done.stderr.decode("utf-8", "replace").strip()}'
        raise MemoryAddsError(msg)
    answers = done.stdout.decode('utf-8', 'replace').splitlines()
    if len(answers) != len(probes):
        msg = f'git cat-file --batch-check answered {len(answers)} of {len(probes)} probes'
        raise MemoryAddsError(msg)
    return answers


def pushed(root: Path, ref_lines: str) -> tuple[str, ...]:
    """Git's pre-push stdin: each pushed sha judged since its merge-base with ``origin/<integration>``.

    Before the push that founds a repo, origin holds no integration ref and so no published entry: the
    whole pushed history is judged from the empty tree, where every memory path is an add.
    """
    policy = policy_at(root, 'HEAD')
    integration = f'origin/{policy.integration}'
    founded = _run(root, 'rev-parse', '--verify', '-q', f'{integration}^{{commit}}')[0] == 0
    out: list[str] = []
    for line in ref_lines.splitlines():
        parts = line.split()
        if len(parts) != _REF_LINE_FIELDS or parts[1] == _ZERO:
            continue
        if founded:
            counterpart = parts[2].replace('refs/heads/', 'refs/remotes/origin/', 1)
            out.extend(problems_between(root, integration, parts[1], (f'origin/{policy.trunk}', counterpart)))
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
