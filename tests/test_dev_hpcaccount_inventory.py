"""``hpcaccount look --account <user> inventory <path>``: what a directory holds before it is archived or cleaned.

User ruling 2026-11-25: an account is cleaned completely, results of record archived first. A directory may go
without an archive only when every checkout in it is PROVEN pushed -- so the read must be able to say NOT PUSHED:
the planted controls below are a dirty tree, a commit on no remote, a stash, a checkout with no remote and a git
that could not answer.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from _gnu_userland import gnu_path
from lab_commons.hpc.cluster import Runner

from dev_lab.dev.hpcaccount import inventory, look
from dev_lab.dev.hpcaccount.fleet import Target

_SH = shutil.which('sh')
_GIT = shutil.which('git')


def _git(repo: Path, *args: str) -> str:
    env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
           'GIT_COMMITTER_EMAIL': 't@x', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}  # fmt: skip
    assert _GIT is not None, 'no git on PATH'
    done = subprocess.run(
        [_GIT, '-C', str(repo), *args], check=True, capture_output=True, text=True, encoding='utf-8', env=env
    )
    return done.stdout


def _read(home: Path, path: str, first: Path | None = None) -> str:
    """Run the inventory's fixed line in a real POSIX shell, *home* as ``$HOME`` (*first*: a PATH dir before all)."""
    assert _SH is not None, 'no sh on PATH: every runner (Linux, Git for Windows) carries one'
    env = {
        **os.environ,
        'PATH': f'{first.as_posix()}:{gnu_path()}' if first else gnu_path(),
        'HOME': home.as_posix(),
        'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_CONFIG_NOSYSTEM': '1',
    }
    line = inventory.command(path)
    done = subprocess.run([_SH, '-c', line], capture_output=True, text=True, encoding='utf-8', env=env, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A home whose ``work`` holds a pushed checkout, an unpushed one, a remote-less one and plain data."""
    home = tmp_path / 'home'
    origin = tmp_path / 'origin.git'
    work = home / 'work'
    (work / 'data' / 'deep').mkdir(parents=True)
    (work / 'data' / 'deep' / 'result.csv').write_text('1,2\n', encoding='utf-8')
    (work / '.hidden').write_text('x', encoding='utf-8')
    _git(tmp_path, 'init', '--bare', '-q', str(origin))
    for name in ('pushed', 'ahead', 'local'):
        repo = work / 'src' / name
        repo.mkdir(parents=True)
        _git(repo, 'init', '-q', '-b', 'main')
        (repo / 'a.txt').write_text(name, encoding='utf-8')
        (repo / '.gitignore').write_text('out/\n', encoding='utf-8')
        _git(repo, 'add', '.')
        _git(repo, 'commit', '-q', '-m', 'one')
        if name != 'local':
            _git(repo, 'remote', 'add', 'origin', origin.as_posix())
            _git(repo, 'push', '-q', 'origin', f'main:{name}')
    (work / 'src' / 'pushed' / 'out').mkdir()
    (work / 'src' / 'pushed' / 'out' / 'big.bin').write_bytes(b'0' * 10)
    ahead = work / 'src' / 'ahead'
    (ahead / 'b.txt').write_text('b', encoding='utf-8')
    _git(ahead, 'add', '.')
    _git(ahead, 'commit', '-q', '-m', 'not on any remote')
    (ahead / 'a.txt').write_text('dirty', encoding='utf-8')
    return home


@pytest.mark.parametrize(
    'path', ['..', '...', '../etc', '/etc', 'a/../../b', '.a/../b', 'a b', 'x/$(rm -rf ~)', 'a;b', 'a/./b', '-x', '.-x']
)
def test_a_path_that_is_not_home_relative_names_is_refused(path: str) -> None:
    with pytest.raises(ValueError, match=r'^look: '):
        look.command_of('inventory', path, '/root')


def test_inventory_is_a_read_of_look_and_takes_a_path() -> None:
    assert 'inventory' in look.READS
    assert look.command_of('inventory', 'work/src', '/root') == inventory.command('work/src')


def test_the_home_root_and_a_hidden_directory_are_inventoried() -> None:
    """O75: ``inventory`` (or ``inventory .``) reads the home ROOT; a dot-dir (``.cache``) is a name like any other."""
    assert look.command_of('inventory', '', '/root') == look.command_of('inventory', '.', '/root')
    assert look.command_of('inventory', '.', '/root') == inventory.command('.')
    assert look.command_of('inventory', '.cache/uv', '/root') == inventory.command('.cache/uv')


def test_every_inventory_ends_before_the_look_gives_the_account_up() -> None:
    """2026-12-30: a path of 876,000 files outlasted the connection, and the look called the account unreachable."""
    assert look._TIMEOUT_S - inventory.WALL >= 20, 'what it counted before still travels back'
    line = inventory.command('work')
    assert line.startswith(f'timeout {inventory.WALL} ')
    assert 'quota' not in line, 'the quota is the home root'


def _bin(tmp_path: Path, **scripts: str) -> Path:
    """A PATH dir of shell scripts standing in for the account's tools."""
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(exist_ok=True)
    for name, body in scripts.items():
        (bin_dir / name).write_text(f'#!/bin/sh\n{body}\n', encoding='utf-8')
        (bin_dir / name).chmod(0o755)
    return bin_dir


def test_the_home_root_lists_each_entry_then_one_quota_read(home: Path, tmp_path: Path) -> None:
    quota = _bin(tmp_path, quota='echo "Disk quotas for user u1 (uid 1): $*"')
    text = _read(home, '.', quota)
    found = inventory.parse(text)
    assert found.path == home.resolve().as_posix() or found.path.endswith('/home'), found.path
    assert {Path(entry.path).name for entry in found.entries} == {'work'}
    assert found.quota == ['Disk quotas for user u1 (uid 1): -s'], 'quota -s, a FIXED argv'
    rows = inventory.rows(text)
    assert 'quota: Disk quotas for user u1 (uid 1): -s' in rows
    assert not any(row.startswith(inventory.REFUSED) for row in rows)


def test_gpfs_mmlsquota_is_read_when_present(home: Path, tmp_path: Path) -> None:
    tools = _bin(tmp_path, mmlsquota='echo "gpfs home $# args"', quota='echo never')
    assert inventory.parse(_read(home, '.', tools)).quota == ['gpfs home 0 args']


def test_the_home_root_walk_past_its_wall_is_refused_by_name(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(inventory, 'WALL', 1)
    slow = _bin(tmp_path, find='sleep 20', quota='echo q')
    text = _read(home, '.', slow)
    rows = inventory.rows(text)
    assert f'{inventory.REFUSED} the walk ran past 1 s' in '\n'.join(rows), rows
    assert 'quota: q' in rows, 'the quota is read even when the walk ran out'


def test_a_look_whose_walk_ran_past_its_wall_exits_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    grant = SimpleNamespace(user='u1')
    monkeypatch.setattr(look, 'declared_login', lambda _g: '')
    monkeypatch.setattr(look, 'reached_machine', lambda _users: SimpleNamespace(grants=[grant]))
    monkeypatch.setattr(look, 'declared_target', lambda _g, _shell: Target('login1', '/root'))
    said: list[str] = []

    def runner(text: str) -> Callable[..., Runner]:
        return lambda _g, *_a, **_kw: lambda _command, _stdin: text

    assert look.look('u1', 'inventory', say=said.append, connect=runner(''), pin=runner('P\t/h\nX\t120\n')) == 2
    assert said[0] == 'u1@login1: inventory'
    assert said[-1].startswith(inventory.REFUSED), said
    said.clear()
    assert look.look('u1', 'inventory', say=said.append, connect=runner(''), pin=runner('P\t/h\nQ\tq\n')) == 0


def test_the_line_only_reads() -> None:
    line = inventory.command('work')
    assert '--no-optional-locks' in line, 'git status would refresh (write) the index'
    for verb in ('rm ', 'mv ', 'chmod', 'git push', 'git fetch', 'git gc', 'git checkout', 'git reset', 'tee '):
        assert verb not in line, verb
    redirects = line.replace('2>/dev/null', '').replace('2>&1', '').replace('($1 > m)', '')
    assert '>' not in redirects, 'the only redirections are to /dev/null and stderr into stdout (and one awk compare)'


def test_each_entry_is_counted_with_its_files_bytes_and_newest_change(home: Path) -> None:
    entries = inventory.parse(_read(home, 'work')).entries
    names = {Path(entry.path).name: entry for entry in entries}
    assert set(names) == {'data', 'src', '.hidden'}, 'a dot entry is listed too'
    assert names['data'].files == 3, 'data, deep and result.csv: what a file quota counts'
    assert names['data'].bytes >= len('1,2\n'), 'a directory entry adds its own size, which filesystems differ on'
    assert names['data'].newest >= int((home / 'work' / 'data' / 'deep' / 'result.csv').stat().st_mtime)


def test_a_pushed_checkout_is_proven_and_every_other_kind_is_not(home: Path) -> None:
    checkouts = {Path(c.path).name: c for c in inventory.parse(_read(home, 'work')).checkouts}
    assert set(checkouts) == {'pushed', 'ahead', 'local'}
    assert checkouts['pushed'].reasons() == [], checkouts['pushed']
    assert checkouts['pushed'].ignored == ['out/'], 'what git ignores is listed for a person to judge'
    assert any('1 commit(s) on no remote' in r for r in checkouts['ahead'].reasons())
    assert any('changed' in r for r in checkouts['ahead'].reasons())
    assert 'no remote' in checkouts['local'].reasons()


def test_planted_control_a_stash_and_an_unanswering_git_are_not_pushed() -> None:
    text = 'P\t/h/w\nG\t/h/w/r\nR\torigin\thttps://forge/r.git\nS\t0\nU\tfatal: bad revision HEAD\nT\t1\n'
    (checkout,) = inventory.parse(text).checkouts
    assert 'git could not count unpushed commits: fatal: bad revision HEAD' in checkout.reasons()
    assert '1 stash entr(y/ies)' in checkout.reasons()


def test_rows_name_each_verdict_and_an_absent_path() -> None:
    assert inventory.rows('A\t/h/gone\n') == ['inventory: /h/gone does not exist']
    text = (
        'P\t/h/w\nE\t3\t2048\t1764000000\t/h/w/data\nG\t/h/w/r\nR\torigin\thttps://forge/r.git\nS\t0\n'
        'U\t0\nT\t0\nG\t/h/w/q\nS\t2\ns\t M a.txt\ns\t?? new\nU\t0\nT\t0\n'
    )
    rows = inventory.rows(text)
    assert rows[0].startswith('inventory: /h/w -- 1 entr(y/ies), 3 files')
    assert any(row.endswith('/h/w/data') and '2.0K' in row and '2025-11-24' in row for row in rows)
    assert '  /h/w/r: pushed (origin https://forge/r.git)' in rows
    assert '  /h/w/q: NOT PUSHED -- 2 changed or untracked path(s); no remote' in rows
    assert '     M a.txt' in rows, 'a porcelain line is shown as git printed it'


def test_a_commit_only_a_tag_or_an_own_namespace_holds_is_not_pushed(home: Path) -> None:
    """Measured 2026-11-25: an account's work sat on ``refs/r2/solid`` and a detached HEAD, on no branch."""
    pushed = home / 'work' / 'src' / 'pushed'
    for ref in ('refs/tags/kept', 'refs/r2/solid'):
        sha = _git(pushed, 'commit-tree', 'HEAD^{tree}', '-p', 'HEAD', '-m', f'only {ref} holds this').strip()
        _git(pushed, 'update-ref', ref, sha)
    (checkout,) = (c for c in inventory.parse(_read(home, 'work')).checkouts if Path(c.path).name == 'pushed')
    assert '2 commit(s) on no remote' in checkout.reasons(), checkout


def test_the_family_generated_lab_ci_is_never_unpushed_work(home: Path) -> None:
    """Measured 2026-11-30: every run tree holds an untracked ``.lab-ci/`` the family writes: each read NOT PUSHED."""
    pushed = home / 'work' / 'src' / 'pushed'
    (pushed / '.lab-ci').mkdir()
    (pushed / '.lab-ci' / 'env.sh').write_text('export X=1\n', encoding='utf-8')
    (checkout,) = (c for c in inventory.parse(_read(home, 'work')).checkouts if Path(c.path).name == 'pushed')
    assert checkout.reasons() == [], checkout
    (pushed / 'notes.txt').write_text('mine', encoding='utf-8')
    (checkout,) = (c for c in inventory.parse(_read(home, 'work')).checkouts if Path(c.path).name == 'pushed')
    assert checkout.reasons() == ['1 changed or untracked path(s)'], 'PLANTED CONTROL: a real untracked file counts'


def test_a_job_read_without_its_id_names_the_job_door() -> None:
    """every-wall-teaches: `look job` without an id names `job <job id or name>`, never a false 'no other read'."""
    with pytest.raises(ValueError, match=r'job takes one job id or name \(job <job id or name>\)'):
        look.command_of('job', '', '/root')
