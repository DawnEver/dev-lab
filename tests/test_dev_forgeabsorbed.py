"""A head taken into an open one gives its cores up once its own request is closed, and never before."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import pytest
from test_dev_forgerun import HERE
from test_dev_forgeschedule_refs import _INTEGRATION, _commit, _git, _publish, _repo, _served

from dev_lab.dev import forgerunstate, forgesupersede
from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev.fetchedrefs import origin_tips
from dev_lab.dev.forgeabsorbed import absorbed_by
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.netverb import Report

if TYPE_CHECKING:
    from pathlib import Path

OLD, NEW, OTHER = 'pr/a/integration-1', 'pr/a/integration-2', 'pr/b/integration'


def _pull(number: int, head: str, sha: str) -> PullRequest:
    return PullRequest(number, 't', 'open', '', 'u', 'me', head, _INTEGRATION, sha)


@pytest.fixture
def batches(tmp_path: Path) -> tuple[Path, str, str]:
    """A checkout whose batch 2 was built upon batch 1; another task's head stands at batch 2's commit too."""
    repo = _repo(tmp_path)
    _publish(repo)
    first = _commit(repo, 'one', '2026-11-30T12:00:00+00:00')
    second = _commit(repo, 'two', '2026-11-30T13:00:00+00:00')
    for ref, sha in ((OLD, first), (NEW, second), (OTHER, second)):
        _git(repo, 'update-ref', f'refs/remotes/origin/{ref}', sha)
    return repo, first, second


@pytest.mark.parametrize(
    ('opened', 'absorbed'),
    [
        ((NEW,), True),
        ((NEW, OLD), False),  # its own request is open: the next batch may be pushed upon it while it is tested
        ((), False),  # the one that holds it asks for nothing
        ((OTHER,), True),  # a batch of another task holds it: the verdict is the batch's
    ],
)
def test_a_head_is_absorbed_by_an_open_head_that_contains_it(
    batches: tuple[Path, str, str], opened: tuple[str, ...], *, absorbed: bool
) -> None:
    repo, first, second = batches
    tips = origin_tips(repo)
    pulls = [_pull(at, head, tips[head]) for at, head in enumerate(opened, 1)]
    assert absorbed_by(repo, OLD, first, tips=tips, pulls=lambda: pulls, integration=_INTEGRATION) == (
        second if absorbed else ''
    )


def test_the_forge_is_asked_only_once_git_found_a_head_that_contains_it(batches: tuple[Path, str, str]) -> None:
    repo, _first, second = batches

    def refused() -> list[PullRequest]:
        pytest.fail('the forge was asked')

    tips = origin_tips(repo)
    assert absorbed_by(repo, NEW, second, tips=tips, pulls=refused, integration=_INTEGRATION) == ''
    assert absorbed_by(repo, 'feat/x', second, tips=tips, pulls=refused, integration=_INTEGRATION) == ''


def test_an_absorbed_head_is_no_candidate(batches: tuple[Path, str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    repo, first, second = batches
    opened = (_pull(1, OLD, first), _pull(2, NEW, second))
    assert OLD in {ref for ref, *_ in _served(repo, monkeypatch, opened)}, 'PLANTED CONTROL: its own request is open'
    assert OLD not in {ref for ref, *_ in _served(repo, monkeypatch, (_pull(2, NEW, second),))}


def test_the_run_of_an_absorbed_head_is_superseded(
    batches: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2027-01-01: a folded batch held two accounts while the one holding its every commit waited behind it."""
    repo, first, second = batches
    monkeypatch.setattr(forgesupersede, 'coalesced', lambda *_a: True)
    monkeypatch.setattr(forgesupersede, 'equivalent', lambda *_a: False)
    run = forgerunstate.Run('https://f/o/r.git', first, OLD, 'base', str(tmp_path / 'out'), HERE.description())
    client = cast('Any', None)
    for pulls, tip in (((_pull(2, NEW, second),), second), ((_pull(1, OLD, first), _pull(2, NEW, second)), '')):
        monkeypatch.setattr(forgesupersede, 'pr_list', lambda _client, pulls=pulls: pulls)
        assert forgesupersede.superseding_tip(repo, run, client, lambda _line: None) == tip


def test_a_numbered_head_lives_by_its_request_and_the_tasks_own_branch_does_not(
    batches: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2027-01-02: two numbered heads' requests were closed and their claims went on holding an account's queue."""
    repo, _first, second = batches
    assert {ref for ref, *_ in _served(repo, monkeypatch)} & {OLD, NEW, OTHER} == {OTHER}
    monkeypatch.setattr(forgesupersede, 'coalesced', lambda *_a: True)
    client = cast('Any', None)

    def tip(ref: str) -> str:
        run = forgerunstate.Run('https://f/o/r.git', second, ref, 'base', str(tmp_path / 'out'), HERE.description())
        return forgesupersede.superseding_tip(repo, run, client, lambda _line: None)

    monkeypatch.setattr(forgesupersede, 'pr_list', lambda _client: ())
    assert (tip(NEW), tip(OTHER)) == (forgesupersede.NOT_LANDING, '')

    def unread(_client: object) -> list[PullRequest]:
        raise ForgeCallFailed(Report(('GET', 'pulls'), (), 1))

    monkeypatch.setattr(forgesupersede, 'pr_list', unread)
    assert tip(NEW) == '', 'a listing that failed cancels nothing'
