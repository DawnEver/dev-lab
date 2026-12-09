"""BRANCH FLOW: trunk by fast-forward only, every PR on integration, child branches synced from integration only.

Real git repositories (a bare ``origin`` and a clone) and the loopback forge for BOTH backends; the
evidence is the refs git holds and the requests the forge server recorded.
"""

from __future__ import annotations

from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from _branch_repos import advance, clone_pair, commit
from _forge_fake import Loopback, Recorder, answer, client, git_out, run_git, serve

from dev_lab.dev import forgesync, labsession
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgeintegration import CONTEXT, retarget_note, tick
from dev_lab.dev.forgelanes import OWNER_CLOSED, open_lanes
from dev_lab.dev.forgepulls import Marker, comment_upsert, marker
from dev_lab.dev.forgerecords import RECORDS_TAG, attach, listing
from dev_lab.dev.lanepolicy import Policy, load_policy
from dev_lab.dev.native_session import harness_keys
from dev_lab.dev.relock import RelockFailed
from dev_lab.dev.rules import RULES
from dev_lab.dev.trialmerge import merged_at, trial

_DECLARED = Policy(integration='integrate/main')  # every repo declares its integration branch (D83)

GITEA = Forge('forge.example.org', 'o', 'r')
GITHUB = Forge('github.com', 'o', 'r')
GAPI, HAPI = '/api/v1/repos/o/r', '/repos/o/r'
POLICY = _DECLARED


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


def _part(state: str = 'success', scope: str = 'full', sid: int = 1) -> dict[str, object]:
    return {
        'id': sid,
        'context': 'tests/base',
        'status': state,
        'description': f'scope={scope} ran=3 hands=-',
    }


def _pr(number: int, head: str, base: str, sha: str) -> dict[str, object]:
    return {
        'number': number,
        'title': 't',
        'state': 'open',
        'body': '',
        'html_url': f'u/{number}',
        'user': {'login': 'x'},
        'head': {'ref': head, 'sha': sha},
        'base': {'ref': base},
    }


# --- trial merges ---------------------------------------------------------------------------------


def test_a_trial_merge_names_behind_and_conflicts_without_touching_the_tree(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    lane = advance(work, 'integrate/main', 'x.txt', 'ours\n')
    run_git(work, 'checkout', '-q', '-B', 'feat/a', 'origin/main')
    child = commit(work, 'x.txt', 'theirs\n')
    found = trial(work, 'origin/integrate/main', child)
    assert (found.behind, found.conflicts) == (1, ('x.txt',))
    assert git_out(work, 'status', '--porcelain') == ''
    assert trial(work, 'origin/integrate/main', lane).clean


def _child(tmp_path: Path) -> Path:
    _, work = clone_pair(tmp_path)
    advance(work, 'integrate/main', 'i.txt', 'i\n')
    advance(work, 'feat/other', 'o.txt', 'o\n')
    run_git(work, 'checkout', '-q', '-B', 'feat/mine', 'origin/main')
    commit(work, 'm.txt', 'm\n')
    return work


def test_sync_merges_integration_only_and_never_another_lane(tmp_path: Path) -> None:
    work = _child(tmp_path)
    _, merged = forgesync.sync(work, POLICY)
    assert merged == ('origin/integrate/main',)
    assert (work / 'i.txt').exists()
    assert not (work / 'o.txt').exists(), "another lane's work never arrives sideways"
    with pytest.raises(ValueError, match='DOWNSTREAM-SYNCS-INTEGRATION'):
        forgesync.sync(work, POLICY, ['origin/feat/other'])


def test_a_watched_ref_is_merged_after_integration(tmp_path: Path) -> None:
    work = _child(tmp_path)
    forgesync.watch(work, 'feat/mine', 'origin/feat/other')
    assert forgesync.upstreams(work, 'feat/mine', POLICY) == ('origin/integrate/main', 'origin/feat/other')
    _, merged = forgesync.sync(work, POLICY)
    assert merged == ('origin/integrate/main', 'origin/feat/other')
    forgesync.unwatch(work, 'feat/mine', 'origin/feat/other')
    assert forgesync.upstreams(work, 'feat/mine', POLICY) == ('origin/integrate/main',)
    assert git_out(work, 'status', '--porcelain') == '', 'the opt-in is git config, never a file'


def test_sync_stops_on_a_conflict_naming_files_and_merges_nothing(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    advance(work, 'integrate/main', 'x.txt', 'ours\n')
    run_git(work, 'checkout', '-q', '-B', 'feat/mine', 'origin/main')
    head = commit(work, 'x.txt', 'theirs\n')
    found, merged = forgesync.sync(work, POLICY)
    assert merged == ()
    assert found.conflicting[0][1].conflicts == ('x.txt',)
    assert git_out(work, 'rev-parse', 'HEAD') == head
    assert git_out(work, 'status', '--porcelain') == ''


def test_sync_relocks_the_floated_siblings_and_commits_the_lock_in_the_same_sync(tmp_path: Path) -> None:
    """User ruling 2026-11-07: merge, then relock. PLANTED CONTROL: a door that moves nothing commits nothing.

    The render is the next test's. This repo declares ``[tool.dev_lab.integrator]``, so it is a family member and
    every renderer is due (:func:`dev_lab.dev.famfiles.plan`); the real render needs the ``.venv`` it has not.
    """
    work = _child(tmp_path)
    commit(work, 'uv.lock', 'lab-commons @ old\n')
    forgesync.sync(work, POLICY)
    before = git_out(work, 'rev-parse', 'HEAD')
    assert forgesync.relock(work, door=lambda _root: ('lab-commons',)) == (), 'the lock did not move'
    assert git_out(work, 'rev-parse', 'HEAD') == before

    def door(root: Path) -> tuple[str, ...]:
        (root / 'uv.lock').write_text('lab-commons @ new\n', encoding='utf-8')
        return ('dev-lab', 'lab-commons')

    assert forgesync.relock(work, door=door, render=lambda _root: ()) == ('dev-lab', 'lab-commons')
    assert git_out(work, 'log', '-1', '--format=%s') == forgesync.RELOCK_TITLE
    assert 'Relocked: dev-lab, lab-commons' in git_out(work, 'log', '-1', '--format=%b')
    assert git_out(work, 'status', '--porcelain') == ''
    assert git_out(work, 'show', 'HEAD:uv.lock') == 'lab-commons @ new'


def test_a_relock_that_moved_the_lock_rerenders_and_commits_the_generated_files_with_it(tmp_path: Path) -> None:
    """2026-11-07: a relock onto a dev-lab carrying a new deny row left deny-rules.json stale and the consumer red.

    PLANTED CONTROL: a relock that moves nothing renders nothing and commits nothing.
    """
    work = _child(tmp_path)
    commit(work, 'uv.lock', 'dev-lab @ old\n')
    (work / '.claude' / 'hooks').mkdir(parents=True)
    commit(work, '.claude/hooks/deny-rules.json', '{"old": 1}\n')
    forgesync.sync(work, POLICY)
    before = git_out(work, 'rev-parse', 'HEAD')
    rendered: list[Path] = []

    def render(root: Path) -> tuple[str, ...]:
        rendered.append(root)
        (root / '.claude' / 'hooks' / 'deny-rules.json').write_text('{"new": 1}\n', encoding='utf-8')
        return ('hook_adoption',)

    assert forgesync.relock(work, door=lambda _root: ('dev-lab',), render=render) == ()
    assert (rendered, git_out(work, 'rev-parse', 'HEAD')) == ([], before), 'nothing moved, nothing rendered'

    def door(root: Path) -> tuple[str, ...]:
        (root / 'uv.lock').write_text('dev-lab @ new\n', encoding='utf-8')
        return ('dev-lab',)

    assert forgesync.relock(work, door=door, render=render) == ('dev-lab',)
    assert rendered == [work]
    assert git_out(work, 'rev-parse', 'HEAD^') == before, 'ONE commit carries the lock and the renders'
    assert git_out(work, 'show', '--name-only', '--format=', 'HEAD').splitlines() == [
        '.claude/hooks/deny-rules.json', 'uv.lock',
    ]  # fmt: skip
    assert 'Rendered: hook_adoption' in git_out(work, 'log', '-1', '--format=%b')
    assert git_out(work, 'status', '--porcelain') == ''


def test_a_relock_commits_only_what_it_wrote_and_refuses_a_held_index(tmp_path: Path) -> None:
    """2026-11-07, dev-lab 93e0ea8c: a staged ``_original_rows.py`` rode along in the relock commit.

    PLANTED CONTROL: a file staged while the relock runs stays staged and out of the commit; one staged before
    it starts is refused by name, the lock untouched.
    """
    work = _child(tmp_path)
    commit(work, 'uv.lock', 'dev-lab @ old\n')
    commit(work, 'other.py', 'x = 1\n')

    def door(root: Path) -> tuple[str, ...]:
        (root / 'uv.lock').write_text('dev-lab @ new\n', encoding='utf-8')
        return ('dev-lab',)

    (work / 'other.py').write_text('x = 2\n', encoding='utf-8')
    run_git(work, 'add', 'other.py')
    with pytest.raises(RelockFailed, match=r'(?s)other\.py.*\nDoor: commit or unstage it first'):
        forgesync.relock(work, door=door, render=lambda _root: ())
    assert git_out(work, 'show', 'HEAD:uv.lock') == 'dev-lab @ old'
    run_git(work, 'restore', '--staged', '--', 'other.py')

    def racing(root: Path) -> tuple[str, ...]:
        run_git(root, 'add', 'other.py')
        return ()

    assert forgesync.relock(work, door=door, render=racing) == ('dev-lab',)
    assert git_out(work, 'show', '--name-only', '--format=', 'HEAD') == 'uv.lock'
    assert git_out(work, 'diff', '--cached', '--name-only') == 'other.py', 'still staged, still the owner`s'


def test_a_failed_render_restores_the_relock_and_refuses(tmp_path: Path) -> None:
    """PLANTED CONTROL: the render above commits; here the same relock with a failing renderer leaves no trace."""
    work = _child(tmp_path)
    commit(work, 'uv.lock', 'dev-lab @ old\n')
    before = git_out(work, 'rev-parse', 'HEAD')

    def door(root: Path) -> tuple[str, ...]:
        (root / 'uv.lock').write_text('dev-lab @ new\n', encoding='utf-8')
        return ('dev-lab',)

    def render(root: Path) -> tuple[str, ...]:
        (root / '.gitignore').write_text('half\n', encoding='utf-8')
        msg = 'the renderer famfiles exited 1'
        raise RelockFailed(msg)

    with pytest.raises(RelockFailed, match='famfiles exited 1'):
        forgesync.relock(work, door=door, render=render)
    assert (git_out(work, 'status', '--porcelain'), git_out(work, 'rev-parse', 'HEAD')) == ('', before)


def test_a_failed_relock_restores_every_file_it_touched_then_refuses(tmp_path: Path) -> None:
    """User ruling 2026-11-07: a sync failing partway leaves the tree clean, so the next sync is not refused.

    PLANTED CONTROL: the successful relock above still commits the lock.
    """
    work = _child(tmp_path)
    commit(work, 'uv.lock', 'lab-commons @ old\n')
    commit(work, 'pyproject.toml', '[project]\n')
    before = git_out(work, 'rev-parse', 'HEAD')

    def door(root: Path) -> tuple[str, ...]:
        (root / 'uv.lock').write_text('lab-commons @ half\n', encoding='utf-8')
        (root / 'pyproject.toml').write_text('[project]\nhalf = 1\n', encoding='utf-8')
        (root / 'stray.txt').write_text('new\n', encoding='utf-8')
        msg = 'the dependency door refused: a verify run holds the environment'
        raise RelockFailed(msg)

    with pytest.raises(RelockFailed, match='door refused'):
        forgesync.relock(work, door=door)
    assert git_out(work, 'status', '--porcelain') == ''
    assert git_out(work, 'rev-parse', 'HEAD') == before
    assert git_out(work, 'show', 'HEAD:uv.lock') == 'lab-commons @ old'


def test_sync_refuses_on_the_trunk_and_on_integration(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    for branch in ('main', 'integrate/main'):
        run_git(work, 'checkout', '-q', '-B', branch, 'origin/main')
        with pytest.raises(ValueError, match='not a child branch'):
            forgesync.sync(work, POLICY)


# --- comments, retarget and the integration tick on both backends ---------------------------------


@pytest.mark.parametrize(('forge', 'api'), [(GITEA, GAPI), (GITHUB, HAPI)])
def test_one_comment_is_updated_never_duplicated(server, forge: Forge, api: str) -> None:
    existing = {'id': 9, 'body': f'{marker(Marker.INTEGRATION)}\nold', 'html_url': 'c/9'}
    answer('GET', f'{api}/issues/4/comments', (200, [{'id': 1, 'body': 'hi', 'html_url': 'c/1'}, existing]))
    answer('PATCH', f'{api}/issues/comments/9', (200, {'id': 9, 'body': 'x', 'html_url': 'c/9'}))
    built = client(forge, Loopback(server))
    assert comment_upsert(built, 4, kind=Marker.INTEGRATION, text='new')[0] == 'updated'
    assert [r['method'] for r in Recorder.received if r['method'] != 'GET'] == ['PATCH']
    existing['body'] = f'{marker(Marker.INTEGRATION)}\nnew'
    assert comment_upsert(built, 4, kind=Marker.INTEGRATION, text='new')[0] == 'unchanged'
    assert [r['method'] for r in Recorder.received if r['method'] != 'GET'] == ['PATCH'], 'nothing written twice'


@pytest.mark.parametrize(('forge', 'api'), [(GITEA, GAPI), (GITHUB, HAPI)])
def test_the_tick_retargets_a_trunk_pr_and_reports_each_child_once(
    server, tmp_path: Path, forge: Forge, api: str
) -> None:
    _, work = clone_pair(tmp_path)
    advance(work, 'integrate/main', 'i.txt', 'i\n')
    pr_head = advance(work, 'feat/pr', 'p.txt', 'p\n')
    lane = advance(work, 'feat/lane', 'l.txt', 'l\n')
    statuses = f'{api}/commits/{{}}/statuses' if forge is GITHUB else f'{api}/statuses/{{}}'  # both LIST endpoints
    for sha in (pr_head, lane):
        answer('GET', statuses.format(sha), (200, []))
    answer('GET', f'{api}/pulls', (200, [_pr(4, 'feat/pr', 'main', pr_head)]))
    answer('PATCH', f'{api}/pulls/4', (200, _pr(4, 'feat/pr', 'integrate/main', pr_head)))
    answer('POST', f'{api}/issues/4/comments', (201, {'id': 2, 'body': 'x', 'html_url': 'c/2'}))
    answer('GET', f'{api}/issues/4/comments', (200, []))
    answer('GET', f'{api}/issues', (200, []))
    answer('POST', f'{api}/statuses/{lane}', (201, {'context': CONTEXT, 'state': 'pending', 'description': 'd'}))
    built = client(forge, Loopback(server))
    lines = tick(work, built, POLICY, fetch_pull=lambda _r, _m, _n: pr_head).lines
    writes = [(r['method'], r['path']) for r in Recorder.received if r['method'] != 'GET']
    assert ('PATCH', f'{api}/pulls/4') in writes
    assert Recorder.received[[r['method'] for r in Recorder.received].index('PATCH')]['body'] == {
        'base': 'integrate/main'
    }
    comments = [r['body']['body'] for r in Recorder.received if r['path'] == f'{api}/issues/4/comments' and r['body']]
    assert retarget_note(POLICY) in comments[0]
    assert marker(Marker.INTEGRATION) in comments[1]
    assert 'behind `integrate/main` by 1; clean' in comments[1]
    assert 'syncs from: `origin/integrate/main`' in comments[1]
    assert ('POST', f'{api}/statuses/{lane}') in writes, 'a child without a PR gets a commit status'
    assert not any(r['path'] == f'{api}/statuses/{pr_head}' and r['method'] == 'POST' for r in Recorder.received)
    assert len(lines) == 3


def test_a_merged_child_is_reported_at_its_merge(tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    lane = advance(work, 'feat/a', 'a.txt', 'a\n')
    run_git(work, 'checkout', '-q', '-B', 'integ', 'origin/integrate/main')
    commit(work, 'i.txt', 'i\n')
    run_git(work, 'merge', '-q', '--no-ff', '--no-edit', lane)
    merge = git_out(work, 'rev-parse', 'HEAD')
    assert merged_at(work, 'integ', lane) == merge


# --- run records on the GitHub backend ------------------------------------------------------------


def test_github_run_records_are_assets_of_one_release(server, tmp_path: Path) -> None:
    record = tmp_path / f'run-{"a" * 40}-linux-r1.json.gz'
    record.write_bytes(b'gz')
    answer('GET', f'{HAPI}/releases', (200, []), (200, [{'id': 77, 'tag_name': RECORDS_TAG}]))
    answer('POST', f'{HAPI}/releases', (201, {'id': 77}))
    asset = {'id': 5, 'name': record.name, 'browser_download_url': 'https://github.com/d/5'}
    answer('POST', f'{HAPI}/releases/77/assets', (201, asset))
    answer('GET', f'{HAPI}/releases/77/assets', (200, []), (200, [asset]))  # none held yet, then the listing
    loop = Loopback(server)
    built = client(GITHUB, loop)
    assert attach(built, record).url == 'https://github.com/d/5'
    assert 'uploads.github.com' in loop.asked
    created = next(r for r in Recorder.received if r['path'] == f'{HAPI}/releases' and r['method'] == 'POST')
    assert created['body']['tag_name'] == RECORDS_TAG
    upload = next(
        r for r in Recorder.received if r['method'] == 'POST' and r['path'].startswith(f'{HAPI}/releases/77/assets?')
    )
    assert upload['raw'] == b'gz'
    assert [item.id for item in listing(built)] == [5]


def test_the_policy_declares_integration_and_trunk(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(
        '[tool.dev_lab.integrator]\nintegration = "stage"\ntrunk = "stable"\n', encoding='utf-8'
    )
    assert load_policy(tmp_path) == Policy(integration='stage', trunk='stable')


# --- a pushed lane gets its PR --------------------------------------------------------------------


def _closed(number: int, head: str, *, merged: bool) -> dict[str, object]:
    return _pr(number, head, 'integrate/main', 'f' * 40) | {'state': 'closed', 'merged': merged}


@pytest.mark.parametrize(('forge', 'api'), [(GITEA, GAPI), (GITHUB, HAPI)])
def test_only_a_pushed_unlanded_lane_without_a_pr_gets_one(server, tmp_path: Path, forge: Forge, api: str) -> None:
    _, work = clone_pair(tmp_path)
    advance(work, 'pr/new', 'n.txt', 'n\n', 'feat(n): the newest subject')
    landed = advance(work, 'pr/landed', 'l.txt', 'l\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{landed}:refs/heads/integrate/main')
    advance(work, 'pr/open', 'o.txt', 'o\n')
    advance(work, 'pr/refused', 'r.txt', 'r\n')
    advance(work, 'feat/mine', 'm.txt', 'm\n')
    advance(work, 'pr/relock', 'k.txt', 'k\n')  # THE rolling relock opens its own PR (dev_lab.dev.relock)
    run_git(work, 'fetch', '-q', 'origin')
    declared = (work / 'pyproject.toml').read_text(encoding='utf-8')
    (work / 'pyproject.toml').write_text(f"{declared}[tool.dev_lab.branchset]\ntrunk = 'main'\n", encoding='utf-8')
    closed = [_closed(7, 'pr/refused', merged=False), _closed(8, 'pr/new', merged=True)]
    answer('GET', f'{api}/pulls', (200, closed))
    answer('POST', f'{api}/pulls', (201, _pr(9, 'pr/new', 'integrate/main', '')))
    answer('GET', f'{api}/pulls/9', (200, _pr(9, 'pr/new', 'integrate/main', '') | {'node_id': 'N9'}))
    answer('POST', '/graphql', (200, {'data': {}}))
    built = client(forge, Loopback(server))
    lines, opened = open_lanes(work, built, POLICY, {'pr/open'})
    creates = [r['body'] for r in Recorder.received if (r['method'], r['path']) == ('POST', f'{api}/pulls')]
    assert [(c['head'], c['base'], c['title']) for c in creates] == [
        ('pr/new', 'integrate/main', 'feat(n): the newest subject')
    ], 'landed, open-PR, owner-closed, relock and non-ephemeral lanes get none; a MERGED closed PR blocks nothing'
    assert 'Opened by the forge' in creates[0]['body']
    assert [(branch, pr) for branch, _sha, pr in opened] == [('pr/new', 9)]
    assert OWNER_CLOSED.format(branch='pr/refused', number=7) in lines
    graphql = [r for r in Recorder.received if r['path'] == '/graphql']
    assert len(graphql) == (1 if forge is GITHUB else 0), 'GitHub puts the opened PR on auto-merge'
    assert any('auto-merge enabled' in line for line in lines) is (forge is GITHUB)


def test_a_repo_without_ephemeral_lanes_lists_no_closed_pr(server, tmp_path: Path) -> None:
    _, work = clone_pair(tmp_path)
    advance(work, 'pr/new', 'n.txt', 'n\n')
    built = client(GITEA, Loopback(server))
    assert open_lanes(work, built, POLICY, set()) == ([], []), 'no branch set declared: no namespace to open from'
    assert Recorder.received == []


def test_a_moved_data_pin_alone_commits_pyproject_in_the_relock(tmp_path: Path) -> None:
    """A data pin follows its line like a floated sibling (dev_lab.dev.datadeps). PLANTED: no sibling moved."""
    work = _child(tmp_path)
    commit(work, 'pyproject.toml', 'rev = "old"\n')
    forgesync.sync(work, POLICY)

    def data(root: Path) -> tuple[str, ...]:
        (root / 'pyproject.toml').write_text('rev = "new"\n', encoding='utf-8')
        return ('recipes',)

    assert forgesync.relock(work, door=lambda _root: (), render=lambda _root: (), data=data) == ('recipes',)
    assert 'Relocked: recipes' in git_out(work, 'log', '-1', '--format=%b')
    assert git_out(work, 'show', 'HEAD:pyproject.toml') == 'rev = "new"'
    assert git_out(work, 'status', '--porcelain') == ''


_SESSION = '0f3c2a9e-5b1d-4e7a-9c11-2d3e4f5a6b7c'
_BRIDGE = 'session_015BVi5YEVzxDoc8t7EkKMds'


def _no_session(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*harness_keys(), labsession.CLAUDE_ENV):
        monkeypatch.delenv(name, raising=False)


def test_the_syncs_own_commits_carry_the_sessions_trailers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-11-13: a sync's merge and relock commits carried no session trailer, so they read as nobody's.

    The commit-msg hook stamps ``Lab-Session`` only where it is installed; the sync stamps both trailers itself.
    PLANTED CONTROL: with no session in the environment, neither commit carries one.
    """
    _no_session(monkeypatch)
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', _SESSION)
    monkeypatch.setenv(labsession.CLAUDE_ENV, _BRIDGE)
    work = _child(tmp_path)
    forgesync.sync(work, POLICY)
    merge = git_out(work, 'log', '-1', '--format=%(trailers)')
    assert f'Lab-Session: claude:{_SESSION}' in merge
    assert 'Lab-Host' not in merge, 'the machine stays in the hashed Forge-Host'
    assert f'Claude-Session: https://claude.ai/code/{_BRIDGE}' in merge

    def door(root: Path) -> tuple[str, ...]:
        (root / 'uv.lock').write_text('lab-commons @ new\n', encoding='utf-8')
        return ('lab-commons',)

    commit(work, 'uv.lock', 'lab-commons @ old\n')
    forgesync.relock(work, door=door, render=lambda _root: (), data=lambda _root: ())
    relocked = git_out(work, 'log', '-1', '--format=%(trailers)')
    assert f'Claude-Session: https://claude.ai/code/{_BRIDGE}' in relocked
    assert f'Lab-Session: claude:{_SESSION}' in relocked


def test_planted_control_a_sync_outside_a_session_stamps_no_trailer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_session(monkeypatch)
    work = _child(tmp_path)
    forgesync.sync(work, POLICY)
    assert git_out(work, 'log', '-1', '--format=%(trailers)') == ''
    assert git_out(work, 'log', '-1', '--format=%P').count(' ') == 1, 'still a merge commit'


def _hook(work: Path, body: str) -> None:
    """Install *body* as *work*'s pre-commit hook (``core.hooksPath``), as the family's hooks run on every commit."""
    hooks = work.parent / 'hooks'
    hooks.mkdir(exist_ok=True)
    (hooks / 'pre-commit').write_text(f'#!/bin/sh\n{body}\n', encoding='utf-8', newline='\n')
    (hooks / 'pre-commit').chmod(0o755)
    run_git(work, 'config', 'core.hooksPath', hooks.as_posix())


def test_a_sync_merge_commit_waits_for_hooks_slower_than_the_git_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 2026-11-13: the merge commit ran under the fixed 30 s git timeout and died mid-hook with a traceback.
    work = _child(tmp_path)
    monkeypatch.setattr(forgesync, '_GIT_TIMEOUT_S', 1)  # the planted control: the hook outlasts the git ceiling
    _hook(work, 'sleep 3')
    _, merged = forgesync.sync(work, POLICY)
    assert merged == ('origin/integrate/main',)
    assert git_out(work, 'rev-parse', '-q', '--verify', 'HEAD^2') == git_out(work, 'rev-parse', 'origin/integrate/main')


def test_a_refused_sync_merge_commit_reports_its_state_then_its_door(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = _child(tmp_path)
    head = git_out(work, 'rev-parse', 'HEAD')
    _hook(work, 'echo the hook refused >&2; exit 1')
    code = forgesync.main([], cwd=work, fetch=lambda _root: None, door=lambda _root: ())
    err = capsys.readouterr().err
    assert code == 2
    assert 'Traceback' not in err
    cause, door, _details = err.strip().splitlines()
    assert cause.startswith(f'{forgesync.STEP_FAILED}: ')
    assert 'origin/integrate/main was NOT committed (exit 1) and was aborted' in cause
    assert 'the hook refused' in cause
    assert door.startswith('Door: fix what the commit hooks refused')
    assert git_out(work, 'rev-parse', 'HEAD') == head
    assert not (work / '.git' / 'MERGE_HEAD').exists(), 'the uncommitted merge was aborted'


def test_a_sync_refuses_a_half_done_merge_naming_it_and_the_remedy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 2026-11-13: a killed commit left the tree MERGING (MERGE_HEAD set, all staged); the next sync must say so.
    work = _child(tmp_path)
    run_git(work, 'merge', '--no-ff', '--no-commit', 'origin/integrate/main')
    pending = git_out(work, 'rev-parse', 'MERGE_HEAD')
    code = forgesync.main([], cwd=work, fetch=lambda _root: None, door=lambda _root: ())
    cause, door, _details = capsys.readouterr().err.strip().splitlines()
    assert code == 2
    assert cause.startswith(f'{forgesync.STARTS_FROM_A_COMMIT}: ')
    assert f'a merge of {pending[:10]} is in progress and uncommitted' in cause
    assert 'git commit --no-edit' in door
    assert 'git merge --abort' in door
    assert git_out(work, 'rev-parse', 'MERGE_HEAD') == pending, 'the half-done merge is reported, never discarded'


def _lock(sha: str) -> str:
    url = 'https://github.com/o/lab-commons?branch=integrate%2Fmain'
    return f'[[package]]\nname = "lab-commons"\nsource = {{ git = "{url}#{sha}" }}\n'


def test_a_sync_relock_says_each_pin_it_moved_and_why_integration_does_not_carry_it() -> None:
    """2026-12-01 (a consumer's PR already 0 behind integration): sync left a relock commit and said only its names.

    The line names each sibling's old and new commit, the manifest lines it changed, that integration does not
    carry the commit, why it is there (PR-HEAD-IS-CURRENT) and the door that drops it.
    PLANTED CONTROL: a sibling that did not move is not named.
    """
    before = _lock('a' * 40) + _lock('c' * 40).replace('lab-commons', 'stays')
    after = _lock('b' * 40) + _lock('c' * 40).replace('lab-commons', 'stays')
    said = forgesync.relock_said(before, after, ('-  "old-line",',))
    assert 'lab-commons aaaaaaaa -> bbbbbbbb' in said
    assert 'stays' not in said
    assert 'pyproject.toml -  "old-line",' in said
    assert 'integration does not carry it' in said
    assert 'PR-HEAD-IS-CURRENT' in said
    assert 'git reset --keep HEAD~1' in said


def test_the_branch_rows_state_one_integration_branch_per_task() -> None:
    """D558: each task keeps ONE branch pr/<task>/integration; one PR per feature and train/<module> are retired."""
    by_id = {rule.id: rule.statement for rule in RULES}
    for rule_id in (
        'ONE-BRANCH-PER-SESSION',
        'PRS-TARGET-INTEGRATION',
        'DOWNSTREAM-SYNCS-INTEGRATION',
        'MERGE-OR-DELETE',
        'STACKED-ON-DECLARED',
        'ONE-BRANCH-ONE-OWNER',
        'PUSHED-HEAD-CARRIES-ITS-TASK',
    ):
        assert '/integration`' in by_id[rule_id], rule_id
        assert 'D558' in by_id[rule_id], f'{rule_id} cites the ruling it states'
    assert 'folded into' in by_id['PRS-TARGET-INTEGRATION'], 'the integrator closes a folded PR by cause'
    for rule_id, statement in by_id.items():
        assert 'one feature per PR' not in statement, f'{rule_id} keeps the retired per-feature flow'
        assert 'train/<module>' not in statement or 'no `train/<module>`' in statement, rule_id
