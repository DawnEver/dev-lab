"""A break-glass merge says ``merged`` on its PR only once the re-read target branch holds the head.

A consumer repo's thread carried 25 ``merged`` comments for heads its integration branch never took: the comment
went out before the merge, and a refused merge left it standing. Each refusal and failure here is PLANTED.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from _branch_repos import advance, clone_pair
from _ops_fixtures import config
from test_ops_breakglass import HEAD, TIP, FakeForge, Host

from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgemergecall import MergeRefused
from dev_lab.dev.netverb import Report
from dev_lab.ops.breakglass import BreakglassRefused
from dev_lab.ops.breakglassforge import contains
from dev_lab.ops.breakglassrecord import CLAIM, judged

_CONFLICT = 'it conflicts with integrate/main in a.py: merge integrate/main into the branch and push it'


@dataclass
class PlantedForge(FakeForge):
    """An integration branch holding *holds*, each planted way to fail.

    A merge adds its head unless ``lands`` is false (a forge that answers the merge yet whose branch never takes it);
    ``merge_fails`` plants a merge call that raises, ``ref_unread`` a branch that cannot be re-read.
    """

    holds: set[str] = field(default_factory=set[str])
    lands: bool = True
    merge_fails: Exception | None = None
    ref_unread: str = ''

    def merge(self, number: int, *, head: str, message: str) -> str:
        self.calls.append(('merge', number, message))
        if self.merge_fails is not None:
            raise self.merge_fails
        if self.lands:
            self.holds.add(head)
        return ''

    def contains(self, branch: str, sha: str) -> tuple[str, bool]:
        if self.ref_unread:
            raise OSError(self.ref_unread)
        self.calls.append(('contains', 0, f'{branch}@{sha}'))
        return TIP, sha in self.holds


@dataclass
class PlantedHost(Host):
    forge: PlantedForge = field(default_factory=PlantedForge)


@pytest.fixture
def host(tmp_path: Path) -> PlantedHost:
    return PlantedHost(config(tmp_path, [], extra='wave_ceiling = "4 h"'))


def _comments(host: PlantedHost) -> list[str]:
    return [str(call[2]) for call in host.forge.calls if call[0] == 'comment']


def _outcomes(host: PlantedHost) -> list[str]:
    assert host.config.breakglass is not None
    lines = Path(host.config.breakglass.log).read_text(encoding='utf-8').splitlines()
    return [str(json.loads(line)['outcome']) for line in lines]


def _refused() -> MergeRefused:
    return MergeRefused(_CONFLICT, ForgeCallFailed(Report(('POST', '/pulls/7/merge'), (), 1)))


def test_a_landed_merge_is_said_after_the_merge_naming_the_tip_that_holds_it(host: PlantedHost) -> None:
    host.open()
    assert host.merge().startswith('merged ')
    [said] = _comments(host)
    assert CLAIM.search(said), 'the one reading of a merged claim reads it'
    assert f'(integrate/main at {TIP[:12]})' in said
    assert [call[0] for call in host.forge.calls] == ['merge', 'contains', 'comment', 'folds']


def test_a_refused_merge_says_not_merged_with_its_cause_and_records_nothing(host: PlantedHost) -> None:
    """PLANTED: the 2026-12-02 case -- a head conflicting with the base, refused by the forge's merge."""
    host.forge.merge_fails = _refused()
    host.open()
    with pytest.raises(BreakglassRefused, match='conflicts with integrate/main'):
        host.merge()
    [said] = _comments(host)
    assert not CLAIM.search(said), 'no merged claim for a merge that did not land'
    assert f'of {HEAD[:12]} into integrate/main NOT MERGED: {_CONFLICT}' in said
    assert 'merged' not in _outcomes(host)
    assert '0 merge(s)' in host.ask('status')


def test_a_merge_the_forge_answered_but_the_branch_does_not_hold_is_not_merged(host: PlantedHost) -> None:
    """PLANTED: the forge says yes, the re-read ref says no -- the ref is the judge."""
    host.forge.lands = False
    host.open()
    with pytest.raises(BreakglassRefused, match=f'does not hold {HEAD[:12]}'):
        host.merge()
    [said] = _comments(host)
    assert 'NOT MERGED: the forge answered the merge, but integrate/main at' in said
    assert 'merged' not in _outcomes(host)


def test_a_failed_merge_call_is_re_raised_as_itself_after_saying_not_merged(host: PlantedHost) -> None:
    host.forge.merge_fails = ForgeCallFailed(Report(('POST', '/pulls/7/merge'), (), 1))
    host.open()
    with pytest.raises(ForgeCallFailed):
        host.merge()
    [said] = _comments(host)
    assert ' NOT MERGED: ' in said
    assert not CLAIM.search(said)


def test_a_failed_merge_call_whose_head_landed_is_merged(host: PlantedHost) -> None:
    """The other side: the answer was lost, but the branch holds the head -- merged, and the wave records it."""
    host.forge.merge_fails = ForgeCallFailed(Report(('POST', '/pulls/7/merge'), (), 1))
    host.forge.holds.add(HEAD)
    host.open()
    assert host.merge().startswith('merged ')
    [said] = _comments(host)
    assert CLAIM.search(said)
    assert '1 merge(s)' in host.ask('status')


def test_a_branch_that_cannot_be_re_read_confirms_nothing(host: PlantedHost) -> None:
    host.forge.ref_unread = 'fetching integrate/main failed: timed out'
    host.open()
    with pytest.raises(BreakglassRefused, match='could not be re-read'):
        host.merge()
    [said] = _comments(host)
    assert 'NOT MERGED: integrate/main could not be re-read to confirm it (fetching integrate/main failed' in said


def test_a_comment_that_fails_after_a_landed_merge_never_loses_the_merge(host: PlantedHost) -> None:
    def failing(number: int, body: str) -> None:
        raise ForgeCallFailed(Report(('POST', f'/issues/{number}/comments', body[:10]), (), 1))

    host.forge.comment = failing  # type: ignore[method-assign]
    host.open()
    assert 'its PR comment failed' in host.merge()
    assert 'merged' in _outcomes(host)
    assert '1 merge(s)' in host.ask('status')


@pytest.mark.parametrize(
    'body',
    [
        'BREAK-GLASS merge (wave 20261202T114858Z) of 97ad190048fb into integrate/main, merged. Reason: r',
        'BREAK-GLASS merge (wave W) of 3ad0d34cbc5e into integrate/main, merged red (tests/cargo). Reason',
        'BREAK-GLASS merge (wave W) of 6e4442e6e18c into integrate/main, merged untested. Reason: r',
    ],
)
def test_the_claim_reads_every_merged_label(body: str) -> None:
    assert CLAIM.search(body)


@pytest.mark.parametrize(
    'body',
    [
        'BREAK-GLASS merge (wave W) of 6e4442e6e18c into integrate/main NOT MERGED: it conflicts',
        'a reply quoting it: > BREAK-GLASS merge (wave W) of 6e4442e6e18c into integrate/main, merged',
    ],
)
def test_the_claim_never_reads_a_not_merged_or_a_quote(body: str) -> None:
    assert not CLAIM.search(body)


def test_judged_prefers_the_ref_over_the_answer() -> None:
    def holding(_branch: str, sha: str) -> tuple[str, bool]:
        return TIP, sha == HEAD

    assert judged(holding, 'integrate/main', HEAD, ValueError('lost answer')) == (TIP, '')
    assert judged(holding, 'integrate/main', 'b' * 40, ValueError('refused: conflict\ntrace')) == (
        TIP,
        'refused: conflict',
    )


def test_contains_re_reads_the_remote_branch_against_a_real_bare_repository(tmp_path: Path) -> None:
    """PLANTED both ways: an integration commit is held, a pushed side commit and an unknown sha are not."""
    bare, work = clone_pair(tmp_path)
    url = bare.as_uri()
    first = advance(work, 'integrate/main', 'i1.txt', 'i\n')
    stray = advance(work, 'side', 'stray.txt', 's\n')
    tip = advance(work, 'integrate/main', 'i2.txt', 'i2\n')
    assert contains(url, '', 'integrate/main', first) == (tip, True)
    assert contains(url, '', 'integrate/main', stray) == (tip, False)
    assert contains(url, '', 'integrate/main', 'f' * 40) == (tip, False)
    with pytest.raises(OSError, match='fetching nowhere failed'):
        contains(url, '', 'nowhere', first)


def test_a_refusal_is_said_once_per_head_and_cause_while_each_attempt_is_logged(host: PlantedHost) -> None:
    """PLANTED: the wave tick re-tried a conflicting PR every 5 min and posted the SAME NOT MERGED six times."""
    host.forge.merge_fails = _refused()
    host.open()
    for _ in range(3):
        with pytest.raises(BreakglassRefused, match='conflicts with integrate/main'):
            host.merge()
    assert len(_comments(host)) == 1, 'the same head and cause is said once'
    assert sum('conflicts with integrate/main' in outcome for outcome in _outcomes(host)) == 3
    host.forge.merge_fails = MergeRefused('another cause', ForgeCallFailed(Report(('POST', '/x'), (), 1)))
    with pytest.raises(BreakglassRefused, match='another cause'):
        host.merge()
    assert len(_comments(host)) == 2, 'a new cause is said'
