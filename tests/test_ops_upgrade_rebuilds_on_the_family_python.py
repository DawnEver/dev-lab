"""``ops upgrade`` REBUILDS ``[ops] python`` in place when the target's ``requires-python`` refuses its interpreter.

MEASURED 2026-11-29: a host's ``[ops] python`` venv stood on Python 3.12 when dev-lab moved to the family Python
3.14; every install failed at resolution and the follow timer failed silently. The target's lock declares what it
runs on, so the upgrade installs a fitting interpreter, moves the venv aside, builds it AT THE SAME PATH, installs and
self-checks -- and on any failure restores the old venv.

PLANTED CONTROL: an interpreter that satisfies the target upgrades exactly as before (no uv python, no venv moved).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest
from _ops_fixtures import unstaged
from test_ops_upgrade_installs_the_locked_family import LOCK, OLD, TIP, _config

from dev_lab.ops import upgrade, upgraderebuild

FAMILY_LOCK = 'requires-python = ">=3.14, <3.15"\n' + LOCK
VENV = Path('/opt/dev-lab/.venv')


class Host:
    """A ``[ops] python`` on *version*; records every command and venv move; the tip's self-check may fail."""

    def __init__(self, version: str, *, failing: bool = False, venv_fails: bool = False) -> None:
        """A host at OLD on Python *version*."""
        self.version, self.failing, self.venv_fails = version, failing, venv_fails
        self.installed, self.commands, self.moves = OLD, [], []
        self.removed: list[Path] = []

    def probe(self, argv: Sequence[str]) -> tuple[int, str]:
        if argv[-1] == upgraderebuild.VERSION_PROBE:
            return 0, self.version
        if '-c' in argv and 'direct_url' in argv[-1]:
            return 0, self.installed
        return (1, 'ImportError: planted') if self.failing and self.installed == TIP else (0, '')

    def run(self, argv: Sequence[str]) -> tuple[int, str]:
        self.commands.append(list(argv))
        if 'venv' in argv:
            return (1, 'uv venv: planted') if self.venv_fails else (0, '')
        if 'python' in argv and 'install' in argv:
            self.version = '3.14.0'
            return 0, ''
        if any(arg.startswith('dev-lab') for arg in argv):
            self.installed = TIP
        return 0, ''

    def move(self, source: Path, target: Path) -> None:
        self.moves.append((source, target))


def test_an_interpreter_the_target_refuses_is_named_with_the_targets_spec() -> None:
    assert upgraderebuild.requires(FAMILY_LOCK) == '>=3.14, <3.15'
    assert upgraderebuild.requires(LOCK) == ''  # PLANTED CONTROL: a lock naming no Python bounds nothing


def test_a_refused_interpreter_is_rebuilt_in_place_then_installed(tmp_path: Path) -> None:
    host = Host('3.12.3')
    code, said = upgraderebuild.rebuild(
        _config(tmp_path), '>=3.14, <3.15', run=host.run, move=host.move, remove=host.removed.append,
        onto=lambda: (0, f'dev-lab {OLD} -> {TIP}'),
    )  # fmt: skip
    assert code == 0, said
    assert 'rebuilt in place' in said
    installed, built = host.commands
    assert installed[:2] == ['env', 'UV_PYTHON_INSTALL_DIR=/opt/dev-lab/python']
    assert installed[-3:] == ['python', 'install', '>=3.14, <3.15']
    assert built[-1] == str(VENV)  # AT THE SAME PATH: [ops] python keeps working
    assert '--managed-python' in built
    aside = VENV.with_name('.venv.before-rebuild')
    assert host.moves == [(VENV, aside)]
    assert host.removed == [aside]


def test_a_failed_install_after_the_rebuild_restores_the_old_venv(tmp_path: Path) -> None:
    host = Host('3.12.3')
    code, said = upgraderebuild.rebuild(
        _config(tmp_path), '>=3.14, <3.15', run=host.run, move=host.move, remove=host.removed.append,
        onto=lambda: (1, 'self-check loads FAILED on tip'),
    )  # fmt: skip
    assert code == 1
    assert 'old venv is restored' in said
    aside = VENV.with_name('.venv.before-rebuild')
    assert host.moves == [(VENV, aside), (aside, VENV)]
    assert host.removed == [VENV]


def test_a_failed_venv_build_restores_the_old_venv_and_never_installs(tmp_path: Path) -> None:
    host = Host('3.12.3', venv_fails=True)
    installs: list[str] = []
    code, said = upgraderebuild.rebuild(
        _config(tmp_path), '>=3.14, <3.15', run=host.run, move=host.move, remove=host.removed.append,
        onto=lambda: (installs.append('onto'), (0, ''))[1],
    )  # fmt: skip
    assert code == 1
    assert 'uv venv: planted' in said
    assert installs == []
    assert host.moves[-1] == (VENV.with_name('.venv.before-rebuild'), VENV)


def _upgrade(tmp: Path, host: Host) -> tuple[int, str]:
    return upgrade.run(
        _config(tmp), install=host.run, probe=host.probe, fetch=lambda _source, _ref: (TIP, FAMILY_LOCK),
        follow=lambda _config, _probe: '', candidate=lambda _config: None, stage=unstaged,
    )  # fmt: skip


@pytest.fixture
def moves(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, Path]]:
    """Every venv move the upgrade's rebuild makes, recorded instead of done (nothing on disk is touched)."""
    done: list[tuple[Path, Path]] = []
    monkeypatch.setattr(upgraderebuild, '_move', lambda source, target: done.append((source, target)))
    monkeypatch.setattr(upgraderebuild, '_remove', lambda _path: None)
    return done


def test_the_upgrade_rebuilds_when_its_python_misses_the_targets(
    tmp_path: Path, moves: list[tuple[Path, Path]]
) -> None:
    host = Host('3.12.3')
    code, said = _upgrade(tmp_path, host)
    assert code == 0, said
    assert f'dev-lab {OLD} -> {TIP}' in said
    assert 'rebuilt in place' in said
    assert moves == [(VENV, VENV.with_name('.venv.before-rebuild'))]
    assert host.commands[0][-3:] == ['python', 'install', '>=3.14, <3.15']
    assert host.commands[-1][-1] == f'dev-lab[ops] @ git+https://github.com/DawnEver/dev-lab.git@{TIP}'


def test_a_rebuilt_tip_that_fails_its_self_check_restores_the_old_venv_not_the_old_commit(
    tmp_path: Path, moves: list[tuple[Path, Path]]
) -> None:
    host = Host('3.12.3', failing=True)
    code, said = _upgrade(tmp_path, host)
    assert code == 1
    assert 'old venv is restored' in said
    assert moves[-1] == (VENV.with_name('.venv.before-rebuild'), VENV)
    assert not any(command[-1].endswith(f'@{OLD}') for command in host.commands)  # no reinstall into the new venv


def test_a_satisfied_interpreter_upgrades_as_before(tmp_path: Path, moves: list[tuple[Path, Path]]) -> None:
    """The PLANTED CONTROL: the same target on a fitting interpreter installs no Python and moves no venv."""
    host = Host('3.14.1')
    code, said = _upgrade(tmp_path, host)
    assert code == 0, said
    assert 'rebuilt' not in said
    assert moves == []
    assert len(host.commands) == 1
    assert host.commands[0][:3] != ['env', 'UV_PYTHON_INSTALL_DIR=/opt/dev-lab/python']
