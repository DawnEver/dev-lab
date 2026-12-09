"""v1 FAM-15: the task door publishes its own ledger write, and every verb names a clone ahead of its origin.

The origin is a LOCAL bare repository: no test reaches the network. The planted control is a clone one commit
ahead (the check fires) beside an in-sync clone (it stays silent).
"""

from __future__ import annotations

import shutil
import subprocess
import time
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
    monkeypatch.setattr(taskpublish, '_spawn', taskpublish.drain)  # the background publisher, run inline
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


def test_a_read_of_a_divergent_clone_names_its_branch_and_the_publish_door_alone(clone: Path, tmp_path: Path) -> None:
    _other_writer(clone, tmp_path, 'theirs.md', 'theirs')
    _git(clone, 'fetch', 'origin')
    _local_commit(clone, 'mine.md')
    _local_commit(clone, 'also-mine.md')
    branch = _git(clone, 'branch', '--show-current')
    upstream = f'origin/{branch}'
    # Another published branch containing HEAD cannot publish this branch.
    _git(clone, 'push', 'origin', 'HEAD:refs/heads/another')
    before = _git(clone, 'show-ref')
    said = taskpublish.ahead_warning(clone)
    assert said is not None
    assert '2 commits ahead' in said
    assert '1 behind' in said
    assert upstream in said
    assert f'Door: {taskpublish.door(clone)}' in said
    assert said.endswith(taskpublish.door(clone))
    assert _git(clone, 'show-ref') == before
    assert not _git(clone, 'status', '--porcelain')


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


def test_the_publish_door_is_serialized_with_every_ledger_writer(
    clone: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """v1 #705: concurrent fetches of one clone race on its ref lock; the door waits on the ledger's write lock."""
    assert taskpublish.door(clone) == 'python -m dev_lab.dev.taskpublish'
    monkeypatch.setattr(taskpublish, 'ledger', lambda: clone)
    monkeypatch.setattr(_task_io, 'LOCK_WAIT_S', 0.1)
    with held(clone / '.git' / 'task.lock') as mine:  # another seat's task verb holds the clone
        assert mine
        _local_commit(clone, 'held.md')  # a merge to make: the door must take the ledger lock
        assert taskpublish.main([]) == 2
    assert 'stayed locked' in capsys.readouterr().err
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
        [_GIT, '-C', str(clone), 'merge', '--ff-only', *merged],
        check=False,
        capture_output=True,
        text=True,
        encoding='utf-8',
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
    assert all(deadline is not None for _, deadline in seen)
    assert taskpublish.PUBLISH_TIMEOUT_S in {timeout for timeout, _ in seen}, 'the fetch keeps its per-attempt bound'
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


def _origin(clone: Path) -> Path:
    return Path(_git(clone, 'remote', 'get-url', 'origin'))


def test_a_write_returns_before_any_network_call_and_its_publisher_pushes_it(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v1 2026-12-07: a write held the lock through 6 fetch-merge-push rounds; now it only starts the publisher."""
    started: list[Path] = []
    monkeypatch.setattr(taskpublish, '_spawn', started.append)
    with _task_io.locked(clone):
        (clone / 'a.md').write_text('a', encoding='utf-8')
        commit(clone, 'chore(tasks): a', 'a.md')
        assert started == [], 'nothing starts under the lock'
    assert started == [clone]
    assert _git(_origin(clone), 'log', '-1', '--format=%s') == 'seed', 'the verb returned unpublished'
    assert taskpublish.drain(clone) is None
    assert _git(_origin(clone), 'log', '-1', '--format=%s') == 'chore(tasks): a', 'the publisher pushed it'


def test_a_burst_of_writes_leaves_in_one_push_and_a_second_start_joins_the_running_one(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pushes: list[list[str]] = []
    real = netverb.run_network_verb

    def spy(argv: list[str], **kw: object) -> netverb.Report:
        if 'push' in argv:
            pushes.append(argv)
        return real(argv, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(netverb, 'run_network_verb', spy)
    joined: list[str | None] = []
    with held(clone / '.git' / 'task.publish.lock') as running:  # a publisher is mid-push
        assert running
        monkeypatch.setattr(taskpublish, '_spawn', lambda root: joined.append(taskpublish.drain(root)))
        for name in ('x.md', 'y.md', 'z.md'):
            (clone / name).write_text(name, encoding='utf-8')
            commit(clone, f'chore(tasks): {name}', name)
    assert joined == [None, None, None], 'each start joined the running publisher and returned at once'
    assert pushes == [], 'no second publisher pushed'
    assert taskpublish.drain(clone) is None  # the running one re-reads the pending mark after its release
    assert len(pushes) == 1, 'the three commits left in ONE push'
    assert taskpublish.ahead_warning(clone) is None


def test_a_background_failure_is_kept_and_named_by_the_next_verb(clone: Path) -> None:
    _git(clone, 'remote', 'set-url', 'origin', str(clone.parent / 'gone.git'))
    (clone / 'f.md').write_text('f', encoding='utf-8')
    commit(clone, 'chore(tasks): f', 'f.md')
    said = taskpublish.ahead_warning(clone)
    assert said is not None
    assert 'the last background publish failed' in said
    assert taskpublish.door(clone) in said


def test_the_door_joins_a_running_publisher_and_refuses_naming_its_log_past_the_bound(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(taskpublish, 'ledger', lambda: clone)
    monkeypatch.setattr(taskpublish, 'JOIN_WAIT_S', 0.05)
    monkeypatch.setattr(taskpublish, '_sleep', lambda _s: time.sleep(0.01))
    with held(clone / '.git' / 'task.publish.lock') as running:
        assert running
        assert taskpublish.main([]) == 2
    assert taskpublish.main([]) == 0, 'the control: no publisher running, the door publishes'


def test_the_ledger_fetch_names_only_its_own_branch(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """v1: a bare `git fetch origin` of ~700 heads took 20-30 s; the ledger reads one ref."""
    seen: list[list[str]] = []
    real = netverb.run_network_verb
    monkeypatch.setattr(netverb, 'run_network_verb', lambda argv, **kw: seen.append(argv) or real(argv, **kw))
    _local_commit(clone, 'n.md')
    assert taskpublish.publish(clone) is None
    assert taskpublish.refresh(clone) is None
    branch = _git(clone, 'symbolic-ref', '--short', 'HEAD')
    fetches = [argv for argv in seen if 'fetch' in argv]
    assert len(fetches) == 2
    for argv in fetches:
        assert argv[-1] == f'+refs/heads/{branch}:refs/remotes/origin/{branch}'
        assert '--no-tags' in argv


def test_the_queue_fetch_reads_only_matching_heads_and_skips_the_fetch_when_nothing_moved(
    clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v1: ``forge queue`` spent 25.9 of 29.9 s in a whole-remote fetch; it ranks a handful of heads."""
    from dev_lab.dev import forge  # noqa: PLC0415

    other = tmp_path / 'seed'
    subprocess.run([_GIT, 'clone', '-q', str(_origin(clone)), str(other)], check=True)
    for name in ('pr/a/integration', 'pr/a/feature', 'gone/x'):
        _git(other, 'push', '-q', 'origin', f'HEAD:refs/heads/{name}')
    _git(clone, 'update-ref', 'refs/remotes/origin/pr/b/integration', 'HEAD')  # deleted on origin: pruned
    seen: list[list[str]] = []
    real = netverb.run_network_verb
    monkeypatch.setattr(netverb, 'run_network_verb', lambda argv, **kw: seen.append(argv) or real(argv, **kw))
    moved = forge.fetch_matching(clone, ['pr/*/integration'])
    assert moved == ['pr/a/integration', 'pr/b/integration']
    refs = _git(clone, 'for-each-ref', '--format=%(refname)', 'refs/remotes/origin')
    assert 'refs/remotes/origin/pr/a/integration' in refs
    assert 'pr/a/feature' not in refs, 'a head the queue does not rank is never fetched'
    assert 'pr/b/integration' not in refs
    assert not any('fetch' in argv for argv in seen), 'its commit was already here: set without a fetch'
    _local_commit(other, 'new.md')
    _git(other, 'push', '-q', 'origin', 'HEAD:refs/heads/pr/a/integration')
    seen.clear()
    assert forge.fetch_matching(clone, ['pr/*/integration']) == ['pr/a/integration']
    [fetched] = [argv for argv in seen if 'fetch' in argv]
    assert fetched[-1] == '+refs/heads/pr/a/integration:refs/remotes/origin/pr/a/integration'
    assert '--no-tags' in fetched
    seen.clear()
    assert forge.fetch_matching(clone, ['pr/*/integration']) == [], 'the control: nothing moved'
    assert [argv for argv in seen if 'fetch' in argv] == []


def test_the_push_names_a_full_refs_heads_destination(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A bare `<sha>` (or `HEAD`) source with no refs/ destination is refused by git: name `<sha>:refs/heads/<b>`."""
    pushes: list[list[str]] = []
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
        if 'push' in argv:
            pushes.append(argv)
        return real(argv, cwd=cwd, env=env, sleep=sleep, timeout=timeout, deadline=deadline)

    monkeypatch.setattr(netverb, 'run_network_verb', spy)
    _local_commit(clone, 'refspec')
    assert taskpublish.publish(clone) is None
    branch = _git(clone, 'symbolic-ref', '--short', 'HEAD')
    sha = _git(clone, 'rev-parse', 'HEAD')
    assert pushes, 'the control: the publish pushed'
    assert pushes[-1][-1] == f'{sha}:refs/heads/{branch}'
