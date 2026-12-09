"""ONE WORK QUEUE: value per cost, aging, user boosts, per-repo overrides and host weights -- each with its control."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from lab_commons.compute.model import Candidate, Ranked, Schedule, boost_of, expected_cost, rank, starved, value
from lab_commons.hpc.shell import FULL, INCREMENTAL

from dev_lab.dev.forgehosts import host_id
from dev_lab.dev.forgeorigin import vouched
from dev_lab.dev.forgeschedule import (
    coalesced,
    host_weights,
    load_schedule,
    starved_alarms,
)
from dev_lab.dev.forgescope import FULL_SUITE_LABEL, scope_of

NOW = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)
FAMILY = Schedule()


def _cand(ref: str, kind: str, *, repo: str = 'o/r', waited_h: float = 0.0, labels: tuple[str, ...] = ()) -> Candidate:
    return Candidate(repo, ref, ref.ljust(40, '0'), 'linux', kind, NOW - timedelta(hours=waited_h), FULL, labels=labels)


def _order(ranked: tuple[Ranked, ...]) -> list[str]:
    return [item.candidate.ref for item in ranked]


def test_the_value_is_base_plus_boost_plus_aging() -> None:
    one = _cand('a', 'pr', waited_h=2, labels=('priority:user', 'priority:5', 'unrelated'))
    assert value(one, FAMILY, NOW) == 60 + 1000 + 5 + 10 * 2


def test_an_undeclared_class_is_refused_by_name() -> None:
    with pytest.raises(ValueError, match="class 'nightly'"):
        value(_cand('a', 'nightly'), FAMILY, NOW)


def test_a_cheap_lower_value_job_beats_an_expensive_higher_one() -> None:
    """Value per cost, among classes served by score. PLANTED CONTROL: at equal cost the higher value wins."""
    cheap, dear = _cand('cheap', 'branch', repo='o/cheap'), _cand('dear', 'feature', repo='o/dear')
    schedules = {'o/cheap': FAMILY, 'o/dear': FAMILY}
    assert _order(rank([dear, cheap], schedules, NOW, cost_h={'o/cheap': 1.0, 'o/dear': 4.0})) == ['cheap', 'dear']
    assert _order(rank([cheap, dear], schedules, NOW, cost_h={'o/cheap': 4.0, 'o/dear': 4.0})) == ['dear', 'cheap']


def test_aging_eventually_lifts_a_waiting_job() -> None:
    """PLANTED CONTROL: fresh, a feature ranks above the request; after a day it does not."""
    feature = _cand('feat/x', 'feature')
    schedules = {'o/r': FAMILY}
    fresh = _cand('issue/1', 'request')
    assert _order(rank([fresh, feature], schedules, NOW, cost_h={}))[0] == 'feat/x'
    old = _cand('issue/1', 'request', waited_h=24)
    assert _order(rank([feature, old], schedules, NOW, cost_h={}))[0] == 'issue/1'


def test_a_user_boost_jumps_the_queue() -> None:
    """PLANTED CONTROL: the same PR without the label stays behind the integration head."""
    integration = _cand('integrate/main', 'integration')
    plain, boosted = _cand('feat/x', 'pr'), _cand('feat/x', 'pr', labels=('priority:user',))
    assert _order(rank([plain, integration], {'o/r': FAMILY}, NOW, cost_h={}))[0] == 'integrate/main'
    assert _order(rank([integration, boosted], {'o/r': FAMILY}, NOW, cost_h={}))[0] == 'feat/x'
    assert boost_of(('priority:12.5',), FAMILY) == 12.5


def test_a_repo_override_changes_the_order(tmp_path: Path) -> None:
    """PLANTED CONTROL: the family default puts the feature first; the override, key by key, the branch."""
    pr, branch = _cand('feat/x', 'feature'), _cand('exp/y', 'branch')
    assert _order(rank([branch, pr], {'o/r': FAMILY}, NOW, cost_h={}))[0] == 'feat/x'
    (tmp_path / 'pyproject.toml').write_text(
        '[tool.lab_commons.schedule]\nclasses = {branch = 90}\nclasses_by_ref = {"exp/*" = "branch"}\n',
        encoding='utf-8',
    )
    declared = load_schedule(tmp_path)
    assert declared.classes['pr'] == 60, 'a key it omits keeps the family default'
    assert declared.classes_by_ref == {'exp/*': 'branch'}, 'an ordered rule is replaced whole, never merged'
    assert _order(rank([pr, branch], {'o/r': declared}, NOW, cost_h={}))[0] == 'exp/y'


def test_the_class_rule_is_ordered_and_first_match_wins() -> None:
    rule = Schedule(classes_by_ref={'feat/hot/*': 'pr', 'feat/*': 'feature'})
    assert (rule.class_of('feat/hot/x'), rule.class_of('feat/x'), rule.class_of('wip/x')) == ('pr', 'feature', None)
    assert FAMILY.class_of('feat/x') == 'feature', 'the family default: a feature branch is its own class'
    assert FAMILY.class_of('lane/x') == 'branch'
    assert FAMILY.base('pr') > FAMILY.base('feature') > FAMILY.base('branch')
    assert 'feature' in FAMILY.starve_after_hours


def test_a_rule_naming_an_unvalued_class_is_refused(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(
        '[tool.lab_commons.schedule]\nclasses_by_ref = {"x/*" = "nightly"}\n', encoding='utf-8'
    )
    with pytest.raises(ValueError, match='nightly'):
        load_schedule(tmp_path)


def test_the_retired_allow_list_is_refused_by_name_with_the_rule_that_replaced_it(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[tool.lab_commons.schedule]\nbranches = []\n', encoding='utf-8')
    with pytest.raises(ValueError, match='classes_by_ref'):
        load_schedule(tmp_path)


def test_an_unknown_schedule_key_is_refused(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[tool.lab_commons.schedule]\naging_rates = 1\n', encoding='utf-8')
    with pytest.raises(ValueError, match=r"\['aging_rates'\]"):
        load_schedule(tmp_path)


def test_a_host_weight_shifts_the_split_between_repos() -> None:
    """PLANTED CONTROL: unweighted, the two repos' equal heads tie broken by age; weighted, the light repo yields."""
    a = _cand('integrate/main', 'integration', repo='o/a', waited_h=1)
    b = _cand('integrate/main', 'integration', repo='o/b')
    schedules = {'o/a': FAMILY, 'o/b': FAMILY}
    assert next(i.candidate.repo for i in rank([a, b], schedules, NOW, cost_h={})) == 'o/a'
    weights = host_weights({'weights': {'o/b': 3}})
    assert next(i.candidate.repo for i in rank([a, b], schedules, NOW, cost_h={}, weights=weights)) == 'o/b'


def test_the_cost_is_measured_core_seconds_else_the_prior() -> None:
    measured = {'durations': {'t1': 3600.0, 't2': 3600.0}, 'overheads': {'build': 3600.0}}
    assert expected_cost(measured, 4.0) == 3.0
    assert expected_cost(measured, 4.0, cores=3) == 1.0, 'a box: wall-hours over its cores'
    assert expected_cost({}, 4.0) == 4.0


def test_a_blocked_candidate_past_its_class_bound_is_starved() -> None:
    """PLANTED CONTROLS: the same wait unblocked, and a wait under the bound, are not starved."""
    old = rank([_cand('feat/x', 'pr', waited_h=13)], {'o/r': FAMILY}, NOW, cost_h={})[0]
    young = rank([_cand('feat/y', 'pr', waited_h=11)], {'o/r': FAMILY}, NOW, cost_h={})[0]
    blocked = [dataclasses.replace(item, blocked='not admitted: lacking cpu') for item in (old, young)]
    assert [i.candidate.ref for i in starved(blocked, {'o/r': FAMILY})] == ['feat/x']
    assert starved([old], {'o/r': FAMILY}) == ()


def test_a_priority_candidate_ranks_first_over_a_higher_score() -> None:
    """A host's priority orders, it reserves nothing; CONTROL: no priority keeps the score order."""
    head = _cand('integrate/main', 'integration')
    lane = _cand('lane/x', 'branch')
    schedules = {'o/r': Schedule()}
    assert [r.candidate for r in rank([lane, head], schedules, NOW, cost_h={})] == [head, lane]
    first = rank([lane, head], schedules, NOW, cost_h={}, priority=lambda one: one.ref == 'lane/x')
    assert [(r.candidate, r.priority) for r in first] == [(lane, True), (head, False)]


def test_an_origin_host_stands_only_where_its_login_publishes_the_host_card() -> None:
    claimed = dataclasses.replace(_cand('lane/x', 'pr'), origin='bob', origin_host='G')
    owners = {'G': ('alice', 'bob'), 'H': ('carol',)}
    assert vouched([claimed], owners) == (claimed,)
    forged = dataclasses.replace(claimed, origin_host='H')
    assert vouched([forged], owners) == (dataclasses.replace(forged, origin_host=''),)
    unknown = dataclasses.replace(claimed, origin_host='Z')
    assert vouched([unknown], owners)[0].origin_host == ''


def test_a_public_repos_opaque_card_vouches_the_raw_trailer_and_vouches_no_other() -> None:
    """A public repo keys the card by ``host_id``; the trailer still names the raw host. CONTROL: another host."""
    claimed = dataclasses.replace(_cand('lane/x', 'pr'), origin='bob', origin_host='ada/bob')
    owners = {host_id('ada/bob'): ('bob',)}
    assert vouched([claimed], owners) == (claimed,)
    other = dataclasses.replace(claimed, origin_host='ada/eve')
    assert vouched([other], owners)[0].origin_host == ''


def test_on_a_scarce_host_integration_then_prs_oldest_first_precede_every_other_class() -> None:
    """QUEUE ORDER (user ruling 2026-10-22): integration, then PRs OLDEST FIRST, then the rest by score.

    A cheaper (higher-score) newer PR in another repo and a branch aged past every PR still follow. PLANTED
    CONTROL: a schedule declaring no strict order and no oldest-first class ranks the same four by score.
    """
    integration = _cand('integrate/main', 'integration', repo='o/dear')
    old_pr, new_pr = _cand('pr/old', 'pr', repo='o/dear', waited_h=3), _cand('pr/new', 'pr', repo='o/cheap')
    aged = _cand('lane/aged', 'branch', repo='o/cheap', waited_h=100)
    cost = {'o/dear': 8.0, 'o/cheap': 1.0}
    found = rank([aged, new_pr, old_pr, integration], {'o/dear': FAMILY, 'o/cheap': FAMILY}, NOW, cost_h=cost)
    assert _order(found) == ['integrate/main', 'pr/old', 'pr/new', 'lane/aged']
    loose = Schedule(served_first=(), oldest_first=())
    scored = rank([integration, old_pr, new_pr, aged], {'o/dear': loose, 'o/cheap': loose}, NOW, cost_h=cost)
    assert _order(scored) == ['lane/aged', 'pr/new', 'integrate/main', 'pr/old']


def test_a_request_ranks_above_every_pr_head_by_family_default(tmp_path: Path) -> None:
    """G-REQ-STARVE: a targeted request waited hours behind a seat's PR runs; it now precedes every PR head.

    The one ranking's ``served_first`` tier (no second ranking): integration, then requests, then PR heads.
    PLANTED CONTROL: a repo declaring its own ``served_first`` still orders as it declares.
    """
    schedule = load_schedule(tmp_path)
    assert schedule.served_first == ('integration', 'request', 'pr')
    pr, request = _cand('pr/old', 'pr', waited_h=30), _cand('issue/7', 'request')
    integration = _cand('integrate/main', 'integration')
    found = rank([pr, request, integration], {'o/r': schedule}, NOW, cost_h={})
    assert _order(found) == ['integrate/main', 'issue/7', 'pr/old']
    (tmp_path / 'pyproject.toml').write_text(
        '[tool.lab_commons.schedule]\nserved_first = ["integration", "pr"]\n', encoding='utf-8'
    )
    declared = load_schedule(tmp_path)
    assert _order(rank([request, pr], {'o/r': declared}, NOW, cost_h={})) == ['pr/old', 'issue/7']


def test_a_pr_head_is_coalesced_so_one_pr_session_holds_at_most_one_run_per_part() -> None:
    """At most one PR per session in flight: a PR head is a COALESCED class (its newer tip waits behind its run).

    PLANTED CONTROL: a lane ``branch`` is still tested at every pushed sha.
    """
    assert 'pr' in FAMILY.coalesce
    assert 'branch' not in FAMILY.coalesce


def test_a_served_ref_no_class_names_is_a_pr_head_so_its_moved_tip_supersedes_its_run(tmp_path: Path) -> None:
    """``coalesced`` classes a ref as the serve does: a served ref no ``classes_by_ref`` pattern names is an open PR.

    Ada 2026-10-26: ``pr/post-milestone-followups`` matched no pattern, so ``coalesced`` said False and its old
    head's run never stood down, while ``behind`` (the candidate's kind ``pr``) kept every newer tip waiting on it.
    PLANTED CONTROL: a ``lane/*`` branch is still classed ``branch`` -- not coalesced.
    """
    (tmp_path / 'pyproject.toml').write_text(
        '[project]\nname = "x"\n[tool.dev_lab.integrator]\nintegration = "integrate/main"\n', encoding='utf-8'
    )
    assert coalesced(tmp_path, 'pr/post-milestone-followups')
    assert coalesced(tmp_path, 'integrate/main')  # tip-only: a moved integration tip supersedes (2026-12-02)
    assert not coalesced(tmp_path, 'lane/a-lane')


@pytest.mark.parametrize(
    ('kind', 'labels', 'scope'),
    [
        ('integration', (), FULL),  # the full suite runs on the integration tip
        ('pr', (), INCREMENTAL),  # a PR head runs only what its diff reaches
        ('branch', (), INCREMENTAL),
        ('pr', (FULL_SUITE_LABEL,), FULL),  # a full run on request
        ('request', (), FULL),
    ],
)
def test_only_the_integration_tip_runs_the_full_suite_unless_a_head_asks_for_it(
    kind: str, labels: tuple[str, ...], scope: str
) -> None:
    """User ruling 2026-11-07: one PR's tests finish within an hour -- a PR head runs at incremental scope."""
    assert scope_of(kind, labels) == scope


def _schedule(tmp_path: Path, body: str) -> Schedule:
    (tmp_path / 'pyproject.toml').write_text(f'[tool.lab_commons.schedule]\n{body}', encoding='utf-8')
    return load_schedule(tmp_path)


def test_the_schedule_durations_carry_their_units_and_land_in_the_schedules_hours(tmp_path: Path) -> None:
    """User ruling 2026-11-25: each duration is a quantity string, read once; the Schedule keeps its hour fields."""
    declared = _schedule(
        tmp_path,
        'starve_after = {pr = "30 min"}\ndaily_budget = {branch = "200 h"}\n'
        'prior_cost = "90 min"\nrequest_unadmitted = "1 d"\n',
    )
    assert declared.starve_after_hours['pr'] == pytest.approx(0.5, abs=1e-12)
    assert declared.starve_after_hours['integration'] == FAMILY.starve_after_hours['integration'], 'merged key by key'
    assert declared.daily_budget_core_h == {'branch': pytest.approx(200.0, abs=1e-9)}
    assert declared.prior_cost_h == pytest.approx(1.5, abs=1e-12)
    assert declared.request_unadmitted_hours == pytest.approx(24.0, abs=1e-12)


@pytest.mark.parametrize(
    ('body', 'named'),
    [
        ('prior_cost = 4.0\n', r'prior_cost = 4\.0 is a bare number'),
        ('starve_after = {pr = 12}\n', r'starve_after\.pr = 12 is a bare number'),
        ('starve_after = "12 h"\n', 'starve_after is a table'),
        ('request_unadmitted = "6 GiB"\n', 'is a size, not a duration'),
    ],
)
def test_a_schedule_duration_without_its_unit_is_refused_by_name(tmp_path: Path, body: str, named: str) -> None:
    with pytest.raises(ValueError, match=named):
        _schedule(tmp_path, body)


@pytest.mark.parametrize(
    ('body', 'line'),
    [
        ('prior_cost_h = 4.0\n', 'write prior_cost = "4 h"'),
        ('request_unadmitted_hours = 6\n', 'write request_unadmitted = "6 h"'),
        ('starve_after_hours = {pr = 12}\n', r'write starve_after = \{pr = "12 h"\}'),
        ('daily_budget_core_h = {branch = 200}\n', r'write daily_budget = \{branch = "200 h"\}'),
    ],
)
def test_a_retired_schedule_key_is_refused_with_its_new_line(tmp_path: Path, body: str, line: str) -> None:
    """FORMATS-MIGRATE-ONCE: the unit-suffixed key is never read; the refusal writes its replacement."""
    with pytest.raises(ValueError, match=rf'is retired.*{line}'):
        _schedule(tmp_path, body)


def test_a_candidate_ranked_below_a_full_pool_past_its_bound_raises_a_starved_alarm() -> None:
    """Measured 2026-12-07: every task integration tip waited unclaimed up to 31 h and no alarm fired.

    The alarm read only parts NO host admits; a tip merely ranked below a full pool carries no ``blocked`` reason.
    Every candidate past its class's bound is starved, a blocked one with its reason, an unblocked one with its rank.
    PLANTED CONTROLS: a young candidate, and one held behind its own ref's run in flight, raise nothing.
    """
    queue = rank(
        [
            _cand('pr/a/integration', 'pr', waited_h=31),
            _cand('pr/b/integration', 'pr', waited_h=1),
            _cand('pr/c/integration', 'pr', waited_h=20),
        ],
        {'o/r': FAMILY},
        NOW,
        cost_h={},
    )
    queue = tuple(
        dataclasses.replace(one, blocked='waiting behind its ref run in flight')
        if one.candidate.ref == 'pr/c/integration'
        else one
        for one in queue
    )
    [alarm] = starved_alarms(queue, FAMILY, 'o/r')
    assert 'pr/a/integration' in alarm.subject
    assert 'ranked 1/3, not claimed' in alarm.body
