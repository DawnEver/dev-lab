"""ENV-BEHIND-LOCK: a forge verb started from an interpreter that lags the checkout's uv.lock says so at once.

Consumer v1 #1480, #1923: ``forge pr create`` ran from the main checkout's interpreter, whose dev-lab was older than
the lane's lock, and the old code ran to the 900 s deadline with no hint. A write verb now refuses at its start, a
read warns and runs on; both name the checkout's own interpreter and the follow door.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import forgecli, forgeissuepr, lockpins
from dev_lab.dev.lockpins import Installed

_OLD, _NEW = 'a' * 40, 'b' * 40


def _checkout(root: Path, pinned: str) -> Path:
    subprocess.run([shutil.which('git') or 'git', 'init', '-q', str(root)], check=True)
    (root / 'uv.lock').write_text(
        'version = 1\n\n[[package]]\nname = "dev-lab"\nversion = "0.1"\n'
        f'source = {{ git = "https://forge.example.org/Team/dev-lab.git?rev={pinned}#{pinned}" }}\n',
        encoding='utf-8',
    )
    (root / 'sub').mkdir()
    return root / 'sub'


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []
    monkeypatch.setattr(forgeissuepr, 'issue_and_pr', lambda args: calls.append(list(args)) or 0)
    monkeypatch.setattr(lockpins, 'installed_git', lambda: (Installed('dev-lab', _OLD),))
    return calls


def test_a_write_verb_from_an_interpreter_behind_the_lock_refuses_naming_both_doors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ran: list[list[str]]
) -> None:
    monkeypatch.chdir(_checkout(tmp_path, _NEW))
    assert forgecli.main(['pr', 'create', '--title', 't']) == 1
    said = capsys.readouterr().err
    assert 'ENV-BEHIND-LOCK' in said
    assert f'dev-lab installed {_OLD[:12]}, uv.lock pins {_NEW[:12]}' in said
    assert 'dev_lab.dev.dep --bootstrap' in said
    assert not ran


def test_a_read_verb_behind_the_lock_warns_and_runs_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ran: list[list[str]]
) -> None:
    monkeypatch.chdir(_checkout(tmp_path, _NEW))
    assert forgecli.main(['pr', 'view', '7']) == 0
    assert 'ENV-BEHIND-LOCK' in capsys.readouterr().err
    assert ran == [['pr', 'view', '7']]


def test_an_interpreter_holding_the_pinned_kit_says_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ran: list[list[str]]
) -> None:
    monkeypatch.chdir(_checkout(tmp_path, _OLD))
    assert forgecli.main(['pr', 'create', '--title', 't']) == 0
    assert 'ENV-BEHIND-LOCK' not in capsys.readouterr().err
    assert ran == [['pr', 'create', '--title', 't']]


def test_the_review_door_is_judged_against_the_lock_it_was_installed_from(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ran: list[list[str]]
) -> None:
    """dev-lab #1633: CI's review door is the BASE's kit by design; a relock PR's head lock must not refuse it."""
    base = tmp_path / 'door'
    base.mkdir()
    _checkout(base, _OLD)
    (base / lockpins.INSTALLED_FROM).write_bytes((base / 'uv.lock').read_bytes())
    monkeypatch.setattr(lockpins.sys, 'prefix', str(base))
    monkeypatch.chdir(_checkout(tmp_path / 'head', _NEW))
    assert forgecli.main(['pr', 'create', '--title', 't']) == 0
    assert 'ENV-BEHIND-LOCK' not in capsys.readouterr().err
    assert ran == [['pr', 'create', '--title', 't']]


def test_an_env_behind_the_lock_it_was_installed_from_still_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ran: list[list[str]]
) -> None:
    base = tmp_path / 'door'
    base.mkdir()
    _checkout(base, _NEW)
    (base / lockpins.INSTALLED_FROM).write_bytes((base / 'uv.lock').read_bytes())
    monkeypatch.setattr(lockpins.sys, 'prefix', str(base))
    monkeypatch.chdir(_checkout(tmp_path / 'head', _OLD))
    assert forgecli.main(['pr', 'create', '--title', 't']) == 1
    assert 'ENV-BEHIND-LOCK' in capsys.readouterr().err
    assert not ran


@pytest.mark.usefixtures('ran')
def test_the_door_is_one_a_seat_may_run_never_a_venv_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A seat was told to sync a venv, which its deny rules refuse; the doors it may run are named, own one first."""
    where = _checkout(tmp_path, _NEW)
    monkeypatch.chdir(where)
    assert forgecli.main(['pr', 'create', '--title', 't']) == 1
    said = capsys.readouterr().err
    door = said.split('\nDoor: ', 1)[1]
    root = tmp_path.resolve().as_posix()
    own = door.index("this checkout's own interpreter")
    assert own < door.index(f'-m dev_lab.dev.dep --bootstrap {root}')
    assert 'sync' not in said.lower()


@pytest.mark.usefixtures('ran')
def test_its_own_lagging_interpreter_is_told_the_bootstrap_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    where = _checkout(tmp_path, _NEW)
    monkeypatch.setattr(lockpins.sys, 'prefix', str(tmp_path / '.venv'))
    monkeypatch.chdir(where)
    assert forgecli.main(['pr', 'create', '--title', 't']) == 1
    door = capsys.readouterr().err.split('\nDoor: ', 1)[1]
    assert door.startswith(
        f'{lockpins.running_interpreter()} -m dev_lab.dev.dep --bootstrap {tmp_path.resolve().as_posix()}'
    )
    assert 'own interpreter' not in door
