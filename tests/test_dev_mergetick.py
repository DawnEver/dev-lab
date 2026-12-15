"""GITHUB'S MERGE TICK, ASKED BY EVENT (user ruling 2026-12-14): no cron; every door with no status dispatches it.

Driven through the stateful fake forge (its Actions workflows and dispatches) and the real merge decision.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _forge_state import StateForge
from _roles_fixtures import EVERY_CI, carry
from test_dev_forgemerge_ready import _HUB, _hub_pr

from dev_lab.dev import forgehold, forgemergeready, forgepause, mergetick
from dev_lab.dev.ciworkflows import workflows
from dev_lab.dev.forgehold import hold
from dev_lab.dev.forgepause import pause
from dev_lab.dev.mergetick import MERGE_TICK, disabled, rejudge
from dev_lab.dev.roles import CI, HOST, MERGE, ROLES, Roles

_DISABLED = 'disabled_manually'
_DOOR = f'gh workflow enable {MERGE_TICK} --repo o/r'


def _hub(state: str = 'active') -> StateForge:
    forge = StateForge(_HUB)
    forge.default_branch = 'integrate/main'
    forge.workflows = {MERGE_TICK: state, 'ci.yml': 'active'}
    return forge


def test_a_declared_workflow_disabled_on_the_forge_is_a_wall_naming_its_door() -> None:
    """The tick sat ``disabled_manually`` from 2026-11-07, unseen. PLANTED CONTROL: active, nothing is said."""
    walls = disabled(_hub(_DISABLED), [MERGE_TICK, 'ci.yml'])
    assert len(walls) == 1
    assert _DISABLED in walls[0]
    assert _DOOR in walls[0]
    assert disabled(_hub(), [MERGE_TICK, 'ci.yml']) == []


def test_a_workflow_the_forge_does_not_hold_yet_is_not_drift() -> None:
    assert disabled(_hub(), ['review-again.yml']) == []


def test_check_exits_1_naming_each_disabled_declared_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(mergetick, 'workflows', lambda _root: {MERGE_TICK: {}, 'ci.yml': {}})
    assert mergetick.main(['check', '--root', str(tmp_path)], client=_hub(_DISABLED)) == 1
    assert _DOOR in capsys.readouterr().out
    assert mergetick.main(['check', '--root', str(tmp_path)], client=_hub()) == 0  # PLANTED CONTROL


def test_rejudge_dispatches_the_tick_on_the_default_branch_and_a_disabled_one_is_refused_by_name() -> None:
    forge = _hub()
    asked, said = rejudge(forge)
    assert asked
    assert forge.dispatched == [(MERGE_TICK, {'ref': 'integrate/main'})]
    assert 'dispatched' in said
    off = _hub(_DISABLED)
    asked, said = rejudge(off)
    assert not asked
    assert off.dispatched == []
    assert _DOOR in said


def test_a_tick_missing_where_merge_is_on_ci_is_a_wall_naming_the_repo_and_the_render_door() -> None:
    """A release where no tick was landed said "the next PR run judges it" and the PR sat.

    PLANTED CONTROL: merge bound to a host renders no tick, so its absence is not a wall.
    """
    forge = _hub()
    forge.workflows = {'ci.yml': 'active'}
    asked, said = rejudge(forge, roles=Roles.of_kinds(**dict.fromkeys(ROLES, CI)))
    assert not asked
    assert forge.dispatched == []
    assert 'o/r' in said
    assert 'ciworkflows render' in said
    assert MERGE_TICK in said
    asked, said = rejudge(forge, roles=Roles.of_kinds(**{**dict.fromkeys(ROLES, CI), MERGE: HOST}))
    assert asked
    assert 'its executor judges' in said


def test_off_github_nothing_is_dispatched_gitea_merge_workflow_re_judges() -> None:
    forge = StateForge()  # Gitea
    asked, said = rejudge(forge)
    assert asked
    assert 'merge.yml' in said
    assert not [call for call in forge.asked if 'actions/workflows' in call]


def test_a_release_asks_the_tick_and_a_disabled_tick_fails_the_release_loudly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A release posts no status: without the dispatch a released green PR waited for a cron that never ran."""
    _work, forge, number, _head = _hub_pr(tmp_path)
    forge.workflows = {MERGE_TICK: 'active'}
    hold(forge, number)
    assert forgehold.main(['release', str(number)], client=forge) == 0
    assert [name for name, _ in forge.dispatched] == [MERGE_TICK]
    assert 'judges it again' in capsys.readouterr().out
    forge.workflows[MERGE_TICK] = _DISABLED
    hold(forge, number)
    assert forgehold.main(['release', str(number)], client=forge) == 1
    out = capsys.readouterr().out
    assert 'is released' in out
    assert _DOOR in out


def test_a_landing_resume_asks_the_tick(tmp_path: Path) -> None:
    _work, forge, _number, _head = _hub_pr(tmp_path)
    forge.workflows = {MERGE_TICK: 'active'}
    pause(forge, 'inspecting', by='a@box')
    assert forgepause.main(['resume'], client=forge) == 0
    assert [name for name, _ in forge.dispatched] == [MERGE_TICK]


def test_the_tick_judging_the_same_ready_pr_twice_merges_it_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two dispatches (a release and the nightly) judge the same PR: ONE merge, the second judges nothing anew.

    The merge is asked at the judged head only, and never of a PR the forge holds merged (forgemergeready._merged).
    """
    carry(monkeypatch, EVERY_CI)  # the tick merges where merge is bound to ci
    work, forge, number, _head = _hub_pr(tmp_path)
    assert forgemergeready.main(['ready'], cwd=work, client=forge) == 0
    assert forgemergeready.main(['ready'], cwd=work, client=forge) == 0
    assert [merged for merged, _ in forge.merges] == [number], 'exactly ONE merge'


def test_the_rendered_tick_is_event_driven_serialized_and_asked_by_the_nightly_run(tmp_path: Path) -> None:
    """No cron on the tick; one tick at a time, never cancelled; the nightly ci.yml run alone dispatches it."""
    (tmp_path / 'pyproject.toml').write_text(
        '[tool.dev_lab.ci."ci.yml"]\n[tool.dev_lab.ci."merge-tick.yml"]\n', encoding='utf-8'
    )
    rendered = workflows(tmp_path)
    tick = rendered[MERGE_TICK]
    assert set(tick['on']) == {'status', 'workflow_dispatch'}
    assert tick['concurrency'] == {'group': 'merge-tick', 'cancel-in-progress': False}
    job = rendered['ci.yml']['jobs']['merge-tick']
    assert "(github.event_name == 'schedule')" in job['if'], 'the nightly run alone'
    assert 'python -m dev_lab.dev.mergetick rejudge' in ' '.join(step.get('run', '') for step in job['steps'])
    assert job['permissions'] == {'contents': 'read', 'actions': 'write'}
