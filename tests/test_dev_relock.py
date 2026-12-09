"""The forge relocks integration through ONE ROLLING pull request, in-house moves at once, third-party on a cadence.

The staleness reading is ``lockcheck.stale`` -- the one staleness reading -- so these cases plant that reading
(and the door's rewrite of the lock) and run everything else for real: a bare ``origin``, a clone fetching
``origin/integrate/main``, a worktree, a commit, ``ls-remote`` and a leased force-push.
"""

from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from dev_lab.dev import _dep_project, forgeservesteps, locklag, relock, uvfollow
from dev_lab.dev._dep_project import OtherUvRefused
from dev_lab.dev._relock_lockfile import dist_of, floated, in_house, line_of
from dev_lab.dev.forgealarm import DRIFT, PROMPTS, Alarm
from dev_lab.dev.forgesync import relock_floating
from dev_lab.dev.forgework import Client, PullRequest
from dev_lab.dev.labsession import ORIGIN_HOST
from dev_lab.dev.lanepolicy import FAMILY_INTEGRATION, Policy
from dev_lab.dev.lockcheck import UV_PIN
from dev_lab.dev.locklag import LAG_WINDOW, Lag, _behind, floating_lag, hours, lag_of
from dev_lab.dev.relock import (
    BRANCH,
    DEFAULT_CADENCE,
    SCOPE,
    TITLE,
    RelockFailed,
    _tree_python,
    cadence,
    carry,
    chosen,
    rerender,
)

_DECLARED = Policy(integration='integrate/main')  # every repo declares its integration branch (D83)

_GIT = shutil.which('git') or 'git'
_PINT = 'uv.lock is not the newest resolution: Update pint v0.26.1 -> v0.26.2'
_SIBLING = 'uv.lock is not the newest resolution: Update lab-commons v0.3.1 -> v0.3.2'
_DAY = 86400.0

#: A lock sourcing one sibling from git FOLLOWING its line, one git package held at a tag, and one index package.
_LOCK = """version = 1

[[package]]
name = "lab-commons"
source = { git = "https://github.com/DawnEver/lab-commons.git#ed24ab516a140b62b77a89a1b546d5fee8903d22" }

[[package]]
name = "held_dep"
source = { git = "https://example.invalid/held.git?tag=v1#0123456789abcdef0123456789abcdef01234567" }

[[package]]
name = "pint"
source = { registry = "https://pypi.org/simple" }
"""


class _Attempt:
    def __init__(self, output: str) -> None:
        self.output = output


class _Report:
    """The shape ``stale`` reads: ok, its last attempt's output, and a remedy."""

    ok = True
    remedy = ''

    def __init__(self, output: str = '') -> None:
        self.attempts = (_Attempt(output),) if output else ()


def _resolving(*changes: str) -> Callable[[Path], _Report]:
    output = ''.join(f'{change.partition("resolution: ")[2]}\n' for change in changes)
    return lambda _tree: _Report(output)


_fresh = _resolving()
_stale = _resolving(_PINT)


def _git(root: Path, *argv: str) -> str:
    done = subprocess.run(
        [_GIT, '-C', str(root), *argv], check=False, capture_output=True, text=True, encoding='utf-8', timeout=120
    )  # fmt: skip
    assert done.returncode == 0, f'{argv}: {done.stderr}'
    return done.stdout.strip()


def _commit(world: tuple[Path, Path, str], message: str, files: dict[str, str]) -> str:
    """Commit *files* on the seed's integration, push it, fetch it into the clone; the new tip."""
    clone, origin, _ = world
    seed = origin.parent / 'seed'
    for name, text in files.items():
        (seed / name).parent.mkdir(parents=True, exist_ok=True)
        (seed / name).write_text(text, encoding='utf-8')
    _git(seed, 'add', '-A')
    _git(seed, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', message)
    _git(seed, 'push', '-q', str(origin), 'integrate/main')
    _git(clone, 'fetch', '-q', 'origin')
    return _git(clone, 'rev-parse', 'origin/integrate/main')


@pytest.fixture
def world(tmp_path: Path) -> tuple[Path, Path, str]:
    """``(clone, origin, integration sha)``: a clone whose ``origin/integrate/main`` commits a lock."""
    origin, seed, clone = tmp_path / 'origin.git', tmp_path / 'seed', tmp_path / 'clone'
    _git(tmp_path, 'init', '-q', '--bare', str(origin))
    _git(tmp_path, 'init', '-q', '-b', 'integrate/main', str(seed))
    (seed / 'pyproject.toml').write_text('[project]\nname = "x"\nversion = "0"\n', encoding='utf-8')
    (seed / 'uv.lock').write_text(_LOCK, encoding='utf-8')
    _git(seed, 'add', '-A')
    _git(seed, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'seed')
    _git(seed, 'push', '-q', str(origin), 'integrate/main')
    _git(tmp_path, 'clone', '-q', '-b', 'integrate/main', str(origin), str(clone))
    _git(clone, 'config', 'user.name', 't')
    _git(clone, 'config', 'user.email', 't@t')
    return clone, origin, _git(clone, 'rev-parse', 'origin/integrate/main')


class _Door:
    """The dependency door: appends a line to the lock and records which packages it was told to move."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, tree: Path, packages: Sequence[str]) -> int:
        self.calls.append(tuple(packages))
        with (tree / 'uv.lock').open('a', encoding='utf-8') as lock:
            lock.write(f'# relocked {len(self.calls)}\n')
        return 0


def _never(_tree: Path, _packages: Sequence[str]) -> int:
    msg = 'the door must not run'
    raise AssertionError(msg)


class _Forge:
    """The forge calls a relock makes: list the open pull requests, open one, rewrite one's body, close one."""

    def __init__(self) -> None:
        self.open: list[PullRequest] = []
        self.created: list[tuple[str, str, str, str]] = []
        self.edited: list[tuple[int, str]] = []
        self.closed: list[int] = []

    def pulls(self) -> list[PullRequest]:
        return self.open

    def create(self, title: str, body: str, *, head: str, base: str, draft: bool) -> PullRequest:
        assert draft is False, 'a relock is done work'
        self.created.append((title, body, head, base))
        pull = PullRequest(99, title, 'open', body, 'https://forge/pulls/99', 'serve', head, base)
        self.open.append(pull)
        return pull

    def edit(self, number: int, body: str) -> None:
        self.edited.append((number, body))

    def close(self, number: int) -> None:
        self.closed.append(number)
        self.open = [pull for pull in self.open if pull.number != number]


def _carry(clone: Path, forge: _Forge, *, now: float = 0.0, **seams: object) -> str:
    seams.setdefault('upgrade', _Door())
    # Every world's pyproject.toml makes the pythontoolchain renderer due (rust-toolchain.toml adds lockcheck's);
    # the fake door syncs no .venv, so the render is a seam unless a test passes its own.
    seams.setdefault('rerender', lambda _tree: ())
    return carry(
        clone, _DECLARED, pulls=forge.pulls, create=forge.create, edit=forge.edit, close=forge.close, now=now,
        **cast('dict[str, Any]', seams),
    )  # fmt: skip


def _scope(origin: Path) -> str:
    return _git(origin, 'log', '-1', f'--format=%(trailers:key={SCOPE},valueonly)', BRANCH)


# --- reading ------------------------------------------------------------------------------------------------


def test_the_dist_is_the_word_the_change_names() -> None:
    assert dist_of(_PINT) == 'pint'
    assert dist_of('uv.lock is not the newest resolution: Add ruff v0.17.1') == 'ruff'
    assert dist_of('uv.lock is not the newest resolution: something else entirely') == 'lock'
    assert dist_of(f'{UV_PIN} is not the newest uv: 0.13.7 -> 0.14.0') == 'uv'


def test_in_house_is_a_git_source_following_a_line_read_off_the_lock() -> None:
    """PLANTED control: a git source held at a tag and an index package are third-party."""
    assert in_house(_LOCK) == {'lab-commons'}
    assert in_house('not toml [') == frozenset(), 'an unreadable lock follows nothing'


_SIBLING_SHA = 'ed24ab516a140b62b77a89a1b546d5fee8903d22'
_BRANCHED = _LOCK.replace('lab-commons.git#', 'lab-commons.git?branch=release%2Fx#')


def test_the_lag_reading_follows_the_sources_branch() -> None:
    asked: list[str] = []
    floating_lag(_BRANCHED, _HOUR, behind=lambda _url, branch, _sha: asked.append(branch) or _CURRENT)
    assert asked == ['release/x']
    assert floating_lag('not toml [', _HOUR, behind=_never_counted) == (), 'PLANTED CONTROL: nothing floats, none read'


_HOUR = timedelta(hours=1)
_CURRENT = Lag(0, timedelta(0))
_SECOND = timedelta(seconds=1)


def _never_counted(_url: str, _branch: str, _sha: str) -> Lag:
    raise AssertionError


def test_current_enough_is_the_one_time_window() -> None:
    """User ruling 2026-11-15: a pin whose oldest missed landing is within :data:`LAG_WINDOW` is current enough.

    PLANTED CONTROLS: a current pin passes; just inside passes however many landings it missed; just outside refuses
    naming the sibling, the landings, the hours and the window.
    """
    assert floating_lag(_LOCK, LAG_WINDOW, behind=lambda _u, _b, _s: _CURRENT) == (), 'a current pin'
    inside = Lag(200, LAG_WINDOW - _SECOND)
    assert floating_lag(_LOCK, LAG_WINDOW, behind=lambda _u, _b, _s: inside) == (), (
        'just inside: a count does not decide'
    )
    (why,) = floating_lag(_LOCK, LAG_WINDOW, behind=lambda _u, _b, _s: Lag(1, LAG_WINDOW + _SECOND))
    assert 'lab-commons 1 landings' in why
    assert f'(window {hours(LAG_WINDOW)})' in why


def test_relock_floating_moves_only_the_siblings_and_raises_on_a_failed_door(tmp_path: Path) -> None:
    """PLANTED CONTROL: a tree with no lock moves nothing and never calls the door."""
    asked: list[Sequence[str]] = []
    assert relock_floating(tmp_path, upgrade=lambda _t, names: asked.append(names) or 0) == ()
    assert asked == []
    (tmp_path / 'uv.lock').write_text(_LOCK, encoding='utf-8')
    assert relock_floating(tmp_path, upgrade=lambda _t, names: asked.append(names) or 0) == ('lab-commons',)
    assert asked == [('lab-commons',)]
    with pytest.raises(RelockFailed, match='exited 3'):
        relock_floating(tmp_path, upgrade=lambda _t, _names: 3)


def test_before_the_cadence_only_sibling_moves_are_chosen() -> None:
    """PLANTED control: due, every move is chosen; the toolchain and the uv pin are never siblings."""
    rust = 'rust-toolchain.toml is not the newest stable: 1.99.0 -> 1.99.1'
    found = (_PINT, _SIBLING, rust)
    assert chosen(found, frozenset({'lab-commons'}), due=False) == (_SIBLING,)
    assert chosen(found, frozenset({'lab-commons'}), due=True) == found


def test_the_cadence_is_declared_once_in_the_repo_default_daily() -> None:
    assert cadence('[project]\nname = "x"\n') == DEFAULT_CADENCE == timedelta(days=1)
    assert cadence('[tool.dev_lab.relock]\nthird_party_every = "12 h"\n') == timedelta(hours=12)
    with pytest.raises(ValueError, match='unknown key'):
        cadence('[tool.dev_lab.relock]\nevery = "1 d"\n')
    with pytest.raises(ValueError, match='is a bare number'):
        cadence('[tool.dev_lab.relock]\nthird_party_every = "24"\n')


# --- the rolling pull request --------------------------------------------------------------------------------


def test_a_stale_integration_lock_is_carried_as_the_one_rolling_pull_request(world: tuple[Path, Path, str]) -> None:
    """PLANTED control: the same integration with a fresh lock pushes and opens nothing."""
    clone, origin, sha = world
    forge = _Forge()
    said = _carry(clone, forge, resolve=_fresh, upgrade=_never)
    assert said == f'the lock of integrate/main at {sha[:12]} needs no relock'
    assert (forge.created, _git(origin, 'branch', '--list', BRANCH)) == ([], '')

    door = _Door()
    said = _carry(clone, forge, resolve=_stale, upgrade=door)
    assert said == f'relocked integrate/main at {sha[:12]} onto {BRANCH} (full, 1 move(s)): https://forge/pulls/99'
    ((title, body, head, base),) = forge.created
    assert (head, base, title) == (BRANCH, 'integrate/main', TITLE)
    assert _PINT in body
    assert door.calls == [()], 'never relocked before: third-party is due, the door upgrades everything'
    assert _git(origin, 'rev-parse', f'{BRANCH}^') == sha, 'the relock is one commit on integration'
    assert _git(origin, 'diff', '--name-only', sha, BRANCH) == 'uv.lock', 'it moves the lock and nothing else'
    assert _git(origin, 'log', '-1', '--format=%s', BRANCH) == TITLE
    assert _scope(origin) == 'full'
    assert _git(clone, 'worktree', 'list', '--porcelain').count('worktree ') == 1, 'its worktree is removed'
    assert _git(clone, 'status', '--porcelain') == '', 'the serving checkout is never written'


def test_an_open_relock_carrying_these_moves_on_this_tip_is_left_alone(world: tuple[Path, Path, str]) -> None:
    clone, origin, _ = world
    forge = _Forge()
    _carry(clone, forge, resolve=_stale)
    head = _git(origin, 'rev-parse', BRANCH)
    said = _carry(clone, forge, resolve=_stale, upgrade=_never)
    assert said == '#99 already carries the 1 move(s) integrate/main needs'
    assert (_git(origin, 'rev-parse', BRANCH), len(forge.created), forge.edited) == (head, 1, [])


def test_a_newer_resolution_updates_the_same_pull_request_in_place(world: tuple[Path, Path, str]) -> None:
    """At most ONE relock PR: a tick finding new staleness rewrites the one branch and body, opens nothing."""
    clone, origin, sha = world
    forge = _Forge()
    _carry(clone, forge, resolve=_stale)
    newer = 'uv.lock is not the newest resolution: Update pint v0.26.1 -> v0.26.3'
    said = _carry(clone, forge, resolve=_resolving(newer))
    assert said == f'rebuilt #99 on {sha[:12]} (full, 1 move(s)): https://forge/pulls/99'
    assert len(forge.created) == 1
    ((number, body),) = forge.edited
    assert number == 99
    assert newer in body
    assert _PINT not in body
    assert _git(origin, 'rev-parse', f'{BRANCH}^') == sha, 'still ONE commit on integration'
    assert newer in _git(origin, 'log', '-1', '--format=%B', BRANCH)


def test_an_integration_that_moved_while_the_pull_request_was_open_is_rebuilt_on(
    world: tuple[Path, Path, str],
) -> None:
    clone, origin, _ = world
    forge = _Forge()
    _carry(clone, forge, resolve=_stale)
    tip = _commit(world, 'feat: integration moves', {'a.txt': 'a\n'})
    said = _carry(clone, forge, resolve=_stale)
    assert said.startswith(f'rebuilt #99 on {tip[:12]}')
    assert _git(origin, 'rev-parse', f'{BRANCH}^') == tip, 'rebuilt on the new tip, never merged into'
    assert _git(origin, 'diff', '--name-only', tip, BRANCH) == 'uv.lock'


def test_an_open_relock_integration_no_longer_needs_is_closed(world: tuple[Path, Path, str]) -> None:
    clone, _, sha = world
    forge = _Forge()
    _carry(clone, forge, resolve=_stale)
    said = _carry(clone, forge, resolve=_fresh, upgrade=_never)
    assert said == f'closed #99: integrate/main at {sha[:12]} needs no relock'
    assert forge.closed == [99]


def test_a_push_that_lost_its_lease_to_a_racing_writer_is_a_named_refusal(world: tuple[Path, Path, str]) -> None:
    """PLANTED control: the same push with origin's real head as its lease lands (every case above)."""
    clone, origin, _ = world
    forge = _Forge()
    _carry(clone, forge, resolve=_stale)
    raced = _git(origin, 'rev-parse', BRANCH)
    with pytest.raises(RelockFailed, match='lease'):
        _carry(clone, forge, resolve=_resolving(_SIBLING), remote_head=lambda _root: '0' * 39 + '1')
    assert _git(origin, 'rev-parse', BRANCH) == raced, "the racing writer's head stands"


# --- the cadence --------------------------------------------------------------------------------------------


def _relocked_fully(world: tuple[Path, Path, str]) -> float:
    """Give integration's history a full relock commit; its commit time."""
    _commit(world, f'{TITLE}\n\n{SCOPE}: full', {'uv.lock': _LOCK + '# relocked\n'})
    return float(_git(world[0], 'log', '-1', '--format=%ct', 'origin/integrate/main'))


def test_an_in_house_move_before_the_cadence_moves_only_the_sibling(world: tuple[Path, Path, str]) -> None:
    """PLANTED control: the same staleness a cadence later moves everything, through one full upgrade."""
    clone, origin, _ = world
    at = _relocked_fully(world)
    forge, door = _Forge(), _Door()
    said = _carry(clone, forge, now=at + 3600, resolve=_resolving(_PINT, _SIBLING), upgrade=door)
    assert '(in-house, 1 move(s))' in said
    assert door.calls == [('lab-commons',)], 'only the sibling is named to the door'
    ((_, body, _, _),) = forge.created
    carried, _, held = body.partition('held for the cadence')
    assert _SIBLING in carried
    assert _PINT in held
    assert _PINT not in carried
    assert _scope(origin) == 'in-house'

    said = _carry(clone, forge, now=at + _DAY, resolve=_resolving(_PINT, _SIBLING), upgrade=door)
    assert '(full, 2 move(s))' in said
    assert door.calls[-1] == ()
    assert _scope(origin) == 'full'


def test_third_party_only_staleness_waits_for_the_cadence(world: tuple[Path, Path, str]) -> None:
    """PLANTED control: a cadence after the last full relock, the same staleness is carried."""
    clone, origin, _ = world
    at = _relocked_fully(world)
    forge = _Forge()
    said = _carry(clone, forge, now=at + 3600, resolve=_stale, upgrade=_never)
    assert said.endswith('needs no relock; 1 third-party move(s) held for the cadence')
    assert (forge.created, _git(origin, 'branch', '--list', BRANCH)) == ([], '')
    assert '(full, 1 move(s))' in _carry(clone, forge, now=at + _DAY, resolve=_stale)


def test_a_declared_cadence_is_read_at_the_tip(world: tuple[Path, Path, str]) -> None:
    """PLANTED control: the default cadence holds this move an hour after a full relock (the case above)."""
    at = _relocked_fully(world)
    manifest = '[project]\nname = "x"\nversion = "0"\n[tool.dev_lab.relock]\nthird_party_every = "1 h"\n'
    _commit(world, 'build: hourly third-party relock', {'pyproject.toml': manifest})
    assert '(full, 1 move(s))' in _carry(world[0], _Forge(), now=at + 3600, resolve=_stale)


# --- refusals and seams kept from the single-shot relock -----------------------------------------------------


def test_a_door_that_moves_nothing_is_a_named_refusal(world: tuple[Path, Path, str]) -> None:
    """The resolution says stale and the door leaves the lock as it was: refused, never an empty PR."""
    clone, origin, _ = world
    forge = _Forge()
    with pytest.raises(RelockFailed, match=r'left uv\.lock unchanged'):
        _carry(clone, forge, resolve=_stale, upgrade=lambda _t, _p: 0)
    with pytest.raises(RelockFailed, match='the dependency door exited 1'):
        _carry(clone, forge, resolve=_stale, upgrade=lambda _t, _p: 1)
    assert (forge.created, _git(origin, 'branch', '--list', BRANCH)) == ([], '')
    assert _git(clone, 'worktree', 'list', '--porcelain').count('worktree ') == 1


def test_no_integration_branch_is_a_named_refusal(tmp_path: Path) -> None:
    _git(tmp_path, 'init', '-q')
    with pytest.raises(RelockFailed, match='no origin/integrate/main'):
        _carry(tmp_path, _Forge(), resolve=_stale, upgrade=_never)


def test_no_serve_tick_relocks_each_forges_ci_does() -> None:
    """D129: freshness is ONE party's -- the CI relock job -- so the serve tick carries no relock step."""
    with pytest.raises(AttributeError):
        _ = importlib.import_module(forgeservesteps.__name__).relock
    assert 'relock' not in forgeservesteps.__all__
    with pytest.raises(AttributeError):
        _ = importlib.import_module(forgeservesteps.__name__).carry


def test_the_ci_relock_writes_the_lock_only_from_its_own_kit(monkeypatch, tmp_path: Path) -> None:
    """The CI runner is small: the door resolves ``--lock-only`` from the job's kit, never bootstrapping the tree."""
    seen: list[list[str]] = []

    def fake(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, '', '')

    monkeypatch.setattr(relock._door, 'run', fake)
    monkeypatch.setattr(relock, 'lock_writer_for', lambda _tree: str(tmp_path / 'uv.exe'))
    assert relock.lock_only_upgrade(tmp_path, ('dev-lab',)) == 0
    assert seen == [
        [
            sys.executable,
            '-m',
            'dev_lab.dev.dep',
            '--lock-upgrade',
            str(tmp_path),
            '--lock-only',
            '--upgrade-package=dev-lab',
        ]
    ]
    assert not (tmp_path / '.venv').exists()


def test_the_carry_defaults_to_the_lock_only_writer_and_renderer() -> None:
    """The carry's one caller is the CI job, so its defaults build no environment of the repo (D129)."""
    import inspect  # noqa: PLC0415

    defaults = {name: p.default for name, p in inspect.signature(carry).parameters.items()}
    assert defaults['upgrade'] is relock.lock_only_upgrade
    assert defaults['rerender'] is relock.lock_only_rerender


@pytest.mark.parametrize(
    ('source', 'spec'),
    [
        (
            'source = { git = "https://github.com/DawnEver/dev-lab?branch=integrate%2Fmain#' + 'a' * 40 + '" }',
            ['dev-lab @ git+https://github.com/DawnEver/dev-lab@' + 'a' * 40],
        ),
        ('source = { editable = "." }', None),
    ],
)
def test_the_render_kit_installs_exactly_the_pinned_dev_lab(
    tmp_path: Path, source: str, spec: list[str] | None
) -> None:
    """The renders follow the NEW pin: a kit of that commit alone (dev-lab itself: its own tree)."""
    (tmp_path / 'uv.lock').write_text(f'version = 1\n\n[[package]]\nname = "dev-lab"\n{source}\n', encoding='utf-8')
    assert relock.kit_spec(tmp_path) == (spec if spec is not None else ['-e', str(tmp_path)])


def test_planted_control_a_dev_lab_from_an_index_has_no_render_kit(tmp_path: Path) -> None:
    (tmp_path / 'uv.lock').write_text(
        'version = 1\n\n[[package]]\nname = "dev-lab"\nsource = { registry = "https://pypi.org/simple" }\n', 'utf-8'
    )
    with pytest.raises(RelockFailed, match='not a git commit'):
        relock.kit_spec(tmp_path)


def test_the_render_kit_is_a_venv_holding_only_dev_lab(monkeypatch, tmp_path: Path) -> None:
    tree = tmp_path / 'tree'
    tree.mkdir()
    (tree / 'uv.lock').write_text(
        'version = 1\n\n[[package]]\nname = "dev-lab"\nsource = { editable = "." }\n', 'utf-8'
    )
    monkeypatch.setattr(relock, 'lock_writer_for', lambda _tree: 'uv')
    ran: list[list[str]] = []
    python = relock.render_kit(tree, tmp_path / 'kit', run=lambda argv, _cwd: ran.append(argv) or 0)
    assert [argv[1] for argv in ran] == ['venv', 'pip']
    assert ran[1][-2:] == ['-e', str(tree)]
    assert ran[1][ran[1].index('--python') + 1] == python
    assert 'sync' not in {word for argv in ran for word in argv}


def test_the_ci_verb_names_the_pushed_pull_request_for_its_dispatch() -> None:
    """A push the job token makes starts no workflow: the verb hands the PR number to the dispatch step."""
    assert relock._said_pr('rebuilt #12 on abc (full, 1 move(s)): https://x/pull/12') == '12'
    assert (
        relock._said_pr('relocked integrate/main at abc onto pr/relock (full, 1 move(s)): https://x/o/r/pull/7') == '7'
    )
    assert relock._said_pr('#3 already carries the 1 move(s) integrate/main needs') == ''
    assert relock._said_pr('closed #3: integrate/main at abc needs no relock') == ''


def test_a_failed_ci_relock_is_a_drift_alarm_keyed_relock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A carry that raises is alarmed (DRIFT, about relock -- a failure, never a prompt) and fails the job."""
    raised: list[Alarm] = []
    out = tmp_path / 'out'

    def failing(*_a: object, **_k: object) -> str:
        msg = 'there is no origin/integrate/main here to relock'
        raise RelockFailed(msg)

    manifest = '[project]\nname = "x"\nversion = "0"\n[tool.dev_lab.integrator]\nintegration = "integrate/main"\n'
    (tmp_path / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    monkeypatch.setattr(relock, 'carry', failing)
    monkeypatch.setattr('dev_lab.dev.forgeclient.client_for', lambda _root: _CLIENT)
    monkeypatch.setattr('dev_lab.dev.forgepulls.pr_list', lambda _client: ())
    monkeypatch.setattr('dev_lab.dev.forgealarm.sound', lambda alarm, **_k: raised.append(alarm))
    monkeypatch.setattr('dev_lab.dev.drift.relock_finding', lambda _root: None)
    assert relock.main(['--root', str(tmp_path), '--github-output', str(out)]) == 1
    (alarm,) = raised
    assert alarm.subject == 'the integrate/main lock could not be relocked'
    assert (alarm.kind, alarm.about) == (DRIFT, 'relock')
    assert alarm.kind not in PROMPTS
    assert not out.exists(), 'nothing pushed, nothing dispatched'


def test_planted_control_a_carried_relock_hands_its_pr_and_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / 'out'
    manifest = '[project]\nname = "x"\nversion = "0"\n[tool.dev_lab.integrator]\nintegration = "integrate/main"\n'
    (tmp_path / 'pyproject.toml').write_text(manifest, encoding='utf-8')
    monkeypatch.setattr(relock, 'carry', lambda *_a, **_k: 'rebuilt #9 on abc (full, 1 move(s)): https://x/pull/9')
    monkeypatch.setattr('dev_lab.dev.forgeclient.client_for', lambda _root: _CLIENT)
    monkeypatch.setattr('dev_lab.dev.forgepulls.pr_list', lambda _client: ())
    monkeypatch.setattr('dev_lab.dev.drift.relock_finding', lambda _root: None)
    assert relock.main(['--root', str(tmp_path), '--github-output', str(out)]) == 0
    assert out.read_text(encoding='utf-8') == 'pr=9\n'


_CLIENT = cast(
    'Client',
    SimpleNamespace(pr_create=lambda *_a, **_k: None, issue_edit=lambda *_a: None, issue_close=lambda _n: None),
)


def test_a_relock_commit_is_the_forges_and_carries_no_session(monkeypatch, tmp_path: Path) -> None:
    """ONE-BRANCH-ONE-OWNER: a forge started inside a session must not stamp that session on its own commits."""
    seen: dict = {}

    def fake(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, '', '')

    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'session-from-the-host-shell')
    monkeypatch.setattr(relock._door, 'run', fake)
    relock._git(tmp_path, 'status')
    assert 'CLAUDE_CODE_SESSION_ID' not in seen['env']
    assert 'PATH' in {key.upper() for key in seen['env']}


def test_a_relock_commit_runs_the_family_commit_stage_and_carries_its_stamp(world: tuple[Path, Path, str]) -> None:
    """HOOKS-ARE-WIRED: a relock commit carries the ``Forge-Host`` stamp the head gate's ``hooks-wired`` reads.

    It commits where no hook is installed (a CI runner), so it runs the commit-msg stage itself, or every relock PR
    reads unwired.

    The world opts in to the family hooks (``[tool.dev_lab.hooks]``): a repo that does not runs no stage at all.
    PLANTED control: the integration commit made with no stage carries none.
    """
    clone, origin, _ = world
    with (clone / 'pyproject.toml').open('a', encoding='utf-8') as pyproject:
        pyproject.write('\n[tool.dev_lab.hooks]\n')
    _git(clone, 'commit', '-q', '-am', 'opt in to the family hooks')
    _git(clone, 'push', '-q', 'origin', 'HEAD:integrate/main')
    _git(clone, 'fetch', '-q', 'origin')
    sha = _git(clone, 'rev-parse', 'origin/integrate/main')
    _carry(clone, _Forge(), resolve=_stale)
    stamp = f'--format=%(trailers:key={ORIGIN_HOST},valueonly)'
    assert _git(origin, 'log', '-1', stamp, BRANCH).strip(), 'the relock commit names its origin host'
    assert _git(origin, 'log', '-1', stamp, sha).strip() == ''
    assert _scope(origin) == 'full', 'the stage keeps the relock trailer'


def test_a_toolchain_behind_the_newest_stable_is_carried_like_a_stale_lock(world: tuple[Path, Path, str]) -> None:
    """User ruling 2026-10-25: the forge refreshes ``rust-toolchain.toml`` by the same pull request as the lock."""
    clone, origin, _ = world
    sha = _commit(world, 'pin', {'rust-toolchain.toml': '[toolchain]\nchannel = "1.99.0"\n'})

    def bumped(tree: Path, _packages: Sequence[str]) -> int:
        (tree / 'rust-toolchain.toml').write_text('[toolchain]\nchannel = "1.99.1"\n', encoding='utf-8')
        return 0

    said = _carry(clone, _Forge(), resolve=_fresh, stable=lambda: '1.99.1', upgrade=bumped)
    assert said.startswith(f'relocked integrate/main at {sha[:12]} onto {BRANCH} (full, 1 move(s))')
    assert _git(origin, 'diff', '--name-only', sha, BRANCH) == 'rust-toolchain.toml'


def test_a_relock_rerenders_the_generated_workflows_in_the_same_commit(world: tuple[Path, Path, str]) -> None:
    """A relock that moves dev-lab carries what the new pin renders, in the same commit.

    2026-11-03: lab-commons pinned a dev-lab 224 commits old, so its rendered review job could not import
    the review method and passed silently.
    PLANTED control: a render that writes nothing leaves the relock the lock alone (the first carry case).
    """
    clone, origin, sha = world
    rendered: list[Path] = []

    def render(tree: Path) -> tuple[str, ...]:
        rendered.append(tree)
        workflow = tree / '.github' / 'workflows' / 'ci.yml'
        workflow.parent.mkdir(parents=True)
        workflow.write_text('{"jobs": {"review": {"steps": ["install the review method"]}}}\n', encoding='utf-8')
        (tree / '.gitignore').write_text('rendered\n', encoding='utf-8')
        return ('ciworkflows', 'famfiles')

    _carry(clone, _Forge(), resolve=_stale, rerender=render)
    assert len(rendered) == 1, 'the render runs once, after the door moved the lock'
    assert _git(origin, 'diff', '--name-only', sha, BRANCH).splitlines() == [
        '.github/workflows/ci.yml', '.gitignore', 'uv.lock',
    ], 'every renderer`s output rides, not the workflows alone'  # fmt: skip
    assert _git(origin, 'rev-parse', f'{BRANCH}^') == sha, 'still ONE commit on integration'


def test_a_render_that_fails_is_a_named_refusal_and_pushes_nothing(world: tuple[Path, Path, str]) -> None:
    clone, origin, _ = world
    forge = _Forge()

    def failing(_tree: Path) -> tuple[str, ...]:
        msg = 'the renderer famfiles exited 3'
        raise RelockFailed(msg)

    with pytest.raises(RelockFailed, match='the renderer famfiles exited 3'):
        _carry(clone, forge, resolve=_stale, rerender=failing)
    assert (forge.created, _git(origin, 'branch', '--list', BRANCH)) == ([], '')


def test_a_tree_without_its_venv_is_refused_not_rendered_with_this_interpreter(tmp_path: Path) -> None:
    """The running interpreter holds the OLD pin: rendering with it would carry the stale workflow (#71 review)."""
    (tmp_path / '.gitignore').write_text('x\n', encoding='utf-8')
    with pytest.raises(RelockFailed, match=r'no \.venv'):
        rerender(tmp_path)


def test_rerender_runs_every_due_renderer_with_the_trees_interpreter_and_names_a_failure(tmp_path: Path) -> None:
    """PLANTED CONTROL: a tree with no generated file runs nothing, so it needs no interpreter at all."""
    assert not any(line.endswith(': rendered') for line in rerender(tmp_path, run=lambda _argv, _tree: (1, '')))
    (tmp_path / '.claude' / 'hooks').mkdir(parents=True)
    (tmp_path / '.claude' / 'hooks' / 'deny-commands.cjs').write_text('x\n', encoding='utf-8')
    python = tmp_path / '.venv' / 'bin' / 'python'
    python.parent.mkdir(parents=True)
    python.write_text('', encoding='utf-8')
    ran: list[list[str]] = []
    assert 'agent_guard: rendered' in rerender(tmp_path, run=lambda argv, _tree: ran.append(argv) or (0, ''))
    assert ran == [[str(python), '-m', 'dev_lab.dev.agent_guard', '--install', '--repo', str(tmp_path)]]
    with pytest.raises(RelockFailed, match='the renderer agent_guard exited 4') as refused:
        rerender(tmp_path, run=lambda _argv, _tree: (4, 'Traceback\nUnbound: names unknown roles [relock]'))
    assert 'Unbound: names unknown roles [relock]' in str(refused.value), "the renderer's own words are carried"


def test_a_multi_line_failure_is_one_annotation_line_carrying_every_line() -> None:
    """forge-a1 2026-12-07: the ops alert reads the ``relock failed`` line, which cut uv's output at its newline."""
    failed = RelockFailed('the newest resolution could not run (... output tail:\nerror: Failed to fetch\nfatal: x)')
    line = relock.failure_line('the integrate/main lock could not be relocked', failed)
    assert '\n' not in line
    assert line.startswith('::error title=relock failed::the integrate/main lock could not be relocked: ')
    assert line.endswith('output tail: | error: Failed to fetch | fatal: x)')


def test_planted_control_a_tree_with_its_venv_renders_with_that_interpreter(tmp_path: Path) -> None:
    for python in (tmp_path / '.venv' / 'Scripts' / 'python.exe', tmp_path / '.venv' / 'bin' / 'python'):
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_text('', encoding='utf-8')
    assert Path(_tree_python(tmp_path)).parent.parent == tmp_path / '.venv'


def _uv_bumped(tree: Path, _packages: Sequence[str]) -> int:
    (tree / UV_PIN).write_text('version = "0.14.0"\nfollow = "minor"\n', encoding='utf-8')
    return 0


def test_a_uv_pin_behind_the_newest_release_is_carried_like_a_stale_lock(world: tuple[Path, Path, str]) -> None:
    """User directive 2026-11-05: the forge raises dev-lab's uv pin by the same relock pull request."""
    clone, origin, _ = world
    sha = _commit(world, 'pin uv', {UV_PIN: 'version = "0.13.7"\nfollow = "minor"\n'})
    said = _carry(
        clone, _Forge(), resolve=_fresh, uv=lambda: '0.14.0', follow_uv=lambda _version: '', upgrade=_uv_bumped
    )
    assert said.startswith(f'relocked integrate/main at {sha[:12]} onto {BRANCH}')
    assert _git(origin, 'diff', '--name-only', sha, BRANCH) == UV_PIN


def _not_followed(version: str) -> str:
    return f'uv 0.13.7 did not follow to {version}'


def test_planted_control_a_host_without_the_new_uv_refuses_the_relock_naming_the_update(
    world: tuple[Path, Path, str],
) -> None:
    """A lock is never written by the old uv: the relock RAISES naming the beside-installed release; pushes nothing."""
    clone, origin, _ = world
    _commit(world, 'pin uv', {UV_PIN: 'version = "0.13.7"\nfollow = "minor"\n'})
    with pytest.raises(RelockFailed, match=r'uv 0.14.0 release reachable'):
        _carry(
            clone,
            _Forge(),
            resolve=_fresh,
            uv=lambda: '0.14.0',
            follow_uv=lambda version: f'uv 0.13.7 did not follow to {version}',
            upgrade=_never,
        )
    assert _git(origin, 'branch', '--list', BRANCH) == ''


def test_the_lag_reading_judges_each_floated_sibling_against_the_window() -> None:
    """``lock/lag``: past the window is a sentence. PLANTED CONTROLS: AT the window is none; unmeasured refuses."""
    asked: list[tuple[str, str, str]] = []

    def behind(lag: Lag) -> Callable[[str, str, str], Lag]:
        return lambda url, branch, sha: asked.append((url, branch, sha)) or lag

    (why,) = floating_lag(_LOCK, _HOUR, behind=behind(Lag(21, _HOUR + _SECOND)))
    assert 'lab-commons 21 landings (1.0 h) behind its integrate/main (window 1.0 h)' in why
    assert asked == [('https://github.com/DawnEver/lab-commons.git', 'integrate/main', _SIBLING_SHA)]
    assert floating_lag(_LOCK, _HOUR, behind=behind(Lag(21, _HOUR))) == ()

    def offline(_url: str, _branch: str, _sha: str) -> Lag:
        msg = 'no network'
        raise RelockFailed(msg)

    (why,) = floating_lag(_LOCK, _HOUR, behind=offline)
    assert 'no network' in why


def _sibling(tmp_path: Path) -> Callable[..., str]:
    sibling = tmp_path / 'sibling'
    sibling.mkdir()

    def git(*argv: str, at: int = 1_700_000_000) -> str:
        return subprocess.run(
            [shutil.which('git') or 'git', '-C', str(sibling), '-c', 'user.name=t', '-c', 'user.email=t@t', *argv],
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=True,
            env={**os.environ, 'GIT_COMMITTER_DATE': f'@{at} +0000', 'GIT_AUTHOR_DATE': f'@{at} +0000'},
        ).stdout.strip()

    git('init', '-q', '-b', 'integrate/main')
    return git


def test_the_lag_is_aged_from_the_oldest_landing_the_pin_lacks(tmp_path: Path) -> None:
    """A treeless fetch of the sibling's line ages ``<pin>..<tip>`` from its OLDEST landing, by committer time.

    PLANTED CONTROLS: the tip itself lags nothing; a pin off the line raises; a missing line names its fetch.
    """
    git = _sibling(tmp_path)
    git('commit', '-q', '--no-verify', '--allow-empty', '-m', 'feat: pin', at=1_000)
    pin = git('rev-parse', 'HEAD')
    for n, at in enumerate((5_000, 9_000, 9_500)):
        git('commit', '-q', '--no-verify', '--allow-empty', '-m', f'feat: {n}', at=at)
    url = (tmp_path / 'sibling').as_uri()
    assert _behind(url, 'integrate/main', pin, now=lambda: 10_000.0) == Lag(3, timedelta(seconds=5_000))
    assert _behind(url, 'integrate/main', git('rev-parse', 'HEAD'), now=lambda: 10_000.0) == _CURRENT
    with pytest.raises(RelockFailed, match='is not on'):
        _behind(url, 'integrate/main', 'e' * 40)
    with pytest.raises(RelockFailed, match=r'could not be fetched \(`git fetch .* refs/heads/gone`\)'):
        _behind(url, 'gone', pin)


def test_the_lag_ages_the_first_parent_landing_never_a_merged_commit(tmp_path: Path) -> None:
    """A PR merged into the line lands when its merge does: its own older commits do not age the lag."""
    git = _sibling(tmp_path)
    git('commit', '-q', '--no-verify', '--allow-empty', '-m', 'feat: pin', at=1_000)
    pin = git('rev-parse', 'HEAD')
    git('checkout', '-q', '-b', 'pr/old')
    git('commit', '-q', '--no-verify', '--allow-empty', '-m', 'feat: written long ago', at=2_000)
    git('checkout', '-q', 'integrate/main')
    git('merge', '-q', '--no-ff', '--no-edit', 'pr/old', at=9_000)
    lag = lag_of(lambda *argv: _git_run(tmp_path / 'sibling', *argv), pin, 'HEAD', now=lambda: 10_000.0)
    assert lag == Lag(1, timedelta(seconds=1_000))


def _git_run(cwd: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [shutil.which('git') or 'git', '-C', str(cwd), *argv],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )


def test_a_lag_count_never_fetches_lazily_from_the_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pin the treeless fetch does not hold must fail locally, never start git's lazy promisor fetch.

    A lazy fetch is a GRANDCHILD network process: a timeout kills the local git, the grandchild keeps the pipe
    open, and the pre-push hook waited hours (2026-11-13). Only the one declared fetch reaches the network.
    """
    seen: list[tuple[list[str], dict[str, str]]] = []

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        env = kwargs.get('env')
        seen.append((argv, dict(env) if isinstance(env, dict) else {}))
        return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')

    monkeypatch.setattr(locklag._door, 'run', run)
    monkeypatch.setattr(locklag, 'run_network_verb', lambda *_a, **_k: SimpleNamespace(ok=True, remedy=''))
    assert locklag._behind('https://forge.example/t/sib.git', 'integrate/main', 'a' * 40) == _CURRENT
    local = [(argv, env) for argv, env in seen if 'init' not in argv]
    assert local, 'the local graph reads ran'
    assert all(env.get('GIT_NO_LAZY_FETCH') == '1' for _argv, env in local)


_A_SHA = '0123456789abcdef0123456789abcdef01234567'


@pytest.mark.parametrize(
    ('query', 'line'),
    [
        ('rev=integrate%2Fmain', 'integrate/main'),
        ('rev=integrate/main', 'integrate/main'),
        ('rev=main', 'main'),
        ('branch=release%2Fx', 'release/x'),
        ('', FAMILY_INTEGRATION),
        (f'rev={_A_SHA}', None),
        (f'rev={_A_SHA[:12]}', _A_SHA[:12]),
        ('tag=v1', None),
    ],
)
def test_a_rev_naming_a_branch_floats_and_only_a_full_sha_or_a_tag_holds(query: str, line: str | None) -> None:
    """A rev is judged by what it IS, URL-decoded: a branch floats; a full sha holds; a tag is declared held.

    PLANTED CONTROLS: the 40-hex sha and the tag hold; a 12-hex prefix is not a full sha and is not taken for one.
    """
    assert line_of(query) == line


_BRANCH_REV = _LOCK.replace('lab-commons.git#', 'lab-commons.git?rev=integrate%2Fmain#').replace(
    'held.git?tag=v1#', f'held.git?rev={_A_SHA}#'
)


def test_forge_sync_relocks_a_branch_rev_source_and_leaves_a_sha_pinned_one(tmp_path: Path) -> None:
    """The consumer defect: ``?rev=integrate%2Fmain`` was read as held, so the relock skipped it.

    PLANTED CONTROL: the source pinned at a full sha is never handed to the door.
    """
    (tmp_path / 'uv.lock').write_text(_BRANCH_REV, encoding='utf-8')
    asked: list[Sequence[str]] = []
    assert relock_floating(tmp_path, upgrade=lambda _t, names: asked.append(names) or 0) == ('lab-commons',)
    assert asked == [('lab-commons',)]
    reads: list[str] = []
    floating_lag(_BRANCH_REV, _HOUR, behind=lambda _u, branch, _s: reads.append(branch) or _CURRENT)
    assert reads == ['integrate/main'], 'the lag reads the branch the rev names'


def _ran_door(monkeypatch, tree: Path, envs: list[dict[str, str]] | None = None) -> list[str]:
    seen: list[list[str]] = []

    def fake(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        if envs is not None:
            envs.append(cast('dict[str, str]', kwargs['env']))
        return subprocess.CompletedProcess(argv, 0, '', '')

    monkeypatch.setattr(relock._door, 'run', fake)
    monkeypatch.setattr(relock, 'lock_writer_for', lambda _tree: str(tree / 'tools' / 'uv' / '0.13.9' / 'uv.exe'))
    assert relock.door_upgrade(tree, ('dev-lab',)) == 0
    return seen[0]


def test_the_lock_door_runs_the_trees_own_interpreter_not_the_callers(monkeypatch, tmp_path: Path) -> None:
    """The door runs from the tree's own environment, which holds the dev_lab its lock pins.

    2026-11-19: ``forge sync`` launched it from a STALE caller env whose older dev_lab refused the tree's alias.
    """
    for python in (tmp_path / '.venv' / 'Scripts' / 'python.exe', tmp_path / '.venv' / 'bin' / 'python'):
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_text('', encoding='utf-8')
    argv = _ran_door(monkeypatch, tmp_path)
    assert Path(argv[0]).parent.parent == tmp_path / '.venv'
    assert argv[1:] == ['-m', 'dev_lab.dev.dep', '--lock-upgrade', str(tmp_path), '--upgrade-package=dev-lab']


def test_a_tree_without_an_environment_is_bootstrapped_first_then_the_door_runs_its_own(monkeypatch, tmp_path) -> None:
    """A fresh relock worktree has no environment: the caller bootstraps it, then the door runs the tree's own.

    2026-12-01 (a consumer's verification account, every serve tick): the door ran ``--lock-upgrade`` from the
    caller's kit interpreter, which SYNC-OWNS-ITS-ENV refuses -- the relock of integration never ran. The door the
    refusal names (``dep --bootstrap <tree>``) is taken by the relock itself.
    """
    seen: list[list[str]] = []

    def fake(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        if '--bootstrap' in argv:
            python = tmp_path / '.venv' / 'bin' / 'python'
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_text('', encoding='utf-8')
        return subprocess.CompletedProcess(argv, 0, '', '')

    monkeypatch.setattr(relock._door, 'run', fake)
    monkeypatch.setattr(relock, 'lock_writer_for', lambda _tree: str(tmp_path / 'uv.exe'))
    assert relock.door_upgrade(tmp_path, ('dev-lab',)) == 0
    assert seen[0] == [sys.executable, '-m', 'dev_lab.dev.dep', '--bootstrap', str(tmp_path)]
    assert Path(seen[1][0]) == tmp_path / '.venv' / 'bin' / 'python'
    assert seen[1][1:4] == ['-m', 'dev_lab.dev.dep', '--lock-upgrade']


def test_planted_control_a_failed_bootstrap_fails_the_door_without_a_foreign_lock_upgrade(
    monkeypatch, tmp_path
) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(
        relock._door, 'run', lambda argv, **_k: seen.append(argv) or subprocess.CompletedProcess(argv, 3, '', '')
    )
    monkeypatch.setattr(relock, 'lock_writer_for', lambda _tree: str(tmp_path / 'uv.exe'))
    assert relock.door_upgrade(tmp_path) == 3
    assert len(seen) == 1, 'no --lock-upgrade under the caller after a failed bootstrap'


def test_the_door_finds_the_pinned_writer_first_on_path_whatever_kit_the_tree_runs(monkeypatch, tmp_path) -> None:
    """The caller places the pinned uv beside the host's and puts it first on the door's PATH.

    2026-11-21: ``forge sync`` ran the door from a tree whose OLDER dev_lab predates the beside-installed writer;
    it found a pip-installed uv 0.13.7 on PATH and tried ``uv self update``. Whatever kit runs the door now, the
    first uv on its PATH is already the pinned one, so no kit moves the host's uv.
    """
    envs: list[dict[str, str]] = []
    _ran_door(monkeypatch, tmp_path, envs)
    first = envs[0]['PATH'].split(os.pathsep)[0]
    assert Path(first) == tmp_path / 'tools' / 'uv' / '0.13.9'


def test_planted_control_a_writer_that_cannot_be_had_fails_the_door_by_name(monkeypatch, tmp_path) -> None:
    def refuse(_tree: Path) -> str:
        msg = 'every lock is written by uv 0.13.9, and that uv could not be had'
        raise OtherUvRefused(msg)

    monkeypatch.setattr(relock, 'lock_writer_for', refuse)
    monkeypatch.setattr(relock._door, 'run', lambda *_a, **_k: pytest.fail('the door ran without its writer'))
    with pytest.raises(relock.RelockFailed, match='could not be had'):
        relock.door_upgrade(tmp_path)


def test_lock_writer_for_never_moves_a_pip_installed_path_uv(monkeypatch, tmp_path) -> None:
    """A PATH uv of the wrong version installed by pip: the writer is the beside release; nothing self-updates."""
    path_uv = str(tmp_path / 'Python313' / 'Scripts' / 'uv.EXE')
    placed = tmp_path / 'tools' / 'uv' / '0.13.9' / 'uv.exe'
    monkeypatch.setattr(relock.shutil, 'which', lambda _name: path_uv)
    monkeypatch.setattr(_dep_project, 'installed_uv_version', lambda uv: '0.13.7' if uv == path_uv else '0.13.9')
    monkeypatch.setattr(uvfollow, 'run_network_verb', lambda *_a, **_k: pytest.fail('the PATH uv was moved'))
    monkeypatch.setattr(
        _dep_project.uvrelease,
        'writer',
        lambda wanted, uv, **_kw: str(placed) if uv == path_uv and wanted.version else pytest.fail(uv),
    )
    assert relock.lock_writer_for(tmp_path) == str(placed)


_OTHER_SHA = 'fedcba9876543210fedcba9876543210fedcba98'


@pytest.mark.parametrize(
    ('rev', 'locked', 'line'),
    [
        (_A_SHA[:8], _A_SHA, None),
        (_A_SHA[:12].upper(), _A_SHA, None),
        (_A_SHA[:8], _OTHER_SHA, _A_SHA[:8]),
        (_A_SHA[:8], '', _A_SHA[:8]),
        ('main', 'main' + _A_SHA[4:], 'main'),
    ],
)
def test_an_abbreviated_sha_rev_of_the_locked_commit_holds(rev: str, locked: str, line: str | None) -> None:
    """``rev = "595b43eb"`` resolves to the commit it abbreviates: a pin, never a branch to fetch.

    PLANTED CONTROLS: the same prefix against a different locked commit, or with no locked commit, still floats;
    a non-hex rev never holds by prefix.
    """
    assert line_of(f'rev={rev}', locked) == line


def test_the_lag_never_fetches_a_short_sha_pin_as_a_branch() -> None:
    """The consumer defect: a ``?rev=<8-hex>`` git source was fetched as ``refs/heads/<8-hex>`` and read ref-absent."""
    lock = (
        '[[package]]\nname = "triangle"\nversion = "1"\n'
        f'source = {{ git = "https://example.invalid/triangle?rev={_A_SHA[:8]}#{_A_SHA}" }}\n'
    )
    assert floated(lock) == ()
    assert floating_lag(lock, _HOUR, behind=lambda *_: pytest.fail('a pin was fetched as a branch')) == ()


# --- origin's relock head is read only off a ref line; the door's own words reach the refusal ----------------------


def _ls_remote_saying(monkeypatch: pytest.MonkeyPatch, output: str) -> None:
    from dev_lab.dev.netverb import Attempt, Diagnosis, Report  # noqa: PLC0415

    attempt = Attempt(1, 0, output, Diagnosis.SUCCEEDED)
    monkeypatch.setattr(relock, 'run_network_verb', lambda argv, **_kw: Report(tuple(argv), (attempt,), 3))
    monkeypatch.setattr(relock, '_git', lambda _root, *_argv: (0, ''))


def test_an_ls_remote_that_said_no_ref_line_is_a_named_refusal(monkeypatch, tmp_path: Path) -> None:
    """forge-a1 2026-12-08: ls-remote exited 0 saying only a credential-store ``fatal:``; it became the lease."""
    said = 'fatal: unable to get credential storage lock in 1000 ms: Permission denied'
    _ls_remote_saying(monkeypatch, said)
    with pytest.raises(RelockFailed, match=r'(?s)no ref line.*credential storage lock.*credential store'):
        relock._remote_head(tmp_path)


def test_origin_head_is_the_sha_of_the_ref_line_alone(monkeypatch, tmp_path: Path) -> None:
    sha = 'a' * 40
    _ls_remote_saying(monkeypatch, f'warning: noise\n{sha}\trefs/heads/{BRANCH}\n')
    assert relock._remote_head(tmp_path) == sha
    _ls_remote_saying(monkeypatch, '')
    assert relock._remote_head(tmp_path) == ''


def test_a_failing_lock_only_door_names_what_it_said(monkeypatch, tmp_path: Path) -> None:
    """forge-a1 2026-12-08: 'the dependency door exited 1' carried no cause; the door's last lines must."""

    def fake(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, 'Resolving\n', 'error: No solution found for pkg==9\n')

    monkeypatch.setattr(relock._door, 'run', fake)
    monkeypatch.setattr(relock, 'lock_writer_for', lambda _tree: str(tmp_path / 'uv.exe'))
    with pytest.raises(RelockFailed, match=r'exited 1.*No solution found for pkg==9'):
        relock.lock_only_upgrade(tmp_path, ())
