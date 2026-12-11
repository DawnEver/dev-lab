"""THE LEDGER INDEX (D280 (4)): ``python -m dev_lab.dev.task index`` lists a task's decisions by the journal grammar.

The citation grammar a consumer cites a decision clause with (``D171 (2) G1-G22``) is
:mod:`dev_lab.dev.taskjournal`'s, stated once there: a parenthetical comma list is split, an ascending range of one
prefix expands, a decision id is never a clause. Every rule here has its planted control; conftest gives each test its
own machine home, so the ledger planted is never the machine's.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from _task_ledger import open_task, plant_ledger

from dev_lab.dev import task, taskjournal

_JOURNAL = (
    '# toolchain\n\n'
    '- 2026-11-24 opened: the task\n'
    '- 2026-11-24 D1: Old repo is frozen; no clause here.\n'
    '- 2026-11-24 O1 open: an item, not a decision (1)\n'
    '- 2026-11-25 D2: D2 (user 2026-11-25, all as recommended): (1) keep G4 and B2-08; (2) drop Q8.\n'
)
_D1 = 'D1 = { date = "2026-11-24", clauses = [] }'
_D2 = (
    'D2 = { date = "2026-11-25", clauses = '
    '["(1)", "(2)", "(all as recommended)", "(user 2026-11-25)", "B2-08", "G4", "Q8"] }'
)


@pytest.fixture
def ledger() -> Path:
    root = plant_ledger()
    open_task(root, 'toolchain')
    (root / 'toolchain' / 'JOURNAL.md').write_text(_JOURNAL, encoding='utf-8')
    return root


def test_a_parenthetical_comma_list_is_split_and_a_decision_id_is_never_a_clause() -> None:
    text = 'D9 (user, 2026-11-29; W13): (a) see D235 (old (nested) kept), B4-11, T05, W-b; WXyz is no item.'
    assert taskjournal.clauses(text) == ['(2026-11-29; W13)', '(a)', '(nested)', '(user)', 'B4-11', 'T05', 'W-b']


def test_an_ascending_range_of_one_prefix_holds_every_item_between() -> None:
    assert taskjournal.clauses('Q29-Q31') == ['Q29', 'Q30', 'Q31']
    assert 'G9' in taskjournal.clauses('the vocabulary G1-G22 is adopted')


def test_a_mixed_prefix_or_descending_range_stays_one_item() -> None:
    assert taskjournal.clauses('G5-N7 and G9-G2') == ['G5-N7', 'G9-G2']


def test_a_citation_reads_its_decision_and_every_clause_by_the_one_grammar() -> None:
    cited = [
        (decision, part)
        for decision, clauses in taskjournal.CITATION.findall('see D171 (2) G1-G3 and D114 (2, 3) and D6.')
        for inner, named in taskjournal.CLAUSE.findall(clauses)
        for part in taskjournal.clause_parts(inner, named)
    ]
    assert cited == [('D171', '2'), ('D171', 'G1'), ('D171', 'G2'), ('D171', 'G3'), ('D114', '2'), ('D114', '3')]


def test_index_lists_every_decision_once_fenced_and_names_its_regenerating_verb(
    ledger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    del ledger
    assert task.main(['index', 'toolchain'], cwd=Path.cwd()) == 0
    out = capsys.readouterr().out
    assert [ln for ln in out.splitlines() if ln.startswith('D')] == [_D1, _D2]
    assert 'python -m dev_lab.dev.task index toolchain' in out
    assert '# spelling-off' in out.split('[decisions]')[1].splitlines()[1]
    assert tomllib.loads(out)['decisions']['D2']['clauses'][-1] == 'Q8'


def test_index_out_writes_the_file_and_counts_what_is_new(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / 'maps' / 'ledger-index.toml'
    assert task.main(['index', 'toolchain', '--out', str(out)], cwd=Path.cwd()) == 0
    first = out.read_text(encoding='utf-8')
    assert 'decisions 2 new 2' in capsys.readouterr().out
    with (ledger / 'toolchain' / 'JOURNAL.md').open('a', encoding='utf-8') as journal:
        journal.write('- 2026-11-26 D3: a third\n')
    assert task.main(['index', 'toolchain', '--out', str(out)], cwd=Path.cwd()) == 0
    assert 'decisions 3 new 1' in capsys.readouterr().out
    assert out.read_text(encoding='utf-8').startswith(first.split(_D2)[0])


@pytest.mark.parametrize(
    ('indexed', 'cause'),
    [
        ('D7 = { date = "2026-11-24", clauses = [] }', 'D7 is indexed but the toolchain ledger has no D7 (removed)'),
        ('D1 = { date = "2026-11-20", clauses = [] }', 'D1 is indexed dated 2026-11-20 but the ledger dates it'),
    ],
)
def test_a_decision_the_previous_index_holds_and_the_ledger_lost_is_refused_by_name(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], indexed: str, cause: str
) -> None:
    del ledger
    out = tmp_path / 'ledger-index.toml'
    out.write_text(f'[decisions]\n{indexed}\n', encoding='utf-8')
    assert task.main(['index', 'toolchain', '--out', str(out)], cwd=Path.cwd()) == 1
    err = capsys.readouterr().err
    assert cause in err
    assert 'python -m dev_lab.dev.task show toolchain' in err
    assert out.read_text(encoding='utf-8') == f'[decisions]\n{indexed}\n', 'a refusal writes nothing'


def test_a_journal_minting_one_id_twice_is_refused_with_the_renumbering_door(
    ledger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with (ledger / 'toolchain' / 'JOURNAL.md').open('a', encoding='utf-8') as journal:
        journal.write('- 2026-11-26 D2: a union-merge twin\n')
    assert task.main(['index', 'toolchain'], cwd=Path.cwd()) == 1
    assert 'python -m dev_lab.dev.task amend --line 7' in capsys.readouterr().err


def test_an_unknown_task_is_refused_naming_the_listing_door(ledger: Path, capsys: pytest.CaptureFixture[str]) -> None:
    del ledger
    assert task.main(['index', 'nosuch'], cwd=Path.cwd()) == 1
    assert 'python -m dev_lab.dev.task list' in capsys.readouterr().err
