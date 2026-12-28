"""LICENSE-FACT-IS-DECLARED: no row makes work wait on a license the machine declares; a wrong row is corrected."""

from __future__ import annotations

from pathlib import Path

import pytest
from _task_ledger import on_branch, open_task, plant_ledger

from dev_lab.dev import licenseclaim, task, taskbacklog
from dev_lab.dev._task_io import TaskRefused

HELD = {'simba': {'seats': 5}, 'simba_jmag': {'seats': 4}, 'jmag': {'seats': 4}, 'workstation': {}}
B33 = (
    'SIMBA x JMAG co-sim blocked by license: aesim.simba.License.JMAGModuleAvailable is False on this box. '
    'Needs a SIMBA-JMAG license (user/IT) before the cosim rung can run'
)


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x', 'CLAUDE_CODE_SESSION_ID': 's1'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(licenseclaim, 'section', lambda name: HELD if name == 'capabilities' else {})
    root = plant_ledger()
    open_task(root, 'toolchain')
    return root


@pytest.mark.parametrize('text', [
    B33,
    B33.replace('license', f'licen{"ce"}'),  # both spellings
    'SIMBA-JMAG license absent on this box (user/IT)', 'waits for a SIMBA license', 'no JMAG license here',
])  # fmt: skip
def test_an_absence_against_the_declaration_is_found(text: str) -> None:
    assert licenseclaim.denied(text, HELD)
    assert not licenseclaim.denied(text, {}), 'a machine that declares no seat contradicts nothing'


@pytest.mark.parametrize('text', [
    'B4 is no longer license-blocked: the SIMBA JMAG module is available',
    'not a license block: no production route runs a SIMBA x JMAG coupled job',
    'the PLECS license is absent', 'SIMBA misses a signal net; the license is present',
    'SIMBA SDK license expired (LicenseExpired)',
])  # fmt: skip
def test_a_correction_another_program_and_an_expiry_are_no_false_claim(text: str) -> None:
    assert not licenseclaim.denied(text, HELD)


def test_the_module_is_named_beside_its_program() -> None:
    assert licenseclaim.denied('SIMBA-JMAG license absent', HELD) == ('jmag', 'simba', 'simba_jmag')


def test_each_text_that_makes_work_wait_is_refused(ledger: Path, tmp_path: Path) -> None:
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    with pytest.raises(TaskRefused, match='LICENSE-FACT-IS-DECLARED'):
        taskbacklog.add(ledger, 'toolchain', B33, source='#1', estimate='1d')
    taskbacklog.add(ledger, 'toolchain', 'co-simulation', source='#1', estimate='1d')
    said = 'SIMBA-JMAG license absent on this box'
    assert task.main(['next', '--defer', 'B1', '--reason', said], cwd=work) != 0
    assert task.main(['open-item', said], cwd=work) != 0
    assert task.main(['ask', said, '--kind', 'budget', '--option', 'x', '--recommend', 'a'], cwd=work) != 0
    assert task.main(['log', f'corrected: "{said}" was wrong'], cwd=work) == 0


def test_an_old_row_is_named_false_and_retitled(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = on_branch(tmp_path / 'w', 'pr/toolchain/x')
    old = taskbacklog.Item('B1', 'open', 1, '#1', B33)
    taskbacklog.write(ledger, 'toolchain', [old], 'plant', dry_run=False)
    assert 'FALSE CLAIM' in taskbacklog.listed(ledger, 'toolchain')
    assert task.main(['next'], cwd=work) == 0
    assert 'FALSE CLAIM' in capsys.readouterr().out
    assert task.main(['backlog', 'retitle', 'B1', 'the coupled job has no production route', '--reason', 'live True'],
                     cwd=work) == 0  # fmt: skip
    (row,) = taskbacklog.items(ledger, 'toolchain')
    assert (row.title, row.state) == ('the coupled job has no production route', 'claimed:toolchain')
    assert 'FALSE CLAIM' not in taskbacklog.listed(ledger, 'toolchain')
    assert 'B1 retitled: live True' in (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8')
