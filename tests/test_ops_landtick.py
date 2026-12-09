"""The LAND tick lands a task PR whose head the review marked LAND -- and only that one.

The LAND is read the way ``forge land`` reads it (by the head sha it names, the board thread too), and a head needs
the declared pass lines at that exact sha (D637 (2)). Planted controls, each merging nothing and naming its cause and
door: a draft, a held PR, a red tip, a paused repo, a verdict other than land, a LAND for another head, a sha-less
LAND, a missing pass line, no status verdict outside a wave.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest
from _ops_fixtures import GLASS, NOW, config, family_of
from test_ops_breakglass import GREEN, TIP, FakeForge, Host

from dev_lab.dev.forgehold import HOLD_LABEL
from dev_lab.dev.forgepause import Pause
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.ops.breakglassforge import MergeRules
from dev_lab.ops.config import Board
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
    Wave,
    health,
    health_issue,
    land,
    landing_state,
    report,
    rule_walls,
    toolchain_repo,
)
from dev_lab.ops.request import Merge
from dev_lab.ops.wavesweep import Pull

#: The PR head: a sha holding a digit, as the verdict grammar reads one.
HEAD = '1a2b3c4d' * 5
LAND = f'FIRST-REVIEW: land at {HEAD[:12]}'
OPENED = datetime.fromtimestamp(NOW - 30 * 3600, UTC).isoformat()
BOARD = Board(GLASS[0], 705, 'Rev-2', requires=(r'\bCC\b.*\bpass\b',))


@dataclass
class LandForge(FakeForge):
    """A forge of open PRs, each with its thread; the integration tip carries *tip_posted*."""

    pulls: list[Pull] = field(default_factory=list)
    threads: dict[int, list[str]] = field(default_factory=dict)
    tip_posted: list[CommitStatus] = field(default_factory=lambda: list(GREEN))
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
        return [*self.threads.get(number, []), *super().comments(number)]

    def statuses(self, head: str) -> list[CommitStatus]:
        return list(self.tip_posted) if head == TIP else list(self.posted)


def _pull(number: int = 7, *, draft: bool = False, labels: tuple[str, ...] = ()) -> Pull:
    return Pull(number, 'integrate/main', HEAD, draft, f'pr/t/f{number}', labels, OPENED)


def _forge(**kw: object) -> LandForge:
    kw.setdefault('pulls', [_pull()])
    kw.setdefault('head', HEAD)
    kw.setdefault('threads', {7: ['looks fine', LAND]})
    return LandForge(**kw)  # type: ignore[arg-type]


def _one(forge: LandForge, **kw: object) -> RepoPass:
    (repo,) = land([GLASS[0]], lambda _url: forge, **kw)  # type: ignore[arg-type]
    return repo


def _merges(forge: LandForge) -> list[tuple[str, int, str]]:
    return [call for call in forge.calls if call[0].startswith('merge')]


def test_a_ready_pr_with_a_verdict_and_a_land_at_its_head_merges_unforced() -> None:
    forge = _forge()
    (outcome,) = _one(forge).outcomes
    assert outcome.kind == MERGED, outcome.line()
    assert [(c[0], 'Merged-Branch: pr/t/f7' in c[2]) for c in _merges(forge)] == [('merge-unforced', True)]


def test_an_incremental_verdict_carried_from_an_ancestor_merges() -> None:
    carried = CommitStatus('tests/base', 'success', 'scope=full ran=0 hands=- carried from bbbbbbbbbbbb: docs-only', '')
    assert _one(_forge(posted=[carried, GREEN[1]])).outcomes[0].kind == MERGED


def test_a_land_posted_on_the_board_naming_the_head_merges() -> None:
    """Main's reader: a sha-naming LAND on the board attaches to the open PR with that head."""
    forge = _forge(threads={7: [], 705: [f'[Rev-2]\nLAND #7 {HEAD[:12]}', f'CC {HEAD[:10]}: pass']})
    assert _one(forge, board=BOARD).outcomes[0].kind == MERGED


def _waits(forge: LandForge, **kw: object) -> str:
    (outcome,) = _one(forge, **kw).outcomes
    assert outcome.kind == WAITING, outcome.line()
    assert outcome.door, outcome.line()
    assert not _merges(forge)
    return outcome.cause


def test_a_draft_waits_naming_the_ready_door() -> None:
    assert 'draft' in _waits(_forge(pulls=[_pull(draft=True)]))


def test_a_held_pr_waits() -> None:
    assert 'held' in _waits(_forge(pulls=[_pull(labels=(HOLD_LABEL,))]))


def test_no_status_verdict_and_no_wave_waits() -> None:
    red = [CommitStatus('tests/base', 'pending', 'running', ''), GREEN[1]]
    assert 'no verdict' in _waits(_forge(posted=red))


def test_a_verdict_other_than_land_waits() -> None:
    assert '`changes`' in _waits(_forge(threads={7: [LAND, 'FIRST-REVIEW: changes']}))


def test_no_verdict_line_waits() -> None:
    assert 'not marked LAND' in _waits(_forge(threads={}))


def test_a_land_for_another_head_waits() -> None:
    """A LAND naming an older head attaches to no open PR: the head it judged is not this one."""
    assert 'not marked LAND' in _waits(_forge(threads={7: [f'FIRST-REVIEW: land at {"9d" * 6}']}))


def test_a_sha_less_land_waits_naming_the_head() -> None:
    assert 'names no head sha' in _waits(_forge(threads={7: ['FIRST-REVIEW: land']}))


def test_a_missing_pass_line_waits_and_one_for_another_head_does_not_count() -> None:
    assert 'no declared pass line' in _waits(_forge(), board=BOARD)
    other = _forge(threads={7: [LAND, f'CC {"9d" * 6}: pass']})
    assert 'no declared pass line' in _waits(other, board=BOARD)
    assert _one(_forge(threads={7: [LAND, f'CC {HEAD[:12]}: pass']}), board=BOARD).outcomes[0].kind == MERGED


def test_a_red_integration_tip_stops_every_merge() -> None:
    red = [CommitStatus('tests/base', 'failure', 'VERDICT result=fail', '', created=datetime.fromtimestamp(NOW, UTC))]
    assert 'tip-red stop' in _waits(_forge(tip_posted=red))


def test_a_paused_repo_waits_naming_the_resume_door() -> None:
    pause = Pause(number=9, by='user', since='2026-12-06', reason='freeze')
    assert 'LANDING-PAUSED' in _waits(_forge(pause=pause))


def test_a_merge_the_branch_does_not_hold_is_refused() -> None:
    forge = _forge()
    forge.branch_holds = False
    assert _one(forge).outcomes[0].kind == REFUSED


def test_inside_a_wave_a_land_without_a_status_verdict_lands_through_the_wave() -> None:
    """D586 M1: the wave's admission lands it; outside a wave the same head waits (planted control above)."""
    asked: list[Merge] = []
    wave = Wave(lambda: 'w1', lambda merge: asked.append(merge) or 'landed', RuntimeError)
    red = [CommitStatus('tests/base', 'pending', 'running', ''), GREEN[1]]
    (outcome,) = _one(_forge(posted=red), wave=wave).outcomes
    assert outcome.kind == MERGED, outcome.line()
    assert [(one.pr, one.head) for one in asked] == [(7, HEAD)]
    closed = Wave(lambda: None, lambda merge: asked.append(merge) or 'landed', RuntimeError)
    assert 'no verdict' in _waits(_forge(posted=red), wave=closed)


def test_the_health_line_names_open_age_blocker_and_red_past_four_hours() -> None:
    red = [CommitStatus('tests/base', 'failure', 'fail', '', created=datetime.fromtimestamp(NOW - 5 * 3600, UTC))]
    text = health([_one(_forge(tip_posted=red))], now=NOW)
    for said in ('1 open', 'oldest 30 h', 'tip-red stop', 'RED > 4 h'):
        assert said in text, text


FAMILY: dict[str, dict[str, object]] = {
    'dev-lab': {'remote': GLASS[1], 'branch': 'integrate/main'},
    'alpha': {'remote': GLASS[0], 'branch': 'integrate/main'},
}


def test_the_health_issue_lives_in_the_toolchain_row_and_a_family_without_one_has_none() -> None:
    assert toolchain_repo(FAMILY) == GLASS[1]
    assert toolchain_repo({'alpha': FAMILY['alpha']}) is None


def test_the_one_labeled_issue_is_found() -> None:
    forge = _forge(issues={HEALTH_LABEL: [12]})
    assert health_issue(forge, body='b') == 12
    assert forge.opened == []


def test_no_labeled_issue_opens_one_once_with_the_label_and_title() -> None:
    forge = _forge()
    assert health_issue(forge, body='b') == 100
    assert health_issue(forge, body='b') == 100
    assert forge.opened == [(HEALTH_TITLE, HEALTH_LABEL)]


def test_two_labeled_issues_are_refused_naming_both() -> None:
    with pytest.raises(HealthIssueRefused, match='#3, #4'):
        health_issue(_forge(issues={HEALTH_LABEL: [4, 3]}), body='b')


def _posts(forge: LandForge, issue: int) -> list[str]:
    return [c[2] for c in forge.calls if c[0] == 'comment' and c[1] == issue]


def test_the_tick_lands_and_posts_health_every_two_hours(tmp_path: Path) -> None:
    forge = _forge(issues={HEALTH_LABEL: [5]})
    host = Host(config(tmp_path, []), forge=forge, family=FAMILY)
    host.server.tick()
    assert _merges(forge)  # #7 is ready, verdicted and marked LAND at its head
    assert len(_posts(forge, 5)) == 1
    said, code = report(tmp_path / 'state')
    assert code == 0
    assert json.loads(said)['repos'][0]['name'] == 'owner/alpha'
    assert not [t for t, _ in host.alerts if 'landing' in t.lower()]  # the health line is state, never an alert
    host.clock[0] += 3600
    host.server.tick()
    assert len(_posts(forge, 5)) == 1
    host.clock[0] += 3600
    host.server.tick()
    assert len(_posts(forge, 5)) == 2


def test_a_family_without_a_toolchain_row_posts_and_audits_no_health_line(tmp_path: Path) -> None:
    """The ruling: no dev-lab row, NOTHING printed -- no post, no line said, no audit (a test family)."""
    forge = _forge(pulls=[_pull(draft=True)])
    host = Host(config(tmp_path, []), forge=forge, family=family_of(GLASS))
    said = host.server.tick()
    assert 'health' not in said
    assert not [c for c in forge.calls if c[0] == 'comment']
    assert host.config.breakglass is not None
    log = Path(host.config.breakglass.log)
    audited = log.read_text(encoding='utf-8') if log.is_file() else ''
    assert 'health' not in audited
    assert 'land tick' not in audited  # a WAITING outcome is state, never an audit line


def test_rules_are_read_on_the_first_run_only_unless_a_merge_is_refused() -> None:
    forge = _forge()
    (first,) = land([GLASS[0]], lambda _url: forge, check=lambda _repo: True)
    assert first.rules == ()
    (later,) = land([GLASS[0]], lambda _url: forge)
    assert later.rules is None
    forge.branch_holds = False
    (refused,) = land([GLASS[0]], lambda _url: forge)
    assert refused.rules == ()
    assert forge.rules_read == ['integrate/main', 'integrate/main']


def test_a_required_check_never_posted_and_no_permission_are_named_with_their_doors() -> None:
    walls = rule_walls(MergeRules(can_merge=False, required=('tests/base', 'ci/old')), 'integrate/main', {'tests/base'})
    assert len(walls) == 2
    assert 'push permission' in walls[0]
    assert '`ci/old`' in walls[1]
    assert all('door:' in wall for wall in walls)


def test_the_state_is_the_dashboard_payload_within_its_bounds() -> None:
    red = [CommitStatus('tests/base', 'failure', 'fail', '', created=datetime.fromtimestamp(NOW - 5 * 3600, UTC))]
    (repo,) = land([GLASS[0]], lambda _url: _forge(tip_posted=red))
    state = landing_state([repo], now=NOW, rules={repo.repo: [f'rule {n}' for n in range(12)]})
    (row,) = state['repos']
    assert set(state) == {'schema', 'repos'}  # no alert: the reader derives them
    assert set(row) == {'name', 'open', 'oldest_s', 'blocker', 'red_since', 'rules'}
    assert row['oldest_s'] == 30 * 3600
    assert row['red_since'] == datetime.fromtimestamp(NOW - 5 * 3600, UTC).isoformat(timespec='seconds')
    assert len(row['rules']) == 10
    assert len(row['blocker']) <= MAX_BLOCKER
    (green,) = land([GLASS[0]], lambda _url: _forge(pulls=[]))
    assert landing_state([green], now=NOW)['repos'][0] == {
        'name': 'owner/alpha', 'open': 0, 'oldest_s': None, 'blocker': None, 'red_since': None, 'rules': [],
    }  # fmt: skip


def test_the_report_prints_what_was_recorded_and_computes_nothing(tmp_path: Path) -> None:
    assert report(tmp_path) == (json.dumps({'schema': 1, 'repos': []}), 1)
    (tmp_path / STATE_FILE).write_text(json.dumps({'schema': 1, 'repos': [{'name': 'o/r'}]}), encoding='utf-8')
    said, code = report(tmp_path)
    assert code == 0
    assert json.loads(said) == {'schema': 1, 'repos': [{'name': 'o/r'}]}
