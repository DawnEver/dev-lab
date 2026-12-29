"""``dev_lab.dev.scratch list|discard|claim|stop``: who made each scratch entry, the stop that names it, and the door.

Details: docs-src/dev/refusals.md#recursive-delete.
"""

from __future__ import annotations

import io
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest
from lab_commons import hostenv, launch

from dev_lab.dev import _scratch_clear, scratchorphans, walls
from dev_lab.dev._scratch_owners import (
    CLAIM_WINDOW_S,
    LIVE_S,
    RECENT_S,
    Owner,
    beat,
    claim,
    named,
    owners,
    record,
    unit,
)
from dev_lab.dev.hpcaccount.session import INTEGRATOR
from dev_lab.dev.scratch import SCRATCH_README, ScratchEscape, ScratchInUse, clear_scratch, main, untracked_scratch

SESSION_ENV = 'CLAUDE_CODE_SESSION_ID'


@pytest.fixture(autouse=True)
def machine_home(tmp_path, monkeypatch) -> None:
    """Owner records live under a planted machine home; only ``integrator-session`` holds the integrator role."""
    monkeypatch.setenv(hostenv.HOME_ENV, str(tmp_path / 'home'))
    monkeypatch.setenv(SESSION_ENV, 'this-session')
    monkeypatch.setattr(
        scratchorphans,
        'held',
        lambda session: frozenset({INTEGRATOR}) if session == 'integrator-session' else frozenset(),
    )


def _run(argv: list[str], payload: dict) -> int:
    return main(argv, stdin=io.StringIO(json.dumps(payload)))


def _stop(root, session: str = 'this-session') -> int:
    return _run(['stop'], {'session_id': session, 'cwd': str(root)})


def _report(root, session: str) -> int:
    """The detached ``Stop`` row reporting entries of no live session to the integrator."""
    return scratchorphans.main([], stdin=io.StringIO(json.dumps({'session_id': session, 'cwd': str(root)})))


def _shell(root, command: str, session: str = 'this-session') -> int:
    """The shell claim row after *session* ran *command* in *root*."""
    payload = {'session_id': session, 'cwd': str(root), 'tool_input': {'command': command}}
    return _run(['claim', 'shell'], payload)


def _write(root, rel: str, session: str = 'this-session') -> int:
    """The write claim row before *session* writes *rel*, then the write itself."""
    payload = {'session_id': session, 'cwd': str(root), 'tool_input': {'file_path': str(root / rel)}}
    code = _run(['claim', 'write'], payload)
    _plant(root, rel)
    return code


def _repo(root) -> None:
    """A MAIN checkout (a real ``.git`` directory) declaring the family scratch, its README tracked."""
    launch.run(['git', 'init', '-q', str(root)], check=True)
    (root / 'layout.toml').write_text('', encoding='utf-8')
    (root / 'scratch').mkdir()
    (root / 'scratch' / SCRATCH_README).write_text('anchor\n', encoding='utf-8')
    (root / 'scratch' / 'tracked.txt').write_text('kept\n', encoding='utf-8')
    launch.run(['git', '-C', str(root), 'add', 'layout.toml', 'scratch'], check=True)


def _plant(root, rel: str, text: str = 'x\n') -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _age(path, seconds: float) -> None:
    """Make every file and directory at or under *path* last touched *seconds* ago."""
    stamp = time.time() - seconds
    for each in [*path.rglob('*'), path] if path.is_dir() else [path]:
        os.utime(each, (stamp, stamp))


def _gone(session: str) -> None:
    """*session* was last heard past the live window."""
    beat(session, now=time.time() - 2 * LIVE_S)


def _nested_repo(root) -> None:
    """A one-off holding its own ``.git``, whose files are made read-only as git makes its objects."""
    nested = root / 'scratch' / 'clone'
    launch.run(['git', 'init', '-q', str(nested)], check=True)
    _plant(nested, 'f.txt')
    launch.run(['git', '-C', str(nested), 'add', 'f.txt'], check=True)
    for path in (nested / '.git').rglob('*'):
        if path.is_file():
            path.chmod(stat.S_IREAD)


def _reason(capsys) -> str:
    out = capsys.readouterr().out
    return json.loads(out)['reason'] if out else ''


def _message(capsys) -> str:
    out = capsys.readouterr().out
    return json.loads(out)['systemMessage'] if out else ''


def test_list_names_only_untracked_top_level_entries_with_sizes(tmp_path) -> None:
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/probe.py', 'abc')
    _plant(tmp_path, 'scratch/run/a.txt', 'abcd')
    _plant(tmp_path, 'scratch/run/b.txt', 'ef')
    entries = {rel: size for rel, size, _ in untracked_scratch(tmp_path)}
    assert entries == {'scratch/probe.py': 3, 'scratch/run': 6}


def test_an_entry_removed_mid_scan_is_skipped_not_a_crash(tmp_path, monkeypatch) -> None:
    """#1442: an entry vanishing between the listing and its lstat is already cleared, never a FileNotFoundError."""
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/gone.py', 'abc')
    _plant(tmp_path, 'scratch/kept.py', 'ab')
    real = _scratch_clear._size

    def vanishing(path: Path) -> int:
        if path.name == 'gone.py':
            path.unlink()
        return real(path)

    monkeypatch.setattr(_scratch_clear, '_size', vanishing)
    assert {rel for rel, _, _ in untracked_scratch(tmp_path)} == {'scratch/kept.py'}


def test_an_orphan_removed_before_its_quiet_check_is_not_reported(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(scratchorphans, 'by_owner', lambda *_a, **_k: ([], [('scratch/gone', None)]))
    assert scratchorphans.orphan_entries(tmp_path, 'sess') == []


def test_a_command_names_entries_by_either_slash_and_never_a_lookalike() -> None:
    command = (
        'git clone u D:\\w\\repo\\scratch\\salvage1125 && mkdir -p scratch/a/b; cat "scratch/q.txt" myscratch/no '
        'ls scratch/ scratch/*.py'
    )
    assert named(command, 'scratch/') == {'salvage1125', 'a', 'q.txt'}
    assert named('touch tmp/one-offs/x.txt', 'tmp/one-offs/') == {'x.txt'}


def test_the_stop_names_only_what_this_session_made(tmp_path, capsys) -> None:
    """PLANTED CONTROL: another live session's entry and one nobody named never block this session; its own does.

    The 2026-11-25 wall: a stop named another agent's in-progress ``scratch/salvage1125`` as this session's.
    """
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/salvage1125/f.txt')
    assert _shell(tmp_path, 'git clone url scratch/salvage1125', session='other-session') == 0
    _plant(tmp_path, 'scratch/unnamed.json')
    assert _stop(tmp_path) == 0
    assert capsys.readouterr().out == ''
    assert _write(tmp_path, 'scratch/ours/x.txt') == 0
    assert _stop(tmp_path) == 0
    reason = _reason(capsys)
    assert 'scratch/ours' in reason
    assert 'salvage1125' not in reason
    assert 'unnamed' not in reason
    assert 'scratch/ours: promote-memory: move its content to .claude/memory/' in reason
    assert 'dev_lab.dev.scratch discard scratch/ours --as promoted' in reason
    assert _stop(tmp_path, session='other-session') == 0
    reason = _reason(capsys)
    assert 'scratch/salvage1125' in reason
    assert 'ours' not in reason


def test_the_first_claim_wins_and_a_named_old_entry_is_never_adopted(tmp_path, monkeypatch) -> None:
    _repo(tmp_path)
    _write(tmp_path, 'scratch/mine.txt', session='other-session')
    _write(tmp_path, 'scratch/mine.txt')  # a later write into it never steals it
    _shell(tmp_path, 'cat scratch/mine.txt')
    assert owners(tmp_path)['mine.txt'].session == 'other-session'
    _plant(tmp_path, 'scratch/old.txt')
    fresh = _scratch_clear.born
    monkeypatch.setattr(_scratch_clear, 'born', lambda _path: time.time() - 2 * CLAIM_WINDOW_S)
    _shell(tmp_path, 'cat scratch/old.txt')  # PLANTED CONTROL: reading an old ownerless entry adopts nothing
    assert 'old.txt' not in owners(tmp_path)
    monkeypatch.setattr(_scratch_clear, 'born', fresh)
    _plant(tmp_path, 'scratch/new.txt')
    _shell(tmp_path, 'python probe.py > scratch/new.txt')
    assert owners(tmp_path)['new.txt'].session == 'this-session'


def test_the_record_of_a_former_entry_never_captures_a_new_one_of_the_same_name(tmp_path) -> None:
    """A deleted entry's record (or a write that never landed) is replaced; a fresh one is never stolen."""
    _repo(tmp_path)
    long_ago = time.time() - 2 * CLAIM_WINDOW_S
    assert claim(tmp_path, 'probe.py', 'gone-session', now=long_ago)
    _plant(tmp_path, 'scratch/probe.py')
    _shell(tmp_path, 'python scratch/probe.py')
    assert owners(tmp_path)['probe.py'].session == 'this-session'
    _write(tmp_path, 'scratch/probe.py', session='other-session')  # PLANTED CONTROL: a live claim is never replaced
    assert owners(tmp_path)['probe.py'].session == 'this-session'
    assert claim(tmp_path, 'never.txt', 'gone-session', now=long_ago)
    _write(tmp_path, 'scratch/never.txt')
    assert owners(tmp_path)['never.txt'].session == 'this-session'


def test_discard_REFUSES_another_live_sessions_entry_naming_its_owner(tmp_path, monkeypatch, capsys) -> None:
    """PLANTED CONTROL: by name, another live session's entry is refused however quiet; no approval reaches past it."""
    _repo(tmp_path)
    _write(tmp_path, 'scratch/salvage1125/f.txt', session='other-session')
    _age(tmp_path / 'scratch/salvage1125', 2 * RECENT_S)
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/salvage1125', '--as', 'promoted']) == 2
    assert 'scratch/salvage1125 belongs to live session other-session' in capsys.readouterr().out
    assert (tmp_path / 'scratch/salvage1125/f.txt').exists()
    _gone('other-session')
    assert main(['discard', 'scratch/salvage1125', '--as', 'promoted']) == 0
    assert 'salvage1125' not in owners(tmp_path)


def test_clear_REFUSES_a_freshly_touched_entry_of_no_live_session_until_it_is_quiet(tmp_path) -> None:
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/unnamed/out.json')
    with pytest.raises(ScratchInUse, match=r'scratch/unnamed was touched 0 min ago'):
        clear_scratch(tmp_path, ['unnamed'], session='this-session')
    assert (tmp_path / 'scratch/unnamed/out.json').exists()
    _age(tmp_path / 'scratch/unnamed', 2 * RECENT_S)
    _write(tmp_path, 'scratch/gone.txt', session='gone-session')
    _age(tmp_path / 'scratch/gone.txt', 2 * RECENT_S)
    _gone('gone-session')
    assert clear_scratch(tmp_path, ['unnamed', 'gone.txt'], session='this-session') == [
        'scratch/unnamed',
        'scratch/gone.txt',
    ]


def test_a_gone_sessions_entry_is_reported_to_the_integrator_only(tmp_path, capsys) -> None:
    """PLANTED CONTROL: the same tree is reported to the integrator and no other session; a live owner's never is."""
    _repo(tmp_path)
    _write(tmp_path, 'scratch/left/x.txt', session='gone-session')
    _write(tmp_path, 'scratch/working.txt', session='other-session')
    _plant(tmp_path, 'scratch/unnamed.txt')
    _plant(tmp_path, 'scratch/fresh.txt')
    for rel in ('left', 'working.txt', 'unnamed.txt'):
        _age(tmp_path / 'scratch' / rel, 2 * RECENT_S)
    _gone('gone-session')
    assert _stop(tmp_path) == 0
    assert _report(tmp_path, 'this-session') == 0
    assert capsys.readouterr().out == ''
    assert _stop(tmp_path, session='integrator-session') == 0
    assert capsys.readouterr().out == ''  # never a block: the integrator's inline stop names only its own
    assert _report(tmp_path, 'integrator-session') == 0
    reason = _message(capsys)
    assert 'scratch/left (gone session gone-session)' in reason
    assert 'scratch/unnamed.txt (no recorded owner)' in reason
    assert 'working.txt' not in reason
    assert 'fresh.txt' not in reason
    assert 'integrator' in reason


def test_list_says_whose_each_entry_is(tmp_path, monkeypatch, capsys) -> None:
    _repo(tmp_path)
    _write(tmp_path, 'scratch/mine.txt')
    _write(tmp_path, 'scratch/theirs.txt', session='other-session')
    _plant(tmp_path, 'scratch/unnamed.txt')
    monkeypatch.chdir(tmp_path)
    assert main(['list']) == 0
    rows = {row.split()[-1]: row for row in capsys.readouterr().out.splitlines()}
    assert ' this ' in rows['scratch/mine.txt']
    assert 'live other-session' in rows['scratch/theirs.txt']
    assert ' - ' in rows['scratch/unnamed.txt']


def test_clear_deletes_a_nested_git_whose_files_are_read_only(tmp_path) -> None:
    """Git marks its object files read-only; on Windows that alone stops a tree delete until the hook clears it."""
    _repo(tmp_path)
    _nested_repo(tmp_path)
    claim(tmp_path, 'clone', 'this-session')
    git_dir = tmp_path / 'scratch' / 'clone' / '.git'
    locked = git_dir / 'locked-object'
    locked.write_text('x', encoding='utf-8')
    locked.chmod(stat.S_IREAD)
    assert clear_scratch(tmp_path, ['clone'], session='this-session') == ['scratch/clone']
    assert not (tmp_path / 'scratch' / 'clone').exists()


def test_a_link_escaping_scratch_refuses_the_whole_clear(tmp_path) -> None:
    _repo(tmp_path)
    outside = tmp_path / 'precious'
    _plant(outside, 'data.txt')
    _plant(tmp_path, 'scratch/probe.py')
    (tmp_path / 'scratch' / 'run').mkdir()
    for name in ('probe.py', 'run'):
        claim(tmp_path, name, 'this-session')
    link = tmp_path / 'scratch' / 'run' / 'link'
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        if sys.platform != 'win32':
            raise
        launch.run(['cmd', '/c', 'mklink', '/J', str(link), str(outside)], check=True, capture_output=True)
    with pytest.raises(ScratchEscape, match='scratch/run/link'):
        clear_scratch(tmp_path, ['probe.py', 'run'], session='this-session')
    assert (tmp_path / 'scratch/probe.py').exists()
    assert (outside / 'data.txt').exists()


def test_a_blocked_stop_is_this_sessions_wall_with_its_remedy(tmp_path, capsys) -> None:
    """WALLS-ARE-RECORDED: the scratch block reaches the ledger through the one choke point."""
    _repo(tmp_path)
    assert _stop(tmp_path) == 0
    assert not walls.ledger(tmp_path).exists()
    _write(tmp_path, 'scratch/ours.py')
    assert _stop(tmp_path) == 0
    capsys.readouterr()
    [line] = [json.loads(raw) for raw in walls.ledger(tmp_path).read_text(encoding='utf-8').splitlines()]
    assert (line['rule'], line['remedy_present'], line['session']) == (
        'SCRATCH-IS-NEVER-COMMITTED',
        True,
        'this-session',
    )


def test_discard_removes_a_directory_this_session_owns_and_refuses_one_it_does_not(tmp_path, monkeypatch) -> None:
    """#1034: ``discard`` deleted files only, so an experiment dir (a probe checkout) had no door out of scratch."""
    _repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    beat('other-session')
    _write(tmp_path, 'scratch/hbprobe1/.git/config')
    (tmp_path / 'scratch/hbprobe1/.git/config').chmod(stat.S_IREAD)
    _write(tmp_path, 'scratch/theirs/x.py', session='other-session')
    _plant(tmp_path, 'src/pkg/x.py')
    # PLANTED CONTROL: another live session's entry survives
    assert main(['discard', 'scratch/theirs', '--as', 'promoted']) == 2
    assert (tmp_path / 'scratch/theirs/x.py').exists()
    assert main(['discard', 'src/pkg', '--as', 'promoted']) == 2  # PLANTED CONTROL: never a directory outside scratch
    assert main(['discard', 'scratch/hbprobe1/.git', '--as', 'promoted']) == 2  # only an entry
    assert main(['discard', 'scratch', '--as', 'promoted']) == 2
    assert (tmp_path / 'src/pkg/x.py').exists()
    assert main(['discard', 'scratch/hbprobe1/', '--as', 'promoted']) == 0
    assert not (tmp_path / 'scratch/hbprobe1').exists()
    assert (tmp_path / 'scratch/tracked.txt').exists()


def test_an_entry_spelled_by_absolute_path_from_another_checkout_is_claimed_where_it_lives(
    tmp_path, monkeypatch, capsys
) -> None:
    """#2001: a lane's entry its own session made met the half-hour wall when spelled from another checkout.

    `git -C <lane> ...` from the main checkout's shell was claimed under the main checkout, never the lane.
    PLANTED CONTROL: another live session's equally fresh entry is still refused.
    """
    lane = tmp_path / 'lane'
    _repo(lane)
    elsewhere = tmp_path / 'main'
    _repo(elsewhere)
    _plant(lane, 'scratch/repro/f.txt')
    assert _shell(elsewhere, f'ls {lane.as_posix()}/scratch/repro') == 0
    assert owners(lane)['repro'].session == 'this-session'
    assert 'repro' not in owners(elsewhere)
    _plant(lane, 'scratch/theirs/f.txt')
    assert _shell(elsewhere, f'ls {lane.as_posix()}/scratch/theirs', session='other-session') == 0
    monkeypatch.chdir(lane)
    assert main(['discard', 'scratch/theirs', '--as', 'promoted']) == 2
    assert 'belongs to live session other-session' in capsys.readouterr().out
    assert main(['discard', 'scratch/repro', '--as', 'promoted']) == 0
    assert not (lane / 'scratch/repro').exists()
    assert (lane / 'scratch/theirs/f.txt').exists()


def test_a_fresh_unclaimed_entry_refusal_says_no_session_claimed_it(tmp_path, monkeypatch, capsys) -> None:
    """EVERY-WALL-TEACHES: the half-hour wall names that no claim records the entry, not only its age."""
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/unnamed/out.json')
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/unnamed', '--as', 'promoted']) == 2
    said = capsys.readouterr().out
    assert 'no session claimed it' in said, said
    assert 'its own session discards it at once' in said, said


def test_a_gone_sessions_entry_on_a_task_checkout_goes_to_the_task_seat(tmp_path, monkeypatch, capsys) -> None:
    """PLANTED CONTROL (D178 item 4): a task with a seat is told as that seat; no resolvable task, the integrator."""
    _repo(tmp_path)
    _write(tmp_path, 'scratch/left.txt', session='gone-session')
    _age(tmp_path / 'scratch' / 'left.txt', 2 * RECENT_S)
    _gone('gone-session')
    monkeypatch.setattr(scratchorphans, 'task_seat', lambda _root: ('toolchain', 'SEAT-A'))
    assert _report(tmp_path, 'this-session') == 0
    reason = _message(capsys)
    assert 'as the seat SEAT-A of task toolchain' in reason
    assert 'scratch/left.txt (gone session gone-session)' in reason
    assert 'integrator' not in reason
    monkeypatch.setattr(scratchorphans, 'task_seat', lambda _root: None)
    assert _report(tmp_path, 'this-session') == 0
    assert capsys.readouterr().out == ''  # no resolvable task: not this session's, the integrator's
    assert _report(tmp_path, 'integrator-session') == 0
    assert 'as the integrator' in _message(capsys)


def test_task_seat_reads_the_branch_task_and_its_ledger_seat(tmp_path, monkeypatch) -> None:
    """The seat comes from the ledger record of the task the branch names; no task, no seat, or no ledger -> None."""
    monkeypatch.setattr(scratchorphans, 'ledger', lambda: tmp_path)
    monkeypatch.setattr(scratchorphans, 'task_of', lambda _root: 'toolchain@D1')
    monkeypatch.setattr(scratchorphans, 'fields_of', lambda _l, slug: {'seat': 'SEAT-A'} if slug == 'toolchain' else {})
    assert scratchorphans.task_seat(tmp_path) == ('toolchain', 'SEAT-A')
    monkeypatch.setattr(scratchorphans, 'fields_of', lambda _l, _s: {})
    assert scratchorphans.task_seat(tmp_path) is None
    monkeypatch.setattr(scratchorphans, 'task_of', lambda _root: None)
    assert scratchorphans.task_seat(tmp_path) is None

    def unresolved(_root: object) -> str:
        raise LookupError

    monkeypatch.setattr(scratchorphans, 'task_of', unresolved)
    assert scratchorphans.task_seat(tmp_path) is None


DAY = 'scratch/26/12/28'


@pytest.mark.parametrize(
    ('path', 'entry'),
    [
        ('26/12/28/probe/a/b.py', '26/12/28/probe'),
        ('26/12/28/04', '26/12/28/04'),
        ('26/12/loose.txt', '26/12/loose.txt'),
        ('26/13/28/x', '26/13'),
        ('probe/26/12/28', 'probe'),
        ('2026/12/28/x', '2026'),
    ],
)
def test_the_owned_unit_is_the_entry_below_the_date_path(path: str, entry: str) -> None:
    assert unit(path.split('/')) == entry


def test_two_sessions_under_one_date_directory_each_own_their_entry(tmp_path, monkeypatch, capsys) -> None:
    """2026-12-29: the first session to write under scratch/26 owned the year, and others were refused their files."""
    _repo(tmp_path)
    _write(tmp_path, f'{DAY}/theirs/x.txt', session='other-session')
    _write(tmp_path, f'{DAY}/theirs.txt', session='other-session')
    _write(tmp_path, f'{DAY}/tols-probe/x.txt')
    _plant(tmp_path, f'{DAY}/run/a.txt')
    _shell(tmp_path, f'python probe.py > {DAY}/run/a.txt && ls scratch/26 scratch/26/12/')
    assert {name: owner.session for name, owner in owners(tmp_path).items()} == {
        '26/12/28/theirs': 'other-session',
        '26/12/28/theirs.txt': 'other-session',
        '26/12/28/tols-probe': 'this-session',
        '26/12/28/run': 'this-session',
    }
    assert _stop(tmp_path) == 0
    reason = _reason(capsys)
    assert f'discard {DAY}/tols-probe --as' in reason
    assert 'theirs' not in reason
    monkeypatch.chdir(tmp_path)
    for theirs in ('theirs', 'theirs.txt', 'theirs/x.txt'):
        assert main(['discard', f'{DAY}/{theirs}', '--as', 'promoted']) == 2
        assert 'belongs to live session other-session' in capsys.readouterr().out
    assert main(['discard', f'{DAY}/tols-probe', '--as', 'promoted']) == 0
    assert main(['discard', '26/12/28/run', '--as', 'promoted']) == 0
    assert (tmp_path / DAY / 'theirs/x.txt').exists()
    assert (tmp_path / DAY / 'theirs.txt').exists()
    assert set(owners(tmp_path)) == {'26/12/28/theirs', '26/12/28/theirs.txt'}


def test_a_date_directory_is_refused_naming_its_entries_and_goes_by_itself_once_empty(
    tmp_path, monkeypatch, capsys
) -> None:
    _repo(tmp_path)
    _write(tmp_path, f'{DAY}/mine.txt')
    _write(tmp_path, 'scratch/26/11/02/theirs/x.txt', session='other-session')
    monkeypatch.chdir(tmp_path)
    for bare in ('scratch/26', 'scratch/26/12', DAY):
        assert main(['discard', bare, '--as', 'promoted']) == 2
        said = capsys.readouterr().out
        assert f'{DAY}/mine.txt (this): python -m dev_lab.dev.scratch discard {DAY}/mine.txt --as' in said
        assert ('scratch/26/11/02/theirs (live other-session)' in said) is (bare == 'scratch/26')
    assert main(['discard', f'{DAY}/mine.txt', '--as', 'promoted']) == 0
    assert not (tmp_path / 'scratch/26/12').exists()
    assert (tmp_path / 'scratch/26/11/02/theirs/x.txt').exists()
    (tmp_path / 'scratch/25/01/02').mkdir(parents=True)
    assert main(['discard', 'scratch/25', '--as', 'empty']) == 0
    assert not (tmp_path / 'scratch/25').exists()
    assert (tmp_path / 'scratch').exists()


def test_a_record_keyed_by_a_date_directory_owns_nothing(tmp_path, monkeypatch, capsys) -> None:
    """The records written before 2026-12-29 name a year: neither that session nor another inherits its entries."""
    _repo(tmp_path)
    record(tmp_path, '26', Owner('this-session', time.time()))
    _plant(tmp_path, f'{DAY}/old/x.txt')
    assert owners(tmp_path) == {}
    assert _stop(tmp_path) == 0
    assert capsys.readouterr().out == ''
    monkeypatch.chdir(tmp_path)
    assert main(['discard', f'{DAY}/old', '--as', 'promoted']) == 2
    assert 'no session claimed it' in capsys.readouterr().out
    _age(tmp_path / 'scratch/26', 2 * RECENT_S)
    assert _report(tmp_path, 'integrator-session') == 0
    assert f'{DAY}/old (no recorded owner)' in _message(capsys)


def test_a_date_directory_a_peer_removes_mid_scan_is_skipped(tmp_path, monkeypatch) -> None:
    _repo(tmp_path)
    _plant(tmp_path, f'{DAY}/kept.txt')
    gone = tmp_path / 'scratch/26/11'
    gone.mkdir()
    real = Path.iterdir

    def vanishing(path: Path) -> object:
        if path == gone:
            path.rmdir()
        return real(path)

    monkeypatch.setattr(Path, 'iterdir', vanishing)
    assert [rel for rel, _, _ in untracked_scratch(tmp_path)] == [f'{DAY}/kept.txt']
