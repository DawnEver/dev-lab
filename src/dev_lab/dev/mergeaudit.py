"""A MERGE MAY NOT LOSE OR REWRITE A TEST IN SILENCE -- the three-way audit at test granularity.

THE PREMISE. The tests ARE the feature inventory: every registry, verb set and capability table a
consumer cares about is pinned by one. So a merge can drop a feature past every gate in exactly one
way -- the conflict resolution deletes or rewrites the test that would have caught it, and the gate
then runs green against the weakened specification. A second hand-written feature list would be a
second source of truth that goes stale; this module reads the one that already exists.

THE RULE. For a merge ``M`` of parents ``O`` and ``T`` over base ``B``, each test's EXPECTED body is
what git's own three-way rule gives: ``O == B`` takes ``T``, ``T == B`` takes ``O``, equal changes
take that change, and different changes have no expectation. The base only REFINES the parents: it is
what tells a side's deliberate deletion or edit from a resolution that dropped or reverted it. A
criss-cross (several merge bases, the normal shape of a downstream integration) is audited the same
way, per test: bases that agree on a test give it that base, bases that disagree give it none, and a
test with no base expects a body only where both parents hold the same one. A test whose body in ``M`` is not the
expectation is a :class:`Deviation`:

* :data:`LOST` -- expected present, absent in ``M``;
* :data:`ALTERED` -- ``M`` holds a body (or a presence) the clean merge would not;
* :data:`CONFLICTED` -- both sides changed it differently; whatever ``M`` holds was a human choice.

Every deviation must be NAMED in the merge commit by a trailer line carrying a reason, and a line
naming a deviation the merge does not hold is refused too -- an over-claiming ledger is a ledger
nobody can read. A clean merge needs no line at all.

IDENTITY IS THE NAME, NOT THE PATH: a test keyed ``Class::test_x`` survives an upstream split of its
file. A name defined twice anywhere in the four trees is keyed ``path::name`` everywhere instead, so
the key set is one function of the inputs. A body is fingerprinted with docstrings stripped and
comments gone (``ast`` drops them): prose is not specification.

A RUST TEST IS AUDITED BY ITS PRESENCE: every ``#[test]`` function of every ``*.rs`` file, wherever it lives (Rust
keeps its tests beside the code, not under a test root). No Rust parser is at hand, so its body is not compared: a
Rust test is LOST or brought back, never ALTERED. Added when a sync merge dropped reviewed Rust code and its tests and
this audit, reading Python alone, passed it (measured 2026-12-22).

WHEN IT RUNS: AT COMMIT, ON THE ONE MERGE BEING COMMITTED. A merge's deviations are a fact about
that merge, known the moment it is recorded, so :func:`main` is the ``commit-msg`` hook (the family
base's ``merge-audit`` row): while ``MERGE_HEAD`` exists it audits the INDEX against HEAD and
MERGE_HEAD and refuses the commit with the unnamed list and the remedy; any other commit costs one
file check. The merge decision asks again for every merge a PR adds (:mod:`dev_lab.dev.mergeloss`): a hook can be
missing or older than the rule. Push admission does no audit (user ruling 2026-10-10: a push must never block
development -- auditing 152 unpublished merges held one for over twenty minutes).

WHAT THIS DOES NOT SEE, stated so nobody reads it as more: a fixture or helper that changed under an
unchanged test body. That change still runs under the gate; what is audited here is the
specification the gate is held to.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.blobfetch import fetch_blobs, is_partial, missing
from dev_lab.dev.breakglass import BREAK_GLASS, empty_reason
from dev_lab.dev.forge import _GIT
from dev_lab.dev.indextree import IndexTreeError, index_tree
from dev_lab.dev.lanepolicy import policy_at
from dev_lab.dev.rangebase import NoMergeBaseError, merge_bases
from dev_lab.dev.testsource import MergeAuditError, is_test_file, keyed, tests_in

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

__all__ = [
    'ALTERED',
    'CONFLICTED',
    'LOST',
    'TRAILER',
    'AuditReadError',
    'Deviation',
    'MergeAuditError',
    'Read',
    'audit',
    'batch_timeout',
    'classify',
    'common_base',
    'judge',
    'losses_named',
    'main',
    'pending',
    'pending_parents',
    'rows_of',
    'suspects',
    'unnamed',
]

LOST: Final = 'LOST'
ALTERED: Final = 'ALTERED'
CONFLICTED: Final = 'CONFLICTED'
#: The trailer key a merge commit names each deviation under: ``Merge-Audit: <KIND> <test> -- <reason>``.
TRAILER: Final = 'Merge-Audit'
#: The refusal's last header; every line after it is a trailer to paste, ``<reason>`` to fill.
PASTE_HEADER: Final = 'merge-audit: Paste into the message, filling <reason>:'

_LINE: Final = re.compile(
    rf'^{TRAILER}:\s*(?P<kind>[A-Z]+)\s+(?P<test>\S+)(?:\s+--\s*(?P<reason>\S.*))?$', re.MULTILINE
)
_GIT_TIMEOUT_S: Final = 120
#: A ``cat-file --batch`` read's budget per object on top of :data:`_GIT_TIMEOUT_S`. Measured 2026-11-04: 6,561 local
#: blobs (49.9 MB, acme-consumer ``tests/`` at a 1,235-commit-ahead PR) read in 0.66 s warm, 10.7 s cold -- 1.6 ms
#: each at worst; 20 ms is a 12x margin that still bounds a read gone lazy (a round trip per object) by its count.
_BATCH_S_PER_OBJECT: Final = 0.02
#: The base of a test the merge bases disagree on: equal to no parent body, so only equal parents expect one.
#: The seconds the list of files between two commits may take.
_DIFF_S_PER_PAIR: Final = 3.0
_NO_BASE: Final = '<merge bases disagree>'
#: A two-parent merge is the one shape the rule is about; an octopus is refused, one lane at a time.
_PARENTS: Final = 2


class AuditReadError(MergeAuditError):
    """The audit's OWN read (``git cat-file --batch``) failed twice: the cause is the audit, not the merge."""


#: The refusal when the audit's own read failed after its one retry: it names the audit as the cause and the door.
READ_FAILED: Final = (
    'merge-audit: commit REFUSED -- the audit could not read the test blobs it judges (its own git read failed '
    'twice; this says nothing about your merge): {error}\n'
    'merge-audit: Door: rerun the commit (`git commit` again); if it fails the same way, the error above names '
    'what git could not read.'
)


@dataclass(frozen=True, order=True)
class Deviation:
    """One test the merge holds differently from a clean three-way merge."""

    kind: str
    test: str


def common_base(bases: Sequence[Mapping[str, str]]) -> dict[str, str]:
    """One base from several: a test keeps the body every base agrees on, else :data:`_NO_BASE`.

    A test some bases hold and others lack is a disagreement too; no base at all is the empty mapping.
    """
    merged: dict[str, str] = {}
    for test in {t for b in bases for t in b}:
        bodies = {b.get(test) for b in bases}
        body = bodies.pop() if len(bodies) == 1 else None
        merged[test] = body or _NO_BASE
    return merged


def classify(
    base: Mapping[str, str], ours: Mapping[str, str], theirs: Mapping[str, str], merged: Mapping[str, str]
) -> tuple[Deviation, ...]:
    """Every test *merged* holds differently from the clean three-way merge of the other three."""
    found: set[Deviation] = set()
    for test in {*base, *ours, *theirs, *merged}:
        b, o, t, m = base.get(test), ours.get(test), theirs.get(test), merged.get(test)
        if o == b:
            expected = t
        elif t in (b, o):
            expected = o
        else:
            found.add(Deviation(CONFLICTED, test))
            continue
        if m == expected:
            continue
        found.add(Deviation(LOST if m is None else ALTERED, test))
    return tuple(sorted(found))


def unnamed(found: Sequence[Deviation], message: str) -> tuple[str, ...]:
    """What the ledger in *message* fails to say about *found*; empty when every line matches."""
    named = {Deviation(m['kind'], m['test']) for m in _LINE.finditer(message) if m['reason']}
    problems = [
        f'{d.kind} {d.test}: not named -- add `{TRAILER}: {d.kind} {d.test} -- <reason>`'
        for d in sorted(set(found) - named)
    ]
    problems += [
        f'{d.kind} {d.test}: named, but the merge holds no such deviation -- delete the line'
        for d in sorted(named - set(found))
    ]
    return tuple(problems)


def losses_named(message: str) -> frozenset[str]:
    """The tests *message* names LOST with a reason."""
    return frozenset(m['test'] for m in _LINE.finditer(message) if m['kind'] == LOST and m['reason'])


def paste(found: Sequence[Deviation], message: str) -> tuple[str, ...]:
    """The trailer, pre-filled with its kind and test, for each of *found* that *message* does not name."""
    named = {Deviation(m['kind'], m['test']) for m in _LINE.finditer(message) if m['reason']}
    return tuple(f'{TRAILER}: {d.kind} {d.test} -- <reason>' for d in sorted(set(found) - named))


def suspects(root: Path, merges: Sequence[tuple[str, Sequence[str]]], tests: Collection[str]) -> frozenset[str]:
    """The *merges* (sha, its two parents) that can have dropped one of *tests*; every other one cannot.

    A merge drops a test (:func:`classify`, :data:`LOST`) that both parents hold, or that one holds and their base does
    not. One the base holds and the other parent lacks was removed by a commit there, and the merge only follows it.
    Each question is one git process over all merges, so a branch of hundreds costs one judgment for each merge that
    can have lost the test (measured 2026-12-24: 351 merges at 2.4 s each held a landing 14 minutes).
    """
    if not merges or not tests:
        return frozenset()
    pairs = [(parent, sha) for sha, parents in merges for parent in parents]
    defines: dict[str, set[str]] = {}
    gone = dict(zip(pairs, _left_out(root, pairs, tests, defines), strict=True))
    found: set[str] = set()
    asked: list[tuple[str, str, str, set[str]]] = []
    for sha, (ours, theirs) in merges:
        mine, other = gone[ours, sha], gone[theirs, sha]
        if mine & other:
            found.add(sha)
            continue
        for lacking, names in ((theirs, mine), (ours, other)):
            if names:
                asked += [(sha, base, lacking, names) for base in merge_bases(root, ours, theirs)]
    before = _left_out(root, [(base, lacking) for _, base, lacking, _ in asked], tests, defines)
    return frozenset(found | {sha for (sha, *_, names), held in zip(asked, before, strict=True) if names - held})


def _left_out(
    root: Path, pairs: Sequence[tuple[str, str]], tests: Collection[str], defines: dict[str, set[str]]
) -> list[set[str]]:
    """For each (one, other) commit of *pairs*: which of *tests* the files *one* holds and *other* does not define.

    *defines* keeps which of them each blob read so far defines.
    """
    if not pairs:
        return []
    out = _git(root, 'diff-tree', '--stdin', '--always', '-r', '-z', '--no-renames', '--', '*.py', '*.rs',
               data=''.join(f'{other} {one}\n' for one, other in pairs).encode(),
               timeout=_GIT_TIMEOUT_S + _DIFF_S_PER_PAIR * len(pairs))  # fmt: skip
    sides: list[tuple[set[str], set[str]]] = []  # the blobs only the one holds, and those only the other
    paths: dict[str, str] = {}
    fields = iter(out.decode('utf-8', 'surrogateescape').split('\0'))
    for field_ in fields:
        if field_.startswith(':'):  # `:<old mode> <new mode> <old oid> <new oid> <status>`, then the path
            old_mode, new_mode, old, new, _ = field_[1:].split()
            if not is_test_file(path := next(fields)):
                continue
            for mode, oid, side in ((old_mode, old, 0), (new_mode, new, 1)):
                if mode.startswith(('100', '120')):  # 000000: the file is not there on that side
                    sides[-1][side].add(oid)
                    paths[oid] = path
        elif field_.strip():  # `--always`: every pair says its commit, a pair without a difference too
            sides.append((set(), set()))
    unread = paths.keys() - defines.keys()
    _fetch_missing(root, 'the landing', sorted({one for pair in pairs for one in pair}), unread)
    words = [re.split(r'::|\.', test)[-1].encode() for test in tests]
    for oid, source in _blob_bytes(root, unread).items():
        named = any(word in source for word in words)
        defines[oid] = {name for name, _ in tests_in(paths[oid], source)} & set(tests) if named else set()

    def defined(blobs: Collection[str]) -> set[str]:
        return {name for oid in blobs for name in defines[oid]}

    return [defined(one) - defined(other) for one, other in sides]


def batch_timeout(objects: int) -> float:
    """The seconds a ``cat-file --batch`` of *objects* may take: bounded by the work, never one constant."""
    return _GIT_TIMEOUT_S + objects * _BATCH_S_PER_OBJECT


def _git(root: Path, *args: str, data: bytes | None = None, timeout: float = _GIT_TIMEOUT_S) -> bytes:
    try:
        done = _door.run([_GIT, '-C', str(root), *args], input=data, capture_output=True, check=False, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        msg = f'git {" ".join(args)} timed out after {timeout:.0f} s'
        raise MergeAuditError(msg) from error
    if done.returncode != 0:
        msg = f'git {" ".join(args)} failed: {done.stderr.decode("utf-8", "replace").strip()}'
        raise MergeAuditError(msg)
    return done.stdout


def _test_blobs(root: Path, sha: str, roots: Sequence[str]) -> dict[str, str]:
    """The blob id of every Python test file of *sha* under *roots* and of every Rust file, by path."""
    under = tuple(f'{PurePosixPath(one)}/' for one in roots)
    everywhere = './' in under
    blobs: dict[str, str] = {}
    for entry in _git(root, 'ls-tree', '-r', '-z', sha).decode('utf-8', 'surrogateescape').split('\0'):
        meta, _, path = entry.partition('\t')
        if not path.endswith('.rs') and not (path.endswith('.py') and (everywhere or path.startswith(under))):
            continue
        if meta.startswith(('100', '120')) and is_test_file(path):
            blobs[path] = meta.split()[2]
    return blobs


def _blob_bytes(root: Path, oids: set[str]) -> dict[str, bytes]:
    """The bytes of each of *oids*, read ONCE in one ``cat-file --batch`` timed by :func:`batch_timeout`.

    The audit's four-plus trees share nearly every test blob, so the distinct ids are the work, not the trees.
    A partial clone fetched them first (:func:`_fetch_missing`).
    """
    if not oids:
        return {}
    ordered = sorted(oids)
    failure: Exception | None = None
    for _attempt in range(2):  # a failed read is retried once, then named as the audit's own failure
        try:
            out = _git(
                root, 'cat-file', '--batch', data=''.join(f'{oid}\n' for oid in ordered).encode(),
                timeout=batch_timeout(len(ordered)),
            )  # fmt: skip
            return _parsed(ordered, out)
        except (MergeAuditError, ValueError, IndexError) as error:
            failure = error
    msg = f'git cat-file --batch of {len(ordered)} blob(s): {failure}'
    raise AuditReadError(msg) from failure


def _parsed(ordered: Sequence[str], out: bytes) -> dict[str, bytes]:
    """Split one ``cat-file --batch`` answer into the bytes of each of *ordered*; ``ValueError`` when malformed."""
    contents: dict[str, bytes] = {}
    cursor = 0
    for oid in ordered:  # `--batch` answers in request order: `<oid> blob <size>\n<bytes>\n`
        header_end = out.index(b'\n', cursor)
        size = int(out[cursor:header_end].split()[2])
        contents[oid] = out[header_end + 1 : header_end + 1 + size]
        cursor = header_end + 1 + size + 1
    return contents


def _fetch_missing(root: Path, merge: str, shas: Sequence[str], wanted: set[str]) -> None:
    """Fetch the *wanted* blobs a partial clone lacks in one request, else ``cat-file`` fetches each lazily.

    Only the MISSING ones are asked for: a hand-resolved merge's blob exists locally alone, and a forge refuses a
    want it does not hold. A failed fetch is the audit's refusal, never a crash past its callers.
    """
    try:
        if is_partial(root):
            fetch_blobs(root, wanted & missing(root, shas))
    except OSError as error:
        msg = f'{merge}: could not fetch the test blobs the audit reads -- {error}'
        raise MergeAuditError(msg) from error


def audit(root: Path, merge: str, *, roots: Sequence[str], read: Read | None = None) -> tuple[Deviation, ...]:
    """The deviations of the two-parent merge commit *merge*, reading test files under *roots*."""
    parents = _git(root, 'rev-list', '--parents', '-n', '1', merge).decode().split()[1:]
    return _audit(root, merge, parents, merge, roots=roots, read=read)


def pending_parents(root: Path) -> list[str] | None:
    """HEAD plus every ``MERGE_HEAD`` while a merge is being committed, else ``None``."""
    merge_head = root / _git(root, 'rev-parse', '--git-path', 'MERGE_HEAD').decode().strip()
    if not merge_head.is_file():
        return None
    head = _git(root, 'rev-parse', 'HEAD').decode().strip()
    return [head, *merge_head.read_text(encoding='utf-8').split()]


@dataclass(frozen=True)
class Read:
    """What one judgment has read so far: the merges of one branch share nearly every blob and many trees."""

    #: The tests each blob defines.
    tests: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    #: The test files of each commit or tree, by path.
    trees: dict[str, dict[str, str]] = field(default_factory=dict)


def rows_of(
    root: Path, label: str, shas: Sequence[str], *, roots: Sequence[str], read: Read | None = None
) -> list[list[tuple[str, str, str]]]:
    """``(path, test, fingerprint)`` of every test in each of *shas* (commits or trees), one list per sha.

    *read* keeps what was read across calls.
    """
    read = Read() if read is None else read
    for sha in shas:
        if sha not in read.trees:
            read.trees[sha] = _test_blobs(root, sha, roots)
    trees = [read.trees[sha] for sha in shas]
    new = {oid: path for tree in trees for path, oid in tree.items() if oid not in read.tests}
    _fetch_missing(root, label, shas, set(new))
    for oid, source in _blob_bytes(root, set(new)).items():
        read.tests[oid] = tests_in(new[oid], source)
    return [[(path, name, fp) for path in sorted(tree) for name, fp in read.tests[tree[path]]] for tree in trees]


def _audit(
    root: Path,
    merge: str,
    parents: Sequence[str],
    merged: str,
    *,
    roots: Sequence[str],
    read: Read | None = None,
) -> tuple[Deviation, ...]:
    """The deviations of *merged* (a commit or a tree) as the merge of *parents*; *merge* labels refusals."""
    if len(parents) != _PARENTS:
        msg = f'{merge}: {len(parents)} parents -- the audit judges a two-parent merge; merge lanes one at a time'
        raise MergeAuditError(msg)
    if not roots:  # `test_roots = []` DECLARES no tests (a config-only repo gated by its merge_checks): nothing to lose
        return ()
    try:
        bases = merge_bases(root, *parents)
    except NoMergeBaseError as error:
        msg = f'{merge}: {error}'
        raise MergeAuditError(msg) from error
    rows = rows_of(root, merge, (*parents, merged, *bases), roots=roots, read=read)
    if not any(rows):
        msg = f'{merge}: no test under {list(roots)} in any of its trees -- a vacuous audit is refused'
        raise MergeAuditError(msg)
    counts = [Counter(name for _, name, _ in r) for r in rows]
    shared = {name for c in counts for name, n in c.items() if n > 1}
    ours, theirs, result, *based = (keyed(r, shared) for r in rows)
    return classify(common_base(based), ours, theirs, result)


def pending(root: Path, message: str) -> tuple[str, ...]:
    """What *message* fails to name about the merge being committed in *root*; empty for a non-merge.

    The merged tree is the INDEX (:func:`dev_lab.dev.indextree.index_tree`, never taking ``index.lock``) -- exactly
    what the commit will record -- and the test
    roots are the ones THAT tree declares (:func:`dev_lab.dev.lanepolicy.policy_at`), never the working
    tree's. A non-merge reads no declaration at all: only a merge in progress is judged.
    """
    return unnamed(pending_deviations(root), message)


def pending_deviations(root: Path) -> tuple[Deviation, ...]:
    """The deviations of the merge being committed in *root* (its INDEX, its own test roots); empty for a non-merge."""
    parents = pending_parents(root)
    if parents is None:
        return ()
    try:
        tree = index_tree(root)  # a scratch copy: `git write-tree` on the real index takes index.lock
    except IndexTreeError as error:
        raise MergeAuditError(str(error)) from error
    try:
        roots = policy_at(root, tree).test_roots
    except ValueError as error:
        raise MergeAuditError(str(error)) from error
    return _audit(root, 'the merge being committed', parents, tree, roots=roots)


def judge(
    root: Path, parents: Sequence[str], merged: str, message: str, *, roots: Sequence[str], label: str = ''
) -> tuple[str, ...]:
    """What *message* fails to name about *merged* (a commit or a tree) as the merge of *parents*.

    The ONE judgment: the commit-msg hook (:func:`pending`), the forge's merge of a pull request
    (:mod:`dev_lab.dev.forgemerge`) and the integration branch's push guard
    (:mod:`dev_lab.dev.sessionbranch`) all call it.
    """
    return unnamed(_audit(root, label or merged, parents, merged, roots=roots), message)


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.mergeaudit <commit-msg-file>`` -- the commit-msg hook; ``1`` refuses."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        emit('merge-audit: pass exactly the commit message file (git hands it to commit-msg)', err=True)
        return 1
    message = ''
    try:
        root = Path(_git(Path.cwd(), 'rev-parse', '--show-toplevel').decode().strip())
        message = Path(args[0]).read_text(encoding='utf-8', errors='replace')
        if empty_reason(message):
            emit(f'merge-audit: commit REFUSED -- a {BREAK_GLASS}: trailer must name its reason', err=True)
            return 1
        found = pending_deviations(root)
        # a plain commit may name what an EARLIER merge lost: the exit of a landing refusal (dev_lab.dev.mergeloss)
        problems = unnamed(found, message) if pending_parents(root) is not None else ()
    except AuditReadError as error:
        emit(READ_FAILED.format(error=error), err=True)
        return 1
    except (MergeAuditError, OSError) as error:
        found, problems = (), (str(error),)
    if not problems:
        return 0
    remedy = (
        'merge-audit: Remedy: restore what the resolution dropped, or name each deviation in the message as '
        f'`{TRAILER}: <KIND> <test> -- <reason>` and commit again.'
    )
    lines = [
        'merge-audit: commit REFUSED -- this merge lost or rewrote tests without naming them.',
        *(f'merge-audit:   {line}' for line in problems),
        remedy,
    ]
    if lines_to_paste := paste(found, message):
        lines += [PASTE_HEADER, *lines_to_paste]
    emit('\n'.join(lines), err=True)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
