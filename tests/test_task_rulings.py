"""THE PRIOR-RULINGS READ (workflow design 4.1, M2): ``task rulings <topic>`` and the supersede link as DATA (M3).

conftest gives each test its own machine home, so the ledger planted here is never the machine's.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import task, taskjournal
from dev_lab.dev._task_io import TaskRefused

_DAY = '2026-11-30'
_D78 = '- 2026-10-01 D78: Oracle storage: (1) one bucket per family (5) vendor results are kept forever'


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ('GIT_AUTHOR_NAME', 'GIT_COMMITTER_NAME'):
        monkeypatch.setenv(key, 't')
    for key in ('GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_EMAIL'):
        monkeypatch.setenv(key, 't@x')
    root = plant_ledger()
    open_task(root, 'v1-migration')
    (root / 'v1-migration' / 'JOURNAL.md').write_text(
        f'{_D78}\n- 2026-10-02 D79: the CLI help prints every verb\n', encoding='utf-8'
    )
    return root


@pytest.mark.usefixtures('ledger')
def test_superseded_row_marked_and_live_row_first() -> None:
    """PLANTED: D78 (5) superseded by D332 (1); the live row comes first, the superseded item is named."""
    line = task.decide('v1-migration', 'Oracle scope: (1) vendor results expire after 30 days', supersedes=('D78:5',),
                       date=_DAY)  # fmt: skip
    assert line.startswith('- 2026-11-30 D80 [supersedes D78:5]: Oracle scope')
    said = task.rulings('v1-migration', ['oracle']).splitlines()
    assert said[0].startswith('D80 (2026-11-30) LIVE [supersedes D78:5]:')
    assert said[1].startswith('D78 (2026-10-01) item 5 SUPERSEDED by D80:')
    assert not any('D79' in s for s in said), 'a row off the topic is not listed'


@pytest.mark.usefixtures('ledger')
def test_a_wholly_superseded_row_is_marked_and_dropped_by_live_only() -> None:
    task.decide('v1-migration', 'the CLI help is one page per verb', supersedes=('D79',), date=_DAY)
    said = task.rulings('v1-migration', ['help'])
    assert 'D79 (2026-10-02) SUPERSEDED by D80:' in said
    live = task.rulings('v1-migration', ['help'], live_only=True).splitlines()
    assert live == ['D80 (2026-11-30) LIVE [supersedes D79]: the CLI help is one page per verb'], 'D79 row dropped'


def test_a_declared_synonym_widens_the_topic(ledger: Path) -> None:
    (ledger / 'v1-migration' / 'topics.toml').write_text('storage = ["bucket"]\n', encoding='utf-8')
    (ledger / 'v1-migration' / 'JOURNAL.md').write_text('- 2026-10-01 D1: one bucket per family\n', encoding='utf-8')
    assert task.rulings('v1-migration', ['storage']).startswith('D1 ')
    assert task.rulings('v1-migration', ['pumpkin']).startswith('no ruling of v1-migration matches')


def test_a_cited_id_that_does_not_exist_is_refused_naming_the_door(ledger: Path) -> None:
    with pytest.raises(TaskRefused, match=r'D78:9 has no item 9.*Door: cite D78 or one of its items \(1\), \(5\)'):
        task.decide('v1-migration', 'x', supersedes=('D78:9',), date=_DAY)
    with pytest.raises(TaskRefused, match='D278 is no decision of v1-migration'):
        task.decide('v1-migration', 'x', supersedes=('D278',), date=_DAY)
    assert 'D80' not in (ledger / 'v1-migration' / 'JOURNAL.md').read_text(encoding='utf-8')


def test_the_bracket_is_read_back_as_data() -> None:
    journal = taskjournal.parse('- 2026-11-30 D2 [standing; supersedes D1:5, D0]: text\n')
    assert journal.decisions == ((2, '2026-11-30', 'text'),)
    assert journal.supersedes == {2: ('D1:5', 'D0')}
    assert journal.standing == frozenset({2})


def test_the_digest_lists_standing_then_latest_live_bounded() -> None:
    """U-RULINGS-MEMORY: the SessionStart digest -- standing first, then the newest live, never a superseded one."""
    rows = [f'- 2026-11-{n:02d} D{n}: ruling {n} ' + 'x' * 300 for n in range(1, 20)]
    rows.append('- 2026-11-20 D20 [standing]: the standing one')
    rows.append('- 2026-11-21 D21 [supersedes D19]: replaces nineteen')
    lines = taskjournal.digest(taskjournal.parse('\n'.join(rows)), limit=4, width=60)
    assert [line.split(' ', 1)[0] for line in lines] == ['D20', 'D21', 'D18', 'D17']
    assert all(len(line) <= 60 for line in lines), 'each line is bounded'
    assert lines[2].endswith('...')


_D657 = (
    '- 2026-12-08 D657: batch answers: constitutive-laws Q3 (a) reserved fill conductor; '
    'numerics-lab-gaps Q3 (a) #197 stays in numerics-lab'
)


def test_a_scoped_supersede_replaces_one_batch_question_and_the_rest_stands(ledger: Path) -> None:
    """c164207: D658 supersedes only D657's constitutive-laws Q3; live-only still shows D657, that item marked."""
    (ledger / 'v1-migration' / 'JOURNAL.md').write_text(_D657 + '\n', encoding='utf-8')
    line = task.decide('v1-migration', 'the reserved fill conductor is withdrawn', date=_DAY,
                       supersedes=('D657:constitutive-laws:Q3',))  # fmt: skip
    assert '[supersedes D657:constitutive-laws:Q3]' in line
    live = task.rulings('v1-migration', [], live_only=True)
    assert 'D657 (2026-12-08) item constitutive-laws:Q3 SUPERSEDED by D658:' in live
    assert 'D658 (2026-11-30) LIVE [supersedes D657:constitutive-laws:Q3]' in live
    assert taskjournal.digest(taskjournal.parse((ledger / 'v1-migration' / 'JOURNAL.md').read_text('utf-8')))


def test_a_scoped_supersede_of_a_question_the_row_does_not_name_is_refused(ledger: Path) -> None:
    (ledger / 'v1-migration' / 'JOURNAL.md').write_text(_D657 + '\n', encoding='utf-8')
    with pytest.raises(TaskRefused, match=r'D657:constitutive-laws:Q9.*Door'):
        task.decide('v1-migration', 'x', supersedes=('D657:constitutive-laws:Q9',), date=_DAY)
