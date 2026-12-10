"""An open wave lands what is green: the break-glass tick merges every green, non-draft PR of a served repo.

Planted controls: a green PR outside the wave's repos, a red PR, the cap, and no open wave each merge nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from _ops_fixtures import GLASS, config, family_of
from _roles_fixtures import HPC_REPO, carry
from test_ops_breakglass import GREEN, HEAD, FakeForge, Host

from dev_lab.dev.forgecontexts import MERGE_READY_CONTEXT
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeheadgate import PR_CURRENT_CONTEXT
from dev_lab.dev.forgehold import HOLD_LABEL, RELEASE_DOOR
from dev_lab.dev.forgelandverdict import Resolved
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.netverb import Report
from dev_lab.ops.configcheck import LABEL
from dev_lab.ops.wavesweep import Pull

#: The normal decision, taken AFTER the parts posted, refused the head: the one case the wave is for (dev-lab#644).
REFUSED = CommitStatus(MERGE_READY_CONTEXT, 'failure', 'waits on: a merge the audit passes', '', id=9)
#: A head a wave may land: green tests AND current (it holds the integration branch, its lock is fresh), refused.
CURRENT = (*GREEN, CommitStatus(PR_CURRENT_CONTEXT, 'success', 'holds integrate/main', ''), REFUSED)
RED = (
    CommitStatus('tests/base', 'failure', 'VERDICT result=fail', ''),
    CommitStatus('tests/security', 'success', 'nothing found', ''),
)


@dataclass
class ListingForge(FakeForge):
    """A forge whose open PRs are listed; each PR carries its own head's statuses."""

    pulls: list[Pull] = field(default_factory=list)
    by_head: dict[str, tuple[CommitStatus, ...]] = field(default_factory=dict)
    #: Each PR's verdicts as ``forge land`` reads them; none by default.
    verdicts: dict[int, Resolved] = field(default_factory=dict)

    def review(self, number: int) -> Resolved:
        return self.verdicts.get(number, Resolved((), ()))

    def open_pulls(self) -> list[Pull]:
        return list(self.pulls)

    def pull(self, number: int) -> tuple[str, str, str]:
        found = next(one for one in self.pulls if one.number == number)
        return 'open', found.base, found.head

    def statuses(self, head: str) -> list[CommitStatus]:
        return list(self.by_head.get(head, CURRENT))


@dataclass
class Fleet(Host):
    """A host whose wave serves ONE repo (GLASS[0]); every other URL is a forge with no open PR."""

    def _forge(self, url: str) -> FakeForge:
        self.asked.append(url)
        return self.forge if url == GLASS[0] else ListingForge()


def _host(tmp_path, pulls: list[Pull], by_head: dict[str, tuple[CommitStatus, ...]] | None = None,
          *, glass: tuple[str, ...] = GLASS) -> Fleet:  # fmt: skip
    return Fleet(config(tmp_path, [], extra='wave_ceiling = "4 h"', glass=glass),
                 forge=ListingForge(pulls=pulls, by_head=by_head or {}), family=family_of(glass))  # fmt: skip


def _merged(host: Host) -> list[int]:
    return [number for verb, number, _ in host.forge.calls if verb == 'merge']


def test_an_open_wave_merges_each_green_pr(tmp_path) -> None:
    host = _host(
        tmp_path, [Pull(7, 'integrate/main', HEAD, draft=False), Pull(8, 'integrate/main', 'b' * 40, draft=False)]
    )
    host.open(max_merges=5)
    said = host.server.tick()
    assert _merged(host) == [7, 8]
    assert 'merged' in said
    assert all('wave' in message for verb, _, message in host.forge.calls if verb == 'merge')


def test_no_open_wave_merges_nothing(tmp_path) -> None:  # PLANTED CONTROL
    host = _host(tmp_path, [Pull(7, 'integrate/main', HEAD, draft=False)])
    host.server.tick()
    assert _merged(host) == []


def test_a_red_pr_is_not_merged(tmp_path) -> None:  # PLANTED CONTROL
    red = 'c' * 40
    host = _host(tmp_path, [Pull(7, 'integrate/main', red, draft=False), Pull(8, 'integrate/main', HEAD, draft=False)],
                 {red: RED})  # fmt: skip
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == [8]


def test_a_draft_and_a_merge_ready_pr_are_left_alone(tmp_path) -> None:
    ready = 'd' * 40
    host = _host(tmp_path, [Pull(7, 'integrate/main', HEAD, draft=True), Pull(8, 'integrate/main', ready, draft=False)],
                 {ready: (*GREEN, CommitStatus('tests/merge-ready', 'success', 'ready', ''))})  # fmt: skip
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == [], 'a draft is not landed; a merge-ready PR lands by the normal path'


def test_a_pr_off_the_integration_branch_is_not_merged(tmp_path) -> None:  # PLANTED CONTROL
    host = _host(tmp_path, [Pull(7, 'main', HEAD, draft=False)])
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == []


def test_at_the_cap_nothing_more_merges(tmp_path) -> None:  # PLANTED CONTROL
    heads = ['e' * 40, 'f' * 40, '1' * 40]
    host = _host(tmp_path, [Pull(n, 'integrate/main', h, draft=False) for n, h in zip((7, 8, 9), heads, strict=True)])
    host.open(max_merges=2)
    host.server.tick()
    assert _merged(host) == [7, 8]
    host.server.tick()
    assert _merged(host) == [7, 8], 'the cap ended the wave'


def test_a_green_pr_outside_the_waves_repos_is_not_merged(tmp_path) -> None:  # PLANTED CONTROL
    host = _host(tmp_path, [Pull(7, 'integrate/main', HEAD, draft=False)], glass=(GLASS[1],))
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == []
    assert GLASS[0] not in host.asked, 'a repo the wave does not serve is never even asked'


@dataclass
class RefusingForge(ListingForge):
    """A forge that refuses the merge of one PR, as GitHub refused dev-lab #307 on 2026-11-11."""

    refuses: int = 0

    def merge(self, number: int, *, head: str, message: str) -> str:
        if number == self.refuses:
            raise ForgeCallFailed(Report(f'PUT /pulls/{number}/merge', (), 1))
        return super().merge(number, head=head, message=message)


def test_a_refused_merge_is_skipped_and_the_next_pr_still_merges(tmp_path) -> None:  # PLANTED CONTROL
    pulls = [Pull(7, 'integrate/main', HEAD, draft=False), Pull(8, 'integrate/main', 'b' * 40, draft=False)]
    host = Fleet(config(tmp_path, [], extra='wave_ceiling = "4 h"', glass=GLASS),
                 forge=RefusingForge(pulls=pulls, refuses=7))  # fmt: skip
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == [8]


def test_a_green_pr_that_is_not_current_still_lands(tmp_path) -> None:
    """W5 (dev-lab#644): ``pr-current`` is an alarm -- a stale green head lands; the forge's merge decides the rest.

    PLANTED CONTROL: a red head beside them stays.
    """
    stale = (*GREEN, CommitStatus(PR_CURRENT_CONTEXT, 'failure', 'lacks integrate/main', ''), REFUSED)
    host = _host(
        tmp_path,
        [Pull(7, 'integrate/main', HEAD, draft=False), Pull(8, 'integrate/main', 'b' * 40, draft=False)],
        {HEAD: stale, 'c' * 40: (*GREEN, REFUSED), 'd' * 40: RED},
    )
    host.forge.pulls.append(Pull(9, 'integrate/main', 'c' * 40, draft=False))  # green, pr-current absent
    host.forge.pulls.append(Pull(10, 'integrate/main', 'd' * 40, draft=False))
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == [7, 8, 9]


# User ruling 2026-11-11: a hosts-config PR touching a boundary key (configcheck labels it) lands only by its own
# consent, never by a wave -- and a label the forge cannot read is a skip, never a merge (fail closed).


def _consent_host(
    tmp_path, *, labeled: dict[int, tuple[str, ...]] | None = None, unreadable: frozenset[int] = frozenset()
) -> Fleet:
    pulls = [Pull(7, 'integrate/main', HEAD, draft=False), Pull(8, 'integrate/main', 'b' * 40, draft=False)]
    forge = ListingForge(pulls=pulls, labeled=labeled or {}, unreadable=unreadable)
    return Fleet(config(tmp_path, [], extra='wave_ceiling = "4 h"', glass=GLASS), forge=forge)


def test_the_same_pr_without_the_label_is_landed(tmp_path) -> None:  # PLANTED CONTROL
    host = _consent_host(tmp_path, labeled={7: ('enhancement',)})
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == [7, 8]


def test_a_needs_consent_pr_is_skipped_and_spends_no_merge(tmp_path, capsys) -> None:
    host = _consent_host(tmp_path, labeled={7: (LABEL,)})
    host.open(max_merges=1)
    host.server.tick()
    assert _merged(host) == [8], 'a skipped PR does not count toward max_merges'
    assert f'labeled {LABEL}: it touches a boundary key and lands only by its own consent' in capsys.readouterr().err


def test_a_held_back_pr_is_logged_once_per_wave_not_every_tick(tmp_path, capsys) -> None:
    host = _consent_host(tmp_path, labeled={7: (LABEL,), 8: (LABEL,)})
    host.open(max_merges=5)
    host.server.tick()
    host.server.tick()
    assert _merged(host) == []
    err = capsys.readouterr().err
    assert (err.count('#7 skipped'), err.count('#8 skipped')) == (1, 1)


def test_a_held_pr_is_skipped_by_the_sweep_naming_the_release_door(tmp_path, capsys) -> None:
    host = _consent_host(tmp_path, labeled={7: (HOLD_LABEL,)})
    host.open(max_merges=1)
    host.server.tick()
    assert _merged(host) == [8], 'a held PR does not count toward max_merges'
    assert RELEASE_DOOR.format(n=7) in capsys.readouterr().err


def test_a_label_the_forge_cannot_read_is_a_skip_not_a_merge(tmp_path, capsys) -> None:  # PLANTED CONTROL
    host = _consent_host(tmp_path, unreadable=frozenset({7}))
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == [8]
    assert '#7 skipped' in capsys.readouterr().err


# --- the wave reads its waits from forgemergewaits (the merge split, dev-lab #493) --------------------------


def _current(*statuses: CommitStatus) -> tuple[CommitStatus, ...]:
    return (*statuses, CommitStatus(PR_CURRENT_CONTEXT, 'success', 'holds integrate/main', ''), REFUSED)


def test_a_pending_test_part_is_not_merged(tmp_path) -> None:  # PLANTED CONTROL
    pending = 'e' * 40
    statuses = _current(CommitStatus('tests/base', 'pending', 'running', ''), GREEN[1])
    host = _host(tmp_path, [Pull(7, 'integrate/main', pending, draft=False)], {pending: statuses})
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == [], 'a part still running waits (forgemergewaits.parts_wait), never lands'


def test_a_head_without_its_security_check_is_not_merged(tmp_path, monkeypatch) -> None:  # PLANTED CONTROL
    # tests/security is a serve-posted status: only a repo whose tests are bound off CI waits on it (2026-11-16).
    carry(monkeypatch, HPC_REPO)
    unchecked = 'f' * 40
    host = _host(tmp_path, [Pull(7, 'integrate/main', unchecked, draft=False)], {unchecked: _current(GREEN[0])})
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == [], 'no tests/security posted: the wave waits'


def test_an_unproduced_hand_part_does_not_hold_a_green_base_back(tmp_path) -> None:
    """User ruling 2026-11-10: a hand part is never a merge condition -- the wave reads parts_wait, which says so.

    A resource's part (``gpu``), not an OS the merge systems name (``windows`` gates since 2026-11-27). Its
    planted control is :func:`test_a_pending_test_part_is_not_merged`: the HOSTED part still waits.
    """
    handed = '1' * 40
    statuses = _current(CommitStatus('tests/base', 'success', 'scope=full ran=3 hands=gpu:2', ''), GREEN[1])
    host = _host(tmp_path, [Pull(7, 'integrate/main', handed, draft=False)], {handed: statuses})
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == [7]


def test_a_green_pr_the_normal_path_has_not_judged_is_left_to_it(tmp_path) -> None:
    """dev-lab#644: no merge-ready yet, a pending one, or one older than the parts: the merge tick decides.

    PLANTED CONTROL: the same green head refused by a decision posted after its parts lands (``REFUSED``, id 9).
    """
    unjudged, pending, stale, refused = '2' * 40, '3' * 40, '4' * 40, '5' * 40
    early = CommitStatus(MERGE_READY_CONTEXT, 'failure', 'waits on: its test parts', '', id=1)
    later = tuple(CommitStatus(one.context, one.state, one.description, '', id=5) for one in GREEN)
    by_head = {
        unjudged: GREEN,
        pending: (*GREEN, CommitStatus(MERGE_READY_CONTEXT, 'pending', 'waits on: tests/base', '', id=9)),
        stale: (early, *later),
        refused: (*GREEN, REFUSED),
    }
    pulls = [Pull(n, 'integrate/main', h, draft=False) for n, h in zip((7, 8, 9, 10), by_head, strict=True)]
    host = _host(tmp_path, pulls, by_head)
    host.open(max_merges=5)
    host.server.tick()
    assert _merged(host) == [10]


#: A base declaring a consumer's compile line as a part each pull request's own job produces (D632).
COMPILE_DECLARED = """[tool.dev_lab.integrator]
integration = "integrate/main"
[tool.lab_commons.tests]
resources = ["compile"]
[tool.dev_lab.parts.hosted]
compile = { setup = "cargo check" }
"""

#: Green, NOT refused by the normal decision (no merge-ready yet), and the declared compile part PASS.
REVIEWED = (*GREEN, CommitStatus('tests/compile', 'success', 'scope=full ran=1 hands=-', ''))


def _reviewed(tmp_path, *, land_at: str, posted: tuple[CommitStatus, ...] = REVIEWED) -> tuple[Fleet, ListingForge]:
    forge = ListingForge(pulls=[Pull(7, 'integrate/main', HEAD, draft=False)], by_head={HEAD: posted})
    forge.manifests['integrate/main'] = COMPILE_DECLARED
    forge.verdicts[7] = Resolved(('land',), (), (land_at,))
    host = Fleet(config(tmp_path, [], extra='wave_ceiling = "4 h"'), forge=forge)
    host.open(max_merges=5)
    return host, forge


def test_a_land_at_the_head_with_its_required_parts_pass_merges(tmp_path) -> None:
    host, _ = _reviewed(tmp_path, land_at=HEAD[:12])
    said = host.server.tick()
    assert _merged(host) == [7], said
    assert any('the review marked LAND' in message for verb, _, message in host.forge.calls if verb == 'merge')


def test_a_land_for_another_sha_waits_naming_it(tmp_path) -> None:  # PLANTED CONTROL
    other = 'b' * 40
    host, _ = _reviewed(tmp_path, land_at=other[:12])
    said = host.server.tick()
    assert _merged(host) == []
    assert f'#7 waits: its LAND names {other[:12]}, not the head {HEAD[:12]}' in said
    assert 'door:' in said


def test_a_missing_required_part_waits_naming_it(tmp_path) -> None:  # PLANTED CONTROL
    host, _ = _reviewed(tmp_path, land_at=HEAD, posted=GREEN)
    said = host.server.tick()
    assert _merged(host) == []
    assert '#7 waits: tests/compile does not stand PASS' in said


def test_a_sha_less_land_waits(tmp_path) -> None:  # PLANTED CONTROL
    host, _ = _reviewed(tmp_path, land_at='')
    said = host.server.tick()
    assert _merged(host) == []
    assert 'its LAND names no head sha' in said


def test_a_green_head_without_a_land_or_a_refusal_is_the_normal_paths(tmp_path) -> None:  # PLANTED CONTROL
    host, forge = _reviewed(tmp_path, land_at=HEAD)
    forge.verdicts[7] = Resolved(('revise',), (), (HEAD,))
    said = host.server.tick()
    assert _merged(host) == []
    assert 'waits' not in said, 'a PR the review did not mark LAND is not the sweep to speak for'
