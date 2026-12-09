"""RECORD AND BROADCAST IN ONE STEP (workflow design 4.2, M4): ``task decide --broadcast``; the forge is a fake."""

from __future__ import annotations

from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import task, taskjournal
from dev_lab.dev._task_broadcast import render
from dev_lab.dev._task_io import TaskRefused

_DAY = '2026-11-30'


class _Forge:
    def __init__(self, body: str = '', *, down: bool = False, issues: dict[int, tuple[str, ...]] | None = None) -> None:
        self.body, self.down = body, down
        self.issues = {10: ('broadcast',), 705: ('board', 'pinned')} if issues is None else issues
        self.found: list[str] = []
        self.comments: list[tuple[int, str]] = []
        self.edits: list[int] = []

    def labeled(self, label: str) -> tuple[int, ...]:
        self.found.append(label)
        return tuple(n for n, held in self.issues.items() if label in held)

    def labels(self, number: int) -> tuple[str, ...]:
        return self.issues[number]

    def view(self, number: int) -> str:
        del number
        return self.body

    def edit(self, number: int, body: str) -> None:
        if self.down:
            msg = 'forge unreachable'
            raise OSError(msg)
        self.edits.append(number)
        self.body = body

    def comment(self, number: int, body: str) -> None:
        self.comments.append((number, body))


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ('GIT_AUTHOR_NAME', 'GIT_COMMITTER_NAME'):
        monkeypatch.setenv(key, 't')
    for key in ('GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_EMAIL'):
        monkeypatch.setenv(key, 't@x')
    root = plant_ledger()
    open_task(root, 'v1-migration', extra='broadcast: standing-orders\n')
    (root / 'v1-migration' / 'JOURNAL.md').write_text(
        '- 2026-10-01 D1 [standing]: (1) one bucket (5) results kept forever\n- 2026-10-02 D2: not standing\n',
        encoding='utf-8',
    )
    return root


def _generated(root: Path) -> str:
    found = taskjournal.record(root / 'v1-migration')
    assert found is not None
    return render(found)


def test_decide_broadcast_appends_then_regenerates_10_body(ledger: Path) -> None:
    forge = _Forge(_generated(ledger))
    task.decide('v1-migration', 'results expire', supersedes=('D1:5',), standing=True, broadcast=forge, date=_DAY)
    journal = (ledger / 'v1-migration' / 'JOURNAL.md').read_text(encoding='utf-8')
    assert '- 2026-11-30 D3 [standing; supersedes D1:5]: results expire' in journal
    assert forge.edits == [10]
    assert '- D3 (2026-11-30): results expire' in forge.body
    assert '- D1 (2026-10-01; item 5 superseded by D3): (1) one bucket' in forge.body
    assert 'D2' not in forge.body, 'a row not tagged standing is no standing order'
    assert forge.comments == [(10, 'D3: results expire (supersedes D1:5)')]


def test_a_wholly_superseded_standing_row_is_dropped(ledger: Path) -> None:
    forge = _Forge(_generated(ledger))
    task.decide('v1-migration', 'one bucket per host', supersedes=('D1',), standing=True, broadcast=forge, date=_DAY)
    assert '- D1 ' not in forge.body
    assert '- D3 ' in forge.body


def test_a_hand_edited_10_body_is_refused_before_anything_is_written(ledger: Path) -> None:
    """PLANTED: a person edited #10's body; the decide refuses and writes no journal row."""
    forge = _Forge(_generated(ledger).replace('one bucket', 'two buckets'))
    with pytest.raises(TaskRefused, match=r'(?s)#10 body was edited by hand.*Door: .*--replace-hand-edit'):
        task.decide('v1-migration', 'x', standing=True, broadcast=forge, date=_DAY)
    assert 'D3' not in (ledger / 'v1-migration' / 'JOURNAL.md').read_text(encoding='utf-8')
    assert forge.edits == []
    task.decide('v1-migration', 'x', standing=True, broadcast=forge, replace_hand_edit=True, date=_DAY)
    assert forge.edits == [10]


def test_a_forge_outage_leaves_the_row_journaled_and_names_the_rebroadcast(ledger: Path) -> None:
    forge = _Forge(_generated(ledger), down=True)
    with pytest.raises(TaskRefused, match=r'(?s)D3 is journaled.*Door: python -m dev_lab.dev.task rulings --broadcast'):
        task.decide('v1-migration', 'x', standing=True, broadcast=forge, date=_DAY)
    assert 'D3 [standing]: x' in (ledger / 'v1-migration' / 'JOURNAL.md').read_text(encoding='utf-8')
    forge.down = False
    task.rebroadcast('v1-migration', broadcast=forge)
    assert '- D3 (2026-11-30): x' in forge.body


def test_the_role_resolves_to_the_one_open_broadcast_labeled_issue(ledger: Path) -> None:
    """`broadcast: standing-orders` names the issue by role: a renumbered issue (#11) is found by its label."""
    forge = _Forge(_generated(ledger), issues={11: ('broadcast',), 705: ('board',)})
    task.decide('v1-migration', 'x', standing=True, broadcast=forge, date=_DAY)
    assert forge.found[0] == 'broadcast'
    assert forge.edits == [11]


def _journal(root: Path) -> str:
    return (root / 'v1-migration' / 'JOURNAL.md').read_text(encoding='utf-8')


@pytest.mark.parametrize(
    ('issues', 'said'),
    [({705: ('board',)}, r'no open issue'), ({10: ('broadcast',), 11: ('broadcast',)}, r'#10, #11')],
)
def test_zero_or_two_carriers_refuse_before_writing(
    ledger: Path, issues: dict[int, tuple[str, ...]], said: str
) -> None:
    forge = _Forge(_generated(ledger), issues=issues)
    with pytest.raises(TaskRefused, match=rf'(?s){said}.*label `broadcast`'):
        task.decide('v1-migration', 'x', standing=True, broadcast=forge, date=_DAY)
    assert 'D3' not in _journal(ledger)
    assert forge.edits == []


@pytest.mark.parametrize(
    ('issues', 'clash'),
    [({705: ('board', 'broadcast')}, 'board'), ({10: ('broadcast', 'pinned'), 705: ('board', 'pinned')}, 'pinned')],
)
def test_an_issue_that_is_also_the_board_is_refused_by_name(
    ledger: Path, issues: dict[int, tuple[str, ...]], clash: str
) -> None:
    """PLANTED: publish REPLACES the body, so the board (its label, or any label it carries) is never the target."""
    forge = _Forge(_generated(ledger), issues=issues)
    with pytest.raises(TaskRefused, match=rf"(?s)board label\(s\) {clash}: a broadcast would replace the board's body"):
        task.decide('v1-migration', 'x', standing=True, broadcast=forge, date=_DAY)
    assert 'D3' not in _journal(ledger)
    assert forge.edits == []


def test_a_task_naming_no_broadcast_role_refuses_before_writing(ledger: Path) -> None:
    (ledger / 'v1-migration' / 'TASK.md').write_text('---\nstatus: open\n---\n', encoding='utf-8')
    forge = _Forge()
    with pytest.raises(TaskRefused, match=r'(?s)names no broadcast role.*Door: add `broadcast: standing-orders`'):
        task.decide('v1-migration', 'x', broadcast=forge, date=_DAY)
    assert 'D3' not in _journal(ledger)
    assert forge.found == []


def test_a_numeric_broadcast_names_its_replacement_line_and_label_door(ledger: Path) -> None:
    """Migration, no dual path: v1's `broadcast: 10` is refused naming the exact line and the label door."""
    path = ledger / 'v1-migration' / 'TASK.md'
    path.write_text(path.read_text(encoding='utf-8').replace(': standing-orders', ': 10'), encoding='utf-8')
    with pytest.raises(
        TaskRefused,
        match=r'(?s)replace the line `broadcast: 10` with `broadcast: standing-orders`.*'
        r'`forge issue label 10 --add broadcast`',
    ):
        task.decide('v1-migration', 'x', broadcast=_Forge(), date=_DAY)
    assert 'D3' not in _journal(ledger)


def test_a_dry_run_rebroadcast_names_its_issue_and_touches_no_forge(
    ledger: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`rulings --broadcast --dry-run` edited the issue; it now only names what it would regenerate."""
    del ledger

    def _no_forge(_cwd: Path) -> object:
        msg = 'a dry run reached the forge'
        raise AssertionError(msg)

    monkeypatch.setattr(task._task_broadcast, 'ForgeBroadcast', _no_forge)
    argv = ['rulings', '--broadcast', '--dry-run', '--task', 'v1-migration']
    assert task.main(argv, cwd=tmp_path) == 0
    assert 'would regenerate the standing-orders issue from the v1-migration journal' in capsys.readouterr().out
