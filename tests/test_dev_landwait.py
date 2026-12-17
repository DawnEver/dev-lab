"""PUSH-WAITS-FOR-ITS-LAND: a push to ``pr/<task>/integration`` waits while its open PR holds a LAND at that head.

A LAND is matched by the head sha it names (#1696); a push moves the head, so the LAND stops matching and the landing
restarts (v1 #3356, #3366, #3386, #3392).
An open FIX takes only the fix (D442, B37): a non-fix slice is refused naming the PR and the door.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import NoReturn

import lab_commons.launch as _door
from _forge_state import StateForge

from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.landwait import RULE, _git_subjects, gates, judge
from dev_lab.dev.netverb import Attempt, Diagnosis, Report

_BASE = 'integrate/main'
_BRANCH = 'pr/t/integration'
_HEAD = 'c0ffee' + 'a' * 34
_NEW = 'b' * 40


def _line(branch: str = _BRANCH, remote: str = _HEAD) -> str:
    return f'refs/heads/{branch} {_NEW} refs/heads/{branch} {remote}\n'


def _forge_with(*bodies: str, branch: str = _BRANCH) -> tuple[StateForge, int]:
    forge = StateForge()
    number = forge.add_pull(branch, _BASE, sha=_HEAD)
    for body in bodies:
        forge._comment(number, {'body': body})
    return forge, number


def _judged(
    forge: StateForge, line: str | None = None, subjects: tuple[str, ...] = ('fix(x): answer the review',)
) -> tuple[list[str], list[str]]:
    found = judge(
        Path(),
        _line() if line is None else line,
        integration=_BASE,
        client=lambda: forge,
        subjects=lambda _old, _new: list(subjects),
    )
    return found.refusals, found.warnings


def test_a_land_on_the_remote_head_refuses_naming_the_door() -> None:
    forge, number = _forge_with(f'LAND #{3356} {_HEAD[:12]}')
    refused, warned = _judged(forge)
    assert warned == []
    assert len(refused) == 1
    assert refused[0].startswith(f'{RULE}:')
    assert f'#{number}' in refused[0]
    assert _HEAD[:12] in refused[0]
    assert 'keep committing locally' in refused[0]
    assert 'docs-src/dev/refusals.md#push-waits-for-its-land' in refused[0]


def test_a_first_review_land_line_refuses_too() -> None:
    forge, _ = _forge_with(f'FIRST-REVIEW: land at {_HEAD[:10]}')
    assert len(_judged(forge)[0]) == 1


def test_no_land_passes() -> None:
    forge, _ = _forge_with('looks fine so far')
    assert _judged(forge) == ([], [])


def test_a_land_on_an_older_head_passes() -> None:
    forge, _ = _forge_with(f'LAND {"d" * 12}')
    assert _judged(forge) == ([], [])


def test_an_open_fix_does_not_block_the_push_that_resolves_it() -> None:
    forge, _ = _forge_with(f'FIRST-REVIEW: fix at {_HEAD[:12]}')
    assert _judged(forge, subjects=('fix: the regression', 'fix(task)!: the other')) == ([], [])


def test_a_non_fix_slice_over_an_open_fix_is_refused_naming_the_pr_and_door() -> None:
    forge, number = _forge_with(f'FIRST-REVIEW: fix at {_HEAD[:12]}')
    refused, warned = _judged(forge, subjects=('fix: the regression', 'feat(x): a new slice'))
    assert warned == []
    assert len(refused) == 1
    assert refused[0].startswith(f'{RULE}:')
    assert f'land #{number} first' in refused[0]
    assert 'feat(x): a new slice' in refused[0]
    assert 'fix: the regression' not in refused[0]


def test_a_fix_after_the_land_at_the_same_head_lets_the_fix_be_pushed() -> None:
    forge, _ = _forge_with(f'LAND {_HEAD[:12]}', f'FIRST-REVIEW: fix {_HEAD[:12]}')
    assert _judged(forge) == ([], [])


def test_no_open_fix_passes_any_slice() -> None:
    forge, _ = _forge_with(f'FIRST-REVIEW: fix {"d" * 12}', f'FIRST-REVIEW: land-ok {_HEAD[:12]}')
    assert _judged(forge, subjects=('feat: new work',)) == ([], [])


def test_a_merged_pr_passes() -> None:
    forge, number = _forge_with(f'LAND {_HEAD[:12]}')
    forge._edit_pull(number, {'state': 'closed', 'merged': True})
    assert _judged(forge) == ([], [])


def test_a_non_integration_branch_is_not_judged() -> None:
    def never() -> NoReturn:
        msg = 'the forge is not read for a feature branch'
        raise AssertionError(msg)

    found = judge(Path(), _line('pr/t/feature'), integration=_BASE, client=never)
    assert (found.refusals, found.warnings) == ([], [])


def test_an_unreachable_forge_passes_with_a_warning() -> None:
    def down() -> NoReturn:
        raise ForgeCallFailed(Report(('GET', 'pulls'), (Attempt(1, 503, 'down', Diagnosis.FORGE_REFUSED),), 1))

    found = judge(Path(), _line(), integration=_BASE, client=down)
    assert found.refusals == []
    assert len(found.warnings) == 1
    assert found.warnings[0].startswith(f'{RULE}:')
    assert 'not judged' in found.warnings[0]


def test_a_slow_forge_is_bounded_and_passes_with_a_warning() -> None:
    def slow() -> NoReturn:
        time.sleep(5)
        msg = 'unreachable'
        raise AssertionError(msg)

    began = time.monotonic()
    found = judge(Path(), _line(), integration=_BASE, client=slow, deadline_s=0.2)
    assert time.monotonic() - began < 2
    assert found.refusals == []
    assert 'within 0.2s' in found.warnings[0]


def test_git_subjects_over_an_unfetched_old_sha_read_what_no_remote_holds(tmp_path: Path) -> None:
    """The forge's head is newer than the last fetch: ``old`` is unknown here, so the remote-tracking refs bound it."""

    def git(*args: str) -> str:
        return _door.run(['git', *args], cwd=tmp_path, check=True, capture_output=True).stdout.decode().strip()

    git('init', '-q')
    git('-c', 'user.name=t', '-c', 'user.email=t@example.com', 'commit', '-q', '--allow-empty', '-m', 'feat: a slice')
    head = git('rev-parse', 'HEAD')
    assert _git_subjects(tmp_path)('e' * 40, head) == ['feat: a slice']


def test_gates_name_every_open_head_and_each_land_sha() -> None:
    """v1 #705 c188472: the reaper spares a tree at a sha an open PR holds -- its head under review, or a LAND."""
    older = 'abc1234def56'
    forge, number = _forge_with(f'LAND {older}', 'FIRST-REVIEW: fix at 1234567')
    held = gates(forge)
    assert held[_HEAD] == f'PR #{number} asks a review at its head {_HEAD[:12]}'
    assert held[older] == f'PR #{number} holds a LAND at {older}'
    assert '1234567' not in held, 'only a LAND names a gate beyond the head'
