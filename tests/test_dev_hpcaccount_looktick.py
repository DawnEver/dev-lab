"""``look kit`` and ``look log [<pattern>]``: the account's tick side, read-only (D656, inside D254's read-only scope).

``kit`` says where the account's dev-lab kit stands -- branch, HEAD, commits behind its declared ref as the LAST
fetch saw it (it never fetches: a fetch writes refs), that fetch's age, the env key the tick computes, the venv in
use and the last ``[tick] kit dev-lab`` line. ``log <pattern>`` filters the tick log: the pattern crosses to the
account as DATA, one quoted ``grep -E`` word, and is judged here (length, one line, a regex both dialects take)
before anything is reached.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from _gnu_userland import gnu_path

from dev_lab.dev.hpcaccount import look, looktick
from dev_lab.dev.hpcaccount.fleet import Target
from dev_lab.dev.hpcaccount.lookslurm import LOG_LINES
from dev_lab.dev.hpcaccount.lookwords import PATTERN_MAX

ROOT = '/scratch/u1/lab'
_SH = shutil.which('sh')
_GIT = shutil.which('git')
_ENV = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@x',
        'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}  # fmt: skip


def _sh(line: str, home: Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run a built remote line in a real POSIX shell, *home* as ``$HOME``."""
    assert _SH is not None, 'no sh on PATH: every runner (Linux, Git for Windows) carries one'
    env = {**os.environ, **_ENV, 'PATH': gnu_path(), 'HOME': home.as_posix()}
    return subprocess.run([_SH, '-c', line], capture_output=True, text=True, encoding='utf-8', env=env, cwd=cwd,
                          check=False)  # fmt: skip


def _git(repo: Path, *args: str) -> str:
    assert _GIT is not None, 'no git on PATH'
    done = subprocess.run([_GIT, '-C', str(repo), *args], check=True, capture_output=True, text=True,
                          encoding='utf-8', env={**os.environ, **_ENV})  # fmt: skip
    return done.stdout


def _commit(repo: Path, subject: str) -> None:
    (repo / 'a.txt').write_text(subject, encoding='utf-8')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-q', '-m', subject)


def _ran(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    ran: list[str] = []
    monkeypatch.setattr(look, 'declared_login', lambda _g: '')
    monkeypatch.setattr(look, 'reached_machine', lambda _u: SimpleNamespace(grants=[SimpleNamespace(user='u1')]))
    monkeypatch.setattr(look, 'declared_target', lambda _g, _shell: Target('login1', ROOT))
    return ran


def _look(ran: list[str], what: str, arg: str, said: list[str], out: str = '') -> int:
    def runner(command: str, _stdin: str | None) -> str:
        ran.append(command)
        return out

    return look.look('u1', what, arg, say=said.append, connect=lambda _g, **_kw: runner, pin=lambda _g, _h: runner)


# --- look log [<pattern>] -------------------------------------------------------------------------------------------


def test_planted_control_log_without_a_pattern_is_todays_tail() -> None:
    assert look.command_of('log', '', ROOT) == f'tail -n {LOG_LINES} {ROOT}/serve/tick.log'


def test_a_log_pattern_greps_the_tick_log_bounded_to_a_tail_of_the_matches(tmp_path: Path) -> None:
    root = tmp_path / 'lab'
    (root / 'serve').mkdir(parents=True)
    lines = [f'[tick] kit dev-lab not refreshed {n}' if n % 2 else f'[tick] other {n}' for n in range(LOG_LINES * 3)]
    (root / 'serve' / 'tick.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    line = look.command_of('log', 'kit dev-lab', root.as_posix())
    assert line == f"grep -E -- 'kit dev-lab' {root.as_posix()}/serve/tick.log | tail -n {LOG_LINES}"
    shown = _sh(line, tmp_path, tmp_path).stdout.splitlines()
    assert shown == [one for one in lines if 'kit dev-lab' in one][-LOG_LINES:]


@pytest.mark.parametrize('pattern', ['; rm -rf ~', '$(touch pwned)', '`touch pwned`', "x' ; touch pwned ; '"])
def test_a_shell_shaped_pattern_crosses_as_one_inert_word(tmp_path: Path, pattern: str) -> None:
    """The pattern is ONE quoted word of the remote line: no second command appears, nothing is written or removed."""
    root, home = tmp_path / 'lab', tmp_path / 'home'
    (root / 'serve').mkdir(parents=True)
    home.mkdir()
    (home / 'canary').write_text('kept', encoding='utf-8')
    (root / 'serve' / 'tick.log').write_text('[tick] one\n', encoding='utf-8')
    line = look.command_of('log', pattern, root.as_posix())
    assert shlex.split(line)[:4] == ['grep', '-E', '--', pattern], "the pattern is grep -E's one argument"
    assert f'grep -E -- {shlex.quote(pattern)} ' in line
    done = _sh(line, home, tmp_path)
    assert (home / 'canary').read_text(encoding='utf-8') == 'kept'
    assert not (tmp_path / 'pwned').exists()
    assert not (root / 'serve' / 'pwned').exists()
    assert 'command not found' not in done.stderr, done.stderr


@pytest.mark.parametrize(('pattern', 'why'), [
    ('a\ntouch pwned', 'spans lines'),
    ('a\rb', 'spans lines'),
    ('(', 'is not a regular expression'),
    ('[z-a]', 'is not a regular expression'),
    ('(?=kit)', 'grep -E does not'),
    (r'\d+', 'grep -E does not'),
    ('kit.*?x', 'grep -E does not'),
    ('k' * (PATTERN_MAX + 1), f'over {PATTERN_MAX}'),
])  # fmt: skip
def test_a_bad_pattern_is_refused_by_name_before_any_account_is_reached(
    monkeypatch: pytest.MonkeyPatch, pattern: str, why: str
) -> None:
    ran = _ran(monkeypatch)
    said: list[str] = []
    assert _look(ran, 'log', pattern, said) == 2
    assert ran == [], 'nothing reached the account'
    assert said[0].startswith('look: the log pattern '), said
    assert why in said[0], said


def test_planted_control_a_pattern_of_the_cap_is_taken() -> None:
    assert 'grep -E -- ' in look.command_of('log', 'k' * PATTERN_MAX, ROOT)


def test_the_cli_joins_a_spaced_pattern_into_one(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(look, 'look', lambda _u, what, arg, **_kw: seen.append(f'{what}|{arg}') or 0)
    assert look.main(['--account', 'u1', 'log', 'kit', 'dev-lab']) == 0
    assert seen == ['log|kit dev-lab']


# --- look kit -------------------------------------------------------------------------------------------------------


@pytest.fixture
def kit(tmp_path: Path) -> Path:
    """An account root whose kit is on ``main``, its last fetch 2 commits behind origin, origin since a third ahead."""
    root = tmp_path / 'lab'
    kit = root / 'repos' / 'dev-lab'
    origin, other = tmp_path / 'origin.git', tmp_path / 'other'
    _git(tmp_path, 'init', '--bare', '-q', '-b', 'main', str(origin))
    kit.mkdir(parents=True)
    _git(kit, 'init', '-q', '-b', 'main')
    _commit(kit, 'the kit subject')
    _git(kit, 'remote', 'add', 'origin', origin.as_posix())
    _git(kit, 'push', '-q', 'origin', 'main')
    _git(tmp_path, 'clone', '-q', origin.as_posix(), str(other))
    for n in (1, 2):
        _commit(other, f'ahead {n}')
    _git(other, 'push', '-q', 'origin', 'main')
    _git(kit, 'fetch', '-q', 'origin', '+refs/heads/main:refs/remotes/origin/main')
    _commit(other, 'ahead 3, never fetched')
    _git(other, 'push', '-q', 'origin', 'main')
    python = kit / '.venv' / 'bin' / 'python'
    python.parent.mkdir(parents=True)
    python.write_text('#!/bin/sh\necho "ref main"\necho "env key 0123456789abcdef built"\n', encoding='utf-8')
    python.chmod(0o755)
    (root / 'serve').mkdir()
    (root / 'serve' / 'tick.log').write_text(
        '[tick] kit dev-lab not refreshed this tick at 2026-12-16T09:00:00Z: old\n[tick] other\n'
        '[tick] kit dev-lab not refreshed this tick at 2026-12-17T10:00:00Z: its checkout update exited 1\n'
        '[tick] phase took 3 s\n',
        encoding='utf-8',
    )
    return root


def test_kit_reads_branch_head_behind_fetch_age_key_venv_and_last_kit_line(kit: Path, tmp_path: Path) -> None:
    fetched = kit / 'repos' / 'dev-lab' / '.git' / 'FETCH_HEAD'
    refs = _git(kit / 'repos' / 'dev-lab', 'for-each-ref')
    before = fetched.stat().st_mtime_ns
    out = _sh(look.command_of('kit', '', kit.as_posix()), tmp_path, tmp_path).stdout
    assert 'branch: main' in out, out
    assert 'the kit subject' in out, out
    assert 'ref main' in out, out
    assert 'behind origin/main: 2 (as the last fetch saw it; nothing fetched now)' in out, out
    assert re.search(r'^last fetch: \d+ s ago \(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\)$', out, re.MULTILINE), out
    assert 'env key 0123456789abcdef built' in out, out
    assert any(row.startswith('venv: ') and row.endswith('/repos/dev-lab/.venv') for row in out.splitlines()), out
    assert 'last [tick] kit dev-lab line: [tick] kit dev-lab not refreshed this tick at 2026-12-17T10:00:00Z' in out
    assert fetched.stat().st_mtime_ns == before, 'the read never fetches'
    assert _git(kit / 'repos' / 'dev-lab', 'for-each-ref') == refs, 'the read writes no ref'


def test_kit_says_when_no_fetch_and_no_kit_line_exist(kit: Path, tmp_path: Path) -> None:
    (kit / 'repos' / 'dev-lab' / '.git' / 'FETCH_HEAD').unlink()
    (kit / 'serve' / 'tick.log').write_text('[tick] other\n', encoding='utf-8')
    out = _sh(look.command_of('kit', '', kit.as_posix()), tmp_path, tmp_path).stdout
    assert 'last fetch: none (no FETCH_HEAD)' in out, out
    assert (
        'last [tick] kit dev-lab line: none -- every kit refresh in the log succeeded (only a failure is logged)' in out
    ), out


def test_kit_without_a_ref_from_the_venv_says_why_behind_is_unread(kit: Path, tmp_path: Path) -> None:
    (kit / 'repos' / 'dev-lab' / '.venv' / 'bin' / 'python').write_text('#!/bin/sh\necho boom >&2\nexit 1\n')
    out = _sh(look.command_of('kit', '', kit.as_posix()), tmp_path, tmp_path).stdout
    assert 'boom' in out, out
    assert "behind: unread -- the kit's venv named no declared ref (above)" in out, out


def test_kit_is_a_fixed_read_only_line_taking_no_argument() -> None:
    line = look.command_of('kit', '', ROOT)
    assert not re.search(r'git [^;|)]*\b(fetch|pull|checkout|reset|gc|update-ref)\b', line), 'no git verb that writes'
    for write in ('rm ', 'mv ', ' > ', '>>'):
        assert write not in line.replace('2>&1', '').replace('>&2', ''), write
    assert '--no-optional-locks' in line
    assert 'kit' in look.READS
    assert 'kit' in look.EMPTY
    with pytest.raises(ValueError, match=r'^look: kit takes no argument'):
        look.command_of('kit', 'x', ROOT)


def test_the_kit_probe_computes_the_ticks_env_key_from_the_accounts_declaration() -> None:
    for read in ('load(config_path())', 'env_key(', 'prep.prepared(', 'repo.ref', ' -B -c '):
        assert read in looktick.kit_command(ROOT), read
