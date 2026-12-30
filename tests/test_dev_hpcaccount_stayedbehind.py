"""A deploy that leaves a declared repo behind its target reports FAILURE for that account, never success.

Measured 2026-12-03 (ezxmw9): ``deploy-fleet --at-integration`` of dev-lab a78b983a reported success while the
account's ``<root>/repos/dev-lab`` stayed at eaa49481 and its serve kept importing the old code. Every git the
account runs is a stub here; the transport is a fake that runs the composed line in bash.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import IO, Any

from lab_commons.hpc.grants import Grant

from dev_lab.dev.hpcaccount._fleet_kit import move_kit
from dev_lab.dev.hpcaccount.fleet import ConfigSource, Target, checkouts_of, deploy_fleet, repo_dir
from dev_lab.dev.hpcaccount.stayedbehind import left_behind, settled

_GRANT = Grant(user='alice', hosts=('login02.example',), slurm_account='acct', cluster_name='c1')
_OLD, _NEW = 'e' * 40, 'a' * 40
_URL = 'https://forge.example/team/dev-lab.git'


def _bash() -> str:
    bash = shutil.which('bash')
    assert bash, 'the check runs in bash on the account'
    return bash


def _account(tmp_path: Path, *, head: str, tip: str, origin: str = _URL) -> tuple[Target, dict[str, str]]:
    """A fake account: its checkout's HEAD is *head*, ``ls-remote`` answers *tip*; git is a stub on PATH."""
    root = (tmp_path / 'root').as_posix()
    target = Target('login02.example', root, repos=(('dev-lab', _URL, 'integrate/main'),))
    stubs = tmp_path / 'stubs'
    stubs.mkdir(parents=True)
    git = (
        '#!/bin/sh\n'
        f'case "$*" in\n'
        f'  *rev-parse*) echo {head} ;;\n'
        f'  *get-url*) echo {origin} ;;\n'
        f'  *ls-remote*) [ -n "{tip}" ] && printf "%s\\trefs/heads/integrate/main\\n" {tip} ;;\n'
        'esac\n'
    )
    (stubs / 'git').write_text(git, encoding='utf-8', newline='\n')
    (stubs / 'git').chmod(0o755)
    unix = subprocess.run(
        [_bash(), '-c', f'cygpath -u {stubs.as_posix()!r} 2>/dev/null || echo {stubs.as_posix()!r}'],
        capture_output=True, text=True, encoding='utf-8', check=True,
    ).stdout.strip()  # fmt: skip
    return target, {**os.environ, 'STUBS': unix}


def _run(line: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    script = f'export PATH="$STUBS:$PATH"; {line}'
    return subprocess.run(
        [_bash(), '-c', script], capture_output=True, text=True, encoding='utf-8', env=env, check=False
    )


def test_a_repo_left_behind_its_target_fails_naming_repo_head_target_why_and_door(tmp_path: Path) -> None:
    """The check names the repo, its HEAD, the target, why it may have stayed, and the door; exit non-zero.

    PLANTED CONTROL: the checkout at the tip passes and says so.
    """
    target, env = _account(tmp_path / 'red', head=_OLD, tip=_NEW)
    done = _run(left_behind(_GRANT, target.root, checkouts_of(target)), env)
    assert done.returncode != 0, done.stdout
    said = done.stdout
    assert 'BEHIND' in said
    assert 'dev-lab' in said
    assert str(repo_dir(target, 'dev-lab')) in said
    assert _OLD in said
    assert _NEW in said
    assert 'integrate/main' in said
    assert 'tick.lock' in said, 'why: a live tick holding the lock is named'
    assert 'deploy-fleet --account alice' in said, 'the door'
    target, env = _account(tmp_path / 'green', head=_NEW, tip=_NEW)
    done = _run(left_behind(_GRANT, target.root, checkouts_of(target)), env)
    assert done.returncode == 0, done.stdout
    assert 'BEHIND' not in done.stdout


def test_an_origin_that_is_not_the_declared_url_is_named(tmp_path: Path) -> None:
    """A checkout whose origin is another url fetched a tip the declared url does not hold: said by name."""
    target, env = _account(tmp_path, head=_OLD, tip=_NEW, origin='https://mirror.example/dev-lab.git')
    said = _run(left_behind(_GRANT, target.root, checkouts_of(target)), env).stdout
    assert 'mirror.example' in said


def test_a_tip_that_cannot_be_read_is_a_failure_never_a_pass(tmp_path: Path) -> None:
    """``ls-remote`` naming no tip leaves the checkout unjudged: a failure, by name."""
    target, env = _account(tmp_path, head=_OLD, tip='')
    done = _run(left_behind(_GRANT, target.root, checkouts_of(target)), env)
    assert done.returncode != 0
    assert 'UNVERIFIED' in done.stdout


def test_the_check_fails_a_deploy_that_exited_0_and_keeps_a_deploys_own_failure(tmp_path: Path) -> None:
    """:func:`settled`: the deploy's own non-zero status stands; a 0 with a repo behind becomes non-zero."""
    target, env = _account(tmp_path / 'red', head=_OLD, tip=_NEW)
    assert _run(settled('true', _GRANT, target.root, checkouts_of(target)), env).returncode != 0
    assert _run(settled('( exit 5 )', _GRANT, target.root, checkouts_of(target)), env).returncode == 5
    target, env = _account(tmp_path / 'green', head=_NEW, tip=_NEW)
    assert _run(settled('true', _GRANT, target.root, checkouts_of(target)), env).returncode == 0
    assert _run(settled('( exit 5 )', _GRANT, target.root, checkouts_of(target)), env).returncode == 5


def test_deploy_fleet_reports_failure_for_the_account_left_behind(tmp_path: Path) -> None:
    """Through a FAKE TRANSPORT running the composed line's check: the account's outcome is a failure, said.

    PLANTED CONTROL: the same account at its tip exits 0.
    """
    for name, head, code in (('red', _OLD, 1), ('green', _NEW, 0)):
        here = tmp_path / name
        target, env = _account(here, head=head, tip=_NEW)

        def launch(_dest: str, command: str, log: IO[Any], target: Target = target, env: dict[str, str] = env) -> int:
            assert left_behind(_GRANT, target.root, checkouts_of(target)) in command, (
                'the deploy line ends with the check'
            )
            done = _run(settled('true', _GRANT, target.root, checkouts_of(target)), env)
            log.write(done.stdout)
            return done.returncode

        said: list[str] = []
        layer = here / 'source'
        (layer / 'hosts').mkdir(parents=True)
        (layer / 'family.toml').write_text('[[hpc.grant]]\ncluster = "c1"\nuser = "alice"\n', encoding='utf-8')
        rows = '\n'.join(f'  {{ name = "{n}", url = "{u}", ref = "{r}" }},' for n, u, r in target.repos)
        (layer / 'hosts' / 'c1-alice.toml').write_text(
            f'[deploy]\nhost = "login02.example"\nroot = "{target.root}"\nrepos = [\n{rows}\n]\n', encoding='utf-8'
        )
        source = ConfigSource(layer, 'https://forge.example/team/config-source.git')
        rc = deploy_fleet(
            (_GRANT,), ('alice',), home=here, source=source, dry_run=False, say=said.append, launch=launch,
            nap=lambda _s: None,
        )  # fmt: skip
        assert rc == code, said
        reported = [line for line in said if 'started' not in line]  # the started line quotes the command itself
        assert any('] BEHIND --' in line for line in reported) is (code != 0), said


def test_a_kit_move_refused_by_a_held_tick_lock_says_so_and_fails(tmp_path: Path) -> None:
    """The kit's move waits a bound shorter than the tick wall, naming the holder's pid; still held, it fails, said.

    PLANTED CONTROL: any other failure of the move is said as a failed move, not as a held lock.
    """
    for status, said, absent in ((75, 'held past 10 min by pid 99999999 (', 'exited 75'), (1, 'exited 1', 'held past')):
        here = tmp_path / str(status)
        target, env = _account(here, head=_OLD, tip=_NEW)
        target = replace(target, tick_wall=30 * 60)  # the layer's [schedule] tick_wall = "30 min"
        kit = repo_dir(target, 'dev-lab')
        Path(str(kit)).mkdir(parents=True)
        serve = Path(target.root) / 'serve'
        serve.mkdir()
        # a pid past every system's largest: 4242 lived on a macOS runner (2026-12-30)
        holder = {'pid': 99999999, 'created': None, 'since': '2026-12-03T10:00:00+00:00', 'wall_s': 1800.0, 'repo': 'x'}
        (serve / 'tick.lock.holder').write_text(json.dumps(holder), encoding='utf-8')
        stubs = here / 'stubs'
        flock = f'#!/bin/sh\necho "flock $*" >> "$STUBS/flock.argv"\nexit {status}\n'
        (stubs / 'flock').write_text(flock, encoding='utf-8', newline='\n')
        (stubs / 'flock').chmod(0o755)
        line = move_kit(_GRANT, target, kit, 'integrate/main')
        done = _run(line.replace('export PATH="$HOME/.local/bin:$PATH" ', 'export '), env)
        assert done.returncode == status, done.stdout + done.stderr
        assert (
            '[deploy] alice: waiting for tick.lock held by pid 99999999 (no live process) '
            'since 2026-12-03T10:00:00+00:00, up to 10 min' in done.stdout
        ), done.stdout
        assert 'since 2026-12-03T10:00:00+00:00; the deploy below fails as BEHIND' in done.stdout or status != 75
        assert f'-E 75 -w {10 * 60} ' in (stubs / 'flock.argv').read_text(encoding='utf-8')
        assert 'kit NOT moved' in done.stdout
        assert said in done.stdout
        assert absent not in done.stdout
