"""``dev_lab.dev.tmpsweep``: the WRITES-STAY-IN-THE-TREE census and sweep, over planted roots only.

The roots are injected (:class:`dev_lab.dev.writeroots.Root`), never the real temp dir;
so is the link test. Planted controls: a fresh
entry, the harness ``claude/`` subtree, a declared cache, a checkout, a link and a census-only root all survive
``--apply``; so does another program's old entry (an installer's log: not ours); an old entry of ours does not.
"""

from __future__ import annotations

import io
import json
import os
import time
import tracemalloc
from pathlib import Path

import pytest

from dev_lab.dev.strays import main as strays_main
from dev_lab.dev.tmpsweep import census, main, session_report, sweep, tool_text
from dev_lab.dev.writeroots import Root

_DAY = 86400.0


def _age(path: Path, days: float) -> None:
    then = time.time() - days * _DAY
    for current, _dirs, files in os.walk(path):
        for name in files:
            os.utime(Path(current) / name, (then, then))
        os.utime(current, (then, then))
    if path.is_file():
        os.utime(path, (then, then))


@pytest.fixture
def planted(tmp_path: Path) -> dict[str, Path]:
    temp, src, home = tmp_path / 'temp', tmp_path / 'src', tmp_path / 'home'
    for one in (temp, src, home):
        one.mkdir()
    (temp / 'dev-lab-old.py').write_text('x', encoding='utf-8')
    (temp / 'dev-lab-olddir').mkdir()
    (temp / 'dev-lab-olddir' / 'a.txt').write_text('x', encoding='utf-8')
    (temp / 'fresh.py').write_text('x', encoding='utf-8')
    (temp / 'claude' / 'h' / 's').mkdir(parents=True)
    (temp / 'claude-notif-0f.ps1').write_text('x', encoding='utf-8')  # the harness's own, named at random
    (temp / 'claude-notif-0f.py').write_text('x', encoding='utf-8')  # PLANTED CONTROL: not the harness's
    (temp / 'cache').mkdir()
    (temp / 'repo' / '.git').mkdir(parents=True)
    (temp / 'vscode-setup-0a.log').write_text('x', encoding='utf-8')  # PLANTED CONTROL: another program's, old
    (src / 'dev-lab-old.py').write_text('x', encoding='utf-8')
    (home / 'loose.py').write_text('x', encoding='utf-8')
    (home / '.config').mkdir()
    (home / 'Documents').mkdir()
    for name in ('dev-lab-old.py', 'dev-lab-olddir', 'claude', 'cache', 'repo', 'vscode-setup-0a.log'):
        _age(temp / name, 30)
    _age(src / 'dev-lab-old.py', 30)
    return {'temp': temp, 'src': src, 'home': home}


def _roots(planted: dict[str, Path]) -> tuple[Root, ...]:
    return (Root(planted['temp'], 'temp'), Root(planted['src'], 'census'), Root(planted['home'], 'home'))


def _excluded(planted: dict[str, Path]) -> tuple[Path, ...]:
    return (planted['temp'] / 'claude', planted['temp'] / 'cache')


def test_the_census_lists_direct_entries_minus_exclusions_and_home_dot_and_dirs(planted: dict[str, Path]) -> None:
    found = {entry.path for entry in census(_roots(planted), _excluded(planted))}
    temp = planted['temp']
    assert found == {
        temp / 'dev-lab-old.py', temp / 'dev-lab-olddir', temp / 'fresh.py', temp / 'claude-notif-0f.py', temp / 'repo',
        temp / 'vscode-setup-0a.log',
        planted['src'] / 'dev-lab-old.py',
        planted['home'] / 'loose.py',
    }  # fmt: skip


def test_the_sweep_removes_only_old_entries_of_a_temp_root(planted: dict[str, Path]) -> None:
    entries = census(_roots(planted), _excluded(planted))
    removed, kept = sweep(entries, max_age_days=7.0, owned=('dev-lab-*',))
    temp = planted['temp']
    assert set(removed) == {temp / 'dev-lab-old.py', temp / 'dev-lab-olddir'}
    assert not (temp / 'dev-lab-old.py').exists()
    assert not (temp / 'dev-lab-olddir').exists()
    for survivor in ('fresh.py', 'claude', 'cache', 'repo'):
        assert (temp / survivor).exists(), survivor
    assert (planted['src'] / 'dev-lab-old.py').exists()
    assert (planted['home'] / 'loose.py').exists()
    assert {path for path, _why in kept} >= {temp / 'repo', temp / 'fresh.py'}


def test_another_programs_old_entry_is_never_swept(planted: dict[str, Path]) -> None:
    """Only ours: an installer's old setup log is not the family's to delete (user ruling 2026-11-11)."""
    foreign = planted['temp'] / 'vscode-setup-0a.log'
    removed, kept = sweep(census(_roots(planted), _excluded(planted)), max_age_days=7.0, owned=('dev-lab-*',))
    assert foreign not in removed
    assert foreign.exists()
    assert (foreign, "not ours: another program's entry is never swept") in kept
    removed, _kept = sweep(census(_roots(planted), _excluded(planted)), max_age_days=7.0, owned=('vscode-setup-*',))
    assert foreign in removed  # the control: declared as ours (``[writeroots] owned``), the same entry goes


def test_a_directory_with_one_fresh_file_is_in_use_and_kept(planted: dict[str, Path]) -> None:
    (planted['temp'] / 'dev-lab-olddir' / 'live.log').write_text('x', encoding='utf-8')
    removed, _kept = sweep(census(_roots(planted), _excluded(planted)), max_age_days=7.0, owned=('dev-lab-*',))
    assert planted['temp'] / 'dev-lab-olddir' not in removed
    assert (planted['temp'] / 'dev-lab-olddir' / 'a.txt').exists()


def test_a_link_is_never_followed_or_removed(planted: dict[str, Path]) -> None:
    """The link test is injected: creating a real link or junction needs a privilege the suite cannot assume."""
    outside = planted['temp'] / 'dev-lab-link'
    outside.mkdir()
    (outside / 'keep.txt').write_text('x', encoding='utf-8')
    _age(outside, 30)
    removed, kept = sweep(
        census(_roots(planted), _excluded(planted)),
        max_age_days=7.0,
        linked=lambda path: path.name == 'dev-lab-link',
        owned=('dev-lab-*',),
    )
    assert outside not in removed
    assert (outside / 'keep.txt').exists()
    assert (outside, 'a link or junction is never followed') in kept


_SCRIPTS = frozenset({'.py', '.md'})


def test_the_session_report_names_scripts_written_since_the_session_began(planted: dict[str, Path]) -> None:
    mentions = 'cat > fresh.py; echo > loose.py'
    reason = session_report(
        _roots(planted),
        _excluded(planted),
        since=time.time() - 3600,
        suffixes=_SCRIPTS,
        mentions=mentions,
        checkout=planted['temp'],
    )
    assert reason is not None
    assert reason.startswith('WRITES-STAY-IN-THE-TREE: ')
    assert 'fresh.py' in reason
    assert 'loose.py' in reason
    assert 'dev-lab-old.py' not in reason
    late = time.time() + 60
    assert (
        session_report(
            _roots(planted),
            _excluded(planted),
            since=late,
            suffixes=_SCRIPTS,
            mentions=mentions,
            checkout=planted['temp'],
        )
        is None
    )


def test_a_file_no_tool_call_of_the_session_names_is_not_the_sessions(planted: dict[str, Path]) -> None:
    """#561: a fresh file another live program wrote (a service's port file) is never laid at the session's door."""
    (planted['temp'] / 'svc-port.4242.txt').write_text('52583', encoding='utf-8')
    suffixes = _SCRIPTS | {'.txt'}
    since = time.time() - 3600
    reason = session_report(
        _roots(planted),
        _excluded(planted),
        since=since,
        suffixes=suffixes,
        mentions='fresh.py',
        checkout=planted['temp'],
    )
    assert reason is not None
    assert 'fresh.py' in reason  # PLANTED CONTROL: the session's own write is still named
    assert 'svc-port.4242.txt' not in reason
    assert 'loose.py' not in reason
    assert (
        session_report(
            _roots(planted), _excluded(planted), since=since, suffixes=suffixes, mentions='', checkout=planted['temp']
        )
        is None
    )


def test_the_tool_text_is_what_the_sessions_tool_calls_said(tmp_path: Path) -> None:
    transcript = tmp_path / 't.jsonl'
    lines = [
        {
            'type': 'assistant',
            'message': {'content': [{'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'echo x > a.py'}}]},
        },
        {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'b.py is mentioned in prose only'}]}},
        {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content': 'c.py from a result'}]}},
        'not json',
    ]
    transcript.write_text('\n'.join(x if isinstance(x, str) else json.dumps(x) for x in lines), encoding='utf-8')
    said = tool_text(str(transcript))
    assert 'a.py' in said
    assert 'b.py' not in said
    assert 'c.py' not in said
    assert tool_text(None) == ''
    assert tool_text(str(tmp_path / 'absent.jsonl')) == ''


def test_the_tool_text_streams_a_large_transcript_in_bounded_memory(tmp_path: Path) -> None:
    """2026-12-20: a 250 MB transcript read whole raised MemoryError in the ``strays`` Stop hook, silencing the check.

    The reader streams one line at a time, so its peak is one line, never the file. PLANTED CONTROL: the writes on
    the first and the last line are both still read, so a bounded TAIL (or head) would red here too.
    """

    def call(path: str) -> str:
        item = {'type': 'tool_use', 'name': 'Write', 'input': {'file_path': path, 'content': 'x'}}
        return json.dumps({'type': 'assistant', 'message': {'content': [item]}})

    result = json.dumps({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content': 'r' * 16_000}]}})
    transcript = tmp_path / 'big.jsonl'
    with transcript.open('w', encoding='utf-8', newline='\n') as out:
        out.write(call('first.py') + '\n')
        out.writelines(result + '\n' for _ in range(1000))
        out.write(call('last.py') + '\n')
    assert transcript.stat().st_size > 16_000_000
    tracemalloc.start()
    try:
        said = tool_text(str(transcript))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert 'first.py' in said
    assert 'last.py' in said
    assert peak < 2_000_000, f'a {peak}-byte peak: the transcript was read whole, not streamed'


def test_the_stop_hook_rides_the_stray_census_and_blocks_once(
    planted: dict[str, Path], monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setattr('dev_lab.dev.tmpsweep.declared', lambda: (_roots(planted), _excluded(planted)))
    checkout = planted['src'] / 'repo'
    (checkout / '.git').mkdir(parents=True)
    transcript = planted['src'] / 'session.jsonl'
    call = {
        'type': 'assistant',
        'message': {'content': [{'type': 'tool_use', 'name': 'Write', 'input': {'file_path': 'fresh.py'}}]},
    }
    transcript.write_text(json.dumps(call), encoding='utf-8')
    payload = {'hook_event_name': 'Stop', 'cwd': str(checkout), 'transcript_path': str(transcript)}
    assert strays_main(['hook'], stdin=io.StringIO(json.dumps(payload))) == 0
    decision = json.loads(capsys.readouterr().out)
    assert decision['decision'] == 'block'
    assert 'WRITES-STAY-IN-THE-TREE' in decision['reason']
    assert 'fresh.py' in decision['reason']
    payload['stop_hook_active'] = True
    assert strays_main(['hook'], stdin=io.StringIO(json.dumps(payload))) == 0
    assert capsys.readouterr().out == ''


def test_the_command_is_read_only_without_apply(planted: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('dev_lab.dev.tmpsweep.declared', lambda: (_roots(planted), _excluded(planted)))
    monkeypatch.setattr('dev_lab.dev.tmpsweep.owned_globs', lambda: ('dev-lab-*',))
    assert main([]) == 0
    assert (planted['temp'] / 'dev-lab-old.py').exists()
    assert main(['--apply', '--max-age-days', '7']) == 0
    assert not (planted['temp'] / 'dev-lab-old.py').exists()


def _junction(link: Path, target: Path) -> None:
    """A directory junction on Windows (no privilege needed), else a symlink; xfail where neither exists."""
    try:
        if os.name == 'nt':
            import _winapi  # noqa: PLC0415 -- a Windows-only module, imported only there

            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as error:
        pytest.xfail(f'no junction or symlink here: {error}')


def test_an_old_entry_holding_a_link_to_itself_is_swept_and_the_walk_ends(tmp_path: Path) -> None:
    """The jmag-stall leftover: an ``alias`` naming its own parent is a cycle a walk entering links never leaves."""
    temp = tmp_path / 'temp'
    entry = temp / 'dev-lab-jmag-stall-abc'
    entry.mkdir(parents=True)
    (entry / 'verdict.json').write_text('{}', encoding='utf-8')
    _junction(entry / 'alias', entry)
    _age(entry / 'verdict.json', 30)
    _age(entry, 30)
    removed, kept = sweep(census([Root(temp, 'temp')], ()), owned=('dev-lab-*',))
    assert (removed, kept) == ([entry], [])
    assert temp.is_dir(), 'PLANTED CONTROL: the root itself stays'


def test_the_listing_counts_our_entries_by_family(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    temp = tmp_path / 'temp'
    for name in ('dev-lab-pytest-a1', 'dev-lab-pytest-b2', 'dev-lab-jmag-stall-c3', 'other-x'):
        (temp / name).mkdir(parents=True)
    monkeypatch.setattr('dev_lab.dev.tmpsweep.declared', lambda: ((Root(temp, 'temp'),), ()))
    monkeypatch.setattr('dev_lab.dev.tmpsweep.owned_globs', lambda: ('dev-lab-*',))
    assert main([]) == 0
    out = capsys.readouterr().out
    assert 'family dev-lab-pytest: 2 entr(y/ies)' in out
    assert 'family dev-lab-jmag-stall: 1 entr(y/ies)' in out
    assert 'family other' not in out, 'PLANTED CONTROL: another program is no family of ours'


def test_the_leaks_door_lists_first_and_removes_only_with_apply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drive, home = tmp_path / 'drive', tmp_path / 'home'
    (drive / 'var' / 'tmp' / 'lab-supervise-candidate' / 'home').mkdir(parents=True)
    home.mkdir()
    monkeypatch.setattr('dev_lab.dev.tmpsweep.fixed_drives', lambda: [drive])
    monkeypatch.setattr('dev_lab.dev.tmpsweep.Path.home', lambda: home)
    assert main(['--leaks']) == 0
    assert (drive / 'var').is_dir(), 'the listing changes nothing'
    assert main(['--leaks', '--apply']) == 0
    assert list(drive.iterdir()) == [], 'the family and its emptied parents are gone, the drive stays'


def test_only_the_sessions_writing_calls_attribute_a_file(tmp_path: Path) -> None:
    """LIVE 2026-12-02: a temp file another session wrote was named in a Read and an Agent prompt, never written."""
    transcript = tmp_path / 't.jsonl'
    calls = [
        ('Read', {'file_path': 'TEMP/peer-report.md'}),
        ('Agent', {'prompt': 'the peer left TEMP/peer-notes.txt'}),
        ('Grep', {'pattern': 'x', 'path': 'TEMP/peer-grep.py'}),
        ('Write', {'file_path': 'TEMP/mine.py', 'content': 'own-body.md'}),
        ('Edit', {'file_path': 'edited.py', 'old_string': 'a', 'new_string': 'b'}),
        ('Bash', {'command': 'echo x > shelled.txt'}),
        ('PowerShell', {'command': 'Set-Content ps.txt x'}),
    ]
    lines = [
        {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': name, 'input': given}]}}
        for name, given in calls
    ]
    transcript.write_text('\n'.join(json.dumps(x) for x in lines), encoding='utf-8')
    said = tool_text(str(transcript))
    for theirs in ('peer-report.md', 'peer-notes.txt', 'peer-grep.py', 'own-body.md'):
        assert theirs not in said
    for mine in ('mine.py', 'edited.py', 'shelled.txt', 'ps.txt'):
        assert mine in said


def test_the_session_report_ends_on_a_door_naming_scratch_and_the_stdin_body(planted: dict[str, Path]) -> None:
    """#1737 item 1: the deferred report names its door (scratch/, an issue body piped) -- never ``No door``."""
    reason = session_report(
        _roots(planted),
        _excluded(planted),
        since=time.time() - 3600,
        suffixes=_SCRIPTS,
        mentions='fresh.py',
        checkout=planted['temp'],
    )
    assert reason is not None
    assert 'No door' not in reason
    door = next(line for line in reason.splitlines() if line.startswith('Door: '))
    assert 'scratch/' in door
    assert 'issue create|comment N|mail send S> --body-file -' in door
