"""THE TASK DOOR (user rulings 2026-11-23): the one writer of the machine's task ledger, its grammar and authority.

conftest gives each test its own machine home (``LAB_COMMONS_HOME``), so the ledger planted here is
``<tmp>/repos/tasks`` -- never the machine's. The forge is a fake: no test reaches the network.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from _task_ledger import on_branch, plant_ledger, typed, typed_payload
from lab_commons.home import part

from dev_lab.dev import ledgerguard, task, taskauthority, taskgrantstore, taskjournal, taskledger
from dev_lab.dev._deny_ledger_row import LEDGER_WRITES_THROUGH_ITS_DOOR as ROW
from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev._task_record import current, read
from dev_lab.dev.taskmigrate import RETIRED_AUTHORITY, migrate

_DAY = '2026-11-23'


class _Forge:
    def __init__(self) -> None:
        self.opened: list[str] = []
        self.closed: list[str] = []

    def open(self, slug: str, goal: str) -> str:
        del goal
        self.opened.append(slug)
        return f'https://forge.example/t/tasks/issues/{len(self.opened)}'

    def close(self, url: str) -> None:
        self.closed.append(url)


class _NoBranches:
    """No pr/<slug>/* head: the branch half of close is tests/test_dev_task_close_prunes.py."""

    def unmerged(self, slug: str) -> list[str]:
        del slug
        return []

    def prune(self, slug: str) -> list[str]:
        del slug
        return []


@pytest.fixture
def ledger(monkeypatch: pytest.MonkeyPatch) -> Path:
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x', 'CLAUDE_CODE_SESSION_ID': 's'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    root = plant_ledger()
    assert str(root).startswith(str(part('repos'))), 'the ledger is the isolated machine home'
    return root


def _grant(root: Path, verb: str, slug: str) -> None:
    payload = typed_payload(f'/task {verb} {slug}')
    assert taskauthority.main(['hook'], stdin=io.StringIO(payload)) == 0
    assert any(e['event'] == 'granted' and e['slug'] == slug for e in taskgrantstore.events(root))


def _open(root: Path, slug: str = 'toolchain') -> _Forge:
    forge = _Forge()
    _grant(root, 'open', slug)
    task.open_task(slug, 'build the door', forge=forge, date=_DAY)
    return forge


def _log(root: Path) -> list[str]:
    done = subprocess.run(
        [shutil.which('git') or 'git', '-C', str(root), 'log', '--format=%s'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=True,
    )
    return done.stdout.splitlines()


def test_open_needs_the_users_grant_and_spends_it_once(ledger: Path) -> None:
    """PLANTED CONTROL: no grant, no task; the grant opens exactly one, then is spent."""
    with pytest.raises(taskauthority.AuthorityRefused, match='Door: the user types `/task open toolchain`'):
        task.open_task('toolchain', 'build the door', forge=_Forge())
    assert not (ledger / 'toolchain').exists()
    forge = _open(ledger)
    head = (ledger / 'toolchain' / 'TASK.md').read_text(encoding='utf-8')
    found = read('toolchain')
    assert found is not None
    assert found.authority in head
    assert forge.opened == ['toolchain']
    assert f'opened: build the door (authority {found.authority})' in (ledger / 'toolchain' / 'JOURNAL.md').read_text()
    shared = [f'chore(tasks): authority {found.authority} {event}' for event in ('consumed', 'granted')]
    assert _log(ledger) == ['chore(tasks): open toolchain', *shared], 'the grant and its spend reach the shared ledger'
    assert taskauthority.problem(ledger, 'toolchain', found.authority) is None
    assert taskauthority.problem(ledger, 'toolchain', 'forged')[0] == 'error'
    with pytest.raises(TaskRefused, match='exists'):
        task.open_task('toolchain', 'again', forge=_Forge())


def test_a_prompt_that_merely_mentions_the_command_grants_nothing(ledger: Path) -> None:
    for prompt in ('please /task open x', 'task open x', '/task opened x'):
        assert taskauthority.grant_from_prompt(ledger, prompt) is None
    code = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'x', 'goal': 'goal'}])
    unknown = taskauthority.grant_from_prompt(ledger, 'approve 000000', **typed('approve 000000'))
    assert unknown is None, 'planted: an unknown code'
    grants = taskauthority.grant_from_prompt(ledger, f'approve {code}', **typed(f'approve {code}'))
    assert grants is not None
    grant = grants[0]
    assert grant is not None
    assert (grant['verb'], grant['slug']) == ('open', 'x')
    with pytest.raises(taskauthority.AuthorityRefused):
        taskauthority.consume(ledger, 'close', 'x')  # exactly one verb
    assert taskauthority.consume(ledger, 'open', 'x') == grant['id']
    with pytest.raises(taskauthority.AuthorityRefused):
        taskauthority.consume(ledger, 'open', 'x')
    assert taskauthority.grant_from_prompt(ledger, f'approve {code}', **typed(f'approve {code}')) is None, (
        'a spent code is dead'
    )


def test_a_grant_expires(ledger: Path) -> None:
    taskauthority.grant_from_prompt(ledger, '/task open x', now=0.0, **typed('/task open x', at=0.0))
    with pytest.raises(taskauthority.AuthorityRefused):
        taskauthority.consume(ledger, 'open', 'x', now=taskauthority.GRANT_S + 1.0)


def _hook(prompt: str) -> int:
    return taskauthority.main(['hook'], stdin=io.StringIO(typed_payload(prompt)))


def test_an_approve_that_grants_nothing_says_why(ledger: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Measured 2026-11-25: `approve 294277` came after its request had died and was dropped without a word."""
    old = time.time() - taskauthority.REQUEST_S - 360
    code = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'x', 'goal': 'goal'}], now=old)
    assert _hook(f'approve {code}') == 0
    said = capsys.readouterr().out
    assert f'approve {code} granted nothing' in said
    assert 'past its 24-hour life' in said
    assert 'Door: python -m dev_lab.dev.task request open x' in said
    assert not any(e['event'] == 'granted' for e in taskgrantstore.events(ledger))
    assert _hook('approve abcdef') == 0
    assert 'no request holds the code abcdef' in capsys.readouterr().out
    fresh = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'y', 'goal': 'goal'}])
    assert _hook(f'approve {fresh}') == 0
    assert 'granted nothing' not in capsys.readouterr().out, 'planted control: a live request is granted'
    taskauthority.consume(ledger, 'open', 'y')
    assert _hook(f'approve {fresh}') == 0
    assert f'the code {fresh} already granted open y' in capsys.readouterr().out


def test_a_request_waits_a_day_and_the_grant_it_becomes_lives_half_an_hour(ledger: Path) -> None:
    """User ruling, toolchain D278: only the wait for the user is longer, never what an approval allows."""
    asked = time.time() - taskauthority.REQUEST_S + 600
    code = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'x', 'goal': 'goal'}], now=asked)
    assert _hook(f'approve {code}') == 0
    with pytest.raises(taskauthority.AuthorityRefused):
        taskauthority.consume(ledger, 'open', 'x', now=time.time() + taskauthority.GRANT_S + 60)
    assert taskauthority.consume(ledger, 'open', 'x')


def test_a_refusal_names_why_no_grant_is_recorded(ledger: Path) -> None:
    with pytest.raises(taskauthority.AuthorityRefused) as none:
        taskauthority.consume(ledger, 'open', 'x')
    assert 'no request and no grant is recorded' in str(none.value)
    assert 'python -m dev_lab.dev.taskauthority hook' in str(none.value), 'it names the row that writes grants'
    code = taskauthority.request(ledger, [{'verb': 'open', 'slug': 'x', 'goal': 'goal'}])
    with pytest.raises(taskauthority.AuthorityRefused) as pending:
        taskauthority.consume(ledger, 'open', 'x')
    assert f'request {code}' in str(pending.value)
    assert 'not live in that session' in str(pending.value)
    assert 'dev_lab.dev.dep --lock-upgrade' in str(pending.value), 'the door: relock the session repo onto the row'
    with pytest.raises(taskauthority.AuthorityRefused) as stale:
        taskauthority.consume(ledger, 'open', 'x', now=time.time() + taskauthority.REQUEST_S + 60)
    assert 'past its 24-hour life' in str(stale.value)


def test_a_grant_dated_in_the_future_is_not_live(ledger: Path) -> None:
    """Measured 2026-11-25: rem's history dates events in ms, so a folded unspent grant read as live forever."""
    now = time.time()
    rem_ms = {'event': 'granted', 'id': 'g1', 'verb': 'close', 'slug': 'a', 'at': int((now - 3600) * 1000)}
    assert taskgrantstore.fold(ledger, [json.dumps(rem_ms)]) == 1
    assert taskgrantstore.events(ledger)[0]['at'] == pytest.approx(now - 3600, abs=1.0), 'the fold migrates ms to s'
    with pytest.raises(taskauthority.AuthorityRefused):
        taskauthority.consume(ledger, 'close', 'a', now=now)
    ahead = {'event': 'granted', 'id': 'g2', 'verb': 'close', 'slug': 'b', 'at': (now + 3600) * 1000}
    with taskgrantstore.store(ledger).open('a', encoding='utf-8') as out:  # a record an older fold left as it was
        out.write(json.dumps(ahead) + '\n')
    with pytest.raises(taskauthority.AuthorityRefused):
        taskauthority.consume(ledger, 'close', 'b', now=now)
    taskauthority.grant_from_prompt(ledger, '/task close c', now=now, **typed('/task close c', at=now))
    assert taskauthority.consume(ledger, 'close', 'c', now=now + 1.0), 'planted control: a fresh grant is live'


def test_appends_mint_the_next_id_and_commit(ledger: Path, tmp_path: Path) -> None:
    _open(ledger)
    assert task.append('toolchain', 'decide', 'use A', date=_DAY) == f'- {_DAY} D1: use A'
    assert task.append('toolchain', 'decide', 'use B', date=_DAY) == f'- {_DAY} D2: use B'
    assert task.append('toolchain', 'open-item', 'port', date=_DAY) == f'- {_DAY} O1 open: port'
    assert task.append('toolchain', 'close-item', 'done', item=1, date=_DAY) == f'- {_DAY} O1 closed: done'
    with pytest.raises(TaskRefused, match='not an open item'):
        task.append('toolchain', 'close-item', 'again', item=1)
    for bad in ('two\nlines', '\u4e2d\u6587'):
        with pytest.raises(TaskRefused):
            task.append('toolchain', 'log', bad)
    assert len(_log(ledger)) == 7  # the open, its grant and its spend (D163), four appends
    work = on_branch(tmp_path / 'work', 'pr/toolchain/door')
    assert current(work) == 'toolchain'
    assert task.main(['log', 'from the branch'], cwd=work) == 0
    assert current(on_branch(tmp_path / 'off', 'main')) is None


_UNION = (
    f'- {_DAY} opened: g (authority a)\n- {_DAY} D1: mine\n- {_DAY} O1 open: mine\n'
    f'- {_DAY} D1: theirs\n- {_DAY} O1 open: theirs\n'
)


def _union(ledger: Path) -> None:
    (ledger / 'toolchain' / 'JOURNAL.md').write_text(_UNION, encoding='utf-8')


def test_a_union_merged_journal_is_refused_naming_the_renumbering_amend(ledger: Path, tmp_path: Path) -> None:
    _open(ledger)
    _union(ledger)
    journal = taskjournal.scan(_UNION)
    assert journal.repeats == (('D1', 4), ('O1', 5))
    assert journal.items[0].text == 'mine'
    with pytest.raises(taskjournal.RepeatedId) as refused:
        read('toolchain')
    assert 'D1 again at line 4' in str(refused.value)
    assert 'Door: python -m dev_lab.dev.task amend --line 4' in str(refused.value)
    assert 'D2' in str(refused.value)
    work = on_branch(tmp_path / 'work', 'pr/toolchain/x')
    assert current(work) == 'toolchain', 'the tolerant read resolves, so the remedy can run'
    with pytest.raises(TaskRefused, match='next free id'):
        task.amend('toolchain', 4, f'- {_DAY} D7: theirs', reason='dup')  # planted: not the next free id
    with pytest.raises(TaskRefused):
        task.amend('toolchain', 2, f'- {_DAY} D2: mine', reason='dup')  # planted: line 2 is no repeat
    task.amend('toolchain', 4, f'- {_DAY} D2: theirs', reason='duplicate D1 after a union merge')
    task.amend('toolchain', 5, f'- {_DAY} O2 open: theirs', reason='duplicate O1 after a union merge')
    found = read('toolchain')
    assert found is not None
    assert [d[0] for d in found.journal.decisions] == [1, 2]


def test_close_validates_everything_before_the_first_write(ledger: Path, tmp_path: Path) -> None:
    forge = _open(ledger)
    task.append('toolchain', 'decide', 'use A')
    task.append('toolchain', 'open-item', 'port')
    checkout = on_branch(tmp_path / 'repo', 'main')
    before = (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8')
    with pytest.raises(TaskRefused, match='O1 still open'):
        task.close('toolchain', cwd=checkout, forge=forge, branches=_NoBranches())
    task.append('toolchain', 'close-item', 'done', item=1)
    with pytest.raises(TaskRefused, match='D1 not distilled'):
        task.close('toolchain', cwd=checkout, forge=forge, branches=_NoBranches())
    with pytest.raises(taskauthority.AuthorityRefused):
        task.close('toolchain', cwd=checkout, journal_only=[1], forge=forge, branches=_NoBranches())
    assert forge.closed == []
    assert before in (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8')
    (checkout / '.claude' / 'memory').mkdir(parents=True)
    (checkout / '.claude' / 'memory' / 'm.md').write_text('from tasks/toolchain/JOURNAL.md#D1\n', encoding='utf-8')
    _grant(ledger, 'close', 'toolchain')
    dest = task.close('toolchain', 'done', cwd=checkout, forge=forge, date=_DAY, branches=_NoBranches())
    assert dest == ledger / 'archive' / _DAY / 'toolchain'
    assert not (ledger / 'toolchain').exists()
    assert 'status: closed' in (dest / 'TASK.md').read_text(encoding='utf-8')
    assert forge.closed
    assert _log(ledger)[0] == 'chore(tasks): close toolchain'
    assert read('toolchain') is None
    assert task.main(['list'], cwd=checkout) == 0
    assert task.main(['show', 'toolchain'], cwd=checkout) == 0


def test_archive_is_a_reserved_slug(ledger: Path) -> None:
    del ledger
    with pytest.raises(TaskRefused, match='never "archive"'):
        task.open_task('archive', 'x', forge=_Forge())


def _store(checkout: Path) -> Path:
    return checkout.joinpath(*taskledger.RETIRED_STORE)


def test_migrate_moves_a_retired_store_once(ledger: Path, tmp_path: Path) -> None:
    checkout = on_branch(tmp_path / 'repo', 'pr/a/x')
    old = _store(checkout)
    (old / 'a').mkdir(parents=True)
    (old / 'a' / 'TASK.md').write_text('---\nauthority: z\nstatus: open\n---\n', encoding='utf-8')
    (old / 'archive' / _DAY / 'b').mkdir(parents=True)
    (old / 'archive' / _DAY / 'b' / 'TASK.md').write_text('---\nstatus: closed\n---\n', encoding='utf-8')
    (old / '.bindings').mkdir()
    (old / '.bindings' / 's.json').write_text('{}', encoding='utf-8')
    home = tmp_path / 'user'
    rem = home.joinpath(*RETIRED_AUTHORITY)
    rem.mkdir(parents=True)
    key = hashlib.sha256(str(checkout.resolve()).encode()).hexdigest()[:16]
    (rem / f'{key}.jsonl').write_text('{"event":"granted","id":"g1","verb":"open","slug":"a","at":1}\n', 'utf-8')
    sessions = part('state') / 'sessions'
    sessions.mkdir(parents=True)
    (sessions / 'old.json').write_text('{}', encoding='utf-8')
    with pytest.raises(taskledger.LedgerUnresolvedError, match=r'Door: python -m dev_lab\.dev\.task migrate'):
        taskledger.task_of(checkout)
    plan = migrate(checkout, forge=_Forge(), dry_run=True, user_home=home)
    assert 'would copy a' in plan
    assert f'would copy archive/{_DAY}/b' in plan
    assert 'nothing was written' in plan
    assert not (ledger / 'a').exists()
    assert (sessions / 'old.json').exists()
    assert not taskgrantstore.events(ledger)
    said = migrate(checkout, forge=_Forge(), user_home=home)
    assert (ledger / 'a' / 'TASK.md').is_file()
    assert not (ledger / '.bindings').exists()
    assert not (sessions / 'old.json').exists()
    assert taskgrantstore.events(ledger)[0]['id'] == 'g1'
    assert 'rm -r .claude' in said
    assert old.exists(), 'the checkout tree is never deleted'
    assert 'skipped a' in migrate(checkout, forge=_Forge(), user_home=home), 'byte-identical: skipped'
    (old / 'a' / 'TASK.md').write_text('---\nstatus: closed\n---\n', encoding='utf-8')
    (old / 'c').mkdir()
    (old / 'c' / 'TASK.md').write_text('---\n---\n', encoding='utf-8')
    with pytest.raises(TaskRefused, match=r'a/TASK\.md \(from .*already in the ledger'):
        migrate(checkout, forge=_Forge(), user_home=home)
    assert not (ledger / 'c').exists(), 'a differing non-journal file refuses the WHOLE run before any write'


def test_migrate_union_merges_journals_across_checkouts(ledger: Path, tmp_path: Path) -> None:
    one, two = on_branch(tmp_path / 'one', 'pr/a/x'), on_branch(tmp_path / 'two', 'pr/a/y')
    for checkout, lines in ((one, '- D1 shared\n- O1 one\n'), (two, '- D1 shared\n- O2 two\n')):
        (_store(checkout) / 'a').mkdir(parents=True)
        (_store(checkout) / 'a' / 'TASK.md').write_text('---\nstatus: open\n---\n', encoding='utf-8')
        (_store(checkout) / 'a' / 'JOURNAL.md').write_text(lines, encoding='utf-8')
    home = tmp_path / 'user'
    plan = migrate(one, two, forge=_Forge(), dry_run=True, user_home=home)
    assert 'would copy a' in plan
    assert 'would merge a/JOURNAL.md (+1 line)' in plan, 'the second checkout is planned against the first'
    assert not (ledger / 'a').exists()
    migrate(one, two, forge=_Forge(), user_home=home)
    assert (ledger / 'a' / 'JOURNAL.md').read_text(encoding='utf-8') == '- D1 shared\n- O1 one\n- O2 two\n'
    assert 'skipped a' in migrate(one, two, forge=_Forge(), user_home=home), 'a merged journal is a fixed point'


def test_migrate_never_restores_a_line_the_ledger_amended(ledger: Path, tmp_path: Path) -> None:
    _open(ledger)
    task.append('toolchain', 'decide', 'the old wording', date=_DAY)
    checkout = on_branch(tmp_path / 'repo', 'pr/toolchain/x')
    store = _store(checkout) / 'toolchain'
    store.mkdir(parents=True)
    shutil.copy(ledger / 'toolchain' / 'TASK.md', store / 'TASK.md')
    journal = (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8')
    (store / 'JOURNAL.md').write_bytes(journal.replace('\n', '\r\n').encode('utf-8'))  # a CRLF checkout
    task.amend('toolchain', 2, f'- {_DAY} D1: the new wording', reason='typo', date=_DAY)
    held = (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8')
    home = tmp_path / 'user'
    assert 'skipped toolchain' in migrate(checkout, dry_run=True, user_home=home), 'the amended line counts as held'
    fresh = f'- {_DAY} O1 open: only in the checkout'
    (store / 'JOURNAL.md').write_text(f'{journal}{fresh}\n', encoding='utf-8')
    assert 'would merge toolchain/JOURNAL.md (+1 line)' in migrate(checkout, dry_run=True, user_home=home)
    migrate(checkout, user_home=home)
    assert (ledger / 'toolchain' / 'JOURNAL.md').read_text(encoding='utf-8') == f'{held}{fresh}\n', (
        'planted control: an unamended new line is still appended; the amended one is not restored'
    )


def test_the_ledger_is_written_only_through_its_door(ledger: Path, tmp_path: Path) -> None:
    refused = ledgerguard.refuse_write(ledger / 't' / 'JOURNAL.md')
    assert refused is not None
    assert refused.startswith(f'{ledgerguard.RULE_ID}:')
    assert 'dev_lab.dev.task' in refused
    assert ledgerguard.refuse_write(tmp_path / 'elsewhere.md') is None, 'planted control: outside the ledger'


def test_the_shell_row_refuses_writes_and_permits_reads() -> None:
    pattern = re.compile(str(ROW['pattern']))
    refuses, permits = ROW['refuses'], ROW['permits']
    assert isinstance(refuses, tuple | list)
    assert isinstance(permits, tuple | list)
    assert all(pattern.search(c) for c in refuses)
    assert not any(pattern.search(c) for c in permits)


def test_dry_run_writes_nothing_on_any_writing_verb(
    ledger: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """2026-11-26 (v1 #1): `--dry-run decide` WROTE a duplicate D119; every writing verb now honors it."""
    _open(ledger)
    task.append('toolchain', 'open-item', 'port', date=_DAY)
    journal = ledger / 'toolchain' / 'JOURNAL.md'
    before, commits, grants = journal.read_text(encoding='utf-8'), _log(ledger), taskgrantstore.events(ledger)
    work = on_branch(tmp_path / 'work', 'pr/toolchain/door')
    runs = (
        ['decide', 'use A'],
        ['log', 'progress'],
        ['open-item', 'more'],
        ['close-item', 'O1'],
        ['handoff', 'next'],
        ['amend', '--line', '2', f'- {_DAY} O1 open: ported', '--reason', 'typo'],
        ['request', 'open', 'other', 'a goal'],
    )
    for argv in runs:
        assert task.main([*argv, '--dry-run'], cwd=work) == 0, argv
        assert 'dry-run' in capsys.readouterr().out, argv
    assert journal.read_text(encoding='utf-8') == before
    assert _log(ledger) == commits
    assert taskgrantstore.events(ledger) == grants
    _grant(ledger, 'open', 'other')
    grants = taskgrantstore.events(ledger)
    assert task.main(['open', 'other', 'a goal', '--dry-run'], cwd=work) == 0
    assert not (ledger / 'other').exists()
    assert taskgrantstore.events(ledger) == grants, 'a dry-run spends no grant'
    # PLANTED CONTROL: the same verb without --dry-run writes.
    assert task.main(['decide', 'use A'], cwd=work) == 0
    assert journal.read_text(encoding='utf-8') != before


def test_an_unknown_verb_names_the_venvfollow_door(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A verb this install lacks (a venv behind its checkout) is refused naming the follow door, not bare argparse."""
    with pytest.raises(SystemExit):
        task.main(['no-such-verb'], cwd=tmp_path)
    said = capsys.readouterr().err
    assert 'invalid choice' in said
    assert 'dev_lab.dev.venvfollow --root' in said
    assert tmp_path.as_posix() in said
