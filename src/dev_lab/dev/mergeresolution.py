"""MERGE-RESOLUTION-DECLARED: a conflicted merge says, per conflicted file, how it was resolved and why.

THE DEFECT. A conflict resolution is the one edit in a merge nobody reviews: the diff against either parent
shows the other side's work, not the choice made between them. ``.claude/rules/integration.md``
(downstream, 2026-09-04/05) records the result -- every conflicted file resolved by reinstating the lane's
OLDER shape, invisible until a later pin red. MERGE-DEVIATIONS-NAMED (:mod:`dev_lab.dev.mergeaudit`) sees the
TESTS such a resolution drops; this rule makes the resolution of every conflicted FILE a stated choice.

THE RULE. A merge commit whose parents conflict lists every conflicted file ONCE, one line each::

    src/pkg/table.py: newer-structure -- the lane's rows re-expressed in the derived table
    tests/test_pins.py: both-needed -- upstream's split file plus the lane's new pin

with the class one of :data:`CLASSES` and EVERY class with its why: a resolution is derived from what the code
must do now (first principles), and the why is that derivation.

THE CLASSES ARE THE RESOLUTION PRINCIPLES (user rulings 2026-10-25, 2026-10-31), and the map is DATA:
:data:`GROUNDS` names the family principle (:data:`dev_lab.dev.principles.PRINCIPLES`) each class applies, and
:data:`UNCLASSED` says where each remaining principle is enforced instead; :func:`ungrounded` refuses a principle
placed nowhere, so a principle added to the family cannot be silently missing from merge resolution. No class
is privileged: newer-structure is one of seven, and the why is the first-principles derivation. The 2026-10-31
audit found the integrator citing newer-structure as "the" rule (924 of 1501 class lines in 400 merges) while
dropping the others, because the injected page stated it alone. The conflicted set is RECOMPUTED from
the parents' trees (``git merge-tree --write-tree --name-only``), never read from the message, so a line naming
a file the parents do not conflict on is refused too. A clean merge needs no line.

STRATEGY-BLIND ON PURPOSE. ``-s ours`` and ``-X ours|theirs`` stop on no conflict, yet the recomputation still
finds the parents' one: a strategy that picks a side silently IS the unreviewed resolution this rule names, so
it is declared like any other -- an unrelated history too, whose empty base makes every file both roots hold
differently an add/add conflict. The index cannot answer instead -- every stage is resolved by commit-msg time.

WHERE IT IS ENFORCED: on the FORGE, which no client can skip -- a PR into integration is not merged while a merge
commit its head adds over integration leaves a conflicted file undeclared (:func:`unresolved`, asked by
:func:`dev_lab.dev.forgemerge.decide`), so a web-UI or forge-made merge meets it too. A merge message cannot be
amended, so the remedy is to redo that merge with the declaration. The ``commit-msg`` hook beside ``merge-audit``
(the family base's ``merge-resolution`` row) is the same :func:`judge` on the one merge being committed (HEAD
plus ``MERGE_HEAD``), telling the author early; any other commit costs one file check.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.mergeaudit import pending_parents
from dev_lab.dev.mergememo import MergeMemo
from dev_lab.dev.principles import PRINCIPLES, Principle
from dev_lab.dev.testsource import MergeAuditError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

__all__ = [
    'CLASSES',
    'GROUNDS',
    'UNCLASSED',
    'conflicted',
    'judge',
    'main',
    'merges_added',
    'messages_added',
    'pending',
    'undeclared',
    'ungrounded',
    'unresolved',
]

#: How a conflicted file may be resolved, each class -> the principle(s) that decide it:
#: ``newer-structure`` the newer structure, the other side's content re-expressed inside it (moved to its owner,
#: never a pointer or copy left behind);
#: ``simpler-side`` the simpler correct side kept, older or not (a hop that adds nothing is not kept);
#: ``one-source`` two copies of one fact made one, the rest derived from it;
#: ``deleted-as-baggage`` obsolete structure, a compat layer, an alias or an upgrade path deleted;
#: ``renamed-to-reality`` a name changed to what the thing is;
#: ``both-needed`` both sides' content is live, composed from what the code must do now;
#: ``kept-capability`` a parameter or option one side dropped is kept because a case uses or needs it.
GROUNDS: Final[dict[str, tuple[str, ...]]] = {
    'newer-structure': ('no-backward-compatibility', 'single-source-of-truth', 'everything-in-its-place'),
    'simpler-side': ('occams-razor', 'no-detour'),
    'one-source': ('single-source-of-truth',),
    'deleted-as-baggage': ('no-historical-baggage', 'no-backward-compatibility'),
    'renamed-to-reality': ('names-match-behavior',),
    'both-needed': ('first-principles',),
    'kept-capability': ('keep-valuable-options',),
}

#: The principles that decide no choice between two sides, and what enforces each in a merge instead.
UNCLASSED: Final[dict[str, str]] = {
    'layered-decoupling': "a resolution never adds an upward import; each repo's layering tests refuse one",
    'progressive-disclosure': 'a property of a page, not a side; INJECTED-TEXT-IS-PROGRESSIVE budgets the pages',
    'every-wall-teaches': 'a property of the toolchain, not a side; a refusal met while merging is closed as a gap',
    'no-barrier-fan-out': 'a property of how work is scheduled, not a side; a merge resolves one lane at a time',
    'images-by-absolute-path': 'a property of what a turn hands the user, not a side; the Stop hook refuses one',
    'worktree-names-its-task': 'a property of where the work is done, not a side; the deny row refuses the name',
    'native-first': 'a property of where a stage computes, not a side; NATIVE-FIRST refuses a Python twin',
    'one-accountable-session': 'a property of who answers for a task, not a side; TASK.md names the one seat',
}

CLASSES: Final = frozenset(GROUNDS)

_LINE: Final = re.compile(
    r'^(?P<path>[^\s:][^:\n]*?):[ \t]+(?P<cls>\S+)(?:[ \t]+--[ \t]*(?P<why>\S.*?))?[ \t]*$', re.MULTILINE
)
_GIT: Final = shutil.which('git') or 'git'
#: Every class with the principles it grounds in, as each refusal line names them.
_CLASSES_SAID: Final = ', '.join(f'{cls} ({"/".join(GROUNDS[cls])})' for cls in sorted(CLASSES))
#: The refusal's last header; every line after it is a declaration to paste, ``<class>`` and ``<why>`` to fill.
PASTE_HEADER: Final = 'merge-resolution: Paste into the message, filling <class> and <why>:'
#: The frozen-pins file, whose conflict no hand may resolve, and its door (:mod:`dev_lab.dev._frozen_resolve`).
FREEZE_FILE: Final = 'freeze.toml'
FROZEN_DOOR: Final = (
    'merge-resolution: freeze.toml conflicts -- a frozen file no hand resolves; when each side`s pins are receipted '
    'on that side: python -m dev_lab.dev.frozen resolve (settles, stages and declares it), else the user`s receipt'
)
_GIT_TIMEOUT_S: Final = 120
_CONFLICTS_EXIT: Final = 1
_PARENTS: Final = 2
#: A discard (``-s ours``) of a history with no merge base is still a merge: with an empty base, a file both roots
#: hold differently is git's own add/add conflict, so the declaration answers that set instead of an uncomputed one.
_UNRELATED: Final = ('--allow-unrelated-histories',)


def conflicted(root: Path, parents: Sequence[str]) -> tuple[str, ...]:
    """The files the two *parents* conflict on, sorted, as git's own three-way merge computes them."""
    done = _door.run(
        [
            _GIT,
            '-C',
            str(root),
            'merge-tree',
            '--write-tree',
            '--name-only',
            '--no-messages',
            '-z',
            *_UNRELATED,
            *parents,
        ],
        capture_output=True,
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    if done.returncode not in {0, _CONFLICTS_EXIT}:
        msg = f'git merge-tree failed: {done.stderr.decode("utf-8", "replace").strip()}'
        raise MergeAuditError(msg)
    if done.returncode == 0:
        return ()
    _tree, *names = done.stdout.decode('utf-8', 'surrogateescape').split('\0')
    return tuple(sorted({name for name in names if name}))


def undeclared(conflicts: Sequence[str], message: str) -> tuple[str, ...]:
    """What *message* fails to declare about the resolution of *conflicts*; empty when every line matches."""
    wanted = set(conflicts)
    lines = [m for m in _LINE.finditer(message) if m['path'] in wanted or m['cls'] in CLASSES]
    counts = Counter(m['path'] for m in lines)
    classes = _CLASSES_SAID
    problems = [
        f'{path}: not declared -- add `{path}: <class> -- <why>` (class one of {classes})'
        for path in sorted(wanted - set(counts))
    ]
    problems += [f'{path}: declared {n} times -- list each conflicted file once' for path, n in counts.items() if n > 1]
    for m in lines:
        if m['path'] not in wanted:
            problems.append(f'{m["path"]}: declared, but the parents do not conflict on it -- delete the line')
        elif m['cls'] not in CLASSES:
            problems.append(f'{m["path"]}: {m["cls"]!r} is not a resolution class -- use one of {classes}')
        elif not m['why']:
            problems.append(f'{m["path"]}: {m["cls"]} needs its why -- `{m["path"]}: {m["cls"]} -- <why>`')
    return tuple(problems)


def ungrounded(
    *,
    principles: Sequence[Principle] = PRINCIPLES,
    grounds: Mapping[str, Sequence[str]] = GROUNDS,
    unclassed: Mapping[str, str] = UNCLASSED,
) -> tuple[str, ...]:
    """What is wrong with the class->principle map; empty when every principle is placed exactly once."""
    ids = {one.id for one in principles}
    used = {pid for pids in grounds.values() for pid in pids}
    problems = [
        f'{cls}: grounded in unknown principle {pid}' for cls, pids in grounds.items() for pid in pids if pid not in ids
    ]
    problems += [f'{cls}: grounded in no principle' for cls, pids in grounds.items() if not pids]
    problems += [f'{pid}: placed in UNCLASSED with no reason' for pid, why in unclassed.items() if not why.strip()]
    problems += [f'{pid}: both grounds a class and is UNCLASSED -- pick one' for pid in sorted(used & set(unclassed))]
    problems += [f'{pid}: in UNCLASSED but not a family principle' for pid in sorted(set(unclassed) - ids)]
    problems += [
        f'{one.id}: no resolution class is grounded in it and UNCLASSED gives no reason'
        for one in principles
        if one.id not in used and one.id not in unclassed
    ]
    return tuple(problems)


def judge(root: Path, parents: Sequence[str], message: str) -> tuple[str, ...]:
    """What *message* fails to declare about a merge of *parents*; empty for a non-merge.

    An octopus is :mod:`dev_lab.dev.mergeaudit`'s refusal, not repeated here.
    """
    if len(parents) != _PARENTS:
        return ()
    return undeclared(conflicted(root, parents), message)


def pending(root: Path, message: str) -> tuple[str, ...]:
    """What *message* fails to declare about the merge being committed in *root*; empty for a non-merge."""
    return undeclared(pending_conflicts(root), message)


def pending_conflicts(root: Path) -> tuple[str, ...]:
    """The files the merge being committed in *root* conflicts on; empty for a non-merge or an octopus."""
    parents = pending_parents(root) or ()
    return conflicted(root, parents) if len(parents) == _PARENTS else ()


def paste(conflicts: Sequence[str], message: str) -> tuple[str, ...]:
    """The declaration line, pre-filled with its path, for each of *conflicts* that *message* does not declare."""
    declared = {m['path'] for m in _LINE.finditer(message)}
    return tuple(f'{path}: <class> -- <why>' for path in sorted(set(conflicts) - declared))


def unresolved(root: Path, base: str, head: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Each merge commit *head* adds over *base* paired with what its message fails to declare, oldest first."""
    known = MergeMemo.of(root)
    judged: list[tuple[str, tuple[str, ...]]] = []
    for sha, parents, message in merges_added(root, base, head):
        if len(parents) == _PARENTS:  # an octopus is mergeaudit's refusal
            conflicts = known.recall(sha, lambda two=parents: conflicted(root, two))
            judged.append((sha, undeclared(conflicts, message)))
    known.save()
    return tuple((sha, problems) for sha, problems in judged if problems)


def merges_added(root: Path, base: str, head: str) -> tuple[tuple[str, list[str], str], ...]:
    """``(sha, parents, message)`` of each merge in ``base..head``, oldest first, a retired branch's own excluded."""
    merges = []
    for record in _log(root, f'{base}..{head}', '--merges', '--reverse', '--format=%H %P%n%B'):
        line, _, message = record.partition('\n')
        sha, *parents = line.split()
        merges.append((sha, parents, message))
    inherited = _retired_history(root, base, [(sha, parents) for sha, parents, _ in merges])
    return tuple(one for one in merges if one[0] not in inherited)


def messages_added(root: Path, base: str, head: str) -> tuple[str, ...]:
    """The message of every commit, merge or not, *head* adds over *base*."""
    return tuple(_log(root, f'{base}..{head}', '--format=%B'))


def _log(root: Path, span: str, *args: str) -> list[str]:
    done = _door.run([_GIT, '-C', str(root), 'log', '-z', *args, span], capture_output=True, check=False,
                     timeout=_GIT_TIMEOUT_S)  # fmt: skip
    if done.returncode:
        msg = f'git log failed: {done.stderr.decode("utf-8", "replace").strip()}'
        raise MergeAuditError(msg)
    return [one for one in done.stdout.decode('utf-8', 'surrogateescape').split('\0') if one]


def _retired_history(root: Path, base: str, merges: Sequence[tuple[str, Sequence[str]]]) -> frozenset[str]:
    """The commits a RETIRE merge brings in only as history: its second parent's side, never its resolution.

    A retire (``-s ours``) keeps its first parent's tree whole, so its second parent's commits reach the head as
    the retired branch's own past -- including any merge that branch made, whose message this PR cannot redo
    without dropping the very sha the retire exists to contain. Recognized by CONTENT (tree equal to the first
    parent's), never by message; the retire merge itself is still judged like any other.
    """
    exempt: set[str] = set()
    trees = _trees(root, {one for sha, parents in merges if len(parents) == _PARENTS for one in (sha, parents[0])})
    for sha, parents in merges:
        if len(parents) != _PARENTS or trees[sha] != trees[parents[0]]:
            continue
        exempt.update(_git_out(root, 'rev-list', parents[1], f'^{parents[0]}', f'^{base}').split())
    return frozenset(exempt)


def _trees(root: Path, commits: Iterable[str]) -> dict[str, str]:
    """The tree of each of *commits*, asked in ONE git process: a long branch adds hundreds of merges."""
    ordered = sorted(commits)
    if not ordered:
        return {}
    said = _git_out(root, 'cat-file', '--batch-check', data=''.join(f'{one}^{{tree}}\n' for one in ordered))
    return {one: line.split()[0] for one, line in zip(ordered, said.splitlines(), strict=True)}


def _git_out(root: Path, *args: str, data: str = '') -> str:
    done = _door.run([_GIT, '-C', str(root), *args], input=data.encode(), capture_output=True, check=False,
                     timeout=_GIT_TIMEOUT_S)  # fmt: skip
    if done.returncode:
        msg = f'git {args[0]} failed: {done.stderr.decode("utf-8", "replace").strip()}'
        raise MergeAuditError(msg)
    return done.stdout.decode('utf-8', 'surrogateescape').strip()


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.mergeresolution <commit-msg-file>`` -- the commit-msg hook; ``1`` refuses."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        emit('merge-resolution: pass exactly the commit message file (git hands it to commit-msg)', err=True)
        return 1
    try:
        message = Path(args[0]).read_text(encoding='utf-8', errors='replace')
        conflicts = pending_conflicts(_toplevel())
    except (MergeAuditError, OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        emit(f'merge-resolution: commit REFUSED -- could not compute the conflicted set: {error}', err=True)
        return 1
    problems = undeclared(conflicts, message)
    if not problems:
        return 0
    lines = [
        'merge-resolution: commit REFUSED -- a conflicted file is not declared with how it was resolved.',
        *(f'merge-resolution:   {line}' for line in problems),
        # the Remedy line is the one a summarizer keeps (netverb quotes Remedy/Door lines), so it carries the classes
        (
            f'merge-resolution: Remedy: one line per conflicted file, `<path>: <class> -- <why>` with <class> one of '
            f'{_CLASSES_SAID}, written into MERGE_MSG (git rev-parse --git-path MERGE_MSG) so a later abort keeps '
            'them, then: git commit --no-edit'
        ),
    ]
    if FREEZE_FILE in conflicts:
        lines.append(FROZEN_DOOR)
    if lines_to_paste := paste(conflicts, message):
        lines += [PASTE_HEADER, *lines_to_paste]
    emit('\n'.join(lines), err=True)
    return 1


def _toplevel() -> Path:
    argv = [_GIT, 'rev-parse', '--show-toplevel']
    done = _door.run(argv, capture_output=True, text=True, encoding='utf-8', check=True, timeout=_GIT_TIMEOUT_S)
    return Path(done.stdout.strip())


if __name__ == '__main__':
    raise SystemExit(main())
