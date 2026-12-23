"""``forge request full --sha <sha>``: re-queue a declared integration head's FULL-tier parts, over REAL repositories.

A part standing PASS at scope full is kept, a part under a live claim is left to its holder, and every other one --
derived, declared required, and ``tests/security`` -- gets a ``pending`` that is no claim, so the serve hosts open it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from _branch_repos import advance, clone_pair
from _forge_fake import Loopback, Recorder, answer, client, git_out, serve

from dev_lab.dev import forgepublish, forgerequestfull
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgepublish import RequestRefused
from dev_lab.dev.forgerequestfull import requeue_full
from dev_lab.dev.verdictenv import verdict_policy_at

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

GITEA = Forge('forge.example.org', 'o', 'r')
GAPI = '/api/v1/repos/o/r'


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


def _part(repo: Path, sha: str, part: str, scope: str, state: str, *, ident: int) -> dict[str, object]:
    description = f'scope={scope} ran=3 hands=- env=0123abcd policy={verdict_policy_at(repo, sha)}'
    return {'id': ident, 'context': f'tests/{part}', 'status': state, 'description': description}


def _posted() -> dict[str, str]:
    return {
        r['body']['context']: r['body']['state']
        for r in Recorder.received
        if r['method'] == 'POST' and '/statuses/' in r['path']
    }


def test_requeue_opens_every_unsettled_full_part_and_keeps_a_full_pass(server, tmp_path: Path) -> None:
    _, repo = clone_pair(tmp_path)
    tip = advance(repo, 'integrate/main', 'f.txt', 'f\n')
    built = client(GITEA, Loopback(server))
    now = datetime.now(UTC)
    answer('GET', '/api/v1/user', (200, {'login': 'integrator'}))
    answer('GET', f'{GAPI}/statuses/{tip}', (200, [
        _part(repo, tip, 'base', 'incremental', 'success', ident=1),
        _part(repo, tip, 'jmag', 'full', 'success', ident=2),
        {'id': 3, 'context': 'tests/security', 'status': 'error', 'description': 'no answer, judged again next tick'},
    ]))  # fmt: skip
    answer('POST', f'{GAPI}/statuses/{tip}', (201, {'id': 9, 'context': 'tests/base', 'status': 'pending'}))
    lines = requeue_full(repo, built, tip, now=now, served=lambda _sha: 0, tests='hpc')
    assert _posted() == {'tests/base': 'pending', 'tests/security': 'pending'}, lines
    assert any(line.startswith('tests/jmag: PASS at scope full, kept') for line in lines)


def test_requeue_opens_a_part_that_was_only_ever_released(server, tmp_path: Path) -> None:
    """Measured 2026-12-22: a PR head's ``tests/cargo``, released four times and never settled, was skipped unsaid.

    PLANTED CONTROL: a context that is no part (the review's status) is never opened.
    """
    _, repo = clone_pair(tmp_path)
    tip = advance(repo, 'integrate/main', 'f.txt', 'f\n')
    built = client(GITEA, Loopback(server))
    given_back = 'released: inconclusive (exit 3) -- no part class=environment'
    answer('GET', '/api/v1/user', (200, {'login': 'integrator'}))
    answer('GET', f'{GAPI}/statuses/{tip}', (200, [
        {'id': 1, 'context': 'tests/cargo', 'status': 'error', 'description': given_back},
        {'id': 2, 'context': 'tests/review', 'status': 'error', 'description': 'no answer'},
        {'id': 4, 'context': 'tests/security', 'status': 'success', 'description': 'clean'},
    ]))  # fmt: skip
    answer('POST', f'{GAPI}/statuses/{tip}', (201, {'id': 9, 'context': 'tests/cargo', 'status': 'pending'}))
    lines = requeue_full(repo, built, tip, now=datetime.now(UTC), served=lambda _sha: 0, tests='hpc')
    assert _posted() == {'tests/base': 'pending', 'tests/cargo': 'pending'}, lines


def test_requeue_leaves_a_live_claim_to_its_holder(server, tmp_path: Path) -> None:
    _, repo = clone_pair(tmp_path)
    tip = advance(repo, 'integrate/main', 'f.txt', 'f\n')
    built = client(GITEA, Loopback(server))
    now = datetime.now(UTC)
    claim = f'claim machine=box login=alice until={(now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")} hpc=-'
    answer('GET', '/api/v1/user', (200, {'login': 'integrator'}))
    answer('GET', f'{GAPI}/statuses/{tip}', (200, [
        {'id': 1, 'context': 'tests/base', 'status': 'pending', 'description': claim},
        {'id': 2, 'context': 'tests/security', 'status': 'success', 'description': 'clean'},
    ]))  # fmt: skip
    lines = requeue_full(repo, built, tip, now=now, served=lambda _sha: 0, tests='hpc')
    assert _posted() == {}, lines


def test_requeue_refuses_a_sha_off_integration_or_unserved_naming_the_door(server, tmp_path: Path) -> None:
    _, repo = clone_pair(tmp_path)
    tip = advance(repo, 'integrate/main', 'f.txt', 'f\n')
    built = client(GITEA, Loopback(server))
    stray = git_out(repo, 'commit-tree', 'HEAD^{tree}', '-m', 'stray')
    with pytest.raises(RequestRefused, match=r'not a commit of origin/integrate/main.*--pr <N>'):
        requeue_full(repo, built, stray, now=datetime.now(UTC), served=lambda _sha: None)
    with pytest.raises(RequestRefused, match=r'no served ref heads.*--pr <N>'):
        requeue_full(repo, built, tip, now=datetime.now(UTC), served=lambda _sha: None)
    with pytest.raises(RequestRefused, match='40-hex'):
        requeue_full(repo, built, tip[:12], now=datetime.now(UTC), served=lambda _sha: 0)
    assert _posted() == {}


def test_the_request_door_routes_full_to_the_requeue(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, repo = clone_pair(tmp_path)
    assert forgepublish.main(['full', '--sha', 'abc'], cwd=repo, env={}, fetch=lambda _root: None) == 2
    assert '[request full] refused, nothing posted: supply the full 40-hex' in capsys.readouterr().err


def test_requeue_opens_a_served_pr_heads_parts_and_keeps_a_pass_at_its_scope(server, tmp_path: Path) -> None:
    """D97: a task integration head is the only PR head, so its parts are re-queued there too (off integration)."""
    _, repo = clone_pair(tmp_path)
    head = git_out(repo, 'commit-tree', 'HEAD^{tree}', '-m', 'the PR head')
    built = client(GITEA, Loopback(server))
    answer('GET', '/api/v1/user', (200, {'login': 'integrator'}))
    answer('GET', f'{GAPI}/statuses/{head}', (200, [
        _part(repo, head, 'jmag', 'incremental', 'success', ident=1),
        {'id': 2, 'context': 'tests/security', 'status': 'success', 'description': 'clean'},
    ]))  # fmt: skip
    answer('POST', f'{GAPI}/statuses/{head}', (201, {'id': 9, 'context': 'tests/base', 'status': 'pending'}))
    lines = requeue_full(repo, built, head, now=datetime.now(UTC), served=lambda _sha: 3547, tests='hpc')
    assert _posted() == {'tests/base': 'pending'}, lines
    assert any(line.startswith('tests/jmag: PASS at scope incremental, kept') for line in lines)


def test_pr_names_the_head_a_serve_host_reads(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    rows = [('pr/t/integration', 'a' * 40, 'pr', (), 3547, 'alice'), ('integrate/main', 'b' * 40, 'pr', (), 0, '')]
    monkeypatch.setattr(forgerequestfull, '_served_rows', lambda _root, _client: rows)
    assert forgerequestfull.pr_head(tmp_path, cast('Client', None), 3547) == 'a' * 40
    with pytest.raises(RequestRefused, match=r'PR #12 heads no served ref.*forge pr view 12'):
        forgerequestfull.pr_head(tmp_path, cast('Client', None), 12)


def test_the_request_door_takes_sha_or_pr_never_both(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, repo = clone_pair(tmp_path)
    assert forgepublish.main(['full'], cwd=repo, env={}, fetch=lambda _root: None) == 2
    assert 'name the head: --sha <40-hex> or --pr <N>' in capsys.readouterr().err


def _dispatched() -> list[dict[str, object]]:
    return [r['body'] for r in Recorder.received if r['method'] == 'POST' and r['path'].endswith('/dispatches')]


def test_a_ci_produced_part_dispatches_ci_yml_on_its_branch_and_posts_no_pending(server, tmp_path: Path) -> None:
    _, repo = clone_pair(tmp_path)
    tip = advance(repo, 'integrate/main', 'f.txt', 'f\n')
    built = client(GITEA, Loopback(server))
    answer('GET', '/api/v1/user', (200, {'login': 'integrator'}))
    answer('GET', f'{GAPI}/statuses/{tip}', (200, [_part(repo, tip, 'base', 'incremental', 'success', ident=1)]))
    answer('POST', f'{GAPI}/actions/workflows/ci.yml/dispatches', (204, None))
    lines = requeue_full(repo, built, tip, now=datetime.now(UTC), served=lambda _sha: 0, tests='ci')
    assert _posted() == {}, lines  # no serve host claims a ci-bound repo's part: nothing posted for one
    assert _dispatched() == [{'ref': 'integrate/main', 'inputs': {}}], lines
    assert any(
        line.startswith('tests/base: forge Actions produces it, ci.yml dispatched on integrate/main') for line in lines
    )


def test_a_ci_produced_part_on_a_sha_no_branch_tips_is_refused_naming_the_door(server, tmp_path: Path) -> None:
    _, repo = clone_pair(tmp_path)
    old = advance(repo, 'integrate/main', 'f.txt', 'f\n')
    advance(repo, 'integrate/main', 'g.txt', 'g\n')
    built = client(GITEA, Loopback(server))
    answer('GET', '/api/v1/user', (200, {'login': 'integrator'}))
    answer('GET', f'{GAPI}/statuses/{old}', (200, []))
    with pytest.raises(RequestRefused, match=r'tips no origin branch.*Re-queue the tip.*gh run rerun'):
        requeue_full(repo, built, old, now=datetime.now(UTC), served=lambda _sha: 0, tests='ci')
    assert _posted() == {}
    assert _dispatched() == []


def test_a_served_pr_heads_ci_part_dispatches_with_its_pr_number(server, tmp_path: Path) -> None:
    _, repo = clone_pair(tmp_path)
    advance(repo, 'integrate/main', 'f.txt', 'f\n')
    head = advance(repo, 'pr/t/integration', 'h.txt', 'h\n')
    built = client(GITEA, Loopback(server))
    answer('GET', '/api/v1/user', (200, {'login': 'integrator'}))
    answer('GET', f'{GAPI}/statuses/{head}', (200, []))
    answer('POST', f'{GAPI}/actions/workflows/ci.yml/dispatches', (204, None))
    lines = requeue_full(repo, built, head, now=datetime.now(UTC), served=lambda _sha: 7, tests='ci')
    assert _posted() == {}, lines
    assert _dispatched() == [{'ref': 'pr/t/integration', 'inputs': {'pr': '7'}}], lines
