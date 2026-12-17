"""A part names its producer's door: ci.yml (missing) or a new head (unsettled) for a ci part, else a serve claim."""

from __future__ import annotations

from pathlib import Path

from _branch_repos import advance, clone_pair

from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.partdoor import WAIT_DOOR, door, verdict_door
from dev_lab.dev.platformparts import standing
from dev_lab.dev.producer import Owner, owned


def test_a_ci_bound_base_part_names_the_ci_dispatch_and_a_serve_bound_one_the_claim(tmp_path: Path) -> None:
    _, repo = clone_pair(tmp_path)
    sha = advance(repo, 'integrate/main', 'f.txt', 'f\n')
    assert 'run ci.yml on its branch' in door(repo, sha, 'ci')('base')
    assert f'request full --sha {sha}' in door(repo, sha, 'ci')('base')
    assert 'forge serve` host' in door(repo, sha, 'hpc')('base')
    assert 'forge serve` host' in door(repo, sha, 'ci')('jmag')  # not a ci part: still a serve host's


def test_standing_says_the_given_door_for_a_missing_required_part() -> None:
    found = standing((), head='a' * 40, required=frozenset({'base'}), door=lambda name: f'DOOR<{name}>')
    assert any('missing the required base part' in one and one.endswith('DOOR<base>') for one in found.problems)


def _macos_by_ci(context: str) -> bool:
    return context == 'tests/base@macos'


def _unsettled(*states: tuple[str, str]) -> tuple[str, ...]:
    """The problems :func:`standing` says of each ``(part, state)`` status: the lines a wall's door is read from.

    Its "no tests/base part is posted" line is left out: a head whose base part settled says none.
    """
    statuses = tuple(
        CommitStatus(f'tests/{part}', state, owned(Owner.ENVIRONMENT, 'shards unsettled: one tree, two envs'), '')
        for part, state in states
    )
    return tuple(one for one in standing(statuses, head='a' * 40).problems if one.startswith('tests/'))


def test_an_unsettled_ci_part_names_a_new_head_never_a_wait_or_a_serve_requeue() -> None:
    """A finished Actions run is re-run by nothing but a new head (``forge sync``, then push).

    Measured 2026-12-17: a GitHub Actions part posted ``error`` named "wait for it, or forge request full".
    """
    said = verdict_door(_unsettled(('base@macos', 'error')), _macos_by_ci)
    assert 'python -m dev_lab.dev.forge sync' in said, said
    assert 'tests/base@macos' in said, said
    assert 'wait for it' not in said
    assert 'forge request' not in said


def test_a_serve_part_a_pending_ci_run_or_another_problem_keeps_the_wait_door() -> None:
    """PLANTED CONTROL: a serve host's unsettled part, a CI run still pending, and a mix with any other problem."""
    assert verdict_door(_unsettled(('jmag', 'error')), _macos_by_ci) == WAIT_DOOR
    assert verdict_door(_unsettled(('base@macos', 'pending')), _macos_by_ci) == WAIT_DOOR, (
        'a run still running is waited for'
    )
    mixed = verdict_door((*_unsettled(('base@macos', 'error')), 'missing the required jmag part'), _macos_by_ci)
    assert 'python -m dev_lab.dev.forge sync' in mixed
    assert mixed.endswith(WAIT_DOOR), 'the other problem keeps its door'
    assert verdict_door((), _macos_by_ci) == WAIT_DOOR
