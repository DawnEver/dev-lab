"""EVERY INTEGRATION COMMIT IS QUEUED (D395/D396, user rulings 2026-12-01) -- the serve's refs and ``forge backfill``.

A break-glass wave lands several merges between two serve ticks; v1 carried 38+ integration commits with no status
because only the tip was ever offered, and a draft PR head was offered nothing (D53). Real git repos, the planted
loopback forge (:mod:`tests._forge_fake`).
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import cast

import pytest
from lab_commons.compute.model import INTEGRATION, PR

from dev_lab.dev import forgebackfill, forgeschedule
from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev._forgeschedule_issues import BACKFILL_LABEL, backfilled
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgebackfill import statusless
from dev_lab.dev.forgeschedule import _part_refs, first_parents, load_schedule
from dev_lab.dev.forgestatus import status_list
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy
from tests._forge_fake import Loopback, answer, client, serve

_GIT = 'git'
_INTEGRATION = 'integrate/main'
_REPO = '/api/v1/repos/o/r'
_PYPROJECT = f'[project]\nname = "x"\n[tool.dev_lab.integrator]\nintegration = "{_INTEGRATION}"\n'


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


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
    monkeypatch.setattr(forgeschedule, 'backfilled', lambda _client: ())
    return _part_refs(repo, cast('Client', object()), load_schedule(repo), load_policy(repo), say=lambda _: None)


def test_every_break_glass_merge_on_integration_is_served_not_only_the_tip(tmp_path, monkeypatch) -> None:
    """Two break-glass merges land between ticks: BOTH are integration candidates (D395).

    PLANTED CONTROL: a merged branch's own commit is not integration's first-parent history -- never served.
    """
    repo = _repo(tmp_path)
    side_a, first = _break_glass_merge(repo, 'pr/a/one', '2026-11-30T10:00:00+00:00')
    side_b, tip = _break_glass_merge(repo, 'pr/b/two', '2026-11-30T11:00:00+00:00')
    _publish(repo)
    integration = {sha for ref, sha, kind, *_ in _served(repo, monkeypatch) if kind == INTEGRATION}
    assert {first, tip} <= integration
    assert not {side_a, side_b} & integration


def test_integration_never_coalesces_whatever_the_repo_declares(tmp_path) -> None:
    """A tip must not wait behind (nor supersede) its parent's run: each commit is its own verdict (D395)."""
    (tmp_path / 'pyproject.toml').write_text(
        _PYPROJECT + '[tool.lab_commons.schedule]\ncoalesce = ["integration", "feature", "pr"]\n', encoding='utf-8'
    )
    schedule = load_schedule(tmp_path)
    assert INTEGRATION not in schedule.coalesce
    assert PR in schedule.coalesce


def test_a_draft_pr_head_is_queued_as_a_pr(tmp_path, monkeypatch) -> None:
    """D395 overrides D53 for queuing: a draft head gets its verdict (readiness stays the author's move).

    PLANTED CONTROL: a PR into another base than integration is still not served.
    """
    repo = _repo(tmp_path)
    _publish(repo)
    draft = PullRequest(7, 't', 'open', '', 'u', 'me', 'pr/x/draft', _INTEGRATION, 'd' * 40, draft=True)
    elsewhere = PullRequest(8, 't', 'open', '', 'u', 'me', 'pr/x/other', 'main', 'e' * 40)
    served = {(ref, sha, kind) for ref, sha, kind, *_ in _served(repo, monkeypatch, (draft, elsewhere))}
    assert ('pr/x/draft', 'd' * 40, PR) in served
    assert not any(ref == 'pr/x/other' for ref, *_ in served)


def test_a_backfilled_sha_past_the_window_is_served_and_read_from_the_open_issues(
    tmp_path, monkeypatch, server
) -> None:
    """An integration commit older than the served window is offered once a backfill issue names it."""
    repo = _repo(tmp_path)
    old = _commit(repo, 'old', '2026-11-29T10:00:00+00:00')
    _commit(repo, 'new', '2026-11-30T10:00:00+00:00')
    _publish(repo)
    forge = client(Forge('forge.example.org', 'o', 'r'), Loopback(server))
    issue = {'number': 3, 'body': f'{old}\nnot a sha', 'labels': [{'name': BACKFILL_LABEL}]}
    answer('GET', f'{_REPO}/issues', (200, [issue]))
    assert backfilled(forge) == (old,)
    monkeypatch.setattr(forgeschedule, 'INTEGRATION_HISTORY', 1)
    monkeypatch.setattr(forgeschedule, 'pr_list', lambda _client: ())
    monkeypatch.setattr(forgeschedule, 'backfilled', lambda _client: (old,))
    served = [sha for _, sha, kind, *_ in _part_refs(repo, forge, load_schedule(repo), load_policy(repo),
                                                    say=lambda _: None) if kind == INTEGRATION]  # fmt: skip
    assert old in served


def test_backfill_picks_the_status_less_first_parent_commits_since_the_date_newest_first_to_the_limit(
    tmp_path, server, capsys
) -> None:
    """First-parent since 2026-11-29, newest first: c3, c2 (tests/base posted), the break-glass merge, c1.

    ``--limit 2`` keeps the newest two status-less ones, [c3, merge]; a wider limit adds c1. PLANTED CONTROLS:
    c2 carries tests/base; c0 is before the date; the merged side commit is not first-parent.
    """
    repo = _repo(tmp_path)
    c0 = _commit(repo, 'c0', '2026-11-27T10:00:00+00:00')
    c1 = _commit(repo, 'c1', '2026-11-29T10:00:00+00:00')
    side, merge = _break_glass_merge(repo, 'pr/a/glass', '2026-11-29T12:00:00+00:00')
    c2 = _commit(repo, 'c2', '2026-11-30T10:00:00+00:00')
    c3 = _commit(repo, 'c3', '2026-11-30T12:00:00+00:00')
    _publish(repo)
    for sha in (c0, c1, side, merge, c3):
        answer('GET', f'{_REPO}/statuses/{sha}', (200, []))
    answer('GET', f'{_REPO}/statuses/{c2}', (200, [{'id': 1, 'context': 'tests/base', 'state': 'success'}]))
    forge = client(Forge('forge.example.org', 'o', 'r'), Loopback(server))
    assert first_parents(repo, _INTEGRATION, since='2026-11-29T00:00:00+00:00') == [c3, c2, merge, c1]
    assert statusless(repo, [c3, c2, merge, c1], lambda sha: status_list(forge, sha), limit=9) == [c3, merge, c1]
    argv = ['--since', '2026-11-29', '--limit', '2', '--dry-run']
    assert forgebackfill.main(argv, cwd=repo, fetch=lambda _root: None, client=lambda _root: forge) == 0
    named = capsys.readouterr().out.split('newest first: ')[1].splitlines()[0].split()
    assert named == [c3, merge]
    every = forgebackfill.main(['--since', '2026-11-29', '--limit', '9', '--dry-run'], cwd=repo,
                               fetch=lambda _root: None, client=lambda _root: forge)  # fmt: skip
    assert every == 0
    named = capsys.readouterr().out.split('newest first: ')[1].splitlines()[0].split()
    assert named == [c3, merge, c1]


def test_backfill_refuses_a_limit_that_queues_nothing(tmp_path, capsys) -> None:
    assert forgebackfill.main(['--since', '2026-11-29', '--limit', '0'], cwd=tmp_path) == 2
    assert '--limit 0 queues nothing' in capsys.readouterr().err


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
