"""A remedy names an ABSOLUTE interpreter: the resolver, the famtest convicting a relative one, its adoption.

THE INCIDENT, 2026-10-26: a remedy spelled ``.venv/Scripts/python.exe`` relative, the agent's shell sat in another
directory, the command failed, and the agent handed the user an absolute rewrite instead of running it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from lab_commons.census import Process

from dev_lab.dev import agenthooks, forgecred, forgeoutbox, liverun, scratchrecords, writeroots
from dev_lab.dev._deny_interpreter_row import INTERPRETER_REMEDY
from dev_lab.dev.famtests.remedypaths import (
    assert_a_planted_relative_remedy_is_convicted,
    assert_remedies_name_absolute_interpreters,
    relative_interpreters,
)
from dev_lab.dev.floors import FloorUnmet
from dev_lab.dev.hooks import DENY_RULES, Remedy
from dev_lab.dev.venvpath import (
    PYTHON_SLOT,
    current_os_name,
    expand_interpreter,
    remedy_interpreter,
    running_interpreter,
    venv_interpreter,
)

_OS = current_os_name()


def _venv(root: Path) -> Path:
    python = root / venv_interpreter(os_name=_OS)
    python.parent.mkdir(parents=True)
    python.write_text('', encoding='utf-8')
    return python


def test_the_checkouts_own_interpreter_is_named_absolute(tmp_path: Path) -> None:
    python = _venv(tmp_path)
    assert remedy_interpreter(tmp_path, os_name=_OS) == python.as_posix()


def test_a_linked_worktree_without_a_venv_names_the_main_checkouts(tmp_path: Path) -> None:
    main = tmp_path / 'main'
    python = _venv(main)
    lane = main / '.claude' / 'worktrees' / 'lane'
    lane.mkdir(parents=True)
    (lane / '.git').write_text(f'gitdir: {(main / ".git" / "worktrees" / "lane").as_posix()}\n', encoding='utf-8')
    assert remedy_interpreter(lane, os_name=_OS) == python.as_posix()


def test_no_venv_anywhere_names_the_running_interpreter_which_exists(tmp_path: Path) -> None:
    """dev-lab #1306: a printed door names an EXISTING interpreter, never the missing ``<root>/.venv`` one."""
    said = remedy_interpreter(tmp_path, os_name=_OS)
    assert said == running_interpreter()
    assert Path(said).is_file()


def test_a_linked_worktree_whose_main_has_no_venv_names_an_existing_interpreter(tmp_path: Path) -> None:
    main = tmp_path / 'main'
    lane = main / '.claude' / 'worktrees' / 'lane'
    lane.mkdir(parents=True)
    (lane / '.git').write_text(f'gitdir: {(main / ".git" / "worktrees" / "lane").as_posix()}\n', encoding='utf-8')
    assert Path(remedy_interpreter(lane, os_name=_OS)).is_file()


def test_both_tokens_expand_to_the_absolute_interpreter(tmp_path: Path) -> None:
    python = _venv(tmp_path).as_posix()
    said = expand_interpreter(f'stop it: {PYTHON_SLOT} -m x; or <venv python> -m y', tmp_path, os_name=_OS)
    assert said == f'stop it: {python} -m x; or {python} -m y'


def test_the_planted_control_convicts_and_spares() -> None:
    assert_a_planted_relative_remedy_is_convicted()


@pytest.mark.parametrize(
    'line',
    ['.venv/Scripts/python.exe -m x', './.venv/bin/python -m x', 'stop it: python -m dev_lab.dev.stoprun', '(py -m x)'],
)
def test_a_relative_or_bare_interpreter_is_found(line: str) -> None:
    assert relative_interpreters(line) == (line,)


@pytest.mark.parametrize(
    'line',
    ['C:/r/.venv/Scripts/python.exe -m x', '/srv/r/.venv/bin/python -m x', f'{PYTHON_SLOT} -m x', 'git grep -n'],
)
def test_an_absolute_or_tokenised_interpreter_is_spared(line: str) -> None:
    assert relative_interpreters(line) == ()


def test_a_scan_that_read_too_little_is_not_a_pass() -> None:
    with pytest.raises(FloorUnmet):
        assert_remedies_name_absolute_interpreters({}, floor=1)


def test_every_remedy_this_kit_prints_names_an_absolute_interpreter(tmp_path: Path) -> None:
    """ADOPTION: every deny row's exit, and the runtime remedies of the doors, as the agent reads them."""
    root = tmp_path / 'tree'
    run = Process(7, 1, str(root / venv_interpreter(os_name=_OS)), 'x -m app deck run', 600.0, str(root))
    texts = {f'deny row {rule.id}': rule.remedy for rule in DENY_RULES}
    texts |= {
        'interpreter remedy': INTERPRETER_REMEDY,
        'liverun refusal': liverun.refusal(root, [run]),
        'liverun env_in_use': liverun.env_in_use('DEP', str(root / '.venv'), [run]),
        'forge credential gone': forgecred.AUTH_GONE,
        'forge credential kept': forgecred.AUTH_KEPT,
        'forge outbox': forgeoutbox._REMEDY,
        'write-root live door': writeroots.door_line('x.txt', root),
        'scratch record live refusal': scratchrecords._refusal(root / 'scratch' / 'x.log', root, 'a log'),
    }
    assert_remedies_name_absolute_interpreters(texts, floor=len(DENY_RULES))


def test_the_engine_prints_the_target_checkouts_interpreter_absolute(tmp_path: Path) -> None:
    """The JS printer agrees with the Python resolver: a linked worktree with no venv names main's, absolute."""
    main = tmp_path / 'main'
    python = _venv(main)
    (main / '.git').mkdir()
    lane = main / '.claude' / 'worktrees' / 'lane'
    lane.mkdir(parents=True)
    (lane / '.git').write_text(f'gitdir: {(main / ".git" / "worktrees" / "lane").as_posix()}\n', encoding='utf-8')
    rules = lane / '.claude' / 'hooks' / 'deny-rules.json'
    rules.parent.mkdir(parents=True)
    row = {'name': 'X', 'pattern': 'boom', 'reason': f'X: h\nstop it: {PYTHON_SLOT} -m s; door <venv python> -m d'}
    rules.write_text(json.dumps([row]), encoding='utf-8')
    said = agenthooks.decide('boom', rules, cwd=lane)
    assert said == f'X: h\nstop it: {python.as_posix()} -m s; door {python.as_posix()} -m d'
    assert remedy_interpreter(lane, os_name=_OS) == python.as_posix()


@pytest.mark.parametrize('spelling', ['./.venv/Scripts/python.exe', '.venv/Scripts/python.exe', '.venv/bin/python'])
def test_a_relative_remedy_command_renders_as_the_slot(spelling: str) -> None:
    """A consumer's concrete remedy prints as ``{python}``; the planted control: the raw command IS convicted."""
    command = f'{spelling} -m dev_lab.dev.verify'
    assert relative_interpreters(command)
    rule = next(rule for rule in DENY_RULES if rule.id == 'BARE-TEST-INVOCATION')
    reason = rule.reason(Remedy(rule.needs or '', command))
    assert not relative_interpreters(reason)
    assert f'{PYTHON_SLOT} -m dev_lab.dev.verify' in reason


def test_an_absolute_remedy_command_renders_unchanged() -> None:
    command = 'C:/r/.venv/Scripts/python.exe -m dev_lab.dev.verify'
    rule = next(rule for rule in DENY_RULES if rule.id == 'BARE-TEST-INVOCATION')
    assert command in rule.reason(Remedy(rule.needs or '', command))


def _lane_of(main: Path) -> Path:
    """A linked worktree of *main* (whose ``.git`` is a directory) with a rules file at the engine's seat."""
    (main / '.git').mkdir(parents=True, exist_ok=True)
    lane = main / '.claude' / 'worktrees' / 'lane'
    lane.mkdir(parents=True)
    (lane / '.git').write_text(f'gitdir: {(main / ".git" / "worktrees" / "lane").as_posix()}\n', encoding='utf-8')
    return lane


def _engine_says(lane: Path) -> str | None:
    rules = lane / '.claude' / 'hooks' / 'deny-rules.json'
    rules.parent.mkdir(parents=True, exist_ok=True)
    rules.write_text(
        json.dumps([{'name': 'X', 'pattern': 'boom', 'reason': f'X: h\ndoor {PYTHON_SLOT} -m d'}]), 'utf-8'
    )
    return agenthooks.decide('boom', rules, cwd=lane)


def test_a_lane_with_its_own_venv_names_the_lanes(tmp_path: Path) -> None:
    lane = _lane_of(tmp_path / 'main')
    python = _venv(lane).as_posix()
    assert remedy_interpreter(lane, os_name=_OS) == python
    assert _engine_says(lane) == f'X: h\ndoor {python} -m d'


def test_a_main_without_a_venv_never_names_mains_absent_one(tmp_path: Path) -> None:
    """v1 #705: main had no venv, and the hint named ``<main>/.venv/.../python`` -- a door that is not there."""
    main = tmp_path / 'main'
    lane = _lane_of(main)
    assert (main / '.venv').as_posix() not in (_engine_says(lane) or '')
    python = _venv(lane).as_posix()
    assert remedy_interpreter(lane, os_name=_OS) == python
    assert _engine_says(lane) == f'X: h\ndoor {python} -m d'


def test_no_interpreter_anywhere_names_the_bootstrap_first(tmp_path: Path) -> None:
    lane = _lane_of(tmp_path / 'main')
    said = _engine_says(lane) or ''
    target = lane.resolve().as_posix()
    assert f'bootstrap first: cd {target} && <any python with dev_lab> -m dev_lab.dev.dep --bootstrap {target}' in said
    assert '.venv' not in said
