"""The LAND tick merges a PR that is ready, has a verdict and is marked LAND -- and only that one.

Planted controls, each merging nothing and naming its cause and door: a draft, a held PR, no verdict, a verdict
other than land, no verdict line, a paused repo, a red integration tip. The incremental verdict (a part carried from
an ancestor's PASS) merges like a direct one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
from _ops_fixtures import GLASS, NOW, config
from test_ops_breakglass import GREEN, HEAD, TIP, FakeForge, Host

from dev_lab.dev.forgehold import HOLD_LABEL
from dev_lab.dev.forgepause import Pause
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.ops.breakglassforge import MergeRules
from dev_lab.ops.landtick import (
    HEALTH_LABEL,
    HEALTH_TITLE,
    MAX_BLOCKER,
    MERGED,
    REFUSED,
    STATE_FILE,
    WAITING,
    HealthIssueRefused,
    RepoPass,
    family_repos,
    health,
    health_issue,
    land,
    landing_state,
    report,
    rule_walls,
    toolchain_repo,
)
from dev_lab.ops.wavesweep import Pull

LAND = 'FIRST-REVIEW: land'
OPENED = datetime.fromtimestamp(NOW - 30 * 3600, UTC).isoformat()


@dataclass
class LandForge(FakeForge):
    """A forge of open PRs, each with its comments; the integration tip carries *tip_posted*."""

    pulls: list[Pull] = field(default_factory=list)
    threads: dict[int, list[str]] = field(default_factory=dict)
    tip_posted: list[CommitStatus] = field(default_factory=lambda: list(GREEN))
    forced: list[bool] = field(default_factory=list)
    #: Open issue numbers per label; each opened issue is recorded as ``(title, label)``.
    issues: dict[str, list[int]] = field(default_factory=dict)
    opened: list[tuple[str, str]] = field(default_factory=list)
    #: What the forge's rules ask of a merge, and each branch they were read for.
    rules: MergeRules = field(default_factory=lambda: MergeRules(can_merge=True, required=('tests/base',)))
    rules_read: list[str] = field(default_factory=list)

    def merge_rules(self, branch: str) -> MergeRules:
        self.rules_read.append(branch)
        return self.rules

    def labeled_issues(self, label: str) -> list[int]:
        return list(self.issues.get(label, []))

    def open_issue(self, title: str, body: str, label: str) -> int:
        del body
        self.opened.append((title, label))
        self.issues.setdefault(label, []).append(100)
        return 100

    def open_pulls(self) -> list[Pull]:
        return list(self.pulls)

    def comments(self, number: int) -> list[str]:
        return list(self.threads.get(number, []))

    def statuses(self, head: str) -> list[CommitStatus]:
        return list(self.tip_posted) if head == TIP else list(self.posted)

    def merge(self, number: int, *, head: str, message: str, force: bool = True) -> str:
        self.forced.append(force)
        return super().merge(number, head=head, message=message)


def _pull(number: int = 7, *, draft: bool = False, labels: tuple[str, ...] = ()) -> Pull:
    return Pull(number, 'integrate/main', HEAD, draft, f'pr/t/f{number}', labels, OPENED)


def _forge(**kw: object) -> LandForge:
    kw.setdefault('pulls', [_pull()])
    kw.setdefault('threads', {7: ['looks fine', LAND]})
    return LandForge(**kw)  # type: ignore[arg-type]


def _one(forge: LandForge) -> RepoPass:
    (repo,) = land([GLASS[0]], lambda _url: forge)
    return repo


def test_a_ready_pr_with_a_verdict_marked_land_merges_unforced() -> None:
    forge = _forge()
    (outcome,) = _one(forge).outcomes
    assert outcome.kind == MERGED, outcome.line()
    assert forge.forced == [False]
    assert [c for c in forge.calls if c[0] == 'merge' and 'Merged-Branch: pr/t/f7' in c[2]]


def test_an_incremental_verdict_carried_from_an_ancestor_merges() -> None:
    carried = CommitStatus('tests/base', 'success', 'scope=full ran=0 hands=- carried from bbbbbbbbbbbb: docs-only', '')
    forge = _forge(posted=[carried, GREEN[1]])
    assert _one(forge).outcomes[0].kind == MERGED


def _waits(forge: LandForge) -> str:
    (outcome,) = _one(forge).outcomes
    assert outcome.kind == WAITING, outcome.line()
    assert outcome.door, outcome.line()
    assert not [c for c in forge.calls if c[0] == 'merge']
    return outcome.cause


def test_a_draft_waits_naming_the_ready_door() -> None:
    assert 'draft' in _waits(_forge(pulls=[_pull(draft=True)]))


def test_a_held_pr_waits() -> None:
    assert 'held' in _waits(_forge(pulls=[_pull(labels=(HOLD_LABEL,))]))


def test_no_verdict_waits() -> None:
    red = [CommitStatus('tests/base', 'pending', 'running', ''), GREEN[1]]
    assert 'no verdict' in _waits(_forge(posted=red))


def test_a_verdict_other_than_land_waits() -> None:
    assert 'changes' in _waits(_forge(threads={7: [LAND, 'FIRST-REVIEW: changes']}))


def test_no_first_review_line_waits() -> None:
    assert 'not marked LAND' in _waits(_forge(threads={}))


def test_a_red_integration_tip_stops_every_merge() -> None:
    red = [CommitStatus('tests/base', 'failure', 'VERDICT result=fail', '', created=datetime.fromtimestamp(NOW, UTC))]
    assert 'tip-red stop' in _waits(_forge(tip_posted=red))


def test_a_paused_repo_waits_naming_the_resume_door() -> None:
    pause = Pause(number=9, by='user', since='2026-12-06', reason='freeze')
    assert 'LANDING-PAUSED' in _waits(_forge(pause=pause))


def test_a_merge_the_branch_does_not_hold_is_refused() -> None:
    forge = _forge()
    forge.contains = lambda _branch, sha: (TIP, sha != HEAD)  # type: ignore[method-assign]
    assert _one(forge).outcomes[0].kind == REFUSED


def test_the_health_line_names_open_age_blocker_and_red_past_four_hours() -> None:
    red = [CommitStatus('tests/base', 'failure', 'fail', '', created=datetime.fromtimestamp(NOW - 5 * 3600, UTC))]
    text = health([_one(_forge(tip_posted=red))], now=NOW)
    for said in ('1 open', 'oldest 30 h', 'tip-red stop', 'RED > 4 h'):
        assert said in text, text


FAMILY = {
    'dev-lab': {'remote': GLASS[1], 'branch': 'integrate/main'},
    'alpha': {'remote': GLASS[0], 'branch': 'integrate/main'},
    'old': {'remote': 'https://gitea.example/owner/old.git', 'branch': 'main', 'retired': '2026-11-26'},
}


def test_the_repos_are_the_family_rows_but_the_retired() -> None:
    assert family_repos(FAMILY) == [GLASS[1], GLASS[0]]


def test_the_health_issue_lives_in_the_toolchain_row() -> None:
    assert toolchain_repo(FAMILY) == GLASS[1]


def test_no_toolchain_row_is_refused_naming_the_row_to_declare() -> None:
    with pytest.raises(HealthIssueRefused, match='dev-lab'):
        toolchain_repo({'alpha': FAMILY['alpha']})


def test_the_one_labelled_issue_is_found() -> None:
    forge = _forge(issues={HEALTH_LABEL: [12]})
    assert health_issue(forge, body='b') == 12
    assert forge.opened == []


def test_no_labelled_issue_opens_one_once_with_the_label_and_title() -> None:
    forge = _forge()
    assert health_issue(forge, body='b') == 100
    assert health_issue(forge, body='b') == 100
    assert forge.opened == [(HEALTH_TITLE, HEALTH_LABEL)]


def test_two_labelled_issues_are_refused_naming_both() -> None:
    with pytest.raises(HealthIssueRefused, match='#3, #4'):
        health_issue(_forge(issues={HEALTH_LABEL: [4, 3]}), body='b')


def test_the_tick_covers_the_family_and_posts_health_every_two_hours(tmp_path) -> None:
    forge = _forge(issues={HEALTH_LABEL: [5]})
    host = Host(config(tmp_path, []), forge=forge, family=FAMILY)
    host.server.tick()
    assert GLASS[1] in host.asked
    assert 'https://gitea.example/owner/old.git' not in host.asked
    assert [c for c in forge.calls if c[0] == 'merge']  # #7 is ready, verdicted and marked LAND
    assert [c for c in forge.calls if c[0] == 'comment' and c[1] == 5]
    posts = lambda: [c[2] for c in forge.calls if c[0] == 'comment' and c[1] == 5]  # noqa: E731
    assert len(posts()) == 1
    said, code = report(tmp_path / 'state')
    assert code == 0
    assert json.loads(said)['repos'][0]['name'] == 'owner/alpha'
    assert not [t for t, _ in host.alerts if 'landing' in t]  # the health line is state, never an alert
    host.clock[0] += 3600
    host.server.tick()
    assert len(posts()) == 1
    host.clock[0] += 3600
    host.server.tick()
    assert len(posts()) == 2


def test_rules_are_read_on_the_first_run_only_unless_a_merge_is_refused() -> None:
    forge = _forge()
    (first,) = land([GLASS[0]], lambda _url: forge, check=lambda _repo: True)
    assert first.rules == ()
    (later,) = land([GLASS[0]], lambda _url: forge)
    assert later.rules is None
    forge.contains = lambda _branch, sha: (TIP, sha != HEAD)  # type: ignore[method-assign]
    (refused,) = land([GLASS[0]], lambda _url: forge)
    assert refused.rules == ()
    assert forge.rules_read == ['integrate/main', 'integrate/main']


def test_a_required_check_never_posted_and_no_permission_are_named_with_their_doors() -> None:
    walls = rule_walls(MergeRules(can_merge=False, required=('tests/base', 'ci/old')), 'integrate/main', {'tests/base'})
    assert len(walls) == 2
    assert 'push permission' in walls[0]
    assert '`ci/old`' in walls[1]
    assert all('door:' in wall for wall in walls)


def test_a_rule_wall_rides_on_the_health_line_and_nothing_is_forced() -> None:
    forge = _forge(rules=MergeRules(can_merge=True, required=('ci/old',)))
    passes = land([GLASS[0]], lambda _url: forge, check=lambda _repo: True)
    assert forge.forced == [False]
    text = health(passes, now=NOW, rules={passes[0].repo: list(passes[0].rules or ())})
    assert 'RULE: integrate/main requires `ci/old`' in text


def test_the_state_is_the_dashboard_payload_within_its_bounds() -> None:
    red = [CommitStatus('tests/base', 'failure', 'fail', '', created=datetime.fromtimestamp(NOW - 5 * 3600, UTC))]
    (repo,) = land([GLASS[0]], lambda _url: _forge(tip_posted=red))
    state = landing_state([repo], now=NOW, rules={repo.repo: [f'rule {n}' for n in range(12)]})
    (row,) = state['repos']
    assert state['schema'] == 1
    assert set(state) == {'schema', 'repos'}  # no alert: the reader derives them
    assert set(row) == {'name', 'open', 'oldest_s', 'blocker', 'red_since', 'rules'}
    assert row['name'] == 'owner/alpha'
    assert row['oldest_s'] == 30 * 3600
    assert row['red_since'] == datetime.fromtimestamp(NOW - 5 * 3600, UTC).isoformat(timespec='seconds')
    assert len(row['rules']) == 10
    assert len(row['blocker']) <= MAX_BLOCKER
    (green,) = land([GLASS[0]], lambda _url: _forge(pulls=[]))
    assert landing_state([green], now=NOW)['repos'][0] == {
        'name': 'owner/alpha',
        'open': 0,
        'oldest_s': None,
        'blocker': None,
        'red_since': None,
        'rules': [],
    }


def test_the_report_prints_what_was_recorded_and_computes_nothing(tmp_path) -> None:
    assert report(tmp_path) == (json.dumps({'schema': 1, 'repos': []}), 1)
    (tmp_path / STATE_FILE).write_text(json.dumps({'schema': 1, 'repos': [{'name': 'o/r'}]}), encoding='utf-8')
    said, code = report(tmp_path)
    assert code == 0
    assert json.loads(said) == {'schema': 1, 'repos': [{'name': 'o/r'}]}
