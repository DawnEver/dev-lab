"""ENV-BEHIND-LOCK: a forge verb started from an interpreter that lags the checkout's uv.lock says so at once.

Consumer v1 #1480, #1923: ``forge pr create`` ran from the main checkout's interpreter, whose dev-lab was older than
the lane's lock, and the old code ran to the 900 s deadline with no hint. Every forge verb now warns at its start,
naming the checkout's own interpreter and the follow door, and runs on: a forge verb talks to the remote and runs no
code of the checkout, so a stale or refreshing env never blocks it (user ruling D605; review seats stalled 3 h).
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


def test_a_write_verb_behind_the_lock_warns_naming_both_doors_and_runs_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ran: list[list[str]]
) -> None:
    monkeypatch.chdir(_checkout(tmp_path, _NEW))
    assert forgecli.main(['pr', 'create', '--title', 't']) == 0
    said = capsys.readouterr().err
    assert 'ENV-BEHIND-LOCK' in said
    assert f'dev-lab installed {_OLD[:12]}, uv.lock pins {_NEW[:12]}' in said
    assert 'dev_lab.dev.venvfollow --root' in said
    from dev_lab.dev._walls_text import names_its_door  # noqa: PLC0415

    assert names_its_door(said), 'MEASURED on a consumer: the door folded onto the cause line was recorded doorless'
    assert ran == [['pr', 'create', '--title', 't']]


@pytest.mark.usefixtures('ran')
@pytest.mark.parametrize(
    'argv', [['pr', 'comment', '7', '--body', 'LAND'], ['pr', 'review', '7'], ['issue', 'comment', '3']]
)
def test_a_review_verb_behind_the_lock_is_never_blocked(
    argv: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    routed: list[list[str]] = []
    monkeypatch.setattr(forgecli, '_route', lambda args: routed.append(list(args)) or 0)
    monkeypatch.chdir(_checkout(tmp_path, _NEW))
    assert forgecli.main(argv) == 0
    assert 'ENV-BEHIND-LOCK' in capsys.readouterr().err
    assert routed == [argv]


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


def test_an_env_behind_the_lock_it_was_installed_from_still_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ran: list[list[str]]
) -> None:
    base = tmp_path / 'door'
    base.mkdir()
    _checkout(base, _NEW)
    (base / lockpins.INSTALLED_FROM).write_bytes((base / 'uv.lock').read_bytes())
    monkeypatch.setattr(lockpins.sys, 'prefix', str(base))
    monkeypatch.chdir(_checkout(tmp_path / 'head', _OLD))
    assert forgecli.main(['pr', 'create', '--title', 't']) == 0
    assert 'ENV-BEHIND-LOCK' in capsys.readouterr().err
    assert ran == [['pr', 'create', '--title', 't']]
