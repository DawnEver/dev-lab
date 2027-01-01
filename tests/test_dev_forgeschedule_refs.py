"""THE REFS THE SERVE OFFERS -- the integration TIP alone (user ruling 2026-12-02), every open PR head, every train.

D395 (2026-12-01) offered every first-parent integration commit; on 2026-12-02 the fleet spent its cores on heads
a newer tip had already superseded, and the user ruled TIP-ONLY: an older integration head is superseded like any
coalesced ref's. A draft PR head is still offered (D395 overrides D53 for queuing). Real git repos.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import cast

import pytest
from lab_commons.compute.model import INTEGRATION, PR

from dev_lab.dev import forgeschedule
from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev.fetchedrefs import landed_refs
from dev_lab.dev.forgeschedule import coalesced, load_schedule, served_refs
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.relock import TITLE as RELOCK_TITLE

_GIT = 'git'
_INTEGRATION = 'integrate/main'
_PYPROJECT = f'[project]\nname = "x"\n[tool.dev_lab.integrator]\nintegration = "{_INTEGRATION}"\n'


def _git(repo: Path, *args: str, when: str = '2026-11-30T12:00:00+00:00') -> str:
    env = {**os.environ, 'GIT_AUTHOR_DATE': when, 'GIT_COMMITTER_DATE': when}
    done = subprocess.run(
        [_GIT, '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'core.hooksPath=/dev/null', *args],
        cwd=repo, env=env, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60,
    )  # fmt: skip
    return done.stdout.strip()


def _commit(repo: Path, name: str, when: str) -> str:
    (repo / name).write_text(name, encoding='utf-8')
    _git(repo, 'add', name, when=when)
    _git(repo, 'commit', '-q', '-m', name, when=when)
    return _git(repo, 'rev-parse', 'HEAD')


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q', '-b', _INTEGRATION)
    (repo / 'pyproject.toml').write_text(_PYPROJECT, encoding='utf-8')
    _git(repo, 'add', 'pyproject.toml')
    _git(repo, 'commit', '-q', '-m', 'root', when='2026-11-20T12:00:00+00:00')
    return repo


def _break_glass_merge(repo: Path, branch: str, when: str) -> tuple[str, str]:
    """A PR branch merged into integration with a merge commit, as a break-glass wave lands one: (side, merge)."""
    _git(repo, 'checkout', '-q', '-b', branch, when=when)
    side = _commit(repo, branch.replace('/', '-'), when)
    _git(repo, 'checkout', '-q', _INTEGRATION, when=when)
    _git(repo, 'merge', '-q', '--no-ff', '-m', f'chore(merge): break-glass {branch}', branch, when=when)
    return side, _git(repo, 'rev-parse', 'HEAD')


def _publish(repo: Path) -> None:
    """Origin's integration branch as last fetched: the tracking ref the serve reads."""
    _git(repo, 'update-ref', f'refs/remotes/origin/{_INTEGRATION}', _INTEGRATION)


def _served(
    repo: Path, monkeypatch: pytest.MonkeyPatch, pulls: tuple[PullRequest, ...] = ()
) -> list[tuple[str, str, str, tuple[str, ...], int, str]]:
    monkeypatch.setattr(forgeschedule, 'pr_list', lambda _client: pulls)
    return served_refs(repo, cast('Client', object()), load_schedule(repo), load_policy(repo), say=lambda _: None)


def test_only_the_integration_tip_is_served_not_the_heads_it_superseded(tmp_path, monkeypatch) -> None:
    """Two break-glass merges land between ticks: the TIP alone is an integration candidate (ruling 2026-12-02).

    PLANTED CONTROLS: the superseded first merge and either merged side commit are never served.
    """
    repo = _repo(tmp_path)
    side_a, first = _break_glass_merge(repo, 'pr/a/one', '2026-11-30T10:00:00+00:00')
    side_b, tip = _break_glass_merge(repo, 'pr/b/two', '2026-11-30T11:00:00+00:00')
    _publish(repo)
    integration = [sha for ref, sha, kind, *_ in _served(repo, monkeypatch) if kind == INTEGRATION]
    assert integration == [tip]
    assert not {first, side_a, side_b} & set(integration)


def test_integration_coalesces_so_a_moved_tip_supersedes_its_older_heads_run(tmp_path) -> None:
    """Integration is coalesced as declared: its older head's queued tasks are withdrawn (NEWEST-HEAD-ONLY)."""
    (tmp_path / 'pyproject.toml').write_text(_PYPROJECT, encoding='utf-8')
    assert INTEGRATION in load_schedule(tmp_path).coalesce
    assert coalesced(tmp_path, _INTEGRATION)


def test_a_draft_pr_head_is_queued_as_a_pr(tmp_path, monkeypatch) -> None:
    """D395 overrides D53 for queuing: a draft head gets its verdict (readiness stays the author's move).

    PLANTED CONTROL: a PR into another base than integration is still not served.
    """
    repo = _repo(tmp_path)
    _publish(repo)
    draft = PullRequest(7, 't', 'open', '', 'u', 'me', 'pr/x/integration', _INTEGRATION, 'd' * 40, draft=True)
    elsewhere = PullRequest(8, 't', 'open', '', 'u', 'me', 'pr/x/other', 'main', 'e' * 40)
    served = {(ref, sha, kind) for ref, sha, kind, *_ in _served(repo, monkeypatch, (draft, elsewhere))}
    assert ('pr/x/integration', 'd' * 40, PR) in served
    assert not any(ref == 'pr/x/other' for ref, *_ in served)


def test_a_declared_train_ref_is_served_as_a_pr_head_for_its_cargo_part_alone(tmp_path, monkeypatch) -> None:
    """A pushed train head matching ``[tool.dev_lab.forge] train_refs`` is queued like a PR head, cargo only.

    The integrator's train runs its cargo parts on the fleet, its verdict read by ``forge watch <sha>``.
    PLANTED CONTROLS: a ``pr/*`` branch the pattern does not name is not served; undeclared, no train is.
    """
    repo = _repo(tmp_path)
    _publish(repo)
    train = _commit(repo, 'train', '2026-11-30T12:00:00+00:00')
    _git(repo, 'update-ref', 'refs/remotes/origin/pr/t/train-bh', train)
    _git(repo, 'update-ref', 'refs/remotes/origin/pr/t/feature', train)
    assert forgeschedule.train_refs(repo) == ()
    assert not any(ref == 'pr/t/train-bh' for ref, *_ in _served(repo, monkeypatch))
    (repo / 'pyproject.toml').write_text(
        _PYPROJECT + '[tool.dev_lab.forge]\ntrain_refs = ["pr/*/train-*"]\n', encoding='utf-8'
    )
    assert forgeschedule.train_refs(repo) == ('pr/*/train-*',)
    served = {(ref, sha, kind) for ref, sha, kind, *_ in _served(repo, monkeypatch)}
    assert ('pr/t/train-bh', train, PR) in served
    assert not any(ref == 'pr/t/feature' for ref, *_ in served)


def test_task_integration_tips_are_pr_heads_and_a_per_feature_head_is_no_candidate(tmp_path, monkeypatch) -> None:
    """D558: a task lands only through ``pr/<task>/integration``.

    Measured 2026-12-07: the hosts spent their claims on old per-feature PR heads (oldest first in the PR tier)
    while every task integration tip waited unclaimed, some for 31 h. A task integration tip is a PR head with or
    without an open PR; a per-feature head is no candidate, its PR open or not (the user, 2026-12-07: every useless
    HPC run goes). PLANTED CONTROL: the integration branch itself is still served.
    """
    repo = _repo(tmp_path)
    _publish(repo)
    tip = _commit(repo, 'tip', '2026-11-30T12:00:00+00:00')
    for ref in ('pr/a/integration', 'pr/b/integration', 'pr/v1/old-feature', 'pr/v1/orphan-feature'):
        _git(repo, 'update-ref', f'refs/remotes/origin/{ref}', tip)
    with_pr = PullRequest(9, 't', 'open', '', 'u', 'me', 'pr/b/integration', _INTEGRATION, tip)
    feature = PullRequest(3, 't', 'open', '', 'u', 'me', 'pr/v1/old-feature', _INTEGRATION, tip)
    served = {ref: kind for ref, _sha, kind, *_ in _served(repo, monkeypatch, (with_pr, feature))}
    assert served['pr/a/integration'] == PR
    assert served['pr/b/integration'] == PR
    assert 'pr/v1/old-feature' not in served
    assert 'pr/v1/orphan-feature' not in served
    assert served[_INTEGRATION] == INTEGRATION


def test_the_rolling_relock_pr_is_served_and_its_branch_alone_is_not(tmp_path, monkeypatch) -> None:
    """The rolling relock lands as its own PR, so its head is served: else no serve host produces its scarce parts.

    Measured 2026-12-19 (lab-commons #387): the relock head had tests/base and tests/linux, never the macos and windows
    parts a serve host produces; `forge landing board` ranked it first (OVER 24 h) and refused it on those missing
    parts, and `forge request full` refused it as 'not a served head'. PLANTED CONTROL: the relock branch with no
    open PR is still no candidate, as any per-feature head.
    """
    repo = _repo(tmp_path)
    _publish(repo)
    tip = _commit(repo, 'tip', '2026-11-30T12:00:00+00:00')
    _git(repo, 'update-ref', f'refs/remotes/origin/{RELOCK_BRANCH}', tip)
    assert RELOCK_BRANCH not in {ref for ref, *_ in _served(repo, monkeypatch)}
    relock = PullRequest(387, RELOCK_TITLE, 'open', '', 'u', 'bot', RELOCK_BRANCH, _INTEGRATION, tip)
    served = {ref: kind for ref, _sha, kind, *_ in _served(repo, monkeypatch, (relock,))}
    assert served[RELOCK_BRANCH] == PR


def test_a_branch_is_landed_once_its_tip_is_on_the_integration_branch_by_any_parent(tmp_path) -> None:
    """2027-01-01: heads merged days before still took cores. PLANTED CONTROL: one commit more and it is open."""
    repo = _repo(tmp_path)
    side, _merge = _break_glass_merge(repo, 'pr/a/integration', '2026-11-30T12:00:00+00:00')
    _publish(repo)
    more = _commit(repo, 'more', '2026-11-30T13:00:00+00:00')
    _git(repo, 'update-ref', 'refs/remotes/origin/pr/a/integration', side)
    _git(repo, 'update-ref', 'refs/remotes/origin/pr/b/integration', more)
    assert landed_refs(repo, _INTEGRATION) == {'pr/a/integration'}
    assert landed_refs(repo, 'no/such') == frozenset()
