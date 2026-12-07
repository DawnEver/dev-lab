"""Break-glass waves: a consent credential opens one, merges inside it are announced by the server.

Every planted control refuses before any forge write.
"""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import io
import json
import re
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from _branch_repos import advance, clone_pair
from _forge_fake import Loopback, Recorder, answer, git_out, run_git, serve
from _ops_fixtures import ALPHA, GLASS, MIRROR, NOW, code, config
from _roles_fixtures import HPC_REPO, carry

from dev_lab.dev.breakglass import reason
from dev_lab.dev.failprint import Fingerprints
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehold import HOLD_LABEL, RELEASE_DOOR
from dev_lab.dev.forgemerge import hidden_reds
from dev_lab.dev.forgemergecall import MergeRefused
from dev_lab.dev.forgepause import RESUME_DOOR as PAUSE_RESUME_DOOR
from dev_lab.dev.forgepause import Pause
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.lanepolicy import Policy
from dev_lab.dev.netverb import Report
from dev_lab.dev.reviewgate import DeclarationUnread
from dev_lab.dev.servelock import held
from dev_lab.ops import breakglass as breakglass_module
from dev_lab.ops import hostverbs
from dev_lab.ops.breakglass import BreakglassRefused, Server, merge_message
from dev_lab.ops.breakglassforge import ClientForge, NotAncestor, NotFastForward, fast_forward, merge_at
from dev_lab.ops.config import WAVE_HOURS, WAVE_MERGES, Breakglass, OpsConfig
from dev_lab.ops.configcheck import LABEL
from dev_lab.ops.consent.issuer import Issuer
from dev_lab.ops.request import BOUNDS_JUDGED, server_version
from dev_lab.ops.served import app_of_forge
from dev_lab.ops.statelock import StateBusy
from dev_lab.ops.totp import STEP
from dev_lab.ops.wavesweep import Pull

HEAD = 'a' * 40
TIP = 'c' * 40
KEY = 'SHA256:agentkey'
HOUR = 3600.0
DECLARED = '[tool.dev_lab.integrator]\nintegration = "integrate/main"\n'
GREEN = (
    CommitStatus('tests/base', 'success', 'scope=full ran=3 hands=-', ''),
    CommitStatus('tests/security', 'success', 'nothing found', ''),
)


@dataclass
class FakeForge:
    state: str = 'open'
    base: str = 'integrate/main'
    head: str = HEAD
    calls: list[tuple[str, int, str]] = field(default_factory=list)
    #: The head's statuses; green tests by default, as every break-glass merge needs.
    posted: list[CommitStatus] = field(default_factory=lambda: list(GREEN))
    #: The repo's ``pyproject.toml`` per ref; an absent ref is one the forge cannot serve. The default branch
    #: (``main``) declares nothing, as a member's old data commit did: only the PR's base may be read.
    manifests: dict[str, str] = field(default_factory=lambda: {'integrate/main': DECLARED})
    #: Each PR's labels (none by default); a PR in ``unreadable`` plants a forge that cannot answer for them.
    labeled: dict[int, tuple[str, ...]] = field(default_factory=dict)
    unreadable: frozenset[int] = frozenset()
    #: Each ref's failure fingerprints (none by default: a green head reads no record).
    prints: dict[str, Fingerprints] = field(default_factory=dict)
    #: A non-empty reason plants a trunk the sha cannot fast-forward (or a sha off integration).
    refuse_ff: str = ''
    #: A standing landing pause (D132); none by default.
    pause: Pause | None = None
    #: The integration ``uv.lock`` the relock watch reads; empty plants one the forge cannot serve.
    lock: str = ''
    #: ``relock.yml`` runs (epoch seconds) and the dispatches the watch made.
    runs: list[float] = field(default_factory=list)
    dispatched: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Not fields, so a subclass built from ``**kwargs`` keeps its signature: what the merge-at tests plant."""
        #: Each sha whose statuses were read.
        self.read: list[str] = []
        #: A non-empty reason plants a landed sha the PR head does not descend from.
        self.refuse_at = ''
        #: A planted forge refusal of the PR merge (a head moved past the pinned one), and the branch it leaves.
        self.refuse_merge: Exception | None = None
        self.holds = True

    def paused(self) -> Pause | None:
        return self.pause

    def labels(self, number: int) -> tuple[str, ...]:
        if number in self.unreadable:
            raise ForgeCallFailed(Report(f'GET /pulls/{number}', (), 1))
        return self.labeled.get(number, ())

    def file_at(self, path: str, ref: str) -> str:
        if not self.lock:
            unread = f'{path} at {ref} cannot be read: 404'
            raise DeclarationUnread(unread)
        return self.lock

    def workflow_runs(self, workflow: str) -> list[float]:
        del workflow
        return self.runs

    def dispatch(self, workflow: str, ref: str) -> None:
        self.dispatched.append(f'{workflow}@{ref}')

    def declaration(self, ref: str) -> str:
        if ref not in self.manifests:
            unread = f'pyproject.toml at {ref} cannot be read: 404'
            raise DeclarationUnread(unread)
        return self.manifests[ref]

    def pull(self, number: int) -> tuple[str, str, str]:
        del number
        return self.state, self.base, self.head

    def statuses(self, head: str) -> list[CommitStatus]:
        self.read.append(head)
        return list(self.posted)

    def fingerprints(self, ref: str) -> Fingerprints:
        return self.prints.get(ref, {})

    def comment(self, number: int, body: str) -> None:
        self.calls.append(('comment', number, body))

    def merge(self, number: int, *, head: str, message: str) -> str:
        del head
        self.calls.append(('merge', number, message))
        if self.refuse_merge is not None:
            raise self.refuse_merge
        return ''

    def merge_at(self, number: int, *, sha: str, integration: str, message: str) -> str:
        if self.refuse_at:
            raise NotAncestor(self.refuse_at)
        self.calls.append(('merge_at', number, f'{integration}@{sha}\n{message}'))
        return TIP

    def contains(self, branch: str, sha: str) -> tuple[str, bool]:
        """The integration branch re-read after a merge: it holds the merged head (a planted one may not)."""
        self.calls.append(('contains', 0, f'{branch}@{sha}'))
        return TIP, self.holds

    def clean_folds(self, number: int, *, landed_as: str, policy: Policy) -> str:
        """The landing's fold cleanup: recorded; what it says is the line (a planted failure says so)."""
        del policy
        self.calls.append(('folds', number, landed_as))
        return self.folds_said

    #: What the landing's fold cleanup says (a failure is a line, never an exception).
    folds_said: str = 'folds cleaned'

    def fast_forward(self, trunk: str, integration: str, sha: str) -> str:
        if self.refuse_ff:
            raise NotFastForward(self.refuse_ff)
        self.calls.append(('fast_forward', 0, f'{trunk}<-{integration}@{sha}'))
        return 'b' * 40


@dataclass
class Host:
    config: OpsConfig
    forge: FakeForge = field(default_factory=FakeForge)
    alerts: list[tuple[str, str]] = field(default_factory=list)
    #: Whether a channel delivers; ``False`` models every channel failing (the alert is still recorded as tried).
    delivers: bool = True
    #: Each repository URL the server asked a forge for.
    asked: list[str] = field(default_factory=list)
    clock: list[float] = field(default_factory=lambda: [NOW])
    key: str = KEY
    #: Seconds every clock read sleeps: widens each read-modify-write window, as a loaded host would.
    delay: float = 0.0

    #: Replaces the issuer's registration (``None``: the real one).
    register: Callable[[Any, int], object] | None = None

    @property
    def issuer(self) -> Issuer:
        role = self.config.consent
        assert role is not None
        return Issuer(Path(role.totp), Path(role.key), Path(role.state), role.issuer, self._now)

    @property
    def server(self) -> Server:
        issuer = self.issuer
        return Server(self.config, self._forge, self._alert, self._now, consent_key=issuer.public(),
                      register=self.register or issuer.register, key=self.key)  # fmt: skip

    def grant(self, *, hours: float = 4, max_merges: int = 3) -> dict[str, Any]:
        """A ``breakglass.wave`` credential the user granted now (each grant spends the next TOTP step)."""
        request = {
            'action': 'breakglass.wave',
            'subject': 'test wave',
            'params': {'hours': hours, 'max_merges': max_merges},
        }
        credential = self.issuer.issue(request, self.code())
        self.later(STEP)
        return credential

    def open(self, **params: float) -> str:
        return self.ask('open', credential=self.grant(**params))

    def _alert(self, title: str, body: str) -> bool:
        self.alerts.append((title, body))
        return self.delivers

    def _forge(self, url: str) -> FakeForge:
        self.asked.append(url)
        return self.forge

    def _now(self) -> float:
        time.sleep(self.delay)
        return self.clock[0]

    def ask(self, action: str, **fields: object) -> str:
        return self.server.handle(json.dumps({'action': action, **fields}))

    def merge(self, **overrides: object) -> str:
        return self.ask('merge', **{'repo': ALPHA, 'pr': 7, 'head': HEAD, 'reason': 'review-bot is down', **overrides})

    def later(self, seconds: float) -> None:
        self.clock[0] += seconds

    def code(self) -> str:
        return code(int((self.clock[0] - NOW) // STEP))


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(config(tmp_path, [], extra='wave_ceiling = "4 h"'))


def test_a_wave_merges_without_a_code_and_summarizes_on_close(host: Host) -> None:
    assert 'open for 4 h, at most 3' in host.open()
    assert host.merge().startswith(f'merged {ALPHA}#7')
    assert [call[0] for call in host.forge.calls] == ['merge', 'contains', 'comment', 'folds']  # ... then cleaned
    assert reason(host.forge.calls[0][2]) == 'review-bot is down'  # the existing Break-Glass notice reads it
    report = host.ask('close')
    [(_title, summary)] = host.alerts
    assert HEAD in summary  # the SERVER's summary names the head that actually merged
    assert KEY in summary  # ... and the ssh key that asked for it
    assert f'{ALPHA}#7 at {HEAD} by key {KEY}: review-bot is down' in report
    assert 'awaits acknowledgement' not in report
    assert 'audit' in host.ask('status')


def test_a_credential_opens_one_wave_only(host: Host) -> None:
    credential = host.grant()
    host.ask('open', credential=credential)
    host.ask('close')
    with pytest.raises(BreakglassRefused, match='already used'):
        host.ask('open', credential=credential)


def test_a_tampered_credential_is_refused_and_opens_nothing(host: Host) -> None:
    credential = host.grant()
    with pytest.raises(BreakglassRefused, match='signature'):
        host.ask('open', credential=credential | {'params': {'hours': 4, 'max_merges': 5}})
    assert 'no wave' in host.ask('status')
    assert 'open for' in host.ask('open', credential=credential)  # the control: the untouched one opens


def test_an_unreachable_issuer_refuses_to_open_a_wave(host: Host) -> None:
    def down(_credential: object, _amount: int) -> object:
        unreachable = 'issuer down'
        raise ConnectionError(unreachable)

    host.register = down
    with pytest.raises(BreakglassRefused, match='never admitted'):
        host.open()
    assert 'no wave' in host.ask('status')


def test_a_second_open_wave_is_refused(host: Host) -> None:
    host.open()
    host.later(STEP)
    with pytest.raises(BreakglassRefused, match='is open'):
        host.open()


def test_a_merge_outside_a_wave_is_refused(host: Host) -> None:
    with pytest.raises(BreakglassRefused, match='no break-glass wave is open'):
        host.merge()
    assert host.forge.calls == []


def test_a_manual_merge_of_a_needs_consent_pr_is_refused(host: Host) -> None:
    host.open()
    host.forge.labeled[7] = (LABEL,)
    with pytest.raises(BreakglassRefused, match=f'labeled {LABEL}: .* lands only by its own consent'):
        host.merge()
    assert host.forge.calls == []
    host.forge.labeled[7] = ()  # PLANTED CONTROL: the same PR without the label merges
    assert 'merged' in host.merge()


def test_a_held_pr_is_refused_naming_the_release_door_and_merges_after_release(host: Host) -> None:
    """User ruling D48 (2026-11-17): break-glass honors the hold label too."""
    host.open()
    host.forge.labeled[7] = (HOLD_LABEL,)
    with pytest.raises(BreakglassRefused, match=re.escape(RELEASE_DOOR.format(n=7))):
        host.merge()
    assert host.forge.calls == []
    host.forge.labeled[7] = ()  # PLANTED CONTROL: released, the same PR merges
    assert 'merged' in host.merge()


PAUSED = Pause(41, 'alice@box', '2026-12-06T10:00:00Z', 'the merge job double-merged')


def test_a_merge_and_a_promote_are_refused_while_landing_is_paused(host: Host) -> None:
    """User ruling D132: the landing pause stops break-glass too, naming who, why, since when and the door."""
    host.open()
    host.forge.pause = PAUSED
    for land in (host.merge, lambda: _promote(host)):
        with pytest.raises(BreakglassRefused) as refused:
            land()
        for part in ('LANDING-PAUSED', 'alice@box', 'double-merged', '2026-12-06T10:00:00Z', PAUSE_RESUME_DOOR):
            assert part in str(refused.value)
    assert host.forge.calls == []
    host.forge.pause = None  # PLANTED CONTROL: resumed, the same PR merges
    assert 'merged' in host.merge()


def test_a_manual_merge_whose_labels_cannot_be_read_is_refused(host: Host) -> None:  # PLANTED CONTROL
    host.open()
    host.forge.unreadable = frozenset({7})
    with pytest.raises(BreakglassRefused, match='labels cannot be read'):
        host.merge()
    assert host.forge.calls == []


def test_a_merge_after_expiry_is_refused_and_the_expiry_closes_the_wave(host: Host) -> None:
    host.open(hours=1)
    host.later(HOUR + 1)
    with pytest.raises(BreakglassRefused, match='no break-glass wave is open'):
        host.merge()
    assert host.forge.calls == []
    assert 'audit' in host.ask('status')  # closed by the expiry, before the merge was judged


@pytest.fixture
def roomy(tmp_path: Path) -> Host:
    bounds = 'wave_ceiling = "24 h"\nmax_merges_max = 10'
    return Host(config(tmp_path, [], extra=bounds))


def test_a_request_may_ask_up_to_the_ceiling(roomy: Host) -> None:
    said = roomy.open(hours=24, max_merges=10)  # planted control: exactly the ceilings
    assert 'open for 24 h, at most 10 merge(s)' in said
    opened = [json.loads(line) for line in Path(roomy.config.breakglass.log).read_text(encoding='utf-8').splitlines()]
    assert set(opened[-1]) >= {'consent'}  # the audit names the credential that opened the wave
    assert (opened[-1]['hours'], opened[-1]['max_merges']) == (24, 10)


@pytest.mark.parametrize(
    ('fields', 'ceiling'), [({'hours': 24.5}, 'wave_ceiling = 24 h'), ({'max_merges': 11}, 'max_merges_max = 10')]
)
def test_a_request_above_a_ceiling_is_refused_naming_it(roomy: Host, fields: dict[str, float], ceiling: str) -> None:
    with pytest.raises(BreakglassRefused, match=ceiling):
        roomy.open(**fields)
    assert 'open for' in roomy.open()  # never clamped


def test_no_merge_ceiling_admits_any_cap(host: Host) -> None:
    assert 'at most 50 merge(s)' in host.open(max_merges=50)


def test_a_merge_beyond_the_cap_is_refused(host: Host) -> None:
    host.open(max_merges=1)
    host.merge()
    with pytest.raises(BreakglassRefused, match='no break-glass wave is open'):  # the cap ended the wave
        host.merge()
    assert [call[0] for call in host.forge.calls] == ['merge', 'contains', 'comment', 'folds']  # the one merge only


def test_an_unacknowledged_audit_never_blocks_the_next_wave(host: Host) -> None:
    host.open()
    host.ask('close')
    assert 'open for' in host.open()
    assert host.merge().startswith('merged')


def test_ack_needs_no_code_and_records_who(host: Host) -> None:
    host.open()
    host.ask('close')
    assert host.ask('ack', by='user@ws').endswith('acknowledged by user@ws')
    assert 'acknowledged' in host.ask('status')
    with pytest.raises(BreakglassRefused, match='no wave awaits'):
        host.ask('ack', by='user@ws')


@pytest.mark.parametrize(
    ('overrides', 'forge', 'why'),
    [
        ({'repo': 'alpha'}, FakeForge(), 'not a repository this host serves'),
        ({'reason': 'short'}, FakeForge(), 'at least 10'),
        ({}, FakeForge(state='closed'), 'closed, not open'),
        ({}, FakeForge(base='main', manifests={'main': DECLARED}), 'not the integration branch integrate/main'),
        ({}, FakeForge(head='b' * 40), 'not the aaaaaaaaaaaa you were shown'),
    ],
)
def test_planted_pr_controls_refuse_before_any_write(
    host: Host, overrides: dict[str, str], forge: FakeForge, why: str
) -> None:
    host.forge = forge
    host.open()
    with pytest.raises(BreakglassRefused, match=why):
        host.merge(**overrides)
    assert forge.calls == []
    assert host.config.breakglass is not None
    assert 'refused' in Path(host.config.breakglass.log).read_text(encoding='utf-8')


def test_a_malformed_request_is_refused(host: Host) -> None:
    with pytest.raises(BreakglassRefused, match='malformed'):
        host.server.handle('not json')
    with pytest.raises(BreakglassRefused, match='malformed'):
        host.ask('launch')


def test_the_key_is_in_the_wave_record_and_every_audit_line(host: Host) -> None:
    host.open()
    host.merge()
    assert host.config.breakglass is not None
    state = Path(host.config.breakglass.state) / 'waves'
    [record] = state.glob('*.json')
    assert json.loads(record.read_text(encoding='utf-8'))['merges'][0]['key'] == KEY
    lines = Path(host.config.breakglass.log).read_text(encoding='utf-8').splitlines()
    assert {json.loads(line)['key'] for line in lines} == {KEY}


def test_every_merge_is_audited_under_the_one_consent_that_opened_its_wave(host: Host) -> None:
    """The wave has no subject: each merge's (repo, PR, head, reason) is tied to the user's grant by its id."""
    host.open()
    host.merge()
    host.merge(reason='a second emergency fix')
    assert host.config.breakglass is not None
    lines = [json.loads(line) for line in Path(host.config.breakglass.log).read_text(encoding='utf-8').splitlines()]
    [opened] = [line for line in lines if line['outcome'] == 'opened']
    merged = [line for line in lines if line['outcome'] == 'merged']
    assert len(merged) == 2  # the control: both merged
    assert {line['consent'] for line in merged} == {opened['consent']}
    assert all({'repo', 'pr', 'head', 'reason'} <= set(line) for line in merged)
    [record] = (Path(host.config.breakglass.state) / 'waves').glob('*.json')
    assert json.loads(record.read_text(encoding='utf-8'))['consent'] == opened['consent']


def _race(count: int, run: Callable[[], object]) -> None:
    gate = threading.Barrier(count)

    def one() -> None:
        gate.wait()
        with contextlib.suppress(BreakglassRefused):
            run()

    threads = [threading.Thread(target=one) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def test_parallel_sessions_spend_one_credential_once(host: Host) -> None:
    credential = host.grant()
    host.delay = 0.02
    _race(6, lambda: host.ask('open', credential=credential))
    stamp = datetime.fromtimestamp(host.clock[0], UTC).strftime('%Y%m%dT%H%M%SZ')
    assert not any('OPENED' in a[0] for a in host.alerts)  # opening is never alerted; the losers are refused
    assert host.config.breakglass is not None
    lines = Path(host.config.breakglass.log).read_text(encoding='utf-8').splitlines()
    assert [json.loads(line).get('wave') for line in lines if json.loads(line)['outcome'] == 'opened'] == [stamp]


def test_an_alert_that_fails_never_loses_the_audit_or_the_merge(host: Host) -> None:
    host.open()

    def broken(_title: str, _body: str) -> bool:
        unreachable = 'telegram unreachable'
        raise OSError(unreachable)

    server = host.server
    server.alert = broken
    said = server.handle(json.dumps({'action': 'merge', 'repo': ALPHA, 'pr': 7, 'head': HEAD,
                                     'reason': 'review-bot is down'}))  # fmt: skip
    assert said.startswith('merged')
    server.handle(json.dumps({'action': 'close'}))
    assert host.config.breakglass is not None
    outcomes = [json.loads(line)['outcome'] for line in
                Path(host.config.breakglass.log).read_text(encoding='utf-8').splitlines()]  # fmt: skip
    assert 'merged' in outcomes
    assert any(outcome.startswith('alert failed') for outcome in outcomes)


@pytest.mark.parametrize('fields', [{'hours': 0}, {'hours': 4.5}])
def test_bad_bounds_are_refused_before_the_credential_is_spent(host: Host, fields: dict[str, float]) -> None:
    with pytest.raises(BreakglassRefused, match='outside the ceiling'):
        host.open(**fields)
    assert 'open for' in host.open()


def test_an_open_without_a_credential_is_malformed(host: Host) -> None:
    with pytest.raises(BreakglassRefused, match='malformed'):
        host.ask('open', code='123456')


@pytest.mark.parametrize(
    'fields',
    [{'pr': 'seven'}, {'pr': 0}, {'head': 'not-a-sha'}, {'repo': ''}, {'reason': 5}],
)
def test_a_malformed_merge_is_refused_by_the_parser(host: Host, fields: dict[str, object]) -> None:
    host.open()
    with pytest.raises(BreakglassRefused, match='malformed'):
        host.merge(**fields)
    assert host.forge.calls == []


def test_an_internal_failure_is_not_relabeled_malformed(host: Host) -> None:
    host.open()

    def boom(_root: Path) -> FakeForge:
        internal = 'internal'
        raise KeyError(internal)

    server = host.server
    server.forge_for = boom
    with pytest.raises(KeyError):
        server.handle(json.dumps({'action': 'merge', 'repo': ALPHA, 'pr': 7, 'head': HEAD,
                                  'reason': 'review-bot is down'}))  # fmt: skip


def test_an_unreadable_declaration_is_a_refusal_audited_and_alerted(host: Host) -> None:
    host.forge = FakeForge(manifests={'main': DECLARED})  # PLANTED CONTROL: only the default branch declares
    host.open()
    with pytest.raises(BreakglassRefused, match=r'pyproject\.toml at integrate/main cannot be read'):
        host.merge()
    assert host.forge.calls == []
    assert any('REFUSED' in a[0] for a in host.alerts)


def test_the_declaration_is_read_at_the_prs_base_not_the_default_branch(host: Host) -> None:
    host.forge = FakeForge()  # the default branch ``main`` declares nothing; the base ``integrate/main`` does
    host.open()
    assert 'merged' in host.merge()
    assert [call[0] for call in host.forge.calls] == ['merge', 'contains', 'comment', 'folds']


def test_each_repo_is_merged_on_its_own_forge(host: Host) -> None:
    host.open()
    assert 'merged github.com/owner/alpha#7' in host.merge(repo=MIRROR)
    host.merge(repo=ALPHA)
    assert host.asked == [GLASS[1], GLASS[0]]  # one name, two forges: each merged on its own


def test_break_glass_serves_its_own_repos_not_the_promoted_ones(tmp_path: Path) -> None:
    promoted = 'https://gitea.example/owner/beta.git'
    planted = Host(config(tmp_path, [promoted]))
    planted.open()
    with pytest.raises(BreakglassRefused, match='beta is not a repository'):
        planted.merge(repo='gitea.example/owner/beta')
    planted.merge(repo=MIRROR)  # control: a repo break-glass declares, promoted here or not


def test_an_undeclared_ceiling_is_the_d495_week(tmp_path: Path) -> None:
    host = Host(config(tmp_path, []))
    role = host.config.breakglass
    assert role is not None
    assert (role.wave_ceiling, role.max_merges_max) == (WAVE_HOURS * 3600, WAVE_MERGES)
    assert 'open for 168 h, at most 1000 merge(s)' in host.open(hours=WAVE_HOURS, max_merges=WAVE_MERGES)


@pytest.mark.parametrize(
    ('fields', 'ceiling'),
    [({'hours': 168.5}, 'wave_ceiling = 168 h'), ({'max_merges': 1001}, 'max_merges_max = 1000')],
)
def test_a_request_above_the_d495_week_is_refused_naming_it(
    tmp_path: Path, fields: dict[str, float], ceiling: str
) -> None:
    with pytest.raises(BreakglassRefused, match=ceiling):
        Host(config(tmp_path, [])).open(**fields)


@pytest.mark.parametrize(
    ('bad', 'why'),
    [
        ({'apps': {}}, 'github.com names no token'),  # planted: a forge with no credential
        ({'tokens': {'gitea.example': 't', 'gitlab.example': 'l'}}, 'gitlab.example'),  # unused
        ({'repos': (*GLASS, 'https://gitea.example/owner/alpha')}, 'twice'),  # the exact same identity again
        ({'repos': ()}, 'serves no repo'),
        ({'wave_ceiling': 0.0}, 'must be positive'),
        ({'wave_ceiling': float('nan')}, 'must be positive'),
        ({'max_merges_max': -1}, 'must not be negative'),
    ],
)
def test_a_break_glass_declaration_that_lies_is_refused_at_load(
    tmp_path: Path, bad: dict[str, object], why: str
) -> None:
    built = config(tmp_path, [])
    assert built.breakglass is not None
    table: dict[str, Any] = {'account': 'b', 'state': 's', 'log': 'l', 'repos': GLASS,
             'tokens': {'gitea.example': 't'}, 'apps': {'github.com': {'app_id': 1, 'key_file': 'k'}},
             **bad}  # fmt: skip
    with pytest.raises(ValueError, match=why):
        Breakglass(**table)


def test_one_name_on_two_forges_or_owners_is_two_repos(tmp_path: Path) -> None:
    other = 'https://github.com/someone/alpha.git'
    built = config(tmp_path, [], glass=(*GLASS, other))
    assert built.breakglass is not None
    assert [built.breakglass.repo(i) for i in (ALPHA, MIRROR, 'github.com/someone/alpha')] == [*GLASS, other]
    assert built.breakglass.repo('alpha') is None


def test_each_forge_names_its_credential_once(host: Host) -> None:
    role = host.config.breakglass
    assert role is not None
    assert app_of_forge(role.apps, GLASS[1]) == (4242, Path(role.apps['github.com']['key_file']))
    assert role.token_file(GLASS[0]) == role.tokens['gitea.example']
    assert app_of_forge(role.apps, GLASS[0]) is None


@pytest.fixture
def loopback() -> Iterator[Loopback]:
    for httpd in serve():
        yield Loopback(httpd)


@pytest.mark.parametrize(
    ('url', 'api', 'prefix', 'auth', 'merge'),
    [
        ('https://github.com/owner/gamma.git', 'api.github.com', '/repos/owner/gamma', 'Bearer', 'PUT'),
        ('https://gitea.example/owner/alpha.git', 'gitea.example', '/api/v1/repos/owner/alpha', 'token', 'POST'),
    ],
)
def test_the_client_forge_reads_and_merges_on_either_backend(
    loopback: Loopback, url: str, api: str, *, prefix: str, auth: str, merge: str
) -> None:
    pull = {'number': 7, 'title': 't', 'body': '', 'state': 'open', 'html_url': '', 'user': {'login': 'u'},
            'head': {'ref': 'pr/x', 'sha': HEAD}, 'base': {'ref': 'integrate/main'},
            'labels': [{'name': 'needs-consent'}]}  # fmt: skip
    manifest = base64.b64encode(_MANIFEST).decode()
    answer('GET', f'{prefix}/contents/pyproject.toml', (200, {'content': manifest}))
    answer('GET', f'{prefix}/pulls/7', (200, pull))
    answer('POST', f'{prefix}/issues/7/comments', (201, {'id': 1, 'body': 'b', 'html_url': '', 'user': {'login': 'u'}}))
    answer(merge, f'{prefix}/pulls/7/merge', (200, {'merged': True}))
    answer('DELETE', f'{prefix}/git/refs/heads/pr/x', (204, None))
    answer('GET', f'{prefix}/pulls', (200, []))  # the landing lists open PRs stacked on its head (#1047)
    forge = ClientForge(url, 'secret', transport=loopback)
    assert 'integrate/main' in forge.declaration('integrate/main')
    assert forge.pull(7) == ('open', 'integrate/main', HEAD)
    assert forge.labels(7) == ('needs-consent',)
    forge.comment(7, 'BREAK-GLASS')
    forge.merge(7, head=HEAD, message=merge_message(7, 'integrate/main', 'review-bot is down', 'w'))
    assert set(loopback.asked) == {api}
    sent = Recorder.received
    assert {r['headers']['Authorization'] for r in sent} == {f'{auth} secret'}
    assert sent[0]['path'] == f'{prefix}/contents/pyproject.toml?ref=integrate/main'
    (merged,) = [r for r in sent if r['path'] == f'{prefix}/pulls/7/merge']
    assert merged['method'] == merge
    body = json.dumps(merged['body'])
    assert HEAD in body
    assert 'Break-Glass: review-bot is down' in body


#: A repo declaring its branch set: the trunk, one long-lived session branch, and the family's ephemeral ``pr/*``.
_MANIFEST = (
    b'[tool.dev_lab.integrator]\nintegration = "integrate/main"\n'
    b'[tool.dev_lab.branchset]\ntrunk = "main"\nsessions = ["integrate/main"]\nephemeral = ["pr/*"]\n'
)

_BACKENDS = [
    ('https://github.com/owner/gamma.git', '/repos/owner/gamma', 'PUT'),
    ('https://gitea.example/owner/alpha.git', '/api/v1/repos/owner/alpha', 'POST'),
]


def _merge_head(
    loopback: Loopback, url: str, prefix: str, verb: str, *, head_ref: str, status: int = 200,
    stacked: Sequence[dict[str, Any]] = (),
) -> list[Any]:  # fmt: skip
    """Break-glass-merge PR 7 whose head branch is *head_ref*, *stacked* open on it; what the fake forge received."""
    pull = {'number': 7, 'title': 't', 'body': '', 'state': 'open', 'html_url': '', 'user': {'login': 'u'},
            'head': {'ref': head_ref, 'sha': HEAD}, 'base': {'ref': 'integrate/main'}, 'labels': []}  # fmt: skip
    if status == 200:  # the forge answers every read after the merge: merged, and the branch's tip the merged head
        pull |= {'merged': True, 'merge_commit_sha': 'e' * 40}
    answer('GET', f'{prefix}/contents/pyproject.toml', (200, {'content': base64.b64encode(_MANIFEST).decode()}))
    answer('GET', f'{prefix}/pulls/7', (200, pull))
    answer(verb, f'{prefix}/pulls/7/merge', (status, {'merged': status == 200, 'message': 'head moved'}))
    answer('DELETE', f'{prefix}/git/refs/heads/{head_ref}', (204, None))
    quoted = urllib.parse.quote(head_ref, safe='')
    answer('GET', f'{prefix}/branches/{quoted}', (200, {'name': head_ref, 'commit': {'id': HEAD, 'sha': HEAD}}))
    answer('DELETE', f'{prefix}/branches/{quoted}', (204, None))
    answer('GET', f'{prefix}/pulls', (200, list(stacked)))  # the landing lists open PRs stacked on its head (#1047)
    for child in stacked:
        number = child['number']
        answer(
            'POST',
            f'{prefix}/issues/{number}/comments',
            (201, {'id': 1, 'body': 'b', 'html_url': '', 'user': {'login': 'u'}}),
        )
        answer('PATCH', f'{prefix}/pulls/{number}', (200, {**child, 'base': {'ref': 'integrate/main'}}))
    forge = ClientForge(url, 'secret', transport=loopback)
    with contextlib.suppress(ForgeCallFailed):
        forge.merge(7, head=HEAD, message=merge_message(7, 'integrate/main', 'review-bot is down', 'w'))
    return list(Recorder.received)


def _deleted(sent: list[Any], prefix: str, head_ref: str) -> bool:
    """Whether the head was deleted, after the merge: GitHub by a ref DELETE, Gitea by a branch DELETE."""
    routes = {f'{prefix}/git/refs/heads/{head_ref}', f'{prefix}/branches/{urllib.parse.quote(head_ref, safe="")}'}
    return any(r['method'] == 'DELETE' and r['path'] in routes for r in sent)


def test_a_break_glass_merge_overrides_a_gitea_required_check(loopback: Loopback) -> None:
    """Gitea merges past an unmet required check only when the admitted login ASKS (``force_merge``).

    Measured 2026-11-22: a one-branch repo whose branch requires its check workflow refused the wave's merge while
    that check was pending -- the request never asked. PLANTED: GitHub has no such flag; its ruleset names the actor.
    """
    (gitea,) = [r for r in _merge_head(loopback, *_BACKENDS[1], head_ref='pr/x') if r['path'].endswith('/merge')]
    assert gitea['body']['force_merge'] is True
    Recorder.received.clear()
    (github,) = [r for r in _merge_head(loopback, *_BACKENDS[0], head_ref='pr/x') if r['path'].endswith('/merge')]
    assert 'force_merge' not in github['body']


@pytest.mark.parametrize(('url', 'prefix', 'verb'), _BACKENDS)
def test_a_break_glass_merge_deletes_its_ephemeral_head(loopback: Loopback, url: str, prefix: str, verb: str) -> None:
    """D18: every merge path deletes its pr/ head -- break-glass as the integration path does."""
    assert _deleted(_merge_head(loopback, url, prefix, verb, head_ref='pr/task/feature'), prefix, 'pr/task/feature')


def test_a_break_glass_merge_on_github_retargets_a_pr_stacked_on_its_head(loopback: Loopback) -> None:
    """#1047: GitHub closes a PR whose base is deleted, so the landing moves a stacked child onto its own base first.

    PLANTED CONTROL for the empty open-PR list the other merges are served: a child on the head IS retargeted.
    """
    child = {'number': 8, 'title': 'c', 'body': '', 'state': 'open', 'html_url': '', 'user': {'login': 'u'},
             'head': {'ref': 'pr/task/child', 'sha': HEAD},
             'base': {'ref': 'pr/task/feature'}, 'labels': []}  # fmt: skip
    sent = _merge_head(loopback, *_BACKENDS[0], head_ref='pr/task/feature', stacked=[child])
    (moved,) = [r for r in sent if r['method'] == 'PATCH']
    assert moved['path'] == '/repos/owner/gamma/pulls/8'
    assert moved['body'] == {'base': 'integrate/main'}
    assert _deleted(sent, '/repos/owner/gamma', 'pr/task/feature')


@pytest.mark.parametrize('head_ref', ['main', 'integrate/main', 'lane/not-ephemeral'])
@pytest.mark.parametrize(('url', 'prefix', 'verb'), _BACKENDS)
def test_a_break_glass_merge_never_deletes_a_long_lived_or_undeclared_head(
    loopback: Loopback, url: str, prefix: str, verb: str, head_ref: str
) -> None:
    """PLANTED CONTROL: the trunk, a declared session and a head outside every ephemeral glob are kept."""
    assert not _deleted(_merge_head(loopback, url, prefix, verb, head_ref=head_ref), prefix, head_ref)


def test_a_moved_head_is_neither_merged_nor_deleted(loopback: Loopback) -> None:
    """PLANTED CONTROL: GitHub refuses a moved head (409); no delete follows the refused merge."""
    url, prefix, verb = _BACKENDS[0]
    sent = _merge_head(loopback, url, prefix, verb, head_ref='pr/task/feature', status=409)
    assert not any(r['method'] == 'DELETE' for r in sent)


# User ruling 2026-11-04: "break glass still sends three messages -- one final acceptance is enough". A wave sends
# ONE alert, its summary, when it ENDS (closed, cap reached, expired) and only if it merged; never one per merge.


def _titles(host: Host) -> list[str]:
    return [a[0] for a in host.alerts]


def _outcomes(host: Host) -> list[str]:
    assert host.config.breakglass is not None
    log = Path(host.config.breakglass.log).read_text(encoding='utf-8').splitlines()
    return [json.loads(line)['outcome'] for line in log]


def _wave_id(host: Host) -> str:
    return next(line for line in host.ask('status').splitlines() if line.startswith('wave ')).split()[1][:-1]


def _summary(host: Host) -> str:
    return f'break-glass wave {_wave_id(host)} ended: AUDIT AND ACKNOWLEDGE'


def test_opening_a_wave_alerts_nothing_and_is_audited(host: Host) -> None:
    host.open()
    assert host.alerts == []
    assert _outcomes(host) == ['opened']


def test_a_merge_alerts_nothing_while_the_wave_is_open(host: Host) -> None:
    host.open()
    host.merge()
    host.merge(pr=8)
    assert host.alerts == []
    assert _outcomes(host) == ['opened', 'merged', 'folds', 'merged', 'folds']


def test_closing_a_wave_that_merged_sends_one_summary_of_every_merge(host: Host) -> None:
    host.open()
    host.merge()
    host.merge(pr=8, reason='numerics-lab gate is wedged')
    host.ask('close')
    [(title, body)] = host.alerts
    assert title == _summary(host)
    assert f'{ALPHA}#7 at {HEAD} by key {KEY}: review-bot is down' in body
    assert f'{ALPHA}#8 at {HEAD} by key {KEY}: numerics-lab gate is wedged' in body
    assert f'by key {KEY} under consent ' in body  # who opened it, under which grant
    assert 'opened 20' in body  # the window: when it opened and when it ended
    assert 'ended 20' in body


def test_reaching_the_cap_ends_the_wave_and_sends_its_summary(host: Host) -> None:
    host.open(max_merges=2)
    host.merge()
    assert host.alerts == []
    host.merge(pr=8)
    assert _titles(host) == [_summary(host)]
    assert 'audit' in host.ask('status')  # ended, not open
    host.ask('close')
    host.server.tick()
    assert len(host.alerts) == 1


@pytest.mark.parametrize('merged', [True, False])
def test_an_expired_wave_sends_its_summary_only_if_it_merged(host: Host, *, merged: bool) -> None:
    host.open(hours=1)
    if merged:
        host.merge()
    host.later(HOUR + 1)
    host.server.tick()
    assert _titles(host) == ([_summary(host)] if merged else [])
    assert _outcomes(host)[-1] == ('summarized' if merged else 'closed')


def test_closing_an_empty_wave_alerts_nothing_and_is_audited(host: Host) -> None:
    host.open()
    host.ask('close')
    host.server.tick()
    assert host.alerts == []
    assert _outcomes(host) == ['opened', 'closed']


def test_the_summary_is_sent_once_however_often_the_tick_runs(host: Host) -> None:
    host.open()
    host.merge()
    host.ask('close')
    for _ in range(3):
        host.later(24 * HOUR)
        host.server.tick()
    assert _titles(host) == [_summary(host)]  # no reminders either: one wave, one message


def test_a_summary_no_channel_delivered_is_resent_by_the_next_tick_only(host: Host) -> None:
    host.open()
    host.merge()
    host.delivers = False
    host.ask('close')
    host.server.tick()
    assert _titles(host) == [_summary(host)] * 2  # tried on close, retried by the tick
    host.delivers = True
    host.server.tick()
    host.server.tick()
    assert _titles(host) == [_summary(host)] * 3  # delivered once, then never again


def test_a_raising_channel_is_a_failed_delivery_retried_next_tick(host: Host) -> None:
    host.open()
    host.merge()
    server = host.server

    def broken(_title: str, _body: str) -> bool:
        unreachable = 'telegram unreachable'
        raise OSError(unreachable)

    server.alert = broken
    server.handle(json.dumps({'action': 'close'}))
    host.server.tick()
    assert _titles(host) == [_summary(host)]
    assert _outcomes(host).count('summarized') == 1


def test_planted_control_a_wave_marked_summarized_is_never_resent(host: Host) -> None:
    host.open()
    host.merge()
    host.delivers = False
    host.ask('close')
    assert host.config.breakglass is not None
    state = Path(host.config.breakglass.state) / 'waves' / f'{_wave_id(host)}.json'
    data = json.loads(state.read_text(encoding='utf-8'))
    assert data['summarized'] is None  # control: the failed delivery left it unmarked ...
    data['summarized'] = NOW
    state.write_text(json.dumps(data), encoding='utf-8')
    host.delivers = True
    host.server.tick()
    assert _titles(host) == [_summary(host)]  # ... and the mark alone stops the resend


def test_the_summary_carries_no_secret(host: Host) -> None:
    host.open()
    host.merge()
    host.ask('close')
    assert host.config.breakglass is not None
    body = host.alerts[0][1]
    assert host.config.consent is not None
    secrets = [host.config.consent.totp, *host.config.breakglass.tokens.values()]
    for path in (Path(name) for name in secrets):
        if path.is_file():
            assert path.read_text(encoding='utf-8').strip() not in body
    assert host.code() not in body


def test_a_wave_written_before_summaries_reads_as_already_summarized(host: Host) -> None:
    host.open()
    host.merge()
    host.delivers = False
    host.ask('close')
    assert host.config.breakglass is not None
    state = Path(host.config.breakglass.state) / 'waves' / f'{_wave_id(host)}.json'
    data = json.loads(state.read_text(encoding='utf-8'))
    del data['summarized'], data['key']
    data['reminded'] = None  # the earlier format: it alerted on close and reminded
    state.write_text(json.dumps(data), encoding='utf-8')
    host.delivers = True
    host.server.tick()
    assert _titles(host) == [_summary(host)]  # the close's try only: an old wave is never re-alerted


def _merged_lines(host: Host) -> list[dict[str, object]]:
    assert host.config.breakglass is not None
    lines = Path(host.config.breakglass.log).read_text(encoding='utf-8').splitlines()
    return [json.loads(line) for line in lines if json.loads(line)['outcome'] == 'merged']


def _comments(host: Host) -> list[str]:
    return [str(call[2]) for call in host.forge.calls if call[0] == 'comment']


def test_an_untested_head_merges_in_an_open_wave_and_says_untested(host: Host) -> None:
    # User ruling 2026-11-11: break-glass bypasses the tests too -- and the audit says so.
    host.forge.posted = [CommitStatus('pr-current', 'failure', 'stale lock', '')]
    host.open()
    said = host.merge()
    assert 'merged untested' in said
    assert [call for call in host.forge.calls if call[0] == 'merge']
    (line,) = _merged_lines(host)
    assert str(line['tests']).startswith('untested: ')
    assert 'tests/security is not yet judged' in str(line['tests'])
    assert any('merged untested' in body for body in _comments(host))


def test_planted_control_the_same_untested_head_without_a_wave_is_refused(host: Host) -> None:
    host.forge.posted = [CommitStatus('pr-current', 'failure', 'stale lock', '')]
    with pytest.raises(BreakglassRefused, match='no break-glass wave is open'):
        host.merge()
    assert not [call for call in host.forge.calls if call[0] == 'merge']
    assert not _merged_lines(host)


def test_a_red_head_merges_with_its_reds_named(host: Host) -> None:
    host.forge.posted = [GREEN[1], CommitStatus('tests/base', 'failure', 'VERDICT result=fail', '')]
    host.open()
    assert 'merged red (tests/base)' in host.merge()
    (line,) = _merged_lines(host)
    assert str(line['tests']).startswith('red: tests/base; ')
    assert any('merged red (tests/base)' in body for body in _comments(host))
    host.ask('close')
    assert 'red: tests/base' in host.alerts[-1][1]  # the wave's one summary names it too


def test_every_declared_test_green_merges_as_passed(host: Host) -> None:
    host.open()
    assert 'merged' in host.merge()
    assert [line['tests'] for line in _merged_lines(host)] == ['passed']


_ALARM = 'tests/test_arch_module_size_alarm.py::test_the_debt_is_exactly_the_modules_that_are_over_the_band'


@pytest.mark.parametrize(
    'head', [{'a.py', 'b.py'}, {'a.py'}, set()], ids=['new-subject', 'same-subjects', 'gone-subject']
)
def test_a_red_the_base_carries_merges_and_records_only_its_new_subjects(host: Host, head: set[str]) -> None:
    """D13/D18, PLANTED: the base's alarm names a.py; under the wave a head naming b.py too merges, b.py ON RECORD."""
    host.forge.posted = [GREEN[1], CommitStatus('tests/base', 'failure', 'VERDICT result=fail', '')]
    host.forge.prints = {
        HEAD: {'tests/base': {_ALARM: frozenset(head)}},
        'integrate/main': {'tests/base': {_ALARM: frozenset({'a.py'})}},
    }
    host.open()
    assert 'merged red (tests/base)' in host.merge()
    [tests] = [line['tests'] for line in _merged_lines(host)]
    if 'b.py' not in head:
        assert 'new failure subjects' not in str(tests)
        return
    recorded = str(tests).split('new failure subjects', 1)[1].split(')')[0]
    assert 'b.py' in recorded, 'the new subject is recorded by name'
    assert 'a.py' not in recorded, 'only the NEW subject is named'
    assert any('b.py' in body for body in _comments(host))


def test_with_no_wave_the_merge_check_still_refuses_the_new_subject() -> None:
    """D18 CONTROL: outside break-glass the same new subject is the merge check's refusal, naming it."""
    statuses = [CommitStatus('tests/base', 'failure', 'VERDICT result=fail', '')]
    prints = {HEAD: {'tests/base': {_ALARM: frozenset({'a.py', 'b.py'})}},
              'integrate/main': {'tests/base': {_ALARM: frozenset({'a.py'})}}}  # fmt: skip
    why = hidden_reds(prints.__getitem__, HEAD, 'integrate/main', statuses)
    assert why is not None
    assert 'b.py' in why


@pytest.fixture(autouse=True)
def _hpc_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    """These repos are served by an HPC executor: the family binds tests, merge and prune there (planted)."""
    carry(monkeypatch, HPC_REPO)


# -- the emergency trunk promotion (user ruling D105) -----------------------------------------------------------------


def _promote(host: Host, **overrides: object) -> str:
    host.forge.manifests[HEAD] = DECLARED
    return host.ask('promote', **{'repo': ALPHA, 'sha': HEAD, 'reason': 'CI is down for a day', **overrides})


def test_a_promotion_outside_a_wave_is_refused_and_pushes_nothing(host: Host) -> None:
    with pytest.raises(BreakglassRefused, match='no break-glass wave is open'):
        _promote(host)
    assert host.forge.calls == []


def test_a_promotion_inside_a_wave_pushes_the_trunk_counts_and_audits_and_posts_nothing(host: Host) -> None:
    host.open(max_merges=2)
    host.forge.posted = []  # untested: the wave waives the parts, and says so
    said = _promote(host)
    assert said.startswith(f'promoted {ALPHA} main bbbbbbbbbbbb -> {HEAD[:12]}')
    assert 'untested' in said
    assert host.forge.calls == [('fast_forward', 0, f'main<-integrate/main@{HEAD}')]  # no comment, no status
    report = host.ask('close')
    assert f'{ALPHA} main promoted to {HEAD} by key {KEY}: CI is down for a day (parts: untested' in report


def test_a_promotion_counts_against_the_cap(host: Host) -> None:
    host.open(max_merges=1)
    assert 'the cap of 1 ended the wave' in _promote(host)
    with pytest.raises(BreakglassRefused, match='no break-glass wave is open'):
        _promote(host)


def test_a_promotion_that_cannot_fast_forward_is_refused_and_not_counted(host: Host) -> None:
    host.open(max_merges=1)
    host.forge.refuse_ff = 'main (cccccccccccc) is not an ancestor of aaaaaaaaaaaa: it cannot fast-forward'
    with pytest.raises(BreakglassRefused, match='cannot fast-forward'):
        _promote(host)
    host.forge.refuse_ff = ''
    assert _promote(host).startswith('promoted')  # CONTROL: the refusal spent nothing of the cap


def test_a_promotion_of_an_unserved_repo_or_without_a_reason_is_refused(host: Host) -> None:
    host.open()
    with pytest.raises(BreakglassRefused, match='not a repository this host serves'):
        _promote(host, repo='forge.example/o/unknown')
    with pytest.raises(BreakglassRefused, match='a reason of at least'):
        _promote(host, reason='short')
    assert host.forge.calls == []


def test_fast_forward_pushes_an_integration_commit_and_refuses_one_off_it_or_not_a_fast_forward(
    tmp_path: Path,
) -> None:
    """PLANTED both ways, against a real bare repository: only an integration commit containing the trunk moves it."""
    bare, work = clone_pair(tmp_path)
    url = bare.as_uri()
    tip = advance(work, 'integrate/main', 'i1.txt', 'i\n')
    stray = advance(work, 'side', 'stray.txt', 's\n')
    with pytest.raises(NotFastForward, match='not a commit of integrate/main'):
        fast_forward(url, '', 'main', 'integrate/main', stray)
    old = git_out(bare, 'rev-parse', 'main')
    assert fast_forward(url, '', 'main', 'integrate/main', tip) == old
    assert git_out(bare, 'rev-parse', 'main') == tip
    run_git(work, 'fetch', '-q', 'origin')
    advance(work, 'main', 'hotfix.txt', 'h\n')
    later = advance(work, 'integrate/main', 'i2.txt', 'i2\n')
    with pytest.raises(NotFastForward, match='cannot fast-forward'):
        fast_forward(url, '', 'main', 'integrate/main', later)


@pytest.mark.parametrize(
    ('extra', 'why'),
    [
        ('wave_hours_max = 4.0', r'wave_hours_max = 4.0 is retired.*write wave_ceiling = "4 h"'),
        ('wave_ceiling = 4', r'wave_ceiling = 4 is a bare number'),
    ],
)
def test_the_wave_ceiling_carries_its_unit(tmp_path: Path, extra: str, why: str) -> None:
    """User ruling 2026-11-25: a duration is declared with its unit; the unit-suffixed key is refused with its line."""
    with pytest.raises(ValueError, match=why):
        config(tmp_path, [], extra=extra)


@pytest.mark.parametrize(
    ('params', 'ceiling'),
    [
        ({'hours': 24, 'max_merges': 150}, 'max_merges_max = 10: ask for fewer --max-merges'),
        ({'hours': 25, 'max_merges': 1}, r'wave_ceiling = 24 h]: ask for fewer --hours'),
    ],
)
def test_a_preflight_status_refuses_a_bound_open_would_refuse(
    roomy: Host, params: dict[str, float], ceiling: str
) -> None:
    with pytest.raises(BreakglassRefused, match=ceiling):
        roomy.ask('status', params=params)
    assert roomy.ask('status', params={'hours': 24, 'max_merges': 10}).endswith('no wave')  # control: the ceilings
    assert 'open for 24 h' in roomy.open(hours=24, max_merges=10)


def test_status_params_must_be_an_object(host: Host) -> None:
    with pytest.raises(BreakglassRefused, match='params must be'):
        host.ask('status', params=[1])


def test_a_request_the_role_lock_keeps_busy_is_audited_never_alerted(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hosts-config #149/#150: a merge sent while the wave tick held the lock crashed with a traceback and an alert."""
    host.open()

    @contextlib.contextmanager
    def busy(state: Path) -> Iterator[None]:
        msg = f'another break-glass session held {state / "role.lock"} for 60 s'
        raise StateBusy(msg)
        yield  # pragma: no cover

    monkeypatch.setattr(breakglass_module, 'exclusive', busy)
    with pytest.raises(StateBusy):
        host.merge()
    assert host.forge.calls == []
    assert host.alerts == []  # nothing happened: no FAILED alert for a request the next attempt serves
    assert host.config.breakglass is not None
    last = json.loads(Path(host.config.breakglass.log).read_text(encoding='utf-8').splitlines()[-1])
    assert last['action'] == 'merge'
    assert last['outcome'].startswith('busy: another break-glass session held')


@dataclass
class _Sweeping(FakeForge):
    """A forge listing one PR, recording whether the role lock was free while the sweep read it."""

    state_dir: Path = Path()
    free_while_listing: list[bool] = field(default_factory=list)

    def open_pulls(self) -> list[Pull]:
        with held(self.state_dir / 'role.lock') as got:
            self.free_while_listing.append(got)
        return [Pull(7, self.base, self.head, draft=False)]


def test_the_tick_holds_the_role_lock_only_around_each_landing_never_its_forge_reads(host: Host) -> None:
    """The tick swept every served repo's forge under the lock, past a request's 60 s wait (hosts-config #149/#150)."""
    assert host.config.breakglass is not None
    host.forge = _Sweeping(state_dir=Path(host.config.breakglass.state))
    host.open()
    assert 'open' in host.server.tick()
    assert host.forge.free_while_listing  # every served repo was listed ...
    assert all(host.forge.free_while_listing)  # ... with the role lock free for a request


def test_the_serve_verb_says_a_busy_lock_as_busy_exit_1_never_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Busy:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        def handle(self, _line: str) -> str:
            msg = 'another break-glass session held /var/lib/role.lock for 60 s'
            raise StateBusy(msg)

    monkeypatch.setattr(hostverbs.install, 'family_env', lambda _role: {})
    monkeypatch.setattr(hostverbs.consentverbs, 'ends', lambda _config, **_kw: (None, None))
    monkeypatch.setattr(hostverbs.breakglass, 'Server', Busy)
    monkeypatch.setattr(hostverbs.sys, 'stdin', io.StringIO('{"action": "status"}\n'))
    config = SimpleNamespace(breakglass=SimpleNamespace(), path='ops.toml')
    assert hostverbs.breakglass_verb(cast('OpsConfig', config), 'serve') == 1
    err = capsys.readouterr().err
    assert err.startswith('busy: another break-glass session held /var/lib/role.lock for 60 s')
    assert 'send it again' in err
    assert 'Traceback' not in err


def test_status_names_the_version_it_runs_and_the_bounds_it_judged(host: Host) -> None:
    """The preflight's proof the server is new enough: its sha, and that it judged the params it was given."""
    judged = host.ask('status', params={'hours': 2, 'max_merges': 3})
    assert BOUNDS_JUDGED in judged
    assert server_version(judged) == 'unknown'  # a host with no recordable commit says so, never blank
    assert BOUNDS_JUDGED not in host.ask('status')  # planted control: no params, nothing claimed judged
    named = dataclasses.replace(host.server, version='d99d7f6e' * 5)
    assert server_version(named.handle('{"action": "status"}')) == 'd99d7f6e' * 5


REVIEWED = 'e' * 40


def test_at_an_ancestor_lands_that_commit_and_leaves_the_pr_open(host: Host) -> None:
    """v1 #3315: the reviewed sha lands while later commits stay on the branch; the PR is never closed."""
    host.open()
    said = host.merge(at=REVIEWED)
    assert f'{ALPHA}#7 at {REVIEWED[:12]}' in said
    assert [call[0] for call in host.forge.calls] == ['merge_at', 'contains', 'comment', 'folds']
    assert host.forge.calls[0][2].startswith(f'integrate/main@{REVIEWED}')
    assert f'Landed: {REVIEWED}' in host.forge.calls[0][2]  # the merge commit records the landed sha
    assert host.forge.calls[1][2] == f'integrate/main@{REVIEWED}'  # the branch is judged to hold THAT sha
    assert host.forge.read == [REVIEWED]  # its tests are read at the landed sha, never the head
    body = host.forge.calls[2][2]
    assert f'of {REVIEWED[:12]} into integrate/main, merged' in body
    assert f'#7 stays OPEN: the commits after {REVIEWED[:12]} up to {HEAD[:12]} remain on its branch' in body


def test_at_a_commit_the_head_does_not_descend_from_is_refused_naming_the_door(host: Host) -> None:
    host.open()
    host.forge.refuse_at = f'{REVIEWED[:12]} is not an ancestor of #7 head {HEAD[:12]}. Door: name a commit of it'
    with pytest.raises(BreakglassRefused, match=r'not an ancestor of #7 head .*Door:'):
        host.merge(at=REVIEWED)
    assert host.forge.calls == []
    host.forge.refuse_at = ''
    assert 'merged' in host.merge(at=REVIEWED)  # CONTROL: the refusal spent nothing


def test_at_the_head_lands_that_exact_sha_never_the_prs_merge(host: Host) -> None:
    """v1 #3364: a PR merge lands the head the forge holds THEN; --at equal to the head lands exactly that sha."""
    host.open()
    host.merge(at=HEAD)
    assert [call[0] for call in host.forge.calls] == ['merge_at', 'contains', 'comment', 'folds']
    assert host.forge.calls[0][2].startswith(f'integrate/main@{HEAD}')
    assert 'stays OPEN' not in host.forge.calls[2][2]  # nothing remains on the branch to name


def test_a_head_moved_since_the_review_is_refused_naming_both(host: Host) -> None:
    host.open()
    with pytest.raises(BreakglassRefused, match=rf'#7 head is {HEAD[:12]}, not the {REVIEWED[:12]}'):
        host.merge(head=REVIEWED, at=REVIEWED)
    assert host.forge.calls == []


def test_the_forge_refusing_a_moved_head_is_reported(host: Host) -> None:
    host.open()
    host.forge.refuse_merge = MergeRefused(
        'the head moved: re-review it', ForgeCallFailed(Report(('POST', '/pulls/7/merge'), (), 1))
    )
    host.forge.holds = False
    with pytest.raises(BreakglassRefused, match='the head moved'):
        host.merge()
    assert host.forge.calls[0][0] == 'merge'


def test_the_audit_records_the_pr_head_and_the_landed_sha(host: Host) -> None:
    host.open()
    host.merge(at=REVIEWED)
    assert host.config.breakglass is not None
    lines = [json.loads(line) for line in Path(host.config.breakglass.log).read_text(encoding='utf-8').splitlines()]
    merged = next(line for line in lines if line.get('outcome') == 'merged')
    assert (merged['head'], merged['landed']) == (HEAD, REVIEWED)


def test_merge_at_pushes_a_merge_of_the_ancestor_and_refuses_one_off_the_head(tmp_path: Path) -> None:
    """PLANTED both ways, against a real bare repository: only an ancestor of the PR head lands, as a merge commit."""
    bare, work = clone_pair(tmp_path)
    url = bare.as_uri()
    reviewed = advance(work, 'pr/x', 'x1.txt', 'x\n')
    head = advance(work, 'pr/x', 'x2.txt', 'x2\n')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{head}:refs/pull/7/head')
    moved = advance(work, 'integrate/main', 'i1.txt', 'i\n')
    stray = advance(work, 'side', 'stray.txt', 's\n')
    with pytest.raises(NotAncestor, match=rf'{stray[:12]} is not an ancestor of #7 head {head[:12]}.*Door:'):
        merge_at(url, '', 7, sha=stray, integration='integrate/main', message='m\n')
    assert git_out(bare, 'rev-parse', 'integrate/main') == moved
    tip = merge_at(url, '', 7, sha=reviewed, integration='integrate/main', message='chore(merge): m\n')
    assert git_out(bare, 'rev-parse', 'integrate/main') == tip
    assert git_out(bare, 'rev-parse', f'{tip}^1', f'{tip}^2').split() == [moved, reviewed]
    assert 'x2.txt' not in git_out(bare, 'ls-tree', '--name-only', tip)


def test_the_tick_alarms_a_served_repo_whose_relock_stalled(host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    """RELOCK-IS-CURRENT (PROPOSED): the hourly tick reads each served repo's lock by lock/lag and alerts once."""
    from dev_lab.ops import relockwatch  # noqa: PLC0415 -- the watch the tick runs

    late = ('uv.lock pins lab-commons 3 landings (51.9 h) behind its integrate/main (window 8.0 h)',)
    monkeypatch.setattr(relockwatch, 'floating_lag', lambda _lock, _window: late)
    host.forge.lock = 'LOCK'
    host.server.tick()
    host.server.tick()
    stalled = [title for title, _ in host.alerts if title.startswith('RELOCK STALLED')]
    assert len(stalled) == 1, host.alerts
    assert host.forge.dispatched == ['relock.yml@integrate/main'], 'no run listed: the host dispatched it once'


def test_a_landing_cleans_its_folds_in_the_same_merge_and_a_failed_cleanup_never_undoes_it(host: Host) -> None:
    """User ruling 2026-12-06: folds are cleaned AT landing, in the same operation; a failure is said, never undone."""
    host.open()
    said = host.merge()
    assert said.startswith(f'merged {ALPHA}#7'), said
    assert 'folds cleaned' in said, said
    assert ('folds', 7, TIP) in host.forge.calls, 'cleaned at the tip that holds the landing'
    host.forge.folds_said = 'folds NOT cleaned -- fetching failed; the serve sweep retries'
    again = host.merge(pr=8)
    assert again.startswith(f'merged {ALPHA}#8'), again
    assert 'folds NOT cleaned' in again, again
    assert host.config.breakglass is not None
    audit = Path(host.config.breakglass.log).read_text(encoding='utf-8')
    assert 'folds NOT cleaned' in audit, 'the landing log carries the failed cleanup'


def test_a_not_merged_the_merge_keeps_failing_is_commented_once_per_head_and_cause(host: Host) -> None:
    """#1724 carried a NOT MERGED comment every 5 minutes: one comment per (PR, head, cause), the audit per try."""
    host.open()
    host.forge.refuse_merge = MergeRefused(
        'conflicts with integrate/main', ForgeCallFailed(Report(('POST', '/m'), (), 1))
    )
    host.forge.holds = False
    for _ in range(3):
        with pytest.raises(BreakglassRefused):
            host.merge()
    assert sum('NOT MERGED' in body for body in _comments(host)) == 1
    host.forge.head = 'f' * 40  # a new head is a new notice
    with pytest.raises(BreakglassRefused):
        host.merge(head='f' * 40)
    assert sum('NOT MERGED' in body for body in _comments(host)) == 2


REVIEWER, AUTHOR = 'rev-seat', 'author-seat'
AUTOLAND = (
    f'[ops.breakglass.autoland]\nenabled = true\nreviewers = ["{REVIEWER}"]\ncompile_check = ["cc-seat"]\n'
    f'logins = {{ "{REVIEWER}" = ["rev-bot"], "cc-seat" = ["cc-bot"] }}\n'
)
RED = [GREEN[1], CommitStatus('tests/base', 'failure', 'scope=full ran=3 hands=-', '')]
_LOGINS = {REVIEWER: 'rev-bot', 'cc-seat': 'cc-bot'}


@dataclass
class _Reviewed(FakeForge):
    """A forge listing PR 7 with its author seat, changed paths, board comments and tree judges."""

    author_seat: str = AUTHOR
    paths: tuple[str, ...] = ('src/a.py',)
    board: list[tuple[str, str]] = field(default_factory=list)
    conflict: str = ''
    trees: list[str] = field(default_factory=list)

    def open_pulls(self) -> list[Pull]:
        return [Pull(7, self.base, self.head, draft=False)]

    def author(self, number: int) -> tuple[str, str]:
        del number
        return self.author_seat, 'author-bot'

    def changed_paths(self, number: int) -> tuple[str, ...]:
        del number
        return self.paths

    def board_comments(self, number: int) -> list[tuple[int, str, str]]:
        del number
        return [(i, login, body) for i, (login, body) in enumerate(self.board)]

    def tree_walls(self, number: int, base: str, head: str) -> tuple[str, tuple[str, ...]]:
        self.trees.append(f'{number}:{base}@{head}')
        return self.conflict, ()

    def said(self, seat: str, line: str, *, login: str = '') -> None:
        login = login or _LOGINS.get(seat, f'{seat}-bot')
        self.board.append((login, f'[{seat} · claude · pr/x/integration]\n{line}'))


def _autoland_host(tmp_path: Path, *, extra: str = AUTOLAND) -> Host:
    return Host(config(tmp_path, [], extra=extra, glass=(GLASS[0],)), forge=_Reviewed())


def _merges(host: Host) -> list[str]:
    return [str(call[2]) for call in host.forge.calls if call[0] == 'merge']


def test_autoland_is_off_by_default_and_reads_nothing(tmp_path: Path) -> None:
    host = _autoland_host(tmp_path, extra='')
    assert isinstance(host.forge, _Reviewed)
    host.forge.said(REVIEWER, f'LAND {HEAD}')
    host.server.tick()
    assert _merges(host) == []
    assert _comments(host) == []


def test_autoland_lands_a_reviewed_head_without_a_wave(tmp_path: Path) -> None:
    host = _autoland_host(tmp_path)
    assert isinstance(host.forge, _Reviewed)
    host.forge.said(REVIEWER, f'LAND {HEAD[:9]}')
    said = host.server.tick()
    assert f'auto-landed {ALPHA}#7' in said, said
    assert _merges(host)
    assert 'Auto-Land: ' in _merges(host)[0]
    assert 'Break-Glass' not in _merges(host)[0]
    assert host.forge.trees == [f'7:integrate/main@{HEAD}']


def test_autoland_waits_and_says_so_once_per_head_and_missing_gates(tmp_path: Path) -> None:
    host = _autoland_host(tmp_path)
    assert isinstance(host.forge, _Reviewed)
    host.forge.paths = ('rust/crates/a/src/lib.rs',)
    host.server.tick()
    host.server.tick()
    assert len(_comments(host)) == 1
    assert '- LAND:' in _comments(host)[0]
    assert host.forge.trees == []  # no clone while a comment gate holds
    host.forge.said(REVIEWER, f'LAND {HEAD}')
    host.server.tick()
    host.server.tick()
    assert len(_comments(host)) == 2
    assert '- CC:' in _comments(host)[1]
    assert _merges(host) == []
    host.forge.said('cc-seat', f'CC {HEAD}: pass')
    host.server.tick()
    assert len(_merges(host)) == 1


def test_autoland_never_counts_the_authors_own_land_nor_lands_while_paused_or_conflicted(tmp_path: Path) -> None:
    host = _autoland_host(tmp_path)
    assert isinstance(host.forge, _Reviewed)
    host.forge.author_seat = REVIEWER
    host.forge.said(REVIEWER, f'LAND {HEAD}')
    host.server.tick()
    assert _merges(host) == []
    host.forge.author_seat = AUTHOR
    host.forge.conflict = 'src/a.py'
    host.server.tick()
    assert _merges(host) == []
    assert '- CONFLICT:' in _comments(host)[-1]
    host.forge.conflict = ''
    host.forge.pause = Pause(9, 'integrator', '2026-12-07T00:00:00Z', 'investigating')
    host.server.tick()
    assert _merges(host) == []


def test_autoland_never_counts_a_land_whose_forge_login_is_not_the_seats(tmp_path: Path) -> None:
    """User ruling 2026-12-07 (2): the stamp alone never counts."""
    host = _autoland_host(tmp_path)
    assert isinstance(host.forge, _Reviewed)
    host.forge.said(REVIEWER, f'LAND {HEAD}', login='impostor')
    host.server.tick()
    assert _merges(host) == []
    assert '- LAND:' in _comments(host)[-1]


def _red_with(host: Host, ids: set[str]) -> None:
    host.forge.posted = list(RED)
    host.forge.prints = {
        HEAD: {'tests/base': {_ALARM: frozenset(ids)}},
        'integrate/main': {'tests/base': {_ALARM: frozenset({'a.py'})}},
    }


def test_autoland_requires_the_tests_by_default_and_admits_an_inherited_red(tmp_path: Path) -> None:
    """User ruling 2026-12-07 (1): every required part PASS, or every failing id also red on the base (D18)."""
    host = _autoland_host(tmp_path)
    assert isinstance(host.forge, _Reviewed)
    host.forge.said(REVIEWER, f'LAND {HEAD}')
    _red_with(host, {'a.py', 'b.py'})
    host.server.tick()
    assert _merges(host) == []
    assert '- TESTS:' in _comments(host)[-1]
    assert 'b.py' in _comments(host)[-1]
    _red_with(host, {'a.py'})  # every failing id is inherited from the base
    host.server.tick()
    assert len(_merges(host)) == 1


def test_autoland_holds_a_red_that_records_no_failing_id(tmp_path: Path) -> None:
    host = _autoland_host(tmp_path)
    assert isinstance(host.forge, _Reviewed)
    host.forge.said(REVIEWER, f'LAND {HEAD}')
    host.forge.posted = list(RED)
    host.server.tick()
    assert _merges(host) == []
    assert 'records no failing id' in _comments(host)[-1]


def test_autoland_with_require_tests_false_lands_on_gates_one_to_six(tmp_path: Path) -> None:
    """User follow-up 2026-12-07: gate 7 off for this repo -- a red head lands on the review gates alone."""
    extra = AUTOLAND + f'[ops.breakglass.autoland.repos."{ALPHA}"]\nrequire_tests = false\n'
    host = _autoland_host(tmp_path, extra=extra)
    assert isinstance(host.forge, _Reviewed)
    host.forge.said(REVIEWER, f'LAND {HEAD}')
    _red_with(host, {'a.py', 'b.py'})
    host.server.tick()
    assert len(_merges(host)) == 1
