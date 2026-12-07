"""THE RULING-REQUESTS REGISTER (PROPOSED, #1521 phase 1): a question awaiting a user ruling is ONE ledger record Q<n>.

conftest gives each test its own machine home, so the ledger planted here is never the machine's.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from _task_ledger import on_branch, open_task, plant_ledger, typed

from dev_lab.dev import forgealarm, frozen, task, taskasks, taskjournal
from dev_lab.dev._task_io import TaskRefused

_NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x', 'CLAUDE_CODE_SESSION_ID': 's'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    root = plant_ledger()
    open_task(root, 'toolchain')
    open_task(root, 'docs')
    return root


def _ask(
    slug: str = 'toolchain', *, at: datetime = _NOW, options: tuple[str, ...] = ('keep it', 'drop it'),
    recommend: str = 'a', blocks: tuple[str, ...] = (), frozen: tuple[str, ...] = (), why: str = '',
) -> str:  # fmt: skip
    return taskasks.ask(slug, 'Keep the old flag?', options=options, recommend=recommend, blocks=blocks,
                        frozen=frozen, why=why, now=at)  # fmt: skip


def _asks(root: Path, slug: str) -> tuple[taskjournal.Ask, ...]:
    found = taskjournal.record(root / slug)
    assert found is not None
    return found.journal.asks


def test_ask_files_one_numbered_record_that_reads_back(ledger: Path) -> None:
    line = _ask(blocks=('#12', 'row-7'), frozen=('freeze.toml',), why='a caller still passes it')
    assert line.startswith('- 2026-12-04 Q1 asked [at 2026-12-04T12:00:00Z; session s; recommend a; ')
    assert _ask(at=_NOW + timedelta(minutes=1)).startswith('- 2026-12-04 Q2 asked')
    first, second = _asks(ledger, 'toolchain')
    assert (first.n, first.state, first.recommend, first.session) == (1, 'asked', 'a', 's')
    assert first.options == ('keep it', 'drop it')
    assert (first.blocks, first.frozen, first.why) == (('#12', 'row-7'), ('freeze.toml',), 'a caller still passes it')
    assert first.asked_at == _NOW
    assert (second.n, second.blocks, second.why) == (2, (), '')


@pytest.mark.usefixtures('ledger')
@pytest.mark.parametrize(
    ('kw', 'cause'),
    [
        ({'options': ()}, 'at least one --option'),
        ({'recommend': ''}, '--recommend'),
        ({'recommend': 'c'}, 'no option c'),
        ({'options': ('a -- b',)}, ' -- '),
        ({'blocks': ('#1; #2',)}, 'blocks'),
    ],
)
def test_ask_refuses_a_question_the_user_cannot_answer_in_one_tap(kw: dict[str, Any], cause: str) -> None:
    with pytest.raises(TaskRefused, match=cause):
        _ask(**kw)


def test_asks_lists_every_open_question_oldest_first(ledger: Path) -> None:
    _ask('toolchain', at=_NOW - timedelta(hours=1), blocks=('#12',))
    _ask('docs', at=_NOW - timedelta(hours=5))
    _ask('toolchain', at=_NOW - timedelta(minutes=10))
    said = taskasks.listed(ledger, now=_NOW).splitlines()
    assert [line.split()[0] for line in said] == ['docs:Q1', 'toolchain:Q1', 'toolchain:Q2']
    assert 'asked 5 h' in said[0]
    assert 'blocks #12' in said[1]
    assert 'recommend (a) keep it' in said[1]
    older = taskasks.listed(ledger, now=_NOW, older=timedelta(hours=2)).splitlines()
    assert [line.split()[0] for line in older] == ['docs:Q1']
    mine = taskasks.listed(ledger, now=_NOW, slug='toolchain').splitlines()
    assert [line.split()[0] for line in mine] == ['toolchain:Q1', 'toolchain:Q2']


def test_present_renders_one_batch_and_marks_each_presented(ledger: Path) -> None:
    _ask('toolchain', why='a caller still passes it')
    _ask('docs', at=_NOW + timedelta(minutes=1))
    batch = taskasks.present(ledger, now=_NOW)
    assert '1. toolchain:Q1' in batch
    assert '2. docs:Q1' in batch
    assert '(a) keep it  <- recommended' in batch
    assert '--answers <slug>:Q<n>' in batch
    assert [a.state for a in _asks(ledger, 'toolchain')] == ['presented']
    assert _asks(ledger, 'docs')[0].presented_at == _NOW
    assert 'no asked question' in taskasks.present(ledger, now=_NOW), 'a presented question is not presented again'
    assert 'presented' in taskasks.listed(ledger, now=_NOW)


def test_withdraw_closes_a_question_and_refuses_a_closed_one(ledger: Path) -> None:
    _ask()
    taskasks.withdraw('toolchain:Q1', 'answered by D4')
    (only,) = _asks(ledger, 'toolchain')
    assert (only.state, only.closed_by) == ('withdrawn', 'answered by D4')
    assert not taskasks.listed(ledger, now=_NOW)
    with pytest.raises(TaskRefused, match='is withdrawn'):
        taskasks.withdraw('toolchain:Q1', 'again')
    with pytest.raises(TaskRefused, match='no question Q9'):
        taskasks.withdraw('toolchain:Q9', 'missing')


def test_a_user_ruling_answers_questions_across_tasks(ledger: Path) -> None:
    _ask('toolchain')
    _ask('docs')
    typed('keep it, both of them')
    line = task.decide('toolchain', 'keep the old flag', reason='keep it, both of them',
                       answers=('toolchain:Q1', 'docs:Q1'))  # fmt: skip
    assert ' D1: (user, ' in line
    assert [(a.state, a.closed_by) for a in _asks(ledger, 'toolchain')] == [('ruled', 'toolchain:D1')]
    assert [(a.state, a.closed_by) for a in _asks(ledger, 'docs')] == [('ruled', 'toolchain:D1')]


def test_only_a_user_ruling_closes_a_question(ledger: Path) -> None:
    _ask()
    journal = (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8')
    with pytest.raises(TaskRefused, match='--reason'):
        task.decide('toolchain', 'keep it', answers=('toolchain:Q1',))
    with pytest.raises(TaskRefused, match='closed only by a user ruling'):
        task.decide('toolchain', 'keep it', reason='words never typed', answers=('toolchain:Q1',))
    typed('fine')
    with pytest.raises(TaskRefused, match='no question Q4'):
        task.decide('toolchain', 'keep it', reason='fine', answers=('toolchain:Q4',))
    assert (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8') == journal, 'nothing written'


def test_the_cli_files_and_lists(ledger: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cwd = on_branch(ledger.parent / 'checkout', 'pr/toolchain/flag')
    argv = ['ask', 'Keep the old flag?', '--option', 'keep it', '--option', 'drop it', '--recommend', 'b',
            '--blocks', '#12', '--frozen', 'freeze.toml', '--why', 'a caller passes it']  # fmt: skip
    assert task.main(argv, cwd=cwd) == 0
    assert 'Q1 asked' in capsys.readouterr().out
    assert task.main(['asks'], cwd=cwd) == 0
    assert 'toolchain:Q1' in capsys.readouterr().out
    assert task.main(['withdraw', 'toolchain:Q1', 'moot'], cwd=cwd) == 0
    assert _asks(ledger, 'toolchain')[0].state == 'withdrawn'
    helped = task._help()
    for verb in ('ask', 'asks', 'present', 'withdraw'):
        row = next(line for line in helped.splitlines() if line.strip().startswith(f'{verb} '))
        assert '(PROPOSED)' in row


def test_an_old_asked_question_alarms_and_a_stale_presented_one_re_alarms(ledger: Path) -> None:
    _ask('toolchain', at=_NOW - timedelta(hours=3))
    _ask('docs', at=_NOW - timedelta(minutes=30))
    raised = taskasks.alarms(ledger, now=_NOW, table={})
    assert [(a.kind, a.about) for a in raised] == [(forgealarm.ASKS, 'toolchain:Q1:asked')]
    assert 'toolchain:Q1' in raised[0].subject
    assert forgealarm.ASKS in forgealarm.PROMPTS, 'a waiting question is a prompt, never a host failure'
    assert not taskasks.alarms(ledger, now=_NOW, table={'alarm': '4 h'}), 'the threshold is declared'
    taskasks.present(ledger, now=_NOW)
    assert not taskasks.alarms(ledger, now=_NOW + timedelta(hours=23), table={})
    late = taskasks.alarms(ledger, now=_NOW + timedelta(hours=25), table={})
    assert {a.about for a in late} == {'toolchain:Q1:presented:1', 'docs:Q1:presented:1'}
    later = taskasks.alarms(ledger, now=_NOW + timedelta(hours=49), table={})
    assert {a.about for a in later} == {'toolchain:Q1:presented:2', 'docs:Q1:presented:2'}
    taskasks.withdraw('docs:Q1', 'moot')
    assert {a.about for a in taskasks.alarms(ledger, now=_NOW + timedelta(hours=49), table={})} == {
        'toolchain:Q1:presented:2'
    }


def test_the_tick_sounds_each_due_question(ledger: Path) -> None:
    _ask(at=_NOW - timedelta(hours=3))
    heard: list[forgealarm.Alarm] = []
    taskasks.tick(heard.append, now=_NOW, table={})
    assert [a.about for a in heard] == ['toolchain:Q1:asked']
    assert ledger.is_dir()


def test_the_frozen_wall_names_the_ask_door() -> None:
    assert 'task ask' in frozen.REMEDY
    assert '--frozen <path>' in frozen.REMEDY
    assert '--blocks <pr>' in frozen.REMEDY


class _Board:
    """A forge holding the board issue #7; *fail* makes every call a dropped connection."""

    def __init__(self, *, fail: bool = False, boards: tuple[int, ...] = (7,)) -> None:
        self.fail, self.boards, self.posted = fail, boards, list[tuple[int, str]]()

    def labeled(self, label: str) -> tuple[int, ...]:
        if self.fail:
            msg = 'connection reset'
            raise OSError(msg)
        return self.boards if label == taskasks.BOARD else ()

    def comment(self, number: int, body: str) -> None:
        self.posted.append((number, body))


@pytest.mark.usefixtures('ledger')
def test_ask_comments_the_question_onto_the_board() -> None:
    _ask(why='a caller still passes it')
    board = _Board()
    said = taskasks.comment_on_board('toolchain', 1, Path(), board)
    ((number, body),) = board.posted
    assert number == 7
    assert 'toolchain:Q1' in body
    assert 'Keep the old flag?' in body
    assert '(a) keep it  <- recommended' in body
    assert '#7' in said


@pytest.mark.parametrize(('board', 'cause'), [(_Board(fail=True), 'connection reset'), (_Board(boards=()), 'board')])
def test_a_board_comment_that_fails_is_reported_never_fatal(ledger: Path, board: _Board, cause: str) -> None:
    _ask()
    said = taskasks.comment_on_board('toolchain', 1, Path(), board)
    assert 'not posted' in said
    assert cause in said
    assert _asks(ledger, 'toolchain')[0].state == 'asked', 'the question stays filed'


def test_the_cli_ask_comments_onto_the_board_and_survives_a_failure(
    ledger: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cwd = on_branch(ledger.parent / 'checkout', 'pr/toolchain/flag')
    boards = iter((_Board(), _Board(fail=True)))
    monkeypatch.setattr(taskasks, 'board_for', lambda _cwd: next(boards))
    argv = ['ask', 'Keep the old flag?', '--option', 'keep it', '--recommend', 'a']
    assert task.main(argv, cwd=cwd) == 0
    assert 'board #7' in capsys.readouterr().out
    assert task.main(argv, cwd=cwd) == 0
    out = capsys.readouterr().out
    assert 'Q2 asked' in out
    assert 'not posted' in out
