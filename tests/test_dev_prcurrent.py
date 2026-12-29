"""PR-HEAD-IS-CURRENT (user ruling 2026-11-07): a pr/* head holds integration's tip and integration's lock.

Real git (a bare origin and a clone); the network fetch is a planted seam. Every refusal
has its planted control: the same head, made current, passes.
"""

from __future__ import annotations

import inspect
import io
import os
import shutil
import subprocess
import time
from datetime import timedelta
from pathlib import Path

import pytest
from _forge_state import StateForge

from dev_lab.dev import prcurrent
from dev_lab.dev._walls_text import names_its_door
from dev_lab.dev.lanepolicy import IntegrationNotDeclared, KitOlderThanDeclaration, policy_from
from dev_lab.dev.locklag import LAG_WINDOW
from dev_lab.dev.lockpins import Installed
from dev_lab.dev.prcurrent import (
    RULE,
    SYNC,
    behind,
    fetch_ref,
    head_refusals,
    judge,
    kit_stale,
    lock_differs,
    ready_refusals,
    refusals,
)
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.relock import SCOPE

_GIT = shutil.which('git') or 'git'
_DECL = (
    "[tool.dev_lab.branchset]\ntrunk = 'stable'\nsessions = ['int/line']\n\n"
    "[tool.dev_lab.integrator]\nintegration = 'int/line'\ntrunk = 'stable'\n"
)
_ZERO = '0' * 40
#: When integration's landing the head lacks was committed: two days ago, far past the window.
_OLD = int(time.time()) - 2 * 86_400
_SECOND = timedelta(seconds=1)
_HOUR = timedelta(hours=1)


def _git(cwd: Path, *args: str, at: int | None = None) -> str:
    dated = {} if at is None else {'GIT_COMMITTER_DATE': f'{at} +0000', 'GIT_AUTHOR_DATE': f'{at} +0000'}
    done = subprocess.run(
        [_GIT, '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'core.hooksPath=', *args],
        cwd=cwd, capture_output=True, text=True, encoding='utf-8', check=True, timeout=60, env={**os.environ, **dated},
    )  # fmt: skip
    return done.stdout.strip()


def _kit_current(_root: Path, _sha: str) -> str | None:
    return None


def _integration_relocks(work: Path, lock: str) -> None:
    """``int/line`` lands *lock* on origin NOW (inside the window), then the clone is back on ``pr/x``."""
    _git(work, 'checkout', '-B', 'int/line', 'origin/int/line')
    (work / 'uv.lock').write_text(lock, encoding='utf-8')
    _git(work, 'commit', '-am', 'build(deps): relock to the newest resolution')
    _git(work, 'push', 'origin', 'int/line')
    _git(work, 'checkout', 'pr/x')


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone on ``pr/x`` cut from ``int/line``, after which ``int/line`` moved on origin."""
    origin = tmp_path / 'origin.git'
    _git(tmp_path, 'init', '--bare', '-b', 'stable', str(origin))
    work = tmp_path / 'work'
    _git(tmp_path, 'clone', str(origin), str(work))
    (work / 'pyproject.toml').write_text(_DECL, encoding='utf-8')
    (work / 'uv.lock').write_text('seed lock\n', encoding='utf-8')
    _git(work, 'checkout', '-b', 'int/line')
    _git(work, 'add', '.')
    _git(work, 'commit', '-m', 'chore: seed')
    _git(work, 'branch', 'pr/x')
    _git(work, 'commit', '--allow-empty', '-m', 'chore: integration moves on', at=_OLD)
    _git(work, 'push', 'origin', 'int/line')
    _git(work, 'checkout', 'pr/x')
    _git(work, 'commit', '--allow-empty', '-m', 'feat: x')
    return work


def _line(work: Path, branch: str = 'pr/x', sha: str | None = None) -> str:
    tip = sha or _git(work, 'rev-parse', 'HEAD')
    return f'refs/heads/{branch} {tip} refs/heads/{branch} {_ZERO}\n'


def test_a_head_behind_integration_past_the_window_is_refused_naming_sync_and_once_synced_passes(repo: Path) -> None:
    (why,) = refusals(repo, _line(repo), fetch=fetch_ref, kit=_kit_current)
    assert RULE in why
    assert 'lacks 1 landings (' in why
    assert f'of origin/int/line, past the window of {LAG_WINDOW.total_seconds() / 3600:.1f} h' in why
    assert SYNC in why
    _git(repo, 'merge', '--no-edit', 'origin/int/line')
    assert refusals(repo, _line(repo), fetch=fetch_ref, kit=_kit_current) == [], 'CONTROL: synced'


def test_a_head_just_inside_the_time_window_passes_and_just_outside_is_refused(repo: Path) -> None:
    """Integration moves on while the head's tests run: within the window that is current enough.

    The age is the missed landing's committer time to now. PLANTED CONTROL: one second past the window refuses.
    """
    head = _git(repo, 'rev-parse', 'HEAD')
    assert behind(repo, head, 'int/line', now=lambda: _OLD + (LAG_WINDOW - _SECOND).total_seconds()) is None
    assert behind(repo, head, 'int/line', now=lambda: _OLD + (LAG_WINDOW + _SECOND).total_seconds()) is not None


def test_the_window_ages_integrations_first_parent_landing_not_what_it_merged(repo: Path) -> None:
    """A PR merged into integration lands when its merge does, however old the commits it held."""
    _git(repo, 'merge', '--no-edit', 'origin/int/line')  # the head holds the old landing
    _git(repo, 'checkout', '-b', 'pr/other', 'origin/int/line')
    for n in range(3):
        _git(repo, 'commit', '--allow-empty', '-m', f'feat: other {n}', at=_OLD + n)
    _git(repo, 'checkout', '-B', 'int/line', 'origin/int/line')
    landed = _OLD + 86_400
    _git(repo, 'merge', '--no-ff', '--no-edit', 'pr/other', at=landed)
    _git(repo, 'push', 'origin', 'int/line')
    _git(repo, 'checkout', 'pr/x')
    head = _git(repo, 'rev-parse', 'HEAD')
    at = landed + 2 * 3600
    assert behind(repo, head, 'int/line', window=3 * _HOUR, now=lambda: at) is None
    assert behind(repo, head, 'int/line', window=_HOUR, now=lambda: at) is not None, 'CONTROL: the merge is 2 h old'


def test_the_behind_check_reads_origin_afresh_never_a_stale_remote_ref(repo: Path) -> None:
    """The local origin/int/line is rewound to the head's base: only the fetch shows the head is behind."""
    _git(repo, 'update-ref', 'refs/remotes/origin/int/line', 'pr/x~1')
    assert behind(repo, _git(repo, 'rev-parse', 'HEAD'), 'int/line') is not None


def test_a_failed_fetch_refuses_with_the_networks_reason(repo: Path) -> None:
    _git(repo, 'merge', '--no-edit', 'origin/int/line')
    (why,) = refusals(repo, _line(repo), fetch=lambda _root, _branch: 'forge unreachable', kit=_kit_current)
    assert 'could not be fetched' in why
    assert 'forge unreachable' in why


def test_a_lock_equal_to_integrations_is_current_however_old_its_pins(repo: Path, tmp_path: Path) -> None:
    """Measured on a consumer, 2026-11-30: a head whose lock was integration's own blob was refused for pin lag.

    Lock lag is integration's property (``lock/lag``, the rolling relock), never a per-PR condition: the lock here
    pins a sibling whose line cannot even be fetched, and the head is current because the blob is integration's.
    """
    gone = (tmp_path / 'gone' / 'dev-lab.git').as_uri()
    _integration_relocks(repo, _LOCK_PINNING_THE_KIT.replace('https://forge.example/t/dev-lab.git', gone))
    _git(repo, 'merge', '--no-edit', 'origin/int/line')
    head = _git(repo, 'rev-parse', 'HEAD')
    assert _git(repo, 'rev-parse', f'{head}:uv.lock') == _git(repo, 'rev-parse', 'origin/int/line:uv.lock')
    assert lock_differs(repo, head, 'int/line') is None
    assert judge(repo, head, 'int/line') == []


def test_a_lock_behind_integrations_is_refused_naming_the_merge_door_and_is_equal_once_merged(repo: Path) -> None:
    """Integration relocked a moment ago -- inside the window, so BEHIND is silent -- and the head never moved it."""
    _git(repo, 'merge', '--no-edit', 'origin/int/line')
    _integration_relocks(repo, 'the relocked lock\n')
    head = _git(repo, 'rev-parse', 'HEAD')
    (why,) = judge(repo, head, 'int/line')
    assert why.startswith(f"{RULE}: uv.lock of {head[:12]} differs from origin/int/line's; merge int/line (door: ")
    assert SYNC in why
    assert 'own lock change' not in why
    _git(repo, 'merge', '--no-edit', 'origin/int/line')
    assert judge(repo, _git(repo, 'rev-parse', 'HEAD'), 'int/line') == [], 'CONTROL: merged, the lock is equal'


def test_a_lock_the_branch_moved_itself_is_refused_unless_it_declares_the_dependency_change(repo: Path) -> None:
    """A relock riding on a child is a second lock (seven of them on one train, 2026-11-30).

    PLANTED CONTROLS: the same lock change passes beside a ``pyproject.toml`` change, and under the relock's own
    ``Relock-Scope:`` trailer.
    """
    _git(repo, 'merge', '--no-edit', 'origin/int/line')
    (repo / 'uv.lock').write_text('a private relock\n', encoding='utf-8')
    _git(repo, 'commit', '-am', 'build(deps): relock on the child')
    head = _git(repo, 'rev-parse', 'HEAD')
    why = lock_differs(repo, head, 'int/line')
    assert why is not None
    assert "differs from origin/int/line's; merge int/line (door: " in why
    assert "the branch's own lock change declares no dependency change" in why
    assert 'pyproject.toml' in why
    assert f'{SCOPE}:' in why
    _git(repo, 'commit', '--allow-empty', '-m', 'build(deps): declare the relock', '-m', f'{SCOPE}: in-house')
    assert lock_differs(repo, _git(repo, 'rev-parse', 'HEAD'), 'int/line') is None, 'CONTROL: the trailer'
    _git(repo, 'reset', '-q', '--hard', head)
    (repo / 'pyproject.toml').write_text(_DECL + "\n[project]\ndependencies = ['numpy']\n", encoding='utf-8')
    _git(repo, 'commit', '-am', 'build(deps): add numpy')
    assert lock_differs(repo, _git(repo, 'rev-parse', 'HEAD'), 'int/line') is None, 'CONTROL: the manifest'


def test_the_lock_is_read_at_the_pushed_head_never_the_working_tree(repo: Path) -> None:
    """A later commit and an uncommitted edit move the lock; the reading is the pushed head's. PLANTED: no lock."""
    _git(repo, 'merge', '--no-edit', 'origin/int/line')
    old = _git(repo, 'rev-parse', 'HEAD')
    (repo / 'uv.lock').write_text('newer lock\n', encoding='utf-8')
    _git(repo, 'commit', '-am', 'build: newer lock')
    (repo / 'uv.lock').write_text('dirty lock\n', encoding='utf-8')
    assert lock_differs(repo, old, 'int/line') is None
    assert lock_differs(repo, _git(repo, 'rev-parse', 'HEAD'), 'int/line') is not None, 'CONTROL: the commit'
    _git(repo, 'checkout', '--', 'uv.lock')  # git rm refuses a file with uncommitted changes
    _git(repo, 'rm', '-q', 'uv.lock')
    _git(repo, 'commit', '-m', 'build: no lock')
    assert lock_differs(repo, _git(repo, 'rev-parse', 'HEAD'), 'int/line') is not None, 'a dropped lock differs'


def test_a_machine_branch_and_a_deletion_are_not_judged(repo: Path) -> None:
    """The relock is what makes a lock fresh. PLANTED CONTROL: the same tip pushed as pr/x is refused."""
    machine = _line(repo, RELOCK_BRANCH)
    deletion = f'(delete) {_ZERO} refs/heads/pr/x {_git(repo, "rev-parse", "HEAD")}\n'

    def stale_kit(_root: Path, _sha: str) -> str:
        return 'stale kit'

    _integration_relocks(repo, 'the relocked lock\n')
    assert refusals(repo, machine + deletion, fetch=fetch_ref, kit=stale_kit) == []
    assert len(refusals(repo, _line(repo), fetch=fetch_ref, kit=stale_kit)) == 3, 'the kit, BEHIND, the lock'


def test_ready_never_refuses_a_stale_head_or_a_lagging_lock_only_an_unfetchable_one(repo: Path) -> None:
    """D452 (dev-lab #1372): staleness alone is never a refusal; the landing catches the head up itself.

    PLANTED CONTROLS: the same heads ARE judged by :func:`judge` (the alarm), and a head origin cannot serve is
    still refused. Ready is a forge call (ruling 2026-11-13): a dirty checkout has no say.
    """
    forge = StateForge()
    _git(repo, 'push', 'origin', 'pr/x')
    head = _git(repo, 'rev-parse', 'HEAD')
    number = forge.add_pull('pr/x', 'int/line', title='WIP: x', sha=head)
    assert any('past the window of' in why for why in judge(repo, head, 'int/line')), 'CONTROL: it is behind'
    (repo / 'uv.lock').write_text('an unrelated local edit\n', encoding='utf-8')
    assert ready_refusals(repo, forge, forge.pr_view(number)) == [], 'behind, from a dirty checkout: admitted'
    _git(repo, 'checkout', '--', 'uv.lock')
    _git(repo, 'merge', '--no-edit', 'origin/int/line')
    _git(repo, 'push', 'origin', 'pr/x')
    forge.pulls[number]['head']['sha'] = head = _git(repo, 'rev-parse', 'HEAD')
    _integration_relocks(repo, 'the relocked lock\n')
    assert any('uv.lock' in why for why in judge(repo, head, 'int/line')), 'CONTROL: its lock differs'
    assert ready_refusals(repo, forge, forge.pr_view(number)) == [], 'a lagging uv.lock is derived: admitted'

    def unreachable(_root: Path, _ref: str) -> str:
        return 'network down'

    (why,) = ready_refusals(repo, forge, forge.pr_view(number), fetch=unreachable)
    assert 'could not be fetched: network down' in why


def test_no_door_of_pr_current_reads_how_far_a_pin_lags_its_sibling() -> None:
    """Lock lag is integration's (``lock/lag``, the rolling relock): no door here takes a lag reading."""
    for judged_by in (lock_differs, judge, head_refusals, refusals, ready_refusals):
        assert 'read' not in inspect.signature(judged_by).parameters, judged_by.__name__


def test_pr_current_reads_the_one_lag_window_for_integration_too() -> None:
    """DECISION 14: the integration window is ``lock/lag``'s, read at every door that judges staleness."""
    assert 'window' not in inspect.signature(ready_refusals).parameters, 'ready never judges staleness (D452)'
    for judged_by in (behind, judge, head_refusals, refusals):
        assert inspect.signature(judged_by).parameters['window'].default == LAG_WINDOW, judged_by.__name__


_KIT = 'a' * 40
_LOCK_PINNING_THE_KIT = (
    'version = 1\n\n[[package]]\nname = "dev-lab"\nversion = "0.1.0"\n'
    f'source = {{ git = "https://forge.example/t/dev-lab.git?branch=integrate%2Fmain#{_KIT}" }}\n'
)


def test_a_push_from_a_venv_off_the_pushed_lock_is_refused_naming_the_bootstrap_door(repo: Path) -> None:
    """The stale kit: the hooks judging this push ran a dev-lab the pushed tip's lock does not pin.

    PLANTED CONTROLS: the pinned kit passes; a sibling the lock does not pin by git is not judged.
    """
    (repo / 'uv.lock').write_text(_LOCK_PINNING_THE_KIT, encoding='utf-8')
    _git(repo, 'commit', '-qam', 'build: lock the kit')
    (repo / 'uv.lock').write_text('the working tree is not the pushed tip\n', encoding='utf-8')
    head = _git(repo, 'rev-parse', 'HEAD')
    why = kit_stale(repo, head, installed=lambda: (Installed('dev-lab', 'b' * 40),))
    assert why is not None
    assert RULE in why
    assert f'dev-lab installed {"b" * 12}, uv.lock pins {_KIT[:12]}' in why
    assert '-m dev_lab.dev.dep --bootstrap' in why
    assert kit_stale(repo, head, installed=lambda: (Installed('dev-lab', _KIT),)) is None, 'CONTROL: current kit'
    assert kit_stale(repo, head, installed=lambda: (Installed('elsewhere', 'b' * 40),)) is None, 'not pinned'


def test_the_kit_is_judged_once_per_push_and_never_on_an_unjudged_branch(repo: Path) -> None:
    seen: list[str] = []

    def kit(_root: Path, sha: str) -> str | None:
        seen.append(sha)
        return 'stale kit'

    _git(repo, 'merge', '--no-edit', 'origin/int/line')
    two = _line(repo) + _line(repo, 'pr/y')
    assert refusals(repo, two, fetch=fetch_ref, kit=kit) == ['stale kit']
    assert len(seen) == 1
    assert refusals(repo, _line(repo, RELOCK_BRANCH), fetch=fetch_ref, kit=kit) == []
    assert len(seen) == 1, 'CONTROL: a machine branch reads no kit'


def _unreadable_exc(kind: str) -> Exception:
    if kind == 'kit-older':
        try:
            policy_from('[tool.dev_lab.integrator]\nfuture_key = 1\n', 'sha:pyproject.toml')
        except KitOlderThanDeclaration as exc:
            return exc
    if kind == 'kit-older-bare':
        return KitOlderThanDeclaration('unknown key')
    if kind == 'undeclared':
        try:
            policy_from('', 'sha:pyproject.toml')
        except IntegrationNotDeclared as exc:
            return exc
    return subprocess.CalledProcessError(128, ['git', 'show'])


@pytest.mark.parametrize('kind', ['kit-older', 'kit-older-bare', 'undeclared', 'git-failed'])
def test_an_unreadable_integrator_names_one_door_on_its_own_line(
    repo: Path, kind: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """O97: every unreadable-integrator warning names its door once (no missing or duplicate ``Door:``)."""
    raised = _unreadable_exc(kind)

    def broken(_root: Path, _rev: str) -> object:
        raise raised

    monkeypatch.setattr(prcurrent, 'policy_at', broken)
    monkeypatch.setattr(prcurrent, 'kit_stale', _kit_current)
    monkeypatch.chdir(repo)
    monkeypatch.setattr('sys.stdin', io.StringIO(_line(repo)))
    assert prcurrent.main([]) == 1
    stderr = capsys.readouterr().err
    assert f'WARNING: {RULE}:' in stderr
    assert 'declares no readable integrator:' in stderr
    assert names_its_door(stderr), stderr
    assert stderr.count('Door:') == 1, stderr
    if kind.startswith('kit-older'):
        assert 'dev_lab.dev.venvfollow' in stderr
        assert 'worktree' in stderr
    elif kind == 'undeclared':
        assert '[tool.dev_lab.integrator]' in stderr
    else:
        assert 'dev_lab.dev.netverb' in stderr
