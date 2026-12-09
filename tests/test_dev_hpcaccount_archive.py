"""``hpcaccount archive-clean``: the locks' sha256s sent to the account, and delete only after the release.

User ruling 2026-12-03 (option \u7532): the whole-directory upload is retired (Oracle holds lock-named objects only);
the clean still runs only through ``lab_commons.hpc.clean``. The planted control: an account half that does NOT
release the tree must leave the clean door uncalled.
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dev_lab.dev.hpcaccount import archive, archivestream
from dev_lab.dev.hpcaccount.fleet import Target

ROOT = '/scratch/u1/lab'
LOCKED = ['a' * 64]


class _Account:
    """A fake account: what each command asked, and the account half's lines and verdict."""

    def __init__(self, verdict: dict[str, Any]) -> None:
        self.verdict, self.ran, self.specs = verdict, [], []

    def __call__(self, command: str, stdin: str | None) -> str:
        self.ran.append(command)
        assert stdin == archive.STREAM_SOURCE
        self.specs.append(json.loads(shlex.split(command.split(' - ', 1)[1])[0]))
        return f'release: a line\n{archivestream.VERDICT}{json.dumps(self.verdict)}\n'


@pytest.fixture(autouse=True)
def fake(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    grant = SimpleNamespace(user='u1')
    machine = SimpleNamespace(grants=[grant])
    monkeypatch.setattr(archive, 'reached_machine', lambda _users: machine)
    monkeypatch.setattr(archive, 'declared_target', lambda _g, _shell: Target('login1', ROOT))
    return {'machine': machine}


def _wire(account: _Account) -> dict[str, Any]:
    return {'connect': lambda _g: account, 'pin': lambda _g, _host: account, 'locked': lambda: LOCKED}


def _cleaner(cleaned: list[list[str]], machine: object = None) -> Callable[..., int]:
    def clean(argv: list[str], **door: object) -> int:
        cleaned.append(argv)
        assert machine is None or door['machine'] is machine
        return 0

    return clean


def test_the_locked_sha256s_are_every_declared_lock_of_every_checkout(tmp_path: Path) -> None:
    one, two = tmp_path / 'one', tmp_path / 'two'
    (one / 'tests').mkdir(parents=True)
    (one / 'tests' / 'baselines.lock').write_text(
        json.dumps({'test': 't', 'sha256': 'b' * 64, 'name': 'g', 'command': 'c', 'source_sha': 's'}) + '\n',
        encoding='utf-8',
    )
    (two / 'data' / 'cases' / 'ipm').mkdir(parents=True)
    (two / 'pyproject.toml').write_text(
        '[tool.dev_lab.baselines]\nlocks = ["data/cases/**/references.lock"]\n', encoding='utf-8'
    )
    (two / 'data' / 'cases' / 'ipm' / 'references.lock').write_text(
        json.dumps({'test': 't', 'sha256': 'c' * 64, 'name': 'r', 'command': 'c', 'source_sha': 's'}) + '\n',
        encoding='utf-8',
    )
    assert archive.locked_sha256s({'one': one, 'two': two, 'gone': tmp_path / 'gone'}) == {'b' * 64, 'c' * 64}


def test_a_released_tree_goes_through_the_clean_door_confined_to_its_parent(fake: dict[str, Any]) -> None:
    released = {'ok': True, 'verdict': 'released', 'parent': '/scratch/u1/work', 'name': 'data',
                'published': 3, 'regenerable': 0}  # fmt: skip
    account, said, cleaned = _Account(released), [], []
    for apply in (False, True):
        assert archive.archive_clean('u1', 'work/data', apply=apply, timeout=60, clean=_cleaner(cleaned,
                                     fake['machine']), say=said.append, **_wire(account)) == 0  # fmt: skip
    head = ['--root', '/scratch/u1/work', '--grant', 'u1', '--timeout', '60', 'data']
    assert cleaned == [[*head, '--dry-run'], head]
    assert account.specs[0] == {'path': 'work/data', 'locked': LOCKED, 'regenerable': ''}


def test_a_regenerable_reason_reaches_the_account_and_the_clean_log_line() -> None:
    released = {'ok': True, 'verdict': 'released', 'parent': '/scratch/u1/work', 'name': 'data',
                'published': 1, 'regenerable': 4}  # fmt: skip
    account, said, cleaned = _Account(released), [], []
    assert archive.archive_clean('u1', 'work/data', apply=True, regenerable='solver scratch', clean=_cleaner(cleaned),
                                 say=said.append, **_wire(account)) == 0  # fmt: skip
    assert account.specs[0]['regenerable'] == 'solver scratch'
    (line,) = [s for s in said if s.startswith('archive-clean: u1:')]
    assert '4 file(s) declared regenerable' in line
    assert 'solver scratch' in line
    assert len(cleaned) == 1


def test_planted_control_an_unreleased_tree_never_reaches_the_clean_door() -> None:
    account = _Account({'ok': False, 'verdict': 'refused', 'why': '1 file(s) are named by no declared lock'})
    said: list[str] = []
    cleaned: list[list[str]] = []
    assert archive.archive_clean('u1', 'work/data', apply=True, clean=_cleaner(cleaned), say=said.append,
                                 **_wire(account)) == 2  # fmt: skip
    assert cleaned == []
    assert said[-1] == 'archive-clean: u1: refused, nothing deleted -- 1 file(s) are named by no declared lock'


@pytest.mark.parametrize('path', ['../x', '/etc', 'a b'])
def test_a_path_of_another_shape_is_refused_before_anything_is_reached(path: str) -> None:
    account, said = _Account({'ok': True}), []
    assert archive.archive_clean('u1', path, apply=True, clean=_cleaner([]), say=said.append, **_wire(account)) == 2
    assert account.ran == []


def test_the_upload_verb_is_retired() -> None:
    assert 'archive' not in archive.__all__
