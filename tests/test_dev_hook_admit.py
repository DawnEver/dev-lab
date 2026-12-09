"""HOOKS-ARE-WIRED, the refusing half: a history-writing git verb is refused in an unwired checkout, by name.

Planted controls on both sides: a WIRED tree admits every verb, an UNWIRED one is refused for each of
commit, merge, push, cherry-pick and rebase (and netverb's push), and a read verb is never asked about.
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import _deny_hookswired_row, _hook_admit, hook_install, walls
from dev_lab.dev.hooks import DENY_RULES, denies, rules_by_id

_GIT = shutil.which('git') or 'git'
_LAYER = '[[tool.dev_lab.hooks.pre-push]]\nid = "admission"\nrun = ["python", "-m", "x"]\nalways_run = true\n'
_LINES = (
    'git commit -m x',
    'git merge --no-ff lane/a',
    'git push origin HEAD',
    'git cherry-pick abc123',
    'git rebase origin/main',
    'python -m dev_lab.dev.netverb -- git push origin HEAD',
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / 'repo'
    root.mkdir()
    subprocess.run([_GIT, 'init', '-q', str(root)], check=True, capture_output=True)
    (root / 'pyproject.toml').write_text(_LAYER, encoding='utf-8')
    return root


def _payload(command: str, cwd: Path) -> dict[str, object]:
    return {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(cwd)}


@pytest.mark.parametrize('command', _LINES)
def test_an_unwired_checkout_is_refused_by_name_for_each_verb(repo: Path, command: str) -> None:
    """PLANTED CONTROL: nothing installed -- every history-writing verb is refused, naming the wiring door.

    The door is the hook install alone, run from the interpreter at hand -- never an environment build of the
    target, which queued a second checkout's wiring behind a native build's memory claim.
    """
    said = _hook_admit.payload_refusal(_payload(command, repo), hook_install.unwired, 'py')
    assert said is not None
    assert said.startswith(f'{_hook_admit.RULE_ID}: {repo.resolve().as_posix()}')
    assert 'dep --bootstrap' not in said
    assert f'py -m dev_lab.dev.hook_install --repo {repo.resolve().as_posix()} --install' in said


def test_the_refusal_says_a_harness_hook_disable_leaves_the_git_hooks_in_force(repo: Path) -> None:
    """A harness hook disable leaves the git stages in force, and the refusal says so.

    A box with the agent harness's hooks turned off read this wall as doorless (2026-12-04).
    """
    said = _hook_admit.payload_refusal(_payload('git push', repo), hook_install.unwired, 'py')
    assert said is not None
    assert 'git hooks, not the agent harness' in said
    assert 'disableAllHooks' in said


def test_the_door_wires_a_tree_from_this_interpreter_building_nothing_and_claiming_nothing(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Measured 2026-12-01: the door began with an environment build, and a busy box refused its 8 GB claim.

    The door run here is the one the refusal prints, on a tree with no environment: it leaves the tree wired, with
    no environment made and no row on the box ledger, and the refused verb is then admitted.
    """
    ledger = tmp_path / 'resources'
    monkeypatch.setenv('LAB_COMMONS_RESOURCE_DIR', str(ledger))
    payload = _payload('git push origin HEAD', repo)
    said = _hook_admit.payload_refusal(payload, hook_install.unwired, 'py')
    assert said is not None
    door = said.splitlines()[1].split()  # the door is a line of its own
    assert door[:3] == ['py', '-m', 'dev_lab.dev.hook_install']
    assert hook_install.report_installation(door[3:]) == 0
    assert _hook_admit.payload_refusal(payload, hook_install.unwired, 'py') is None
    assert not [path for path in repo.iterdir() if path.name.startswith('.venv')], 'the door built an environment'
    assert not ledger.exists() or not any(ledger.rglob('*')), 'the door wrote to the box ledger'
    assert 'dep --bootstrap' not in str(_deny_hookswired_row.HOOKS_ARE_WIRED['remedy'])


@pytest.mark.parametrize('command', _LINES)
def test_a_wired_checkout_admits_every_verb(repo: Path, command: str) -> None:
    hook_install.install(repo)
    assert _hook_admit.payload_refusal(_payload(command, repo), hook_install.unwired, 'py') is None


@pytest.mark.parametrize('command', _LINES)
def test_a_shape_probe_states_its_trees_wired_and_is_admitted(repo: Path, command: str) -> None:
    """A PROBE of which rule owns a shape (``famtests.agentguard``) judges the shape, never the probing tree's wiring.

    PLANTED CONTROL: the same unwired tree without the key -- or with a value that is not ``True`` -- is refused.
    """
    probe = {**_payload(command, repo), _hook_admit.ASSUME_WIRED: True}
    assert _hook_admit.payload_refusal(probe, hook_install.unwired, 'py') is None
    assert _hook_admit.payload_refusal(_payload(command, repo), hook_install.unwired, 'py') is not None
    loose = {**_payload(command, repo), _hook_admit.ASSUME_WIRED: 'true'}
    assert _hook_admit.payload_refusal(loose, hook_install.unwired, 'py') is not None


def test_the_tree_judged_is_the_one_the_verb_runs_in(repo: Path, tmp_path: Path) -> None:
    """``-C``, ``cd`` and netverb's ``--cwd`` name the tree; the session cwd is wired and admits nothing for it."""
    wired = tmp_path / 'wired'
    wired.mkdir()
    subprocess.run([_GIT, 'init', '-q', str(wired)], check=True, capture_output=True)
    (wired / 'pyproject.toml').write_text(_LAYER, encoding='utf-8')
    hook_install.install(wired)
    for command in (
        f'git -C {repo.as_posix()} commit -m x',
        f'cd {repo.as_posix()} && git commit -m x',
        f'python -m dev_lab.dev.netverb --cwd {repo.as_posix()} -- git push',
    ):
        assert _hook_admit.payload_refusal(_payload(command, wired), hook_install.unwired, 'py') is not None, command
    assert _hook_admit.payload_refusal(_payload('git commit -m x', wired), hook_install.unwired, 'py') is None


@pytest.mark.parametrize(
    'shape',
    [
        "timeout 50m bash -c 'cd {tree} && git push origin HEAD'",
        'cd {tree} && timeout 5m bash -c "git commit -m x"',
        'python -m dev_lab.dev.netverb --repo {tree} -- git push',
    ],
)
def test_the_tree_judged_is_reached_through_a_bounded_shell(repo: Path, tmp_path: Path, shape: str) -> None:
    """#1199: a ``cd`` inside a bounded ``bash -c`` (BACKGROUND-SHELL-IS-BOUNDED's form) and ``--repo`` name the tree.

    PLANTED CONTROL both ways: an unwired target from a wired session refuses, the reverse admits.
    """
    wired = tmp_path / 'wired'
    wired.mkdir()
    subprocess.run([_GIT, 'init', '-q', str(wired)], check=True, capture_output=True)
    (wired / 'pyproject.toml').write_text(_LAYER, encoding='utf-8')
    hook_install.install(wired)
    into_unwired = _payload(shape.format(tree=repo.as_posix()), wired)
    assert _hook_admit.payload_refusal(into_unwired, hook_install.unwired, 'py') is not None
    into_wired = _payload(shape.format(tree=wired.as_posix()), repo)
    assert _hook_admit.payload_refusal(into_wired, hook_install.unwired, 'py') is None


@pytest.mark.parametrize('command', ['git status', 'git log -n 3', 'git fetch origin', 'echo git commit'])
def test_a_verb_that_writes_no_history_is_never_judged(repo: Path, command: str) -> None:
    assert _hook_admit.payload_refusal(_payload(command, repo), hook_install.unwired, 'py') is None


def test_the_admit_door_exits_one_with_the_refusal(repo: Path) -> None:
    payload = json.dumps(_payload('git commit -m x', repo)).encode()
    out = io.BytesIO()
    assert hook_install.report_installation(['--admit'], stdin=io.BytesIO(payload), stdout=out) == 1
    assert out.getvalue().decode().startswith(_hook_admit.RULE_ID)
    hook_install.install(repo)
    assert hook_install.report_installation(['--admit'], stdin=io.BytesIO(payload), stdout=io.BytesIO()) == 0


def test_a_shim_of_ours_another_kit_rendered_still_runs_its_stages_and_is_admitted(repo: Path) -> None:
    """dev-lab #1802: a shim another kit rendered still execs ``githooks run``, so the guard admits it.

    The JUDGING kit's rendering differs once a kit moved since the install (e.g. a verify that synced the venv); the
    follow rewires it. PLANTED CONTROLS: a removed shim and a foreign hook run no family stage and are refused.
    """
    payload = json.dumps(_payload('git push origin HEAD', repo)).encode()
    hook_install.install(repo)
    slot = hook_install.hook_installation(repo).stages[0].path
    slot.write_text(slot.read_text(encoding='utf-8') + '# rendered by another kit\n', encoding='utf-8', newline='\n')
    assert hook_install.unwired(repo), 'the follow still sees it stale and rewires it'
    assert hook_install.report_installation(['--admit'], stdin=io.BytesIO(payload), stdout=io.BytesIO()) == 0
    slot.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8', newline='\n')
    assert hook_install.report_installation(['--admit'], stdin=io.BytesIO(payload), stdout=io.BytesIO()) == 1
    slot.unlink()
    assert hook_install.report_installation(['--admit'], stdin=io.BytesIO(payload), stdout=io.BytesIO()) == 1


def test_the_row_asks_the_installer_and_prefilters_every_verb() -> None:
    row = rules_by_id(DENY_RULES)[_hook_admit.RULE_ID]
    assert row.asks == 'dev_lab.dev.hook_install'
    for command in _LINES:
        assert denies((row,), command) == _hook_admit.RULE_ID, command
    for command in ('git status', 'git log -n 3', 'git commit-tree x', 'echo "git push"'):
        assert denies((row,), command) is None, command
    assert _deny_hookswired_row.HOOKS_ARE_WIRED['id'] == _hook_admit.RULE_ID


_DOOR = 'python -m dev_lab.dev.hook_install --install'


@pytest.mark.parametrize(
    'command',
    [
        f'{_DOOR} && git merge --no-ff lane/a',
        f'{_DOOR} && git push origin HEAD',
        'cd sub && python -m dev_lab.dev.hook_install --repo .. --install && cd .. && git merge x',
        f'.venv/Scripts/python.exe -m dev_lab.dev.hook_install --repo . --install && {_LINES[0]}',
    ],
)
def test_a_line_that_runs_the_door_before_the_verb_is_admitted(repo: Path, command: str) -> None:
    """v1 #1 comments 60738/59598: a fresh bootstrap wiring its hooks first in the same line was refused."""
    (repo / 'sub').mkdir()
    assert _hook_admit.payload_refusal(_payload(command, repo), hook_install.unwired, 'py') is None


@pytest.mark.parametrize(
    'command',
    [
        'git merge x && python -m dev_lab.dev.hook_install --install',  # the door runs AFTER the verb
        f'{_DOOR} ; git merge x',  # the verb runs even when the door failed
        'python -m dev_lab.dev.hook_install --repo /elsewhere --install && git merge x',  # another tree wired
        'python -m dev_lab.dev.hook_install && git merge x',  # a report, not the install
    ],
)
def test_planted_control_a_verb_with_no_door_before_it_is_still_refused(repo: Path, command: str) -> None:
    assert _hook_admit.payload_refusal(_payload(command, repo), hook_install.unwired, 'py') is not None


def test_the_refusal_prints_the_runnable_door_on_its_own_line(repo: Path) -> None:
    """The ledger kept a one-line "Wire it" with no runnable door: the door is a line of its own, a remedy."""
    said = _hook_admit.payload_refusal(_payload('git merge x', repo), hook_install.unwired, 'py')
    assert said is not None
    where = repo.resolve().as_posix()
    door = f'py -m dev_lab.dev.hook_install --repo {where} --install'
    assert door in said.splitlines()
    assert walls.names_its_door(said)
