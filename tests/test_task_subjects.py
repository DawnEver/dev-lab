"""PRIOR RULINGS FIRST, AS A GATE: a decision names its subjects; their active rulings are read before a new one.

``task decide --subject K --authority user|integrator [--supersedes D<n>] [--cites D<n>] [--new-subject]``; the
closed subject table is the task's ``subjects.toml``; ``task rulings [--subject K]`` is the active view, user first;
TASK.md carries a generated summary; ``task migrate-subjects --propose|--apply`` tags a journal written before.

conftest gives each test its own machine home, so the ledger planted here is never the machine's.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import task, taskjournal
from dev_lab.dev._task_io import TaskRefused

_DAY = '2026-11-30'
_TABLE = (
    '[oracle]\ntitle = "Oracle storage"\nkeywords = ["oracle", "bucket"]\n\n'
    '[cli]\ntitle = "The CLI"\nkeywords = ["help"]\n'
)
_ROWS = (
    '- 2026-10-01 D1 [subject oracle; authority user]: one bucket per family (user: "one bucket")\n'
    '- 2026-10-02 D2 [subject oracle; authority integrator]: buckets are named by host\n'
    '- 2026-10-03 D3 [subject cli; authority integrator]: the help prints every verb\n'
)


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ('GIT_AUTHOR_NAME', 'GIT_COMMITTER_NAME'):
        monkeypatch.setenv(key, 't')
    for key in ('GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_EMAIL'):
        monkeypatch.setenv(key, 't@x')
    root = plant_ledger()
    open_task(root, 'v1-migration')
    (root / 'v1-migration' / 'subjects.toml').write_text(_TABLE, encoding='utf-8')
    (root / 'v1-migration' / 'JOURNAL.md').write_text(_ROWS, encoding='utf-8')
    return root


def _journal(root: Path) -> str:
    return (root / 'v1-migration' / 'JOURNAL.md').read_text(encoding='utf-8')


def test_the_marks_are_read_back_as_data() -> None:
    journal = taskjournal.parse('- 2026-11-30 D4 [subject oracle, cli; authority user; supersedes D1; cites D2]: t\n')
    assert journal.subjects == {4: ('oracle', 'cli')}
    assert journal.authority == {4: 'user'}
    assert journal.cites == {4: ('D2',)}
    assert journal.supersedes == {4: ('D1',)}


@pytest.mark.usefixtures('ledger')
def test_c_a_missing_subject_is_refused_naming_the_table() -> None:
    with pytest.raises(TaskRefused, match=r'(?s)SUBJECT-REQUIRED.*--subject.*cli, oracle'):
        task.decide('v1-migration', 'x', date=_DAY)


@pytest.mark.usefixtures('ledger')
def test_c_a_subject_outside_the_table_is_refused() -> None:
    with pytest.raises(TaskRefused, match=r"(?s)SUBJECT-UNDECLARED.*'pumpkin'.*cli, oracle.*--new-subject"):
        task.decide('v1-migration', 'x', subjects=('pumpkin',), date=_DAY)


def test_c_a_task_without_a_table_is_refused_naming_the_migration(ledger: Path) -> None:
    (ledger / 'v1-migration' / 'subjects.toml').unlink()
    with pytest.raises(TaskRefused, match=r'(?s)SUBJECT-TABLE-MISSING.*subjects\.toml.*migrate-subjects --propose'):
        task.decide('v1-migration', 'x', subjects=('oracle',), date=_DAY)


def test_an_untagged_row_is_refused_by_name_with_its_migration(ledger: Path) -> None:
    (ledger / 'v1-migration' / 'JOURNAL.md').write_text(_ROWS + '- 2026-10-04 D4: an old row\n', encoding='utf-8')
    with pytest.raises(TaskRefused, match=r'(?s)SUBJECT-UNTAGGED.*D4.*migrate-subjects --propose'):
        task.decide('v1-migration', 'x', subjects=('cli',), cites=('D3',), date=_DAY)


def test_a_active_rows_unaddressed_are_refused_listing_each(ledger: Path) -> None:
    with pytest.raises(TaskRefused, match=r'PRIOR-RULINGS-UNREAD') as refused:
        task.decide('v1-migration', 'buckets expire', subjects=('oracle',), date=_DAY)
    said = str(refused.value)
    assert 'D1 [user]: one bucket per family' in said
    assert 'D2 [integrator]: buckets are named by host' in said
    assert 'D3' not in said, 'another subject is not listed'
    assert '--cites' in said
    assert '--supersedes' in said
    assert 'D4' not in _journal(ledger)


def test_control_citing_and_superseding_every_active_row_passes(ledger: Path) -> None:
    line = task.decide(
        'v1-migration',
        'buckets expire after 30 days',
        subjects=('oracle',),
        cites=('D1',),
        supersedes=('D2',),
        date=_DAY,
    )
    assert (
        line
        == f'- {_DAY} D4 [subject oracle; authority integrator; supersedes D2; cites D1]: buckets expire after 30 days'
    )
    assert line in _journal(ledger)


def test_new_subject_declares_it_and_refuses_one_already_declared(ledger: Path) -> None:
    task.decide('v1-migration', 'meshes are cached', subjects=('mesh',), new_subject=True, date=_DAY)
    table = tomllib.loads((ledger / 'v1-migration' / 'subjects.toml').read_text(encoding='utf-8'))
    assert 'mesh' in table
    with pytest.raises(TaskRefused, match=r'(?s)SUBJECT-NOT-NEW.*oracle'):
        task.decide('v1-migration', 'x', subjects=('oracle',), new_subject=True, date=_DAY)


@pytest.mark.usefixtures('ledger')
def test_b_an_integrator_row_may_not_supersede_a_user_row() -> None:
    with pytest.raises(TaskRefused, match=r'(?s)USER-RULING-SUPERSEDED.*D1.*ask the user.*--user-words'):
        task.decide('v1-migration', 'two buckets', subjects=('oracle',), supersedes=('D1', 'D2'), date=_DAY)


def test_b_door_a_user_row_quoting_the_user_supersedes_it(ledger: Path) -> None:
    line = task.decide(
        'v1-migration',
        'two buckets',
        subjects=('oracle',),
        supersedes=('D1', 'D2'),
        authority='user',
        user_words='use two buckets',
        date=_DAY,
    )
    assert '[subject oracle; authority user; supersedes D1, D2]: two buckets (user: "use two buckets")' in line
    assert 'D4' in _journal(ledger)


@pytest.mark.usefixtures('ledger')
def test_b_a_user_row_without_the_users_words_is_refused() -> None:
    with pytest.raises(TaskRefused, match=r'(?s)USER-WORDS-MISSING.*--user-words'):
        task.decide('v1-migration', 'x', subjects=('cli',), cites=('D3',), authority='user', date=_DAY)


@pytest.mark.usefixtures('ledger')
def test_view_excludes_superseded_and_puts_user_rows_first() -> None:
    task.decide('v1-migration', 'buckets by family', subjects=('oracle',), cites=('D1',), supersedes=('D2',),
                date=_DAY)  # fmt: skip
    said = task.rulings('v1-migration', [], subject='oracle').splitlines()
    assert said == ['D1 [user]: one bucket per family (user: "one bucket")', 'D4 [integrator]: buckets by family']
    every = task.rulings('v1-migration', [])
    assert 'D2 ' not in every
    assert 'D3 [integrator]' in every


def test_task_md_carries_a_generated_summary(ledger: Path) -> None:
    task.decide('v1-migration', 'buckets by family', subjects=('oracle',), cites=('D1',), supersedes=('D2',),
                date=_DAY)  # fmt: skip
    head = (ledger / 'v1-migration' / 'TASK.md').read_text(encoding='utf-8')
    assert '<!-- BEGIN generated rulings' in head
    assert '- oracle (Oracle storage): D1 [user], D4 [integrator]' in head
    assert '- cli (The CLI): D3 [integrator]' in head
    assert taskjournal.frontmatter(head)['status'] == 'open'


def test_migrate_subjects_proposes_then_applies_only_on_request(ledger: Path) -> None:
    (ledger / 'v1-migration' / 'JOURNAL.md').write_text(
        '- 2026-10-01 D1: one bucket per family (user ruling)\n'
        '- 2026-10-02 D2: buckets by host; supersedes D1\n'
        '- 2026-10-03 D3: something else entirely\n'
        '- 2026-10-04 progress: not a decision\n',
        encoding='utf-8',
    )
    said = task.migrate_subjects('v1-migration', propose=True)
    proposal = ledger / 'v1-migration' / 'subjects-proposal.toml'
    assert proposal.as_posix() in said
    rows = {r['id']: r for r in tomllib.loads(proposal.read_text(encoding='utf-8'))['row']}
    assert rows['D1']['subjects'] == ['oracle']
    assert rows['D1']['authority'] == 'user'
    assert rows['D2']['supersedes'] == ['D1']
    assert rows['D2']['authority'] == 'integrator'
    assert rows['D3']['subjects'] == []
    assert 'D1 [' not in _journal(ledger), 'a proposal writes no row'
    with pytest.raises(TaskRefused, match=r'D3 has no subject'):
        task.migrate_subjects('v1-migration', apply=proposal)
    proposal.write_text(proposal.read_text(encoding='utf-8').replace('subjects = []', 'subjects = ["cli"]'),
                        encoding='utf-8')  # fmt: skip
    task.migrate_subjects('v1-migration', apply=proposal)
    text = _journal(ledger)
    assert '- 2026-10-01 D1 [subject oracle; authority user]: one bucket per family (user ruling)' in text
    assert '- 2026-10-02 D2 [subject oracle; authority integrator; supersedes D1]: buckets by host' in text
    assert '- 2026-10-04 progress: not a decision' in text
    assert not proposal.exists()
    assert task.rulings('v1-migration', [], subject='oracle') == 'D2 [integrator]: buckets by host; supersedes D1'


def test_the_cli_carries_every_field(ledger: Path, tmp_path: Path) -> None:
    from _task_ledger import on_branch  # noqa: PLC0415 -- only this test needs a checkout

    work = on_branch(tmp_path, 'pr/v1-migration/x')
    argv = ['decide', 'a ruling', '--subject', 'cli', '--cites', 'D3', '--authority', 'user', '--user-words', 'yes']
    assert task.main(argv, cwd=work) == 0
    assert 'D4 [subject cli; authority user; cites D3]' in _journal(ledger)
    assert task.main(['decide', 'y', '--subject', 'cli'], cwd=work) == 1
