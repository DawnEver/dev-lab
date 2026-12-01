"""The delete door says what the push's hook said (v1 #1 69192, 69204): a refusal's rule and door, or a CRASH.

Real git: a bare origin, a clone, the door's own leased ``push --delete``; the clone's pre-push hook is planted.
"""

from __future__ import annotations

import stat
from pathlib import Path

from _branch_repos import advance, clone_pair
from _forge_fake import git_out

from dev_lab.dev.branchdelete import hook_said, push_delete

_CRASH = """#!/bin/sh
echo 'Traceback (most recent call last):' >&2
echo '  File "x.py", line 1, in <module>' >&2
echo "ModuleNotFoundError: No module named 'lab_commons.box'" >&2
exit 1
"""
_REFUSE = """#!/bin/sh
echo '[githooks] pre-push: 1 hook(s) failed: task-bound' >&2
echo 'SESSION-COMMITS-UNDER-ITS-TASK: this checkout is bound to no task' >&2
echo '  Door: python -m dev_lab.dev.task bind <slug>' >&2
echo 'unrelated chatter' >&2
exit 1
"""


def _plant(work: Path, script: str) -> None:
    hook = work / '.git' / 'hooks' / 'pre-push'
    hook.write_text(script, encoding='utf-8', newline='\n')
    hook.chmod(hook.stat().st_mode | stat.S_IEXEC)


def _landed(tmp_path: Path) -> tuple[Path, str]:
    _, work = clone_pair(tmp_path)
    sha = advance(work, 'pr/demo/landed', 'l.txt', 'l\n')
    return work, sha


def test_a_crashing_hook_is_reported_as_a_crash_with_its_last_line(tmp_path: Path) -> None:
    work, sha = _landed(tmp_path)
    _plant(work, _CRASH)
    said = push_delete(work, 'pr/demo/landed', sha)
    assert "the pre-push hook CRASHED (not a refusal): ModuleNotFoundError: No module named 'lab_commons.box'" in said
    assert git_out(work, 'ls-remote', '--heads', 'origin', 'pr/demo/landed'), 'nothing was deleted'


def test_a_refusing_hook_is_shown_with_its_rule_and_door(tmp_path: Path) -> None:
    work, sha = _landed(tmp_path)
    _plant(work, _REFUSE)
    said = push_delete(work, 'pr/demo/landed', sha)
    assert 'SESSION-COMMITS-UNDER-ITS-TASK: this checkout is bound to no task' in said
    assert 'Door: python -m dev_lab.dev.task bind <slug>' in said
    assert 'unrelated chatter' not in said


def test_a_delete_only_push_from_a_detached_checkout_passes_the_door(tmp_path: Path) -> None:
    """The family rows' skip of a deletion-only push is pinned in test_dev_githooks_runner; here the door's lease."""
    work, sha = _landed(tmp_path)
    git_out(work, 'checkout', '-q', '--detach', 'origin/main')
    assert push_delete(work, 'pr/demo/landed', sha) == ''
    assert not git_out(work, 'ls-remote', '--heads', 'origin', 'pr/demo/landed')


def test_hook_said_is_empty_for_silence() -> None:
    assert hook_said('') == ''
