"""THE JOURNAL GETS LAYERS (#442 extension item 3): structured rows, the subject gate, the authority wall, the views.

conftest gives each test its own machine home, so the ledger planted here is never the machine's.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import task, taskjournal
from dev_lab.dev._task_io import TaskRefused

_DAY = '2026-11-30'
_SLUG = 'v1-migration'


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ('GIT_AUTHOR_NAME', 'GIT_COMMITTER_NAME'):
        monkeypatch.setenv(key, 't')
    for key in ('GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_EMAIL'):
        monkeypatch.setenv(key, 't@x')
    root = plant_ledger()
    open_task(root, _SLUG, extra='description: "move v1"\n')
    (root / _SLUG / 'subjects.toml').write_text('subjects = ["acceptance", "litz", "trains"]\n', encoding='utf-8')
    (root / _SLUG / 'JOURNAL.md').write_text(
        '- 2026-10-01 D1 [subject acceptance; authority user]: acceptance is the vendor ladder (1) A (2) B\n'
        '- 2026-10-02 D2 [subject litz; authority integrator]: litz strands are modeled\n',
        encoding='utf-8',
    )
    return root


def _journal(root: Path) -> str:
    return (root / _SLUG / 'JOURNAL.md').read_text(encoding='utf-8')


def test_a_row_carries_subject_authority_supersedes_and_a_derived_status() -> None:
    journal = taskjournal.parse(
        '- 2026-11-30 D1 [subject a, b; authority user]: x\n'
        '- 2026-11-30 D2 [subject a; authority integrator; supersedes D1:1; cites D1]: y\n'
        '- 2026-11-30 D3 [subject b; authority user; retracts D1]: z\n'
        '- 2026-11-30 D4 [subject a; authority user; supersedes D2]: w\n'
    )
    assert journal.subjects[1] == ('a', 'b')
    assert journal.authority == {1: 'user', 2: 'integrator', 3: 'user', 4: 'user'}
    assert taskjournal.statuses(journal) == {1: 'retracted', 2: 'superseded', 3: 'active', 4: 'active'}
    assert taskjournal.active_on(journal, 'a') == [4]


def test_the_reader_keeps_only_the_new_shape_and_names_the_migration_door() -> None:
    with pytest.raises(taskjournal.Unshaped, match=r'(?s)D1 carries no subject.*Door: python -m dev_lab.dev.task '
                       r'migrate --propose'):  # fmt: skip
        taskjournal.parse('- 2026-11-30 D1: an old row\n')
    assert taskjournal.scan('- 2026-11-30 D1: an old row\n').unshaped == (1,)


@pytest.mark.usefixtures('ledger')
def test_decide_on_a_subject_refuses_unless_it_cites_the_active_rows() -> None:
    with pytest.raises(TaskRefused, match=r'(?s)subject acceptance has active row\(s\) D1.*Door:.*--supersedes D1'):
        task.decide(_SLUG, 'acceptance is analytic', subjects=('acceptance',), date=_DAY)
    line = task.decide(_SLUG, 'acceptance adds analytic', subjects=('acceptance',), cites=('D1',), date=_DAY)
    assert line == '- 2026-11-30 D3 [subject acceptance; authority integrator; cites D1]: acceptance adds analytic'
    with pytest.raises(TaskRefused, match=r'(?s)active row\(s\) D1, D3'):
        task.decide(_SLUG, 'again', subjects=('acceptance',), cites=('D1',), date=_DAY)


def test_a_subject_outside_the_closed_table_needs_new_subject(ledger: Path) -> None:
    with pytest.raises(TaskRefused, match=r'(?s)iga_defaults is not in the closed subject table.*--new-subject'):
        task.decide(_SLUG, 'IGA degree 2', subjects=('iga_defaults',), date=_DAY)
    task.decide(_SLUG, 'IGA degree 2', subjects=('iga_defaults',), new_subject=True, date=_DAY)
    assert 'iga_defaults' in (ledger / _SLUG / 'subjects.toml').read_text(encoding='utf-8')
    with pytest.raises(TaskRefused, match=r'(?s)litz already has active row\(s\) D2'):
        task.decide(_SLUG, 'litz again', subjects=('litz',), new_subject=True, date=_DAY)


def test_an_integrator_row_never_supersedes_a_user_row(ledger: Path) -> None:
    with pytest.raises(TaskRefused, match=r'(?s)D1 is a user ruling.*Door: ask the user'):
        task.decide(_SLUG, 'x', subjects=('acceptance',), supersedes=('D1:2',), date=_DAY)
    with pytest.raises(TaskRefused, match=r'(?s)D1 is a user ruling.*Door: ask the user'):
        task.decide(_SLUG, 'x', subjects=('acceptance',), retracts=('D1',), date=_DAY)
    line = task.decide(_SLUG, 'the user: B goes', subjects=('acceptance',), authority='user', supersedes=('D1:2',),
                       date=_DAY)  # fmt: skip
    assert '[subject acceptance; authority user; supersedes D1:2]' in line
    assert 'D3' in _journal(ledger)


def test_views_are_rendered_from_the_rows(ledger: Path) -> None:
    task.append(_SLUG, 'open-item', 'user: pick the litz model', date=_DAY)
    task.append(_SLUG, 'open-item', 'blocked on the native rebuild', date=_DAY)
    task.decide(_SLUG, 'train bk carries #413', subjects=('trains',), date=_DAY)
    task.decide(_SLUG, 'litz is homogenized', subjects=('litz',), supersedes=('D2',), date=_DAY)
    head = (ledger / _SLUG / 'TASK.md').read_text(encoding='utf-8')
    assert head.startswith('---\n'), 'the frontmatter stays the source of the fields'
    assert 'status: open' in head
    assert 'Goal: move v1' in head
    assert '- O1 user: pick the litz model' in head.split('## User decisions pending')[1].split('##')[0]
    assert '- O2 blocked on the native rebuild' in head.split('## Blockers')[1].split('##')[0]
    assert 'D3 train bk carries #413' in head.split('## Next trains')[1]
    litz = (ledger / _SLUG / 'subjects' / 'litz.md').read_text(encoding='utf-8')
    assert 'D4' in litz
    assert 'D2' not in litz, 'a subject page lists only the ACTIVE rows'
    task.decide(_SLUG, 'acceptance adds C', subjects=('acceptance',), cites=('D1',), date=_DAY)
    acceptance = (ledger / _SLUG / 'subjects' / 'acceptance.md').read_text(encoding='utf-8')
    assert acceptance.index('D1 ') < acceptance.index('D5 '), 'user rows come first'
    (ledger / _SLUG / 'TASK.md').write_text(head + 'HAND-EDITED\n', encoding='utf-8')
    task.append(_SLUG, 'log', 'note', date=_DAY)
    assert 'HAND-EDITED' not in (ledger / _SLUG / 'TASK.md').read_text(encoding='utf-8')
