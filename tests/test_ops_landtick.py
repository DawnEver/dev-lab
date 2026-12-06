"""The LAND tick merges a PR that is ready, has a verdict and is marked LAND -- and only that one.

Planted controls, each merging nothing and naming its cause and door: a draft, a held PR, no verdict, a verdict
other than land, no verdict line, a paused repo, a red integration tip. The incremental verdict (a part carried from
an ancestor's PASS) merges like a direct one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from _ops_fixtures import GLASS, NOW, config
from test_ops_breakglass import GREEN, HEAD, TIP, FakeForge, Host

from dev_lab.dev.forgehold import HOLD_LABEL
from dev_lab.dev.forgepause import Pause
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.ops.landtick import MERGED, REFUSED, WAITING, RepoPass, health, land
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


def test_the_tick_posts_health_to_the_issue_and_alerts_every_two_hours(tmp_path) -> None:
    glass = GLASS[0]
    identity = 'gitea.example/owner/alpha'
    host = Host(config(tmp_path, [], extra=f'health_issue = "{identity}#5"', glass=(glass,)), forge=_forge())
    host.server.tick()
    assert [c for c in host.forge.calls if c[0] == 'comment' and c[1] == 5]
    assert [t for t, _ in host.alerts if t == 'landing health']
    host.clock[0] += 3600
    host.server.tick()
    assert len([t for t, _ in host.alerts if t == 'landing health']) == 1
    host.clock[0] += 3600
    host.server.tick()
    assert len([t for t, _ in host.alerts if t == 'landing health']) == 2
