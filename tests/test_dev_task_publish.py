"""v1 FAM-15: the task door publishes its own ledger write, and every verb names a clone ahead of its origin.

The origin is a LOCAL bare repository: no test reaches the network. The planted control is a clone one commit
ahead (the check fires) beside an in-sync clone (it stays silent).
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from _task_ledger import plant_ledger

from dev_lab.dev import _task_io, netverb, task, taskjournal, taskpublish
from dev_lab.dev._task_io import commit
from dev_lab.dev.servelock import held

_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(root), *args], check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout.strip()


@pytest.fixture
def clone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(taskpublish, '_sleep', lambda _s: None)
    origin = tmp_path / 'origin.git'
    subprocess.run([_GIT, 'init', '-q', '--bare', str(origin)], check=True, capture_output=True)
    root = plant_ledger()
    _git(root, 'remote', 'add', 'origin', str(origin))
    (root / 'seed.md').write_text('seed\n', encoding='utf-8')
    _git(root, 'add', 'seed.md')
    _git(root, 'commit', '-q', '-m', 'seed')
    _git(root, 'push', '-q', 'origin', 'HEAD')
    return root


def _local_commit(root: Path, name: str) -> None:
    (root / name).write_text(name, encoding='utf-8')
    _git(root, 'add', name)
    _git(root, 'commit', '-q', '-m', name)


def test_an_in_sync_clone_stays_silent(clone: Path) -> None:
    assert taskpublish.ahead_warning(clone) is None


def test_a_clone_one_commit_ahead_is_named_with_its_door(clone: Path) -> None:
    _local_commit(clone, 'one.md')
    said = taskpublish.ahead_warning(clone)
    assert said is not None
    assert '1 commit ahead' in said
    assert taskpublish.door(clone) in said


def test_a_commit_through_the_door_reaches_the_origin(clone: Path) -> None:
    (clone / 'a.md').write_text('a', encoding='utf-8')
    commit(clone, 'chore(tasks): a', 'a.md')
    assert taskpublish.ahead_warning(clone) is None
    origin = Path(_git(clone, 'remote', 'get-url', 'origin'))
    assert _git(origin, 'log', '-1', '--format=%s') == 'chore(tasks): a'


def test_a_failed_publish_is_reported_by_name_and_never_fatal(clone: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _git(clone, 'remote', 'set-url', 'origin', str(clone.parent / 'gone.git'))
    (clone / 'b.md').write_text('b', encoding='utf-8')
    commit(clone, 'chore(tasks): b', 'b.md')
    assert _git(clone, 'log', '-1', '--format=%s') == 'chore(tasks): b', 'the local write stands'
    err = capsys.readouterr().err
    assert 'was not published' in err
    assert taskpublish.door(clone) in err


def test_every_verb_warns_while_the_clone_is_ahead(clone: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert task.main(['list'], cwd=clone) == 0
    assert 'ahead' not in capsys.readouterr().err
    _local_commit(clone, 'two.md')
    assert task.main(['list'], cwd=clone) == 0
    err = capsys.readouterr().err
    assert '1 commit ahead' in err
    assert taskpublish.door(clone) in err


def _other_writer(clone: Path, tmp_path: Path, name: str, text: str) -> None:
    """Another host's ledger write reaching origin first: the shared clone is now behind."""
    other = tmp_path / 'other'
    subprocess.run([_GIT, 'clone', '-q', _git(clone, 'remote', 'get-url', 'origin'), str(other)], check=True)
    (other / name).write_text(text, encoding='utf-8')
    _git(other, 'add', name)
    _git(other, 'commit', '-q', '-m', f'other: {name}')
    _git(other, 'push', '-q', 'origin', 'HEAD')


def test_a_clone_behind_its_origin_merges_it_before_the_push_never_stranding_the_write(
    clone: Path, tmp_path: Path
) -> None:
    """v1 #1 57502: a ledger write on a clone behind origin was ref-rejected and stranded; now origin is merged in."""
    _other_writer(clone, tmp_path, 'theirs.md', 'theirs')
    (clone / 'mine.md').write_text('mine', encoding='utf-8')
    commit(clone, 'chore(tasks): mine', 'mine.md')
    assert taskpublish.ahead_warning(clone) is None, 'the write is published'
    origin = Path(_git(clone, 'remote', 'get-url', 'origin'))
    assert set(_git(origin, 'ls-tree', '--name-only', 'HEAD').split()) >= {'mine.md', 'theirs.md'}
    assert len(_git(origin, 'log', '-1', '--format=%P').split()) == 2, 'MERGED, never rebased'


def test_a_clone_whose_merge_conflicts_is_refused_by_name_and_left_clean(
    clone: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _other_writer(clone, tmp_path, 'same.md', 'theirs')
    (clone / 'same.md').write_text('mine', encoding='utf-8')
    commit(clone, 'chore(tasks): mine', 'same.md')
    err = capsys.readouterr().err
    assert 'diverged' in err
    assert f'git -C {clone.as_posix()} merge origin/' in err
    assert _git(clone, 'log', '-1', '--format=%s') == 'chore(tasks): mine', 'the local write stands'
    assert not (Path(_git(clone, 'rev-parse', '--absolute-git-dir')) / 'MERGE_HEAD').exists(), 'no merge left open'


def test_the_publish_door_is_serialized_with_every_ledger_writer(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """v1 #705: concurrent fetches of one clone race on its ref lock; the door waits on the ledger's write lock."""
    assert taskpublish.door(clone) == 'python -m dev_lab.dev.taskpublish'
    monkeypatch.setattr(taskpublish, 'ledger', lambda: clone)
    monkeypatch.setattr(_task_io, 'LOCK_WAIT_S', 0.1)
    with held(clone / '.git' / 'task.lock') as mine:  # another seat's task verb holds the clone
        assert mine
        with pytest.raises(_task_io.TaskRefused, match='stayed locked'):
            taskpublish.main([])
    assert taskpublish.main([]) == 0, 'the control: with the lock free the door publishes'


def test_a_fetch_head_with_two_merge_lines_cannot_mislead_the_publish(clone: Path, tmp_path: Path) -> None:
    """v1 #2117: concurrent fetches left two for-merge lines; a pull merges them all, the publish merges the ref."""
    _other_writer(clone, tmp_path, 'theirs.md', 'theirs')
    _local_commit(clone, 'mine.md')  # this seat's write: the clone diverged, as on a shared box
    tip = _git(clone, 'rev-parse', 'HEAD')
    _git(clone, 'fetch', '-q', 'origin')  # the objects are here; FETCH_HEAD is what a racing sibling rewrites
    theirs = _git(clone, 'rev-parse', 'FETCH_HEAD')
    lines = [f"{tip}\t\tbranch 'main' of x", f"{theirs}\t\tbranch 'main' of y"]
    (clone / '.git' / 'FETCH_HEAD').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    merged = [line.split('\t')[0] for line in lines]  # what `git pull` merges: every for-merge line
    planted = subprocess.run(
        [_GIT, '-C', str(clone), 'merge', '--ff-only', *merged], check=False, capture_output=True, text=True
    )
    assert planted.returncode != 0, 'the control: a pull merges every for-merge line, and no fast-forward reaches two'
    assert taskpublish.publish(clone) is None
    assert (clone / 'theirs.md').read_text(encoding='utf-8') == 'theirs'


def _racing(monkeypatch: pytest.MonkeyPatch, clone: Path, tmp_path: Path, rounds: int) -> list[int]:
    """Another seat's push lands between our merge and our push, for the first *rounds* rounds (v1 #2117)."""
    other = tmp_path / 'racer'
    subprocess.run([_GIT, 'clone', '-q', _git(clone, 'remote', 'get-url', 'origin'), str(other)], check=True)
    merged, raced = taskpublish._merged, [0]

    def merge_then_race(root: Path) -> str | None:
        said = merged(root)
        if raced[0] < rounds:
            raced[0] += 1
            _git(other, 'pull', '-q', '--no-rebase', 'origin', 'HEAD')
            _local_commit(other, f'race{raced[0]}.md')
            _git(other, 'push', '-q', 'origin', 'HEAD')
        return said

    monkeypatch.setattr(taskpublish, '_merged', merge_then_race)
    return raced


def test_a_race_that_settles_on_the_second_round_publishes(
    clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raced = _racing(monkeypatch, clone, tmp_path, rounds=1)
    _local_commit(clone, 'mine.md')
    assert taskpublish.publish(clone) is None
    assert raced == [1], 'the control: the first push really was raced'
    origin = Path(_git(clone, 'remote', 'get-url', 'origin'))
    assert set(_git(origin, 'ls-tree', '--name-only', 'HEAD').split()) >= {'mine.md', 'race1.md'}


def test_an_endless_race_exhausts_and_refuses_naming_cause_commits_and_door(
    clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raced = _racing(monkeypatch, clone, tmp_path, rounds=10**6)
    _local_commit(clone, 'mine.md')
    said = taskpublish.publish(clone)
    assert said is not None
    assert raced == [taskpublish.RACE_ATTEMPTS], 'bounded: one race per round'
    assert 'kept moving' in said
    assert 'local commit(s)' in said
    assert taskpublish.door(clone) in said
    origin = Path(_git(clone, 'remote', 'get-url', 'origin'))
    assert 'race1.md' in _git(origin, 'ls-tree', '--name-only', 'HEAD').split(), 'never force-pushed over the racer'


def test_a_conflict_is_refused_at_once_and_never_retried(
    clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _other_writer(clone, tmp_path, 'same.md', 'theirs')
    _local_commit(clone, 'same.md')
    pushes: list[list[str]] = []
    real = taskpublish._merged
    monkeypatch.setattr(taskpublish, '_merged', lambda root: pushes.append([]) or real(root))
    said = taskpublish.publish(clone)
    assert said is not None
    assert 'conflicts' in said
    assert len(pushes) == 1, 'one round: a conflict is not retried'


def test_every_publish_network_step_is_bounded_and_announced(
    clone: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dead remote must never hang the door silently: each fetch and push carries a timeout and a deadline."""
    seen: list[tuple[float | None, float | None]] = []
    real = netverb.run_network_verb

    def spy(
        argv: list[str],
        *,
        cwd: Path,
        env: Mapping[str, str] | None,
        sleep: Callable[[float], None],
        timeout: float | None,
        deadline: float | None,
    ) -> netverb.Report:
        seen.append((timeout, deadline))
        return real(argv, cwd=cwd, env=env, sleep=sleep, timeout=timeout, deadline=deadline)

    monkeypatch.setattr(netverb, 'run_network_verb', spy)
    _local_commit(clone, 'bounded')
    assert taskpublish.publish(clone) is None
    assert seen
    assert all(timeout == taskpublish.PUBLISH_TIMEOUT_S and deadline is not None for timeout, deadline in seen)
    said = capsys.readouterr().err
    assert 'fetching origin' in said
    assert 'pushing to origin' in said


def test_a_hook_inherited_git_dir_never_redirects_the_ledger_reads(
    clone: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A git hook names ITS repository in GIT_DIR and GIT_INDEX_FILE; the ledger fetch and reads still hit the ledger.

    Seen 2026-12-05: the frozen-rows commit-msg hook's ledger refresh fetched the CALLER'S repository (GIT_DIR wins
    over ``git -C``), timed out on its 923 refs, and refused every commit as "unverified against origin".
    """
    other = clone.parent / 'ahead'
    _git(tmp_path, 'clone', '-q', _git(clone, 'remote', 'get-url', 'origin'), str(other))
    _local_commit(other, 'remote-only')
    _git(other, 'push', '-q', 'origin', 'HEAD')
    decoy = tmp_path / 'decoy'
    _git(tmp_path, 'init', '-q', str(decoy))
    monkeypatch.setenv('GIT_DIR', str(decoy / '.git'))
    monkeypatch.setenv('GIT_INDEX_FILE', str(decoy / '.git' / 'index'))
    assert taskpublish.refresh(clone) is None
    monkeypatch.delenv('GIT_DIR')
    monkeypatch.delenv('GIT_INDEX_FILE')
    assert (clone / 'remote-only').exists()


def test_the_frozen_rows_journal_read_targets_the_ledger_under_a_hook_git_dir(
    clone: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The commit-msg hook's upstream JOURNAL read (``git show @{u}:...``) hits the ledger, not GIT_DIR's repository."""
    from dev_lab.dev._frozen_since import ledger_journal  # noqa: PLC0415

    other = clone.parent / 'ruled'
    _git(tmp_path, 'clone', '-q', _git(clone, 'remote', 'get-url', 'origin'), str(other))
    (other / 'slug').mkdir()
    (other / 'slug' / 'JOURNAL.md').write_text('upstream ruling\n', encoding='utf-8')
    _git(other, 'add', 'slug')
    _git(other, 'commit', '-q', '-m', 'ruling')
    _git(other, 'push', '-q', 'origin', 'HEAD')
    _git(clone, 'fetch', '-q', 'origin')
    branch = _git(clone, 'rev-parse', '--abbrev-ref', 'HEAD').strip()
    _git(clone, 'branch', '-q', '--set-upstream-to', f'origin/{branch}')  # a ledger clone tracks its upstream
    (clone / 'slug').mkdir()
    (clone / 'slug' / 'JOURNAL.md').write_text('local\n', encoding='utf-8')
    decoy = tmp_path / 'decoy'
    _git(tmp_path, 'init', '-q', str(decoy))
    monkeypatch.setenv('GIT_DIR', str(decoy / '.git'))
    monkeypatch.setenv('GIT_INDEX_FILE', str(decoy / '.git' / 'index'))
    assert 'upstream ruling' in ledger_journal(clone, 'slug')


def test_a_hung_local_git_is_refused_at_its_bound_naming_cause_and_door(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A local git step that stalls -- an editor, a hook, an index.lock -- is cut at its bound."""
    monkeypatch.setattr(_task_io, 'LOCAL_GIT_TIMEOUT_S', 0.5)
    stub = clone.parent / 'hung_git.py'
    stub.write_text('import time\ntime.sleep(30)\n', encoding='utf-8')
    import sys  # noqa: PLC0415

    monkeypatch.setattr(_task_io, '_git_argv', lambda _root, _args: [sys.executable, str(stub)])
    code, said = _task_io.git(clone, 'merge', '--no-edit', 'origin/main')
    assert code != 0
    assert 'did not finish within 0.5 s' in said
    assert 'index.lock' in said
    assert 'Door:' in said


def test_every_local_git_runs_non_interactive(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No editor and no terminal or credential prompt can open: a prompt with no reader is a silent hang."""
    seen: dict[str, object] = {}

    def spy(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen['argv'], seen['env'], seen['timeout'] = argv, kwargs['env'], kwargs.get('timeout')
        return subprocess.CompletedProcess(argv, 0, '', '')

    monkeypatch.setattr(_task_io._door, 'run', spy)
    _task_io.git(clone, 'merge', '-q', 'x')
    env = seen['env']
    assert isinstance(env, Mapping)
    assert env['GIT_TERMINAL_PROMPT'] == '0'
    assert env['GIT_EDITOR'] == 'true'
    assert env['GCM_INTERACTIVE'] == 'never'
    assert 'core.editor=true' in seen['argv']  # type: ignore[operator]
    assert seen['timeout'] == _task_io.LOCAL_GIT_TIMEOUT_S


def test_a_held_ledger_lock_names_its_path_as_the_door(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_task_io, 'LOCK_WAIT_S', 0.1)
    with held(clone / '.git' / 'task.lock') as mine:
        assert mine
        with pytest.raises(_task_io.TaskRefused, match=r'task[.]lock') as refused, _task_io.locked(clone):
            pass
    assert 'Door:' in str(refused.value)


def test_two_seats_minting_one_item_id_leave_the_union_merge_unique_ours_renumbered(
    clone: Path, tmp_path: Path
) -> None:
    """Two seats each appended ``O2`` to one journal; the union merge minted it twice (numerics-lab-gaps ``O13``)."""
    journal = 'gaps/JOURNAL.md'
    (clone / 'gaps').mkdir()
    (clone / '.gitattributes').write_text('JOURNAL.md merge=union\n', encoding='utf-8')
    (clone / journal).write_text('- 2026-12-07 O1 open: first\n', encoding='utf-8')
    _git(clone, 'add', '.')
    _git(clone, 'commit', '-q', '-m', 'journal')
    _git(clone, 'push', '-q', 'origin', 'HEAD')
    theirs = '- 2026-12-07 O2 open: theirs\n'
    _other_writer(clone, tmp_path, journal, '- 2026-12-07 O1 open: first\n' + theirs)
    mine = '- 2026-12-07 O2 open: mine\n- 2026-12-07 progress: O2 begun, O1 kept, O22 apart\n'
    (clone / journal).write_text('- 2026-12-07 O1 open: first\n' + mine, encoding='utf-8')
    _git(clone, 'commit', '-q', '-am', 'mine')
    assert taskpublish.publish(clone) is None
    origin = Path(_git(clone, 'remote', 'get-url', 'origin'))
    merged = _git(origin, 'show', f'HEAD:{journal}').splitlines()
    assert '- 2026-12-07 O2 open: theirs' in merged, "origin's published id stands"
    assert '- 2026-12-07 O3 open: mine' in merged, 'ours moved to the next free id'
    assert '- 2026-12-07 progress: O3 begun, O1 kept, O22 apart' in merged, "our line's citation moved with it"
    assert taskjournal.parse('\n'.join(merged)).repeats == ()
    assert 'O2->O3' in _git(origin, 'log', '-1', '--format=%B')
    assert len(_git(origin, 'log', '-1', '--format=%P').split()) == 2, 'the renumbering is the merge commit itself'
