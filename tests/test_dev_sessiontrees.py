"""SESSION-WORKTREE-CAP: one session holds at most ``[dev] session_worktrees`` linked worktrees of a repository.

Planted on a real repository: a tree the session marked and a tree whose tip commit carries its ``Lab-Session``
trailer both count as the session's; another session's tree does not. At the cap, every door that makes a tree --
``worktrees --add``, ``task start``/take and the agent guard's row on a raw ``git worktree add`` -- refuses naming
the count, the limit, the trees and the cleanup door; below it, they pass.
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import devschema, sessiontrees, taskclaim
from dev_lab.dev.famtests.visibility import commit, plant_checkout
from dev_lab.dev.hooks import DENY_RULES, rules_by_id
from dev_lab.dev.scratchtree import lane

_GIT = shutil.which('git') or 'git'
_ME = 'claude:session-me-0001'
_OTHER = 'claude:session-other-0002'


def _run(cwd: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, *args], cwd=cwd, check=True, capture_output=True, text=True, encoding='utf-8', timeout=60
    ).stdout


def _repo(tmp_path: Path) -> Path:
    work = plant_checkout(tmp_path, trunk='main').work
    (work / '.gitignore').write_text('.claude/\n', encoding='utf-8')
    _run(work, 'add', '.gitignore')
    _run(work, 'commit', '-q', '-m', 'ignore')
    return work


def _tree(work: Path, name: str) -> Path:
    tree = work / '.claude' / 'worktrees' / name
    _run(work, 'worktree', 'add', '-q', '-b', f'pr/t/{name}', str(tree), 'HEAD')
    return tree


def _signed(tree: Path, session: str) -> None:
    commit(tree, 'work.txt')
    message = _run(tree, 'log', '-1', '--format=%B').strip()
    _run(tree, 'commit', '-q', '--amend', '-m', f'{message}\n\n{sessiontrees.TRAILER}: {session}')


def test_a_marked_tree_and_a_signed_tree_are_the_sessions_and_anothers_is_not(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    marked, signed, theirs, bare = (_tree(work, n) for n in ('marked', 'signed', 'theirs', 'bare'))
    sessiontrees.mark(marked, _ME)
    _signed(signed, _ME)
    sessiontrees.mark(theirs, _OTHER)
    assert sessiontrees.marker(marked) == _ME
    assert {p.name for p in sessiontrees.held(work, _ME)} == {'marked', 'signed'}
    assert {p.name for p in sessiontrees.held(work, _OTHER)} == {'theirs'}
    assert sessiontrees.held(work, '') == (), 'a human shell holds no session trees'
    assert bare.is_dir()


def test_the_refusal_names_count_limit_trees_and_the_cleanup_door(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    for name in ('one', 'two'):
        sessiontrees.mark(_tree(work, name), _ME)
    refused = sessiontrees.refusal(work, _ME, limit=2)
    assert refused is not None
    assert refused.startswith(f'{sessiontrees.RULE}: ')
    assert '2 of its 2' in refused
    assert 'one' in refused
    assert 'two' in refused
    assert 'dev_lab.dev.worktrees' in refused
    assert '--remove <name>' in refused
    assert '--prune' in refused
    assert 'session_worktrees' in refused
    assert sessiontrees.refusal(work, _ME, limit=3) is None, 'below the cap: admitted'
    assert sessiontrees.refusal(work, _ME, limit=None) is None, 'no cap declared: admitted'
    assert sessiontrees.refusal(work, '', limit=1) is None, 'a human shell is never capped'


def test_the_cap_is_the_effective_dev_declaration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sessiontrees.devdeclared, 'this_machine', lambda: {sessiontrees.KEY: 10})
    assert sessiontrees.cap() == 10
    monkeypatch.setattr(sessiontrees.devdeclared, 'this_machine', dict)
    assert sessiontrees.cap() is None


def test_the_add_door_refuses_at_the_cap_and_marks_what_it_makes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = _repo(tmp_path)
    monkeypatch.setattr(sessiontrees, 'current', lambda: _ME)
    monkeypatch.setattr(sessiontrees, 'cap', lambda: 1)
    made = lane(work, 'first', 'pr/t/first', 'HEAD', venv=lambda _: 0)
    assert made.startswith('made'), made
    assert sessiontrees.marker(work / '.claude' / 'worktrees' / 'first') == _ME
    refused = lane(work, 'second', 'pr/t/second', 'HEAD', venv=lambda _: 0)
    assert refused.startswith('refused: '), refused
    assert sessiontrees.RULE in refused, refused
    assert not (work / '.claude' / 'worktrees' / 'second').exists()
    assert not _run(work, 'branch', '--list', 'pr/t/second').strip(), 'nothing was made'


def test_task_start_refuses_at_the_cap_before_it_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    work = _repo(tmp_path)
    sessiontrees.mark(_tree(work, 'held'), _ME)
    monkeypatch.setattr(sessiontrees, 'cap', lambda: 1)
    with pytest.raises(taskclaim.TaskRefused, match=sessiontrees.RULE):
        taskclaim.start(
            work, 't', 'feat', base='main', opener=lambda *_: 'x', env={'CLAUDE_CODE_SESSION_ID': 'session-me-0001'}
        )
    assert not _run(work, 'branch', '--list', 'pr/t/feat').strip()


def _payload(work: Path, command: str) -> io.BytesIO:
    body = {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(work)}
    return io.BytesIO(json.dumps(body).encode('utf-8'))


def test_the_guard_row_asks_the_judge_which_refuses_a_raw_add_at_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = rules_by_id(DENY_RULES)[sessiontrees.RULE]
    assert row.asks == 'dev_lab.dev.sessiontrees'
    work = _repo(tmp_path)
    sessiontrees.mark(_tree(work, 'held'), _ME)
    monkeypatch.delenv('CLAUDE_PROJECT_DIR', raising=False)
    monkeypatch.setattr(sessiontrees, 'current', lambda: _ME)
    monkeypatch.setattr(sessiontrees, 'cap', lambda: 1)
    out = io.BytesIO()
    add = 'git worktree add -b pr/t/x .claude/worktrees/x HEAD'
    assert sessiontrees.main(['--admit'], stdin=_payload(work, add), stdout=out) == 1
    assert out.getvalue().decode('utf-8').startswith(f'{sessiontrees.RULE}: ')
    monkeypatch.setattr(sessiontrees, 'cap', lambda: 2)
    assert sessiontrees.main(['--admit'], stdin=_payload(work, add), stdout=io.BytesIO()) == 0
    monkeypatch.setattr(sessiontrees, 'cap', lambda: 1)
    assert sessiontrees.main(['--admit'], stdin=_payload(work, 'git worktree list'), stdout=io.BytesIO()) == 0


@pytest.mark.parametrize(('value', 'ok'), [(10, True), (1, True), (0, False), (-2, False), (True, False), ('x', False)])
def test_the_family_declares_the_cap_as_a_positive_int(value: object, ok: bool) -> None:  # noqa: FBT001
    found = devschema.check_family({'dev': {'ref': 'main', sessiontrees.KEY: value}})
    assert (not any(sessiontrees.KEY in defect for defect in found)) is ok, found


def test_a_host_overrides_the_family_cap_and_restating_it_is_refused() -> None:
    family = {'dev': {'ref': 'main', sessiontrees.KEY: 10}}
    assert not devschema.check({'dev': {sessiontrees.KEY: 1}}, family)
    assert any(sessiontrees.KEY in d for d in devschema.check({'dev': {sessiontrees.KEY: 10}}, family))
