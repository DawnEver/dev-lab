"""SUPERSEDED-BRANCHES-PRUNED (user ruling D217, 2026-12-13): a branch a landed re-land replaced goes without words.

A re-land -- content re-done on today's code in a new PR -- names each branch it replaces on a body line
``Supersedes: <branch>`` (exact name, one a line). Once that PR is MERGED, the landed sweep
(:mod:`dev_lab.dev._branch_sweep`) and the landing cleanup (:mod:`dev_lab.dev.landingfolds`) judge the branch landed
(:func:`superseded`), and its delete passes the pre-push ``lossless-delete`` row by a one-shot
:func:`~dev_lab.dev.deletejudge.grant` (:func:`push_verdict`); the record names ``superseded by #N``. A line on an
unmerged PR supersedes nothing, an open PR head and a rescue branch are never taken here, and every other unlanded
branch still needs the user's words (MERGE-OR-DELETE). Its sibling fact, every patch already on the trunk, is
:func:`dev_lab.dev.deletejudge.patch_landed`.

SUPERSEDED BY REIMPLEMENTATION (D217's second road): a branch whose capability integration re-did in different code
has no ``Supersedes:`` PR to name it, so :func:`delete_reimplemented` (``branchprune delete <b> --superseded-by
<commit> --evidence "<file>:<line> <tests/x.py::test_y>; ..."``) deletes it without the user's words only on proof:
the commit is contained in integration, every source file the branch's own commits touched that exists at that
commit is named by an evidence item carrying at least one test id, every named line and test exists at that commit,
and the branch is no open PR head. The delete is recorded as one :data:`REIMPLEMENTED_EVENT` line and a ``pruned``
alarm naming the head sha, the superseding commit and the evidence, so the deleted head stays findable.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev.branchdelete import push_delete
from dev_lab.dev.checkout import git_out
from dev_lab.dev.deletejudge import ORIGIN, Verdict, grant, judge
from dev_lab.dev.forgealarm import PRUNED, Alarm, sound
from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.lanepolicy import load_policy

if TYPE_CHECKING:
    from dev_lab.dev._forge_records import PullRequest
    from dev_lab.dev.forgework import Client

__all__ = [
    'LANDED',
    'REIMPLEMENTED_EVENT',
    'delete_reimplemented',
    'evidence_problems',
    'push_verdict',
    'superseded',
    'superseded_by',
    'supersedes_list',
]

#: The ``event`` of the one structured line each delete superseded by a reimplementation writes.
REIMPLEMENTED_EVENT: Final = 'lab_commons.forge.branch-superseded'
#: One evidence item: ``<file>:<line>`` then one or more ``<tests/...py>::<test>`` ids.
_ITEM: Final = re.compile(r'^(?P<file>[^\s:]+):(?P<line>\d+)(?P<tests>(?:\s+[^\s:]+::\w+)+)$')
_TEST: Final = re.compile(r'(?P<file>[^\s:]+)::(?P<name>\w+)')

#: The verdict class a superseded branch is counted under in the sweep's summary (not a record kind).
LANDED: Final = 'landed (superseded)'
#: A ``Supersedes: <branch>`` body line, one branch a line; horizontal space only, so an empty line names nothing.
_SUPERSEDES: Final = re.compile(
    r'^[^\S\n]*supersedes[^\S\n]*:[^\S\n]*(?P<branch>\S+)[^\S\n]*$', re.IGNORECASE | re.MULTILINE
)


def supersedes_list(body: str) -> frozenset[str]:
    """The branches a PR *body* names on its ``Supersedes: <branch>`` lines (exact names; none: the empty set)."""
    return frozenset(found['branch'] for found in _SUPERSEDES.finditer(body or ''))


def superseded_by(closed: Iterable[PullRequest]) -> dict[str, int]:
    """``{branch: the newest MERGED PR of *closed* whose body supersedes it}``."""
    merged = sorted((pr for pr in closed if pr.merged), key=lambda pr: pr.number)
    return {name: pr.number for pr in merged for name in supersedes_list(pr.body)}


def superseded(
    root: Path, name: str, by: Mapping[str, int], opened: Collection[str]
) -> tuple[str, str, Verdict] | None:
    """``(LANDED, '', verdict)`` when a merged PR of *by* supersedes origin's *name*; ``None`` otherwise.

    Never an open PR head (*opened*), a rescue branch (D533) or a branch this clone does not hold.
    """
    number = by.get(name)
    if number is None or name in opened or 'rescue' in name.lower():
        return None
    sha = (git_out(root, 'rev-parse', '--verify', '--quiet', f'{ORIGIN}{name}^{{commit}}') or '').strip()
    return (LANDED, '', Verdict(name, sha, container=f'superseded by #{number}', superseded=number)) if sha else None


def push_verdict(root: Path, found: Verdict, push: Callable[[Path, str, str], str]) -> str:
    """*push* the delete of judged *found*; a superseded branch's under a one-shot grant for exactly its sha."""
    if not found.superseded:
        return push(root, found.branch, found.sha)
    with grant(root, found.branch, found.sha):
        return push(root, found.branch, found.sha)


def _is_test(path: str) -> bool:
    return path.startswith('tests/') or path.rpartition('/')[2].startswith('test_')


def evidence_problems(root: Path, sha: str, commit: str, integration: str, evidence: str) -> list[str]:
    """What fails the proof that *commit* on *integration* reimplements origin's branch at *sha*; ``[]``: proven."""
    if git_out(root, 'merge-base', '--is-ancestor', commit, f'{ORIGIN}{integration}') is None:
        return [f'{commit[:12]} is not contained in {integration}']
    items = [one.strip() for one in evidence.split(';') if one.strip()]
    if not items:
        return ['--evidence names nothing: give "<file>:<line> <tests/x.py::test_y>" per behavior']
    problems: list[str] = []
    named: set[str] = set()
    for item in items:
        if not (found := _ITEM.match(item)):
            problems.append(f'"{item}" is not "<file>:<line> <tests/x.py::test_y>..."')
            continue
        text = git_out(root, 'show', f'{commit}:{found["file"]}')
        if text is None or int(found['line']) > len(text.splitlines()) or int(found['line']) < 1:
            problems.append(f'{found["file"]}:{found["line"]} is no line at {commit[:12]}')
            continue
        tests = list(_TEST.finditer(found['tests']))
        missing = [t[0] for t in tests if not re.search(rf'^\s*(?:async\s+)?def {t["name"]}\(',
                                                        git_out(root, 'show', f'{commit}:{t["file"]}') or '',
                                                        re.MULTILINE)]  # fmt: skip
        problems.extend(f'test {one} does not exist at {commit[:12]}' for one in missing)
        if not missing:
            named.add(found['file'])
    touched = (git_out(root, 'log', '--format=', '--name-only', sha, '--not', f'{ORIGIN}{integration}') or '').split()
    held = sorted(
        {p for p in touched if not _is_test(p) and git_out(root, 'cat-file', '-e', f'{commit}:{p}') is not None}
    )
    problems.extend(f'{p}: touched by the branch and on {commit[:12]}, but no evidence item names it with a test'
                    for p in held if p not in named)  # fmt: skip
    return problems


def delete_reimplemented(
    root: Path,
    branch: str,
    *,
    commit: str,
    evidence: str,
    client: Client,
    session: str,
    fetch: Callable[[Path], None],
    say: Callable[[str], None],
    push: Callable[[Path, str, str], str] = push_delete,
    alarm: Callable[[Alarm], object] = sound,
) -> int:
    """Delete origin's *branch*, its capability reimplemented by integration's *commit* as *evidence* proves (D217).

    0 deleted and recorded; 1 refused (a protected branch or open PR head, or unproven) or the push failed.
    """
    fetch(root)
    policy = load_policy(root)
    heads = {pr.head: pr.number for pr in pr_list(client)}
    tip = (git_out(root, 'rev-parse', '--verify', '--quiet', f'{ORIGIN}{branch}^{{commit}}') or '').strip()
    found = judge(root, policy, branch, tip, open_heads=heads)
    if found.refused and not found.lost:
        say(found.refused)
        return 1
    full = (git_out(root, 'rev-parse', '--verify', '--quiet', f'{commit}^{{commit}}') or '').strip()
    problems = evidence_problems(root, found.sha, full, policy.integration, evidence) if full else [
        f'{commit} is not a commit this clone holds'
    ]  # fmt: skip
    if problems:
        say(f'{branch}: refused -- not proven superseded by reimplementation (D217): ' + '; '.join(problems))
        return 1
    with grant(root, branch, found.sha):
        why = push(root, branch, found.sha)
    if why:
        say(f'{branch}: the delete failed: {why}')
        return 1
    words = ' '.join(evidence.split())
    record = {'event': REIMPLEMENTED_EVENT, 'ref': branch, 'sha': found.sha, 'superseded_by': full, 'evidence': words}
    say(json.dumps(record | {'session': session or None}))
    body = (
        f'{branch} at {found.sha}, superseded by {full} (reimplemented); evidence: {words}; session {session or "none"}'
    )
    alarm(Alarm(PRUNED, client.forge.repo, f'{branch} deleted (superseded by reimplementation)', body))
    say(f'{branch}: deleted at {found.sha[:12]} -- superseded by {full[:12]} (reimplemented)')
    return 0


__provenance__ = ('original',)
