"""PROMOTE OR DISCARD: each scratch entry's suggested class, and the per-entry ``discard <entry> --as <reason>`` door.

Details: docs-src/dev/refusals.md#recursive-delete.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
from lab_commons import hostenv, launch

from dev_lab.dev import _scratch_objects, _scratch_verdict, scratchorphans
from dev_lab.dev._scratch_verdict import REASONS, misfits, suggest
from dev_lab.dev.hpcaccount.session import INTEGRATOR
from dev_lab.dev.scratch import SCRATCH_README, main
from dev_lab.dev.scratchcensus import census

SESSION_ENV = 'CLAUDE_CODE_SESSION_ID'


@pytest.fixture(autouse=True)
def machine_home(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(hostenv.HOME_ENV, str(tmp_path / 'home'))
    monkeypatch.setenv(SESSION_ENV, 'this-session')
    monkeypatch.setattr(
        scratchorphans, 'held', lambda session: frozenset({INTEGRATOR}) if session == 'boss' else frozenset()
    )


def _repo(root) -> None:
    launch.run(['git', 'init', '-q', str(root)], check=True)
    (root / 'layout.toml').write_text('', encoding='utf-8')
    (root / 'scratch').mkdir()
    (root / 'scratch' / SCRATCH_README).write_text('anchor\n', encoding='utf-8')
    launch.run(['git', '-C', str(root), 'add', 'layout.toml', 'scratch'], check=True)


def _plant(root, rel: str, text: str = 'x\n') -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _run(argv: list[str], root, session: str = 'this-session', claim: str = '') -> int:
    payload = {'session_id': session, 'cwd': str(root), 'tool_input': {'file_path': str(root / claim)}}
    return main(argv, stdin=io.StringIO(json.dumps(payload)))


@pytest.mark.parametrize(
    ('files', 'suggested'),
    [
        (['__pycache__/a.cpython-314.pyc'], 'discard:pycache'),
        (['run.out', 'run.err'], 'discard:run-output'),
        (['pr-1234.json', 'checks-99.txt'], 'discard:regenerable-forge-dump'),
        ([], 'discard:empty'),
        (['probe.py', 'data.csv'], 'promote-src'),
        (['notes.md'], 'promote-memory'),
        (['figure.png'], 'promote-memory'),
        (['bench.jsonl'], 'promote-log'),
    ],
)
def test_each_entry_gets_a_suggested_class_from_its_content(tmp_path, files, suggested) -> None:
    (tmp_path / 'entry').mkdir()
    for rel in files:
        _plant(tmp_path, f'entry/{rel}')
    assert suggest(tmp_path / 'entry') == suggested


def test_discard_names_one_entry_and_its_reason_and_judges_derived_classes(tmp_path, monkeypatch, capsys) -> None:
    """2026-12-08: the bulk ``clear --yes`` was refused by the auto-mode classifier; each discard is now explicit."""
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/cache/__pycache__/a.pyc')
    _plant(tmp_path, 'scratch/mixed/__pycache__/a.pyc')
    _plant(tmp_path, 'scratch/mixed/keep.py')
    old = time.time() - 7200
    for path in (tmp_path / 'scratch').rglob('*'):
        os.utime(path, (old, old))
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/cache']) == 2  # PLANTED CONTROL: no reason, nothing deleted
    assert '--as' in capsys.readouterr().out
    assert (tmp_path / 'scratch/cache').exists()
    assert main(['discard', 'scratch/mixed', '--as', 'pycache']) == 2  # PLANTED CONTROL: content contradicts it
    assert 'keep.py' in capsys.readouterr().out
    assert (tmp_path / 'scratch/mixed/keep.py').exists()
    assert main(['discard', 'scratch/cache', 'scratch/mixed', '--as', 'pycache']) == 2  # one entry per discard
    assert main(['discard', 'scratch/cache', '--as', 'nonsense']) == 2
    capsys.readouterr()
    assert main(['discard', 'scratch/cache', '--as', 'pycache']) == 0
    assert 'discarded scratch/cache (pycache)' in capsys.readouterr().out
    assert not (tmp_path / 'scratch/cache').exists()
    assert main(['discard', 'scratch/mixed', '--as', 'empty']) == 2  # PLANTED CONTROL: it holds files
    assert main(['discard', 'scratch/mixed', '--as', 'promoted']) == 0
    assert set(REASONS) == {
        'pycache',
        'build-cache',
        'regenerable-forge-dump',
        'run-output',
        'empty',
        'landed',
        'spent-helper',
        'regenerable',
        'repro-repo',
        'dependency-clone',
        'promoted',
    }


def test_a_spent_helper_is_discarded_and_owned_shaped_work_is_refused(tmp_path, monkeypatch, capsys) -> None:
    """2026-12-09: a one-off script for a finished step had no discard reason; a src-shaped module still refuses."""
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/probe.py')
    _plant(tmp_path, 'scratch/notes/plan.md')
    _plant(tmp_path, 'scratch/notes/__pycache__/x.pyc')
    _plant(tmp_path, 'scratch/pkg/__init__.py')
    _plant(tmp_path, 'scratch/pkg/core.py')
    _plant(tmp_path, 'scratch/pkg/test_core.py')
    old = time.time() - 7200
    for path in (tmp_path / 'scratch').rglob('*'):
        os.utime(path, (old, old))
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/pkg', '--as', 'spent-helper']) == 2  # PLANTED CONTROL: a module with tests
    said = capsys.readouterr().out
    assert 'test_core.py' in said
    assert '__init__.py' in said
    assert (tmp_path / 'scratch/pkg').exists()
    assert main(['discard', 'scratch/probe.py', '--as', 'spent-helper']) == 0
    assert 'discarded scratch/probe.py (spent-helper)' in capsys.readouterr().out
    assert main(['discard', 'scratch/notes', '--as', 'spent-helper']) == 0
    assert not (tmp_path / 'scratch/probe.py').exists()
    assert not (tmp_path / 'scratch/notes').exists()


def test_regenerable_output_is_discarded_and_code_is_refused_naming_the_promote_door(
    tmp_path, monkeypatch, capsys
) -> None:
    """2026-12-10: a checker's report at named SHAs had no discard reason; code under it still refuses."""
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/rat_main.txt')
    _plant(tmp_path, 'scratch/probe/diff.py')
    old = time.time() - 7200
    for path in (tmp_path / 'scratch').rglob('*'):
        os.utime(path, (old, old))
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/probe', '--as', 'regenerable']) == 2  # PLANTED CONTROL: code is work
    said = capsys.readouterr().out
    assert 'diff.py' in said
    assert 'regenerable' in said
    assert '--as promoted' in said
    assert main(['discard', 'scratch/probe', '--as', 'nonsense']) == 2
    assert '--as promoted' in capsys.readouterr().out
    assert main(['discard', 'rat_main.txt', '--as', 'regenerable']) == 0
    assert not (tmp_path / 'scratch/rat_main.txt').exists()


def test_the_refusal_and_the_stop_name_the_spent_helper_reason(tmp_path, monkeypatch, capsys) -> None:
    _repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/x', '--as', 'nonsense']) == 2
    assert 'spent-helper' in capsys.readouterr().out
    assert _run(['claim', 'write'], tmp_path, claim='scratch/probe.py') == 0
    _plant(tmp_path, 'scratch/probe.py')
    assert _run(['stop'], tmp_path) == 0
    reason = json.loads(capsys.readouterr().out)['reason']
    assert 'dev_lab.dev.scratch discard scratch/probe.py --as spent-helper' in reason


def test_the_stop_names_each_own_entry_with_its_class_and_door(tmp_path, capsys) -> None:
    _repo(tmp_path)
    assert _run(['claim', 'write'], tmp_path, claim='scratch/probe.py') == 0
    _plant(tmp_path, 'scratch/probe.py')
    assert _run(['claim', 'write'], tmp_path, claim='scratch/__pycache__/x.pyc') == 0
    _plant(tmp_path, 'scratch/__pycache__/x.pyc')
    assert _run(['stop'], tmp_path) == 0
    reason = json.loads(capsys.readouterr().out)['reason']
    assert 'scratch/probe.py: promote-src: move its content to src/ with tests' in reason
    assert 'dev_lab.dev.scratch discard scratch/__pycache__ --as pycache' in reason
    assert 'clear' not in reason
    assert 'keep' not in reason


def test_the_integrator_report_names_each_orphan_with_its_class_and_door(tmp_path, capsys) -> None:
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/old.out')
    old = time.time() - 7200
    os.utime(tmp_path / 'scratch/old.out', (old, old))
    payload = {'session_id': 'boss', 'cwd': str(tmp_path)}
    assert scratchorphans.main([], stdin=io.StringIO(json.dumps(payload))) == 0
    said = json.loads(capsys.readouterr().out)['systemMessage']
    assert 'dev_lab.dev.scratch discard scratch/old.out --as run-output' in said
    assert 'clear' not in said


def test_the_census_suggests_each_entry_its_exit(tmp_path) -> None:
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/__pycache__/a.pyc')
    _plant(tmp_path, 'scratch/probe.py')
    assert {one.rel: one.suggested for one in census(tmp_path)} == {
        'scratch/__pycache__': 'discard:pycache',
        'scratch/probe.py': 'promote-src',
    }


def _git(*args: str) -> None:
    launch.run(['git', *args], check=True)


def _repro(path) -> None:
    _git('init', '-q', str(path))
    _plant(path.parent.parent, f'scratch/{path.name}/test_fixture.py')
    _git('-C', str(path), 'add', 'test_fixture.py')
    _git('-C', str(path), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'repro')


def test_a_spent_repro_repo_is_discarded_and_one_with_a_remote_or_stash_is_refused(
    tmp_path, monkeypatch, capsys
) -> None:
    """2026-12-11: a throwaway repo an agent built to reproduce a test had no honest discard reason."""
    _repo(tmp_path)
    for name in ('spent', 'remoted', 'stashed', 'plain', 'tracking'):
        if name != 'plain':
            _repro(tmp_path / 'scratch' / name)
    _plant(tmp_path, 'scratch/plain/probe.py')
    _git('-C', str(tmp_path / 'scratch/tracking'), 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    _plant(tmp_path, 'scratch/halfbuilt/.git/objects/0a/0b86ed')  # a .git that git does not recognize
    _git('-C', str(tmp_path / 'scratch/remoted'), 'remote', 'add', 'origin', str(tmp_path))
    _plant(tmp_path, 'scratch/stashed/test_fixture.py', 'changed\n')
    _git('-C', str(tmp_path / 'scratch/stashed'), '-c', 'user.name=t', '-c', 'user.email=t@t', 'stash', '-q')
    old = time.time() - 7200
    for path in (tmp_path / 'scratch').rglob('*'):
        os.utime(path, (old, old))
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/remoted', '--as', 'repro-repo']) == 2  # PLANTED CONTROL: it has a remote
    assert 'remote' in capsys.readouterr().out
    assert main(['discard', 'scratch/stashed', '--as', 'repro-repo']) == 2  # PLANTED CONTROL: it holds a stash
    assert 'stash' in capsys.readouterr().out
    assert main(['discard', 'scratch/plain', '--as', 'repro-repo']) == 2  # PLANTED CONTROL: not a git repo
    assert 'not its own git repo' in capsys.readouterr().out
    assert main(['discard', 'scratch/spent', '--as', 'spent-helper']) == 2  # its .git still refuses spent-helper
    capsys.readouterr()
    assert main(['discard', 'scratch/spent', '--as', 'repro-repo']) == 0
    assert 'discarded scratch/spent (repro-repo)' in capsys.readouterr().out
    assert not (tmp_path / 'scratch/spent').exists()
    assert (tmp_path / 'scratch/remoted').exists()
    assert main(['discard', 'scratch/tracking', '--as', 'repro-repo']) == 0  # simulated remote: no remote configured
    assert main(['discard', 'scratch/halfbuilt', '--as', 'repro-repo']) == 0  # no repository: nothing to lose
    assert not (tmp_path / 'scratch/tracking').exists()
    assert not (tmp_path / 'scratch/halfbuilt').exists()
    assert (tmp_path / 'scratch/stashed').exists()


def _commit(root, rel: str, text: str) -> None:
    _plant(root, rel, text)
    _git('-C', str(root), 'add', rel)
    _git('-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', rel)


def _aged(root) -> None:
    old = time.time() - 7200
    for path in (root / 'scratch').rglob('*'):
        os.utime(path, (old, old))


def test_each_misfit_names_what_the_reason_requires_and_why_each_file_fails_it(tmp_path, monkeypatch, capsys) -> None:
    """#2001: every reason answered only 'does not fit: it holds <path>', naming neither the need nor the cause."""
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/mixed/pyproject.toml', '[project]\nname = "never-committed"\n')
    _plant(tmp_path, 'scratch/mixed/resolve.py', 'print(1)\n')
    _aged(tmp_path)
    monkeypatch.chdir(tmp_path)
    for reason in ('spent-helper', 'regenerable', 'pycache', 'run-output', 'empty'):
        assert main(['discard', 'scratch/mixed', '--as', reason]) == 2
        said = capsys.readouterr().out
        assert f'--as {reason} requires {REASONS[reason]}' in said, said
    assert main(['discard', 'scratch/mixed', '--as', 'regenerable']) == 2
    said = capsys.readouterr().out
    assert 'mixed/resolve.py (code, and its content matches no git object of a known repo)' in said, said
    assert main(['discard', 'scratch/mixed', '--as', 'spent-helper']) == 2
    assert 'mixed/pyproject.toml (a test, package or project manifest: owned-shaped work)' in capsys.readouterr().out
    assert (tmp_path / 'scratch/mixed/resolve.py').exists()


def test_a_snapshot_of_a_known_repos_tracked_files_is_regenerable_and_an_edited_one_is_not(
    tmp_path, monkeypatch, capsys
) -> None:
    """#2001: a before-snapshot of a sibling repo's tracked files fit no reason; git holds every file."""
    _repo(tmp_path)
    sibling = tmp_path / 'sibling'
    _git('init', '-q', str(sibling))
    files = {'family.toml': 'x = 1\n', 'hosts/a.toml': 'h = 2\n', 'pyproject.toml': '[project]\nname = "s"\n'}
    for rel, text in files.items():
        _plant(sibling, rel, text)
    _git('-C', str(sibling), 'add', '.')
    _git('-C', str(sibling), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'seed')
    for rel, text in files.items():
        _plant(tmp_path, f'scratch/before/{rel}', text)
        _plant(tmp_path, f'scratch/edited/{rel}', text)
    _plant(tmp_path, 'scratch/before/resolve.py', 'print(1)\n')
    _plant(tmp_path, 'scratch/edited/pyproject.toml', '[project]\nname = "changed"\n')
    _aged(tmp_path)
    monkeypatch.setattr(_scratch_objects.home, 'repos', lambda: {'sibling': sibling})
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/edited', '--as', 'regenerable']) == 2  # PLANTED CONTROL: an edited copy
    assert 'edited/pyproject.toml' in capsys.readouterr().out
    assert main(['discard', 'scratch/before', '--as', 'regenerable']) == 2  # its spent resolver is no git object
    said = capsys.readouterr().out
    assert 'before/resolve.py' in said
    assert 'before/pyproject.toml' not in said
    assert main(['discard', 'scratch/before/resolve.py', '--as', 'spent-helper']) == 0
    _aged(tmp_path)  # the file's removal touched the entry; it was made long ago
    assert main(['discard', 'scratch/before', '--as', 'regenerable']) == 0
    assert not (tmp_path / 'scratch/before').exists()
    assert (tmp_path / 'scratch/edited').exists()


def test_a_file_no_clone_holds_is_asked_of_no_remote(tmp_path, monkeypatch) -> None:
    """A treeless sibling names a promisor remote: git asked it for every unheld scratch file, and verify hung on it."""
    _repo(tmp_path)
    sibling, asked = tmp_path / 'sibling', tmp_path / 'asked'
    _git('init', '-q', str(sibling))
    for key, value in {
        'core.repositoryformatversion': '1', 'extensions.partialclone': 'far', 'remote.far.promisor': 'true',
        'remote.far.url': f'ext::sh -c "echo >{asked.as_posix()}"', 'protocol.ext.allow': 'always',
    }.items():  # fmt: skip
        _git('-C', str(sibling), 'config', key, value)
    _plant(tmp_path, 'scratch/note.txt', 'held by nobody\n')
    entry = tmp_path / 'scratch/note.txt'
    monkeypatch.setattr(_scratch_objects.home, 'repos', lambda: {'sibling': sibling})
    monkeypatch.chdir(tmp_path)
    assert _scratch_objects.known(entry, [entry]) == frozenset()
    assert not asked.exists()


def test_a_linked_worktree_in_scratch_is_refused_naming_the_worktree_removal_door(
    tmp_path, monkeypatch, capsys
) -> None:
    """#2001: a session's detached baseline tree under scratch fit no discard reason and named no door."""
    _repo(tmp_path)
    _git('-C', str(tmp_path), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'seed')
    _git('-C', str(tmp_path), 'worktree', 'add', '-q', '--detach', str(tmp_path / 'scratch' / 'base'), 'HEAD')
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/base', '--as', 'promoted']) == 2
    said = capsys.readouterr().out
    assert 'a linked worktree' in said, said
    assert '-m dev_lab.dev.worktrees --remove base' in said, said
    assert (tmp_path / 'scratch/base/layout.toml').exists()


def _upstream(tmp_path, name: str) -> object:
    """A local bare repo standing in for a third-party upstream (no network)."""
    work = tmp_path / 'up' / name
    _git('init', '-q', str(work))
    (work / 'lib.lean').write_text('x\n', encoding='utf-8')
    _git('-C', str(work), 'add', 'lib.lean')
    _git('-C', str(work), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'upstream')
    bare = tmp_path / 'up' / f'{name}.git'
    _git('clone', '-q', '--bare', str(work), str(bare))
    return bare


def test_a_pristine_dependency_clone_is_discarded_and_one_holding_work_or_this_repo_is_refused(
    tmp_path, monkeypatch, capsys
) -> None:
    """2026-12-12: an aborted build-tool fetch left upstream clones in scratch that no discard reason admitted."""
    _repo(tmp_path)
    _git('-C', str(tmp_path), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'base')
    upstream = _upstream(tmp_path, 'mathlib')
    for name in ('pristine', 'unpushed', 'untracked'):
        _git('clone', '-q', str(upstream), str(tmp_path / 'scratch' / name))
    _git('clone', '-q', str(tmp_path), str(tmp_path / 'scratch' / 'ours'))
    _plant(tmp_path, 'scratch/unpushed/work.lean')
    _git('-C', str(tmp_path / 'scratch/unpushed'), 'add', 'work.lean')
    _git('-C', str(tmp_path / 'scratch/unpushed'), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'w')
    _plant(tmp_path, 'scratch/untracked/new.lean')
    _plant(tmp_path, 'scratch/plain/probe.py')
    _aged(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/ours', '--as', 'dependency-clone']) == 2  # PLANTED CONTROL: a clone of this repo
    assert 'clone of this repository' in capsys.readouterr().out
    assert main(['discard', 'scratch/unpushed', '--as', 'dependency-clone']) == 2  # PLANTED CONTROL: unpushed commit
    assert 'not on its remote' in capsys.readouterr().out
    assert main(['discard', 'scratch/untracked', '--as', 'dependency-clone']) == 2  # PLANTED CONTROL: untracked file
    assert 'untracked or modified' in capsys.readouterr().out
    assert main(['discard', 'scratch/plain', '--as', 'dependency-clone']) == 2  # PLANTED CONTROL: not a git repo
    assert 'not its own git repo' in capsys.readouterr().out
    assert main(['discard', 'scratch/pristine', '--as', 'repro-repo']) == 2  # its origin still refuses repro-repo
    capsys.readouterr()
    assert main(['discard', 'scratch/pristine', '--as', 'dependency-clone']) == 0
    assert 'discarded scratch/pristine (dependency-clone)' in capsys.readouterr().out
    assert not (tmp_path / 'scratch/pristine').exists()
    for kept in ('ours', 'unpushed', 'untracked', 'plain'):
        assert (tmp_path / 'scratch' / kept).exists()


def test_a_copy_named_by_a_relative_path_is_regenerable_and_its_door_says_so(tmp_path, monkeypatch) -> None:
    """A seat's spent source snapshot, named relatively (scratch/<copy>), fits regenerable; an edited copy does not."""
    _repo(tmp_path)
    _plant(tmp_path, 'src/pkg/mod.py', 'print(1)\n')
    _git('-C', str(tmp_path), 'add', 'src')
    _git('-C', str(tmp_path), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'seed')
    _plant(tmp_path, 'scratch/snap/base/src/pkg/mod.py', 'print(1)\n')
    _plant(tmp_path, 'scratch/edited/base/src/pkg/mod.py', 'print(2)\n')
    monkeypatch.setattr(_scratch_objects.home, 'repos', dict)
    monkeypatch.chdir(tmp_path)
    assert _scratch_verdict.misfits(Path('scratch/snap'), 'regenerable') == []
    assert _scratch_verdict.misfits(Path('scratch/edited'), 'regenerable')  # PLANTED CONTROL: an edited copy
    assert '--as regenerable' in _scratch_verdict.copy_door('scratch/snap', Path('scratch/snap'), deep=False)
    assert '--as regenerable' not in _scratch_verdict.copy_door('scratch/edited', Path('scratch/edited'), deep=False)


def test_a_zero_byte_file_is_discarded_as_empty_and_a_file_with_bytes_is_not(tmp_path, monkeypatch, capsys) -> None:
    """2026-12-13: a zero-byte file fitted no reason; ``empty`` now admits it, and still refuses a byte."""
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/blank.txt', '')
    _plant(tmp_path, 'scratch/one.txt', 'x')
    _aged(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/one.txt', '--as', 'empty']) == 2  # PLANTED CONTROL: it holds a byte
    assert 'one.txt' in capsys.readouterr().out
    assert main(['discard', 'scratch/blank.txt', '--as', 'empty']) == 0
    assert not (tmp_path / 'scratch/blank.txt').exists()
    assert (tmp_path / 'scratch/one.txt').exists()


def test_landed_copies_are_discarded_only_on_the_tools_own_proof(tmp_path, monkeypatch, capsys) -> None:
    """2026-12-13 (user: a seat discards its own spent leftovers): merge-union copies had no reason.

    ``landed`` admits an entry only when every file hashes to a blob in HEAD's history -- an OLDER state
    counts -- beside agent-written helpers; the refusal names the exact file that fails the proof.
    """
    _repo(tmp_path)
    _commit(tmp_path, 'src/a.py', 'old state\n')
    _commit(tmp_path, 'src/a.py', 'landed state\n')
    _plant(tmp_path, 'scratch/union/a.ours.py', 'old state\n')
    _plant(tmp_path, 'scratch/union/a.theirs.py', 'landed state\n')
    _plant(tmp_path, 'scratch/union/fix.sed', 's/a/b/\n')
    _plant(tmp_path, 'scratch/union/run.txt', 'notes\n')
    _plant(tmp_path, 'scratch/mixed/a.py', 'landed state\n')
    _plant(tmp_path, 'scratch/mixed/plan.md', 'unlanded thought\n')
    _plant(tmp_path, 'scratch/helpers/fix.py', 'print(1)\n')
    _plant(tmp_path, 'scratch/copy.py', 'old state\n')
    _plant(tmp_path, 'scratch/stray.py', 'never committed\n')
    _aged(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/mixed', '--as', 'landed']) == 2  # PLANTED CONTROL: a file not in history
    said = capsys.readouterr().out
    assert 'mixed/plan.md (byte-identical to no blob' in said
    assert 'mixed/a.py' not in said
    assert main(['discard', 'scratch/helpers', '--as', 'landed']) == 2  # PLANTED CONTROL: helpers beside no copy
    assert 'helpers/fix.py' in capsys.readouterr().out
    assert main(['discard', 'scratch/stray.py', '--as', 'landed']) == 2  # PLANTED CONTROL: a lone helper is no copy
    assert main(['discard', 'scratch/union', '--as', 'landed']) == 0
    assert main(['discard', 'scratch/copy.py', '--as', 'landed']) == 0
    assert not (tmp_path / 'scratch/union').exists()
    assert not (tmp_path / 'scratch/copy.py').exists()
    assert (tmp_path / 'scratch/mixed/plan.md').exists()
    assert (tmp_path / 'scratch/helpers/fix.py').exists()
    assert (tmp_path / 'scratch/stray.py').exists()


def test_a_partial_clones_missing_blob_is_answered_locally_through_the_discard_door(
    tmp_path, monkeypatch, capsys
) -> None:
    """2026-12-29: one unheld blob sent a blobless clone to its unreachable promisor, and the door stood silent."""
    _repo(tmp_path)
    upstream, sibling, asked = tmp_path / 'upstream', tmp_path / 'sibling', tmp_path / 'asked'
    _git('init', '-q', str(upstream))
    _plant(upstream, 'gone.py', 'print("only upstream")\n')
    _git('-C', str(upstream), 'add', '.')
    _git('-C', str(upstream), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'seed')
    _git('-C', str(upstream), 'config', 'uploadpack.allowFilter', 'true')
    _git('clone', '-q', '--no-checkout', '--filter=blob:none', upstream.as_uri(), str(sibling))
    _git('-C', str(sibling), 'config', 'remote.origin.url', f'ext::sh -c "echo >{asked.as_posix()}"')
    _git('-C', str(sibling), 'config', 'protocol.ext.allow', 'always')
    _plant(tmp_path, 'scratch/copy.py', 'print("only upstream")\n')
    monkeypatch.setattr(_scratch_objects.home, 'repos', lambda: {'sibling': sibling})
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/copy.py', '--as', 'regenerable']) == 2
    assert 'matches no git object of a known repo' in capsys.readouterr().out
    assert not asked.exists()


def test_a_repo_that_does_not_answer_is_a_named_refusal_and_nothing_is_deleted(tmp_path, monkeypatch, capsys) -> None:
    """EVERY-WALL-TEACHES: past its bound the probe names the repo and the door; a suggestion goes on without it."""
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/copy.py', 'print(1)\n')
    _plant(tmp_path, 'scratch/report.txt', 'a finished analysis\n')
    real = cast('Callable[..., object]', _scratch_objects.run_bounded)

    def stuck(argv: list[str], **options: object) -> object:
        if 'cat-file' in argv:
            raise subprocess.TimeoutExpired(argv, 1)
        return real(argv, **options)

    monkeypatch.setattr(_scratch_objects, 'run_bounded', stuck)
    monkeypatch.setattr(_scratch_objects.home, 'repos', dict)
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/copy.py', '--as', 'regenerable']) == 2
    said = capsys.readouterr().out
    assert 'did not answer within' in said
    assert str(tmp_path) in said
    assert 'Door: ' in said
    assert (tmp_path / 'scratch/copy.py').exists()
    assert suggest(tmp_path / 'scratch/copy.py') == 'promote-src'
    # a file that fits whatever the repos hold asks them nothing
    assert main(['discard', 'scratch/report.txt', '--as', 'regenerable']) == 0


def test_the_known_repos_are_asked_at_once(tmp_path, monkeypatch) -> None:
    """2026-12-29: fifteen repos asked in turn, a process start each, were most of a 54 s discard."""
    _repo(tmp_path)
    _plant(tmp_path, 'scratch/copy.py', 'print(1)\n')
    names = [f'r{n}' for n in range(5)]
    for name in names:
        (tmp_path / name).mkdir()
    together = threading.Barrier(len(names) + 1, timeout=30)
    real = cast('Callable[..., object]', _scratch_objects.run_bounded)

    def meeting(argv: list[str], **options: object) -> object:
        if 'cat-file' in argv:
            together.wait()  # broken, and so an error, unless every repo is being asked
            return subprocess.CompletedProcess(argv, 0, '', '')
        return real(argv, **options)

    monkeypatch.setattr(_scratch_objects, 'run_bounded', meeting)
    monkeypatch.setattr(_scratch_objects.home, 'repos', lambda: {name: tmp_path / name for name in names})
    entry = tmp_path / 'scratch/copy.py'
    assert _scratch_objects.known(entry, [entry]) == frozenset()


def test_a_repo_whose_work_git_cannot_tell_is_never_discarded_as_a_clone(tmp_path, monkeypatch, capsys) -> None:
    """With no fetch a partial clone's status can fail; a failure is no proof that it holds no work."""
    _repo(tmp_path)
    _git('clone', '-q', str(_upstream(tmp_path, 'lib')), str(tmp_path / 'scratch' / 'lib'))
    _aged(tmp_path)
    real = cast('Callable[..., object]', _scratch_objects.run_bounded)

    def failing(argv: list[str], **options: object) -> object:
        return subprocess.CompletedProcess(argv, 128, '', '') if 'status' in argv else real(argv, **options)

    monkeypatch.setattr(_scratch_objects, 'run_bounded', failing)
    monkeypatch.chdir(tmp_path)
    assert main(['discard', 'scratch/lib', '--as', 'dependency-clone']) == 2
    assert 'what it holds is unknown' in capsys.readouterr().out
    assert (tmp_path / 'scratch/lib').exists()


def test_a_build_cache_is_what_its_tool_tagged(tmp_path: Path) -> None:
    """2026-12-31: 24 GB of Cargo ``target/`` under one scratch had no reason to leave by."""
    entry = tmp_path / 'scratch' / 'probe'
    (entry / 'target' / 'debug').mkdir(parents=True)
    (entry / 'target' / 'debug' / 'lib.rlib').write_bytes(b'x')
    assert misfits(entry, 'build-cache'), 'PLANTED CONTROL: a directory of that name alone proves nothing'
    tagged = tmp_path / 'scratch' / 'tagged'
    (tagged / 'target' / 'debug').mkdir(parents=True)
    (tagged / 'target' / 'debug' / 'lib.rlib').write_bytes(b'x')
    (tagged / 'target' / 'CACHEDIR.TAG').write_bytes(b'Signature: 8a477f597d28d172789f06886806bc55\n')
    assert misfits(tagged, 'build-cache') == []
    (tagged / 'main.rs').write_text('fn main() {}', encoding='utf-8')
    assert [one.split(' ')[0] for one in misfits(tagged, 'build-cache')] == ['tagged/main.rs']
