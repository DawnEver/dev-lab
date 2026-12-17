"""THE BREAK-GLASS SERVER NAMES ITS FOLLOW LAG AND RE-RUNS ITS FOLLOW, no ssh (:mod:`dev_lab.ops.breakglassfollow`).

MEASURED 2026-12-14: forge-a1's break-glass server ran dev-lab 13 first-parent commits behind integrate/main and
``breakglass status`` said only its sha; the follow's audit and unit were readable only over a TOTP-gated ssh.
Planted: a real follow cache (a bare repo with ``refs/follow/main``) and a planted audit. A rolled-back tip with the
host behind is a named wall; a host at the tip is none (the PLANTED CONTROL); a missing audit is said, never silent;
a lag past two follow intervals is a wall even when the audit is clean. The re-run starts only the declared unit,
once per window.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _forge_fake import git_out, run_git
from test_ops_upgrade_installs_the_locked_family import _config

from dev_lab.ops import breakglassfollow
from dev_lab.ops.breakglassfollow import RERUN_EVERY_S, SERVICE, interval_seconds, report, rerun, run_argv
from dev_lab.ops.request import FOLLOW_DOOR, FOLLOW_LINE, follow_unreported

FOLLOW = 'follow = "main"\n'


class Units:
    """``systemctl`` as the role sees it: shows a fixed state, records every start; git goes to the real git."""

    def __init__(self) -> None:
        """No start yet."""
        self.starts: list[list[str]] = []

    def __call__(self, argv: list[str]) -> tuple[int, str]:
        if argv[:2] == ['systemctl', 'show']:
            return 0, 'ActiveState=inactive\nResult=success\n'
        if argv[:2] == ['systemctl', 'start']:
            self.starts.append(argv)
            return 0, ''
        return run_argv(argv)


def _cache(tmp: Path, ahead: int) -> tuple[str, str]:
    """A follow cache under ``home``: ``main`` *ahead* first-parent commits past the installed; ``(installed, tip)``."""
    work = tmp / 'work'
    work.mkdir()
    run_git(work, 'init', '-q', '-b', 'main')
    for n in range(1 + ahead):
        run_git(work, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', f'c{n}')
    installed = git_out(work, 'rev-parse', f'HEAD~{ahead}')
    cache = tmp / 'home' / 'upgrade-follow' / 'source.git'
    cache.parent.mkdir(parents=True)
    run_git(tmp, 'clone', '-q', '--bare', str(work), str(cache))
    run_git(cache, 'update-ref', 'refs/follow/main', 'refs/heads/main')
    return installed, git_out(work, 'rev-parse', 'HEAD')


def _audit(tmp: Path, **row: str) -> None:
    path = tmp / 'home' / 'upgrade-follow' / 'audit.jsonl'
    path.write_text(json.dumps(row) + '\n', encoding='utf-8')


def test_a_rolled_back_tip_with_the_host_behind_is_a_named_wall(tmp_path: Path) -> None:
    installed, tip = _cache(tmp_path, ahead=13)
    _audit(tmp_path, at='2026-12-14T00:00:00+00:00', to=tip, result='rolled-back', detail='self-check failed')
    found = report(_config(tmp_path, FOLLOW), installed, now=datetime.now(UTC), run=Units())
    assert found['behind'] == 13
    assert found['ref'] == 'main'
    assert 'FOLLOW-LAG' in found['wall']
    assert 'rolled-back' in found['wall']
    assert 'self-check failed' in found['wall']
    assert 'breakglass follow' in found['wall']
    assert found['units'][SERVICE] == 'ActiveState=inactive, Result=success'


def test_a_host_at_the_tip_names_no_wall(tmp_path: Path) -> None:
    installed, tip = _cache(tmp_path, ahead=0)
    _audit(tmp_path, at='2026-12-14T00:00:00+00:00', to=tip, result='proven', detail='cycled')
    found = report(_config(tmp_path, FOLLOW), installed, run=Units())
    assert found['behind'] == 0
    assert found['wall'] == ''


def test_a_fresh_lag_inside_the_interval_is_no_wall_but_a_stale_one_is(tmp_path: Path) -> None:
    installed, _tip = _cache(tmp_path, ahead=2)
    config = _config(tmp_path, FOLLOW)
    _audit(tmp_path, at='2026-12-14T00:00:00+00:00', to='', result='proven', detail='')
    assert report(config, installed, now=datetime.now(UTC) + timedelta(minutes=5), run=Units())['wall'] == ''
    late = report(config, installed, now=datetime.now(UTC) + timedelta(hours=2), run=Units())['wall']
    assert '2 first-parent commit(s) behind main' in late


def test_a_missing_audit_is_said_never_silent(tmp_path: Path) -> None:
    installed, _tip = _cache(tmp_path, ahead=0)
    found = report(_config(tmp_path, FOLLOW), installed, run=Units())
    assert 'unreadable' in found['audit']
    assert found['last'] is None


def test_a_cache_never_fetched_is_a_wall(tmp_path: Path) -> None:
    found = report(_config(tmp_path, FOLLOW), 'a' * 40, run=Units())
    assert 'the follow never fetched' in found['wall']


def test_the_client_names_an_old_server_and_not_a_new_one() -> None:
    old = 'break-glass server runs dev-lab 9faca4c932\nno wave\n'
    said = follow_unreported(old, 'status')
    assert 'FOLLOW-UNREPORTED' in said
    assert '9faca4c932' in said
    assert follow_unreported(old + FOLLOW_LINE + '{}', 'status') == ''
    assert follow_unreported(old, 'close') == ''


def test_an_old_server_names_the_promote_never_a_host_restart() -> None:
    # D231: a follow that needs the user is a defect; restarting the follow of a server already at its follow ref's
    # tip installs nothing, so the door is the seat's promote of the trunk the follow tracks.
    said = follow_unreported('break-glass server runs dev-lab 9faca4c932\nno wave\n', 'status')
    assert 'sudo' not in said
    assert 'integrate promote' in said
    assert FOLLOW_DOOR in said
    assert '[ops.upgrade] follow' in said


def test_the_rerun_starts_only_the_declared_unit_once_per_window(tmp_path: Path) -> None:
    units = Units()
    config = _config(tmp_path, FOLLOW)
    state = tmp_path / 'state'
    assert 'follow started' in rerun(config, state, now=1000.0, run=units)
    assert 'already started' in rerun(config, state, now=1000.0 + RERUN_EVERY_S / 2, run=units)
    assert units.starts == [['systemctl', 'start', '--no-block', SERVICE]]
    rerun(config, state, now=1000.0 + RERUN_EVERY_S + 1, run=units)
    assert len(units.starts) == 2


def test_the_rerun_is_refused_without_a_declared_follow(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match='declares no'):
        rerun(_config(tmp_path), tmp_path / 'state', now=0.0, run=Units())


@pytest.mark.parametrize(('schedule', 'seconds'), [('*:0/15', 900.0), ('hourly', 3600.0), ('*:05', 3600.0),
                                                   ('Mon 10:00', None)])  # fmt: skip
def test_the_follow_interval_is_read_from_the_schedule(schedule: str, seconds: float | None) -> None:
    assert interval_seconds(schedule) == seconds


def test_the_module_names_its_door() -> None:
    assert breakglassfollow.SERVICE.endswith('-upgrade-follow.service')
