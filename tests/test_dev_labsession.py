"""ONE-BRANCH-ONE-OWNER's identity: the native session as ``Lab-Session: <agent>:<id>`` at commit-msg.

PLANTED CONTROLS on each side: a commit inside each harness is stamped with its session (and so judged), a
commit from a human shell passes untouched (and so is not judged), an ambiguous or invalid native identity is
refused by name, and a trailer the agent wrote itself is replaced by the hook's.
"""

from __future__ import annotations

import inspect
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from dev_lab.dev import forgeautosync, labsession, native_session, relock
from dev_lab.dev.githooks.table import base_rows

_GIT = shutil.which('git') or 'git'
_ID = '0f3c2a9e-5b1d-4e7a-9c11-2d3e4f5a6b7c'
_HOST = 'box-1'


@pytest.fixture(autouse=True)
def _declared_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """The machine file declares this machine's name (hosts-config's render)."""
    monkeypatch.setattr(native_session.machineconfig, 'machine', lambda: {'devhost': {'host': _HOST}})


def _message(tmp_path: Path, text: str = 'feat: x\n') -> Path:
    message = tmp_path / 'COMMIT_EDITMSG'
    message.write_text(text, encoding='utf-8')
    return message


@pytest.mark.parametrize(
    ('key', 'agent'),
    [('CLAUDE_CODE_SESSION_ID', 'claude'), ('CODEX_THREAD_ID', 'codex'), ('ANTIGRAVITY_CONVERSATION_ID', 'agy')],
)
def test_an_agent_commit_carries_its_native_session_and_no_raw_host(tmp_path: Path, key: str, agent: str) -> None:
    message = _message(tmp_path, f'feat: x\n\n{labsession.TRAILER}: forged-by-the-agent\n')
    assert labsession.main([str(message)], env={key: _ID}) == 0
    text = message.read_text(encoding='utf-8')
    assert text.count(f'{labsession.TRAILER}:') == 1
    assert f'{labsession.TRAILER}: {agent}:{_ID}' in text
    assert _HOST not in text, 'a raw machine name never enters a commit'


@pytest.mark.parametrize(
    'env',
    [{}, {'HARNESS_AGENT': 'codex'}, {'CLAUDECODE': '1'}, {'LAB_SESSION': _ID}],
    ids=['human', 'agent-no-native-id', 'vscode-extension', 'retired-launcher-id'],
)
def test_a_commit_without_a_native_session_passes_unstamped(tmp_path: Path, env: dict[str, str]) -> None:
    """User ruling 2026-10-21: a human's shell is never refused; it carries no trailer and is not judged."""
    message = _message(tmp_path, 'feat: x\n\nClaude-Session: prose nothing reads\n')
    before = message.read_text(encoding='utf-8')
    assert labsession.main([str(message)], env=env) == 0
    assert message.read_text(encoding='utf-8') == before


@pytest.mark.parametrize(
    'env',
    [{'CODEX_THREAD_ID': 'a b'}, {'CODEX_SESSION_ID': _ID}, {'CLAUDE_CODE_SESSION_ID': _ID, 'CODEX_THREAD_ID': _ID}],
    ids=['malformed', 'auxiliary-only', 'ambiguous'],
)
def test_an_invalid_native_session_is_refused_by_name_rather_than_stamped(
    tmp_path: Path, env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    message = _message(tmp_path)
    assert labsession.main([str(message)], env=env) == 1
    assert labsession.TRAILER not in message.read_text(encoding='utf-8')
    said = capsys.readouterr().err
    assert '[lab-session] REFUSED' in said
    assert 'Door:' in said


def test_the_commit_msg_hook_stamps_the_session_on_a_real_commit(tmp_path: Path) -> None:
    """End to end through git's commit-msg hook. PLANTED CONTROL: the same commit from a human shell is unstamped."""
    root, hooks = tmp_path / 'r', tmp_path / 'hooks'
    root.mkdir()
    hooks.mkdir()
    python = Path(sys.executable).as_posix()
    hook = f'#!/bin/sh\nexec "{python}" -m dev_lab.dev.labsession "$@"\n'
    (hooks / 'commit-msg').write_text(hook, encoding='utf-8', newline='\n')
    (hooks / 'commit-msg').chmod(0o755)
    base = {k: v for k, v in os.environ.items() if k not in native_session.harness_keys()}

    def git(*args: str, env: dict[str, str]) -> str:
        return subprocess.run(
            [_GIT, '-c', 'user.email=t@t', '-c', 'user.name=t', '-c', f'core.hooksPath={hooks.as_posix()}', *args],
            cwd=root, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60, env=env,
        ).stdout.strip()  # fmt: skip

    git('init', '-q', '-b', 'main', env=base)
    git('commit', '-q', '--allow-empty', '-m', 'feat: agent', env={**base, 'CODEX_THREAD_ID': _ID})
    stamped = git('log', '-1', '--format=%(trailers:key=Lab-Session,valueonly)', env=base)
    assert stamped == f'codex:{_ID}'
    git('commit', '-q', '--allow-empty', '-m', 'feat: human', env=base)
    assert git('log', '-1', '--format=%(trailers)', env=base) == ''


def test_machine_env_drops_the_session() -> None:
    env = labsession.machine_env(env={'CLAUDE_CODE_SESSION_ID': _ID, 'PATH': 'p'})
    assert 'CLAUDE_CODE_SESSION_ID' not in env
    assert env['PATH'] == 'p'


def test_machine_env_drops_every_native_harness_session_so_the_forge_commit_is_not_task_gated() -> None:
    """dev-lab #630: forge sync's relock commit inherited CLAUDE_CODE_SESSION_ID and the session's task gate."""
    keys = native_session.harness_keys()
    assert {
        'CLAUDE_CODE_SESSION_ID',
        'CODEX_THREAD_ID',
        'CODEX_SESSION_ID',
        'ANTIGRAVITY_CONVERSATION_ID',
        'ANTIGRAVITY_TRAJECTORY_ID',
    } <= keys
    env = labsession.machine_env(env={**dict.fromkeys(keys, _ID), 'PATH': 'p'})
    assert not keys & env.keys()
    assert native_session.session_of(env) == '', 'the task gate judges no session'
    assert env['PATH'] == 'p', 'planted control: the rest of the environment is kept'


def test_sessions_reads_the_trailers_between_two_commits(tmp_path: Path) -> None:
    root = tmp_path / 'r'
    root.mkdir()

    def git(*args: str) -> str:
        return subprocess.run(
            [_GIT, '-c', 'user.email=t@t', '-c', 'user.name=t', *args],
            cwd=root, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60,
        ).stdout.strip()  # fmt: skip

    git('init', '-q', '-b', 'main')
    git('commit', '-q', '--allow-empty', '-m', 'base')
    base = git('rev-parse', 'HEAD')
    git('commit', '-q', '--allow-empty', '-m', f'feat: a\n\n{labsession.TRAILER}: s-one-aaaa')
    git('commit', '-q', '--allow-empty', '-m', 'feat: b (a human)')
    git('commit', '-q', '--allow-empty', '-m', f'feat: c\n\n{labsession.TRAILER}: s-two-bbbb')
    assert labsession.sessions(root, base, 'HEAD') == frozenset({'s-one-aaaa', 's-two-bbbb'})
    assert labsession.sessions(root, 'HEAD', 'HEAD') == frozenset()


def test_the_base_table_runs_the_stamp_at_commit_msg() -> None:
    rows = {row['id']: row for row in base_rows()['commit-msg']}
    assert rows['lab-session']['run'] == ['python', '-m', 'dev_lab.dev.labsession']


def _bare_env(tmp_path: Path) -> dict[str, str]:
    """An environment with NO git identity anywhere: an HPC account with no gitconfig and a GECOS name."""
    home = tmp_path / 'home'
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'EMAIL'))}
    env.update(HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM='1')
    env.update(GIT_CONFIG_GLOBAL=str(home / 'none'))
    return env


def test_a_forge_commit_is_authored_and_committed_by_the_forge(tmp_path: Path) -> None:
    repo = tmp_path / 'repo'
    bare = _bare_env(tmp_path)
    subprocess.run([_GIT, 'init', '-q', str(repo)], check=True, env=bare)
    subprocess.run([_GIT, '-C', str(repo), 'remote', 'add', 'origin', 'https://git.example.org:3000/o/r.git'],
                   check=True, env=bare)  # fmt: skip
    env = labsession.machine_env(repo, env=bare)
    subprocess.run([_GIT, '-C', str(repo), 'commit', '-q', '--allow-empty', '-m', 'build(deps): relock'],
                   check=True, env=env)  # fmt: skip
    who = subprocess.run([_GIT, '-C', str(repo), 'show', '-s', '--format=%an <%ae>|%cn <%ce>'],
                         capture_output=True, text=True, encoding='utf-8', check=True,
                         env=bare).stdout.strip()  # fmt: skip
    assert who == 'Forge <forge@git.example.org>|Forge <forge@git.example.org>'


def test_a_forge_with_no_readable_remote_signs_as_invalid(tmp_path: Path) -> None:
    env = labsession.machine_env(tmp_path, env={})
    assert (env['GIT_AUTHOR_NAME'], env['GIT_COMMITTER_EMAIL']) == ('Forge', 'forge@invalid')


def test_every_forge_git_call_runs_under_the_machine_env() -> None:
    """No forge module that commits or merges builds its git env any other way (the one source)."""
    for module in (forgeautosync, relock):
        source = inspect.getsource(module._git)
        assert 'env=machine_env(root)' in source, module.__name__


def test_the_session_trailers_are_read_from_the_native_session_and_the_bridge() -> None:
    """PLANTED CONTROL: no native session, or an invalid one, stamps no Lab trailer."""
    bridge = 'session_015BVi5YEVzxDoc8t7EkKMds'
    assert labsession.trailers({'CLAUDE_CODE_SESSION_ID': _ID, labsession.CLAUDE_ENV: bridge}) == (
        f'Lab-Session: claude:{_ID}',
        f'Claude-Session: https://claude.ai/code/{bridge}',
    )
    assert labsession.trailers({}) == ()
    assert labsession.trailers({'CODEX_THREAD_ID': 'a b', labsession.CLAUDE_ENV: ''}) == ()
