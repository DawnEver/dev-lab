"""THE RULING-REQUESTS REGISTER (PROPOSED, #1521 phase 1): a question awaiting a ruling is ONE ledger record Q<n>.

Its kind routes it (integrator D105/D106): each kind is planted once and its route asserted, beside the burst batch.

conftest gives each test its own machine home, so the ledger planted here is never the machine's.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from _task_ledger import on_branch, open_task, plant_ledger, typed

from dev_lab.dev import forgealarm, frozen, task, taskasks, taskjournal, taskroute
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
    kind: str = 'capability-drop',
) -> str:  # fmt: skip
    return taskasks.ask(slug, 'Keep the old flag?', kind=kind, options=options, recommend=recommend, blocks=blocks,
                        frozen=frozen, why=why, now=at)  # fmt: skip


def _asks(root: Path, slug: str) -> tuple[taskjournal.Ask, ...]:
    found = taskjournal.record(root / slug)
    assert found is not None
    return found.journal.asks


def test_ask_files_one_numbered_record_that_reads_back(ledger: Path) -> None:
    line = _ask(blocks=('#12', 'row-7'), frozen=('freeze.toml',), why='a caller still passes it')
    assert line.startswith(
        '- 2026-12-04 Q1 asked [at 2026-12-04T12:00:00Z; session s; kind capability-drop; recommend a; '
    )
    assert _ask(at=_NOW + timedelta(minutes=1)).startswith('- 2026-12-04 Q2 asked')
    first, second = _asks(ledger, 'toolchain')
    assert (first.n, first.state, first.recommend, first.session, first.kind) == (
        1,
        'asked',
        'a',
        's',
        'capability-drop',
    )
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
        ({'kind': ''}, 'no --kind: a question names its kind'),
        (
            {'kind': 'opinion'},
            r'--kind opinion: .*proposed-row, method-option -> forum; .*-> user\)\. Door: .*--kind <kind>',
        ),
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
    assert 'route user (capability-drop)' in said[1]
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
    assert 'no asked user-route question' in taskasks.present(ledger, now=_NOW), 'presented once only'
    assert 'presented' in taskasks.listed(ledger, now=_NOW)


@pytest.mark.parametrize(
    ('here', 'text'),
    [
        ('toolchain', 'Q1: the flag goes'),
        ('docs', 'toolchain Q1 (1): the flag goes'),
        ('docs', 'the flag goes, toolchain:Q1'),
    ],
)
def test_a_question_a_later_decision_names_shows_no_recommendation(ledger: Path, here: str, text: str) -> None:
    """2026-12-23: 22 answered questions stood open beside the recommendation their answer had overturned."""
    _ask('toolchain')
    _ask('docs')
    said: list[str] = []
    task.decide(here, text, say=said.append)
    assert 'toolchain:Q1 and does not close it' in ''.join(said)
    named, other = sorted(taskasks.listed(ledger, now=_NOW).splitlines(), key=lambda line: 'docs:Q1  ' in line)
    assert f'recommend (none: {here}:D1 names it' in named
    assert 'recommend (a) keep it' in other
    batch = taskasks.present(ledger, now=_NOW)
    assert batch.count('<- recommended') == 1
    assert f'recommended: (none: {here}:D1 names it' in batch
    taskasks.withdraw('toolchain:Q1', f'answered by {here}:D1')
    assert 'toolchain:Q1' not in taskasks.listed(ledger, now=_NOW)


def test_a_decision_before_the_question_or_of_another_tasks_own_question_names_nothing(ledger: Path) -> None:
    task.decide('toolchain', 'Q1: an older question of that number', date='2026-12-01')
    _ask('toolchain')
    task.decide('docs', 'Q1: our own question')
    assert 'recommend (a) keep it' in taskasks.listed(ledger, now=_NOW)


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
    argv = ['ask', 'Keep the old flag?', '--kind', 'frozen-receipt', '--option', 'keep it', '--option', 'drop it',
            '--recommend', 'b',
            '--blocks', '#12', '--frozen', 'freeze.toml', '--why', 'a caller passes it']  # fmt: skip
    assert task.main(argv, cwd=cwd) == 0
    said = capsys.readouterr().out
    assert 'Q1 asked' in said
    assert 'kind frozen-receipt routes to the USER' in said, 'the asker is told the route'
    assert task.main(['asks'], cwd=cwd) == 0
    assert 'toolchain:Q1' in capsys.readouterr().out
    assert task.main(['withdraw', 'toolchain:Q1', 'moot'], cwd=cwd) == 0
    assert _asks(ledger, 'toolchain')[0].state == 'withdrawn'
    helped = task._help()
    for verb in ('ask', 'asks', 'present', 'escalate', 'withdraw'):
        row = next(line for line in helped.splitlines() if line.strip().startswith(f'{verb} '))
        assert '(PROPOSED)' in row


def test_a_burst_of_user_questions_alarms_as_one_batch_and_re_alarms_per_stale_period(ledger: Path) -> None:
    _ask('toolchain', at=_NOW - timedelta(hours=3))
    _ask('docs', at=_NOW - timedelta(minutes=30))
    _ask('docs', at=_NOW - timedelta(minutes=5))
    _ask('docs', at=_NOW - timedelta(hours=4), kind='method-option')
    raised = taskasks.alarms(ledger, now=_NOW, table={})
    assert [(a.kind, a.about) for a in raised] == [(forgealarm.ASKS, 'asked:toolchain:Q1')], 'ONE alarm per burst'
    assert '3 question(s) await the user' in raised[0].subject
    assert all(ref in raised[0].body for ref in ('toolchain:Q1', 'docs:Q1', 'docs:Q2'))
    assert 'docs:Q3' not in raised[0].body, 'a forum-first question never alarms the user'
    assert forgealarm.ASKS in forgealarm.PROMPTS, 'a waiting question is a prompt, never a host failure'
    assert not taskasks.alarms(ledger, now=_NOW, table={'alarm': '4 h'}), 'the threshold is declared'
    taskasks.present(ledger, now=_NOW)
    assert not taskasks.alarms(ledger, now=_NOW + timedelta(hours=23), table={})
    late = taskasks.alarms(ledger, now=_NOW + timedelta(hours=25), table={})
    assert [a.about for a in late] == ['presented:toolchain:Q1:1']
    assert '3 presented question(s)' in late[0].subject
    later = taskasks.alarms(ledger, now=_NOW + timedelta(hours=49), table={'forum': '100 h'})
    assert [a.about for a in later] == ['presented:toolchain:Q1:2']
    taskasks.withdraw('toolchain:Q1', 'moot')
    assert '2 presented' in taskasks.alarms(ledger, now=_NOW + timedelta(hours=49), table={'forum': '100 h'})[0].subject


def test_the_tick_sounds_the_due_batch(ledger: Path) -> None:
    _ask(at=_NOW - timedelta(hours=3))
    heard: list[forgealarm.Alarm] = []
    taskasks.tick(heard.append, now=_NOW, table={})
    assert [a.about for a in heard] == ['asked:toolchain:Q1']
    assert ledger.is_dir()


def test_the_frozen_wall_names_the_ask_door() -> None:
    """The live wall's second door line names the ask; the deny row's one-line REMEDY cannot hold it."""
    assert 'task ask' in frozen.LIVE_DOORS
    assert '--frozen <path>' in frozen.LIVE_DOORS
    assert '--blocks <pr>' in frozen.LIVE_DOORS


@pytest.mark.parametrize(('kind', 'route'), sorted(taskroute.KINDS.items()))
def test_each_kind_takes_its_route(ledger: Path, kind: str, route: str) -> None:
    """The routing table as built (integrator D105 (1)): a planted control per kind."""
    _ask(kind=kind)
    (one,) = _asks(ledger, 'toolchain')
    assert taskroute.route_of(one, _NOW)[0] == route
    assert bool(taskroute.forum_rows(ledger, now=_NOW, table={})) is (route == taskroute.FORUM)
    batch = taskasks.present(ledger, now=_NOW, dry_run=True)
    assert ('1. toolchain:Q1' in batch) is (route == taskroute.USER)


def test_the_routing_table_is_the_ruling() -> None:
    assert {k for k, r in taskroute.KINDS.items() if r == taskroute.FORUM} == {'proposed-row', 'method-option'}
    assert {k for k, r in taskroute.KINDS.items() if r == taskroute.USER} == {
        'capability-drop',
        'frozen-receipt',
        'account',
        'budget',
    }


def test_a_technical_question_never_ages_into_the_users_hands(ledger: Path) -> None:
    _ask(kind='proposed-row')
    said = taskasks.present(ledger, now=_NOW)
    assert 'no asked user-route question' in said
    assert '1 forum-first question(s) stay with the seats' in said, 'the wall names where it went'
    assert 'task escalate' in said
    (row,) = taskroute.forum_rows(ledger, now=_NOW, table={})
    assert row.startswith('toolchain:Q1 (proposed-row, asked 0 min ago) Keep the old flag?')
    late = _NOW + taskroute.FORUM_DEFAULT
    assert len(taskroute.forum_rows(ledger, now=late, table={})) == 1, 'the seats still see it'
    assert 'no asked user-route question' in taskasks.present(ledger, now=late)
    (one,) = _asks(ledger, 'toolchain')
    assert 'the session answering for its task' in taskroute.route_of(one, late)[1], 'user ruling 2026-12-31'
    assert taskasks.forum_refusal(['toolchain:Q1'], now=late, table={}) == '', 'and it may close it'


def test_a_seat_escalates_a_forum_question_with_its_reason(ledger: Path) -> None:
    _ask(kind='method-option')
    line = taskasks.escalate('toolchain:Q1', 'the seats split two to two', now=_NOW)
    assert ' Q1 escalated [at 2026-12-04T12:00:00Z]: the seats split two to two' in line
    (one,) = _asks(ledger, 'toolchain')
    assert (one.state, one.escalated) == ('asked', 'the seats split two to two')
    assert taskroute.route_of(one, _NOW) == (
        taskroute.USER,
        'kind method-option, escalated: the seats split two to two',
    )
    assert 'escalated: the seats split' in taskasks.present(ledger, now=_NOW)
    with pytest.raises(TaskRefused, match=r'already routes to the user .*Door: .*task present'):
        taskasks.escalate('toolchain:Q1', 'again', now=_NOW)


@pytest.mark.usefixtures('ledger')
def test_a_user_question_cannot_be_escalated() -> None:
    _ask(kind='budget')
    with pytest.raises(TaskRefused, match=r'toolchain:Q1 already routes to the user \(kind budget\)'):
        taskasks.escalate('toolchain:Q1', 'why not', now=_NOW)


def test_a_forum_decision_settles_a_forum_question_and_never_a_user_one(ledger: Path) -> None:
    now = datetime.now(UTC)  # decide judges the route at the wall clock
    _ask(kind='proposed-row', at=now)
    _ask(kind='account', at=now)
    journal = (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8')
    with pytest.raises(TaskRefused, match=r'toolchain:Q2 routes to the user \(kind account\): only a user ruling'):
        task.decide('toolchain', '(forum) pass: keep it', answers=('toolchain:Q1', 'toolchain:Q2'))
    assert (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8') == journal, 'nothing written'
    task.decide('toolchain', '(forum) pass: keep it', answers=('toolchain:Q1',))
    first, second = _asks(ledger, 'toolchain')
    assert (first.state, first.closed_by) == ('ruled', 'toolchain:D1')
    assert second.open


@pytest.mark.parametrize(
    ('bracket', 'text', 'kind', 'route'),
    [
        ('recommend a', 'BDF2 or backward Euler? -- (a) BDF2 -- (b) backward Euler', 'method-option', 'forum'),
        ('recommend a', 'PROPOSED B7: admit the velocity term? -- (a) yes', 'proposed-row', 'forum'),
        ('recommend a; frozen layout.toml', 'PROPOSED row? -- (a) yes -- (b) no', 'frozen-receipt', 'user'),
        ('recommend a', 'Authorize a push to the shared branch? -- (a) yes -- (b) no', 'unclassified', 'user'),
        ('recommend a', 'Which host runs it? -- (a) WS5', 'unclassified', 'user'),
    ],
    ids=['options-forum', 'proposed-forum', 'frozen-user', 'account-like-user', 'unclassifiable-user'],
)
def test_a_question_filed_before_kinds_reaches_the_forum_only_when_its_record_proves_a_forum_kind(
    ledger: Path, bracket: str, text: str, kind: str, route: str
) -> None:
    """The migration (integrator D106 (2)), conservative: nothing that should reach the user is held back."""
    with (ledger / 'toolchain' / 'JOURNAL.md').open('a', encoding='utf-8') as journal:
        journal.write(f'- 2026-12-01 Q1 asked [at 2026-12-01T00:00:00Z; {bracket}]: {text}\n')
    (one,) = _asks(ledger, 'toolchain')
    assert taskroute.kind_of(one) == kind
    assert taskroute.route_of(one, taskroute.COLLECTED + timedelta(hours=1))[0] == route


def test_a_forum_question_filed_before_kinds_counts_its_bound_from_the_collection(ledger: Path) -> None:
    with (ledger / 'toolchain' / 'JOURNAL.md').open('a', encoding='utf-8') as journal:
        journal.write('- 2026-12-01 Q1 asked [at 2026-12-01T00:00:00Z; recommend a]: PROPOSED row? -- (a) yes\n')
    (old,) = _asks(ledger, 'toolchain')
    assert taskroute.route_of(old, taskroute.COLLECTED + timedelta(hours=1))[0] == taskroute.FORUM
    assert 'alone' in taskroute.route_of(old, taskroute.COLLECTED + taskroute.FORUM_DEFAULT)[1]
    assert 'alone' not in taskroute.route_of(old, taskroute.COLLECTED + timedelta(hours=1))[1]
