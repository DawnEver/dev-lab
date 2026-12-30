"""THE FORGE IS THE ONLY FEEDBACK CHANNEL: host cards, live progress and the queue, read from a REAL loopback forge."""

from __future__ import annotations

import dataclasses
import http.client
import json
import re
import socket
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from _forge_fake import Loopback, Recorder, answer, client, credential_env, git_out, make_repo, run_git, serve
from _roles_fixtures import HPC_REPO, carry, seats_family
from lab_commons.compute.model import Candidate
from lab_commons.hpc.shell import FULL
from lab_commons.outcomes import Conclusion

from dev_lab.dev import forgehosts, forgequeue, forgequeueshow, forgeschedule
from dev_lab.dev.branchactivity import UNKNOWN
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgeclaim import Claim
from dev_lab.dev.forgehosts import HostCard, card_owners, publish, read_cards
from dev_lab.dev.forgerequest import UndeclaredRequest, request_context
from dev_lab.dev.forgerequestline import request_line
from dev_lab.dev.hostsissue import HOSTS_TITLE
from dev_lab.dev.platformparts import Part

NOW = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)
NOW_HTTP = 'Sun, 11 Oct 2026 12:00:00 GMT'
API = '/api/v1/repos/o/r'
FORGE = Forge('forge.example.org', 'o', 'r')


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    for httpd in serve():
        Recorder.date = NOW_HTTP
        yield httpd


def _issue(number: int, title: str) -> dict[str, object]:
    url = f'https://forge.example.org/o/r/issues/{number}'
    return {'number': number, 'title': title, 'state': 'open', 'body': '', 'html_url': url, 'user': {'login': 'a'}}


def _comment(comment_id: int, card: HostCard) -> dict[str, object]:
    body = f'<!-- lab-commons:host:{card.host} -->\n{card.text()}'
    return {'id': comment_id, 'body': body, 'html_url': f'https://forge.example.org/c/{comment_id}'}


def _card(host: str, platform: str, ticked: datetime, **extra: object) -> HostCard:
    return dataclasses.replace(HostCard(host, 'alice', platform, ticked.isoformat()), **extra)


def test_the_first_card_opens_the_hosts_issue_and_the_next_edits_it_in_place(server) -> None:
    built = client(FORGE, Loopback(server))
    card = _card('ada/alice', 'linux', NOW, supply={'cpu': 64, 'submits': 10})
    answer('GET', f'{API}/issues', (200, []), (200, []), (200, [_issue(3, HOSTS_TITLE)]))
    private = (200, {'open_issues_count': 0, 'open_pr_counter': 0, 'private': True})
    answer('GET', API, private, private)
    answer('POST', f'{API}/issues', (201, _issue(3, HOSTS_TITLE)))
    answer('GET', f'{API}/issues/3/comments', (200, []))
    answer('POST', f'{API}/issues/3/comments', (201, _comment(10, card)))
    assert publish(built, card) == 'created'
    posted = [r for r in Recorder.received if r['method'] == 'POST']
    assert posted[0]['body']['title'] == HOSTS_TITLE
    assert '<!-- lab-commons:host:ada/alice -->' in posted[1]['body']['body']
    Recorder.received.clear()
    later = _card('ada/alice', 'linux', NOW + timedelta(minutes=5))
    answer('GET', f'{API}/issues', (200, [_issue(3, HOSTS_TITLE)]))
    answer('GET', API, private)
    answer('GET', f'{API}/issues/3/comments', (200, [_comment(10, card)]))
    answer('PATCH', f'{API}/issues/comments/10', (200, _comment(10, later)))
    assert publish(built, later) == 'updated'
    assert not [r for r in Recorder.received if r['method'] == 'POST'], 'one comment per host, edited in place'


def test_a_card_older_than_three_of_its_ticks_is_stale(server) -> None:
    """PLANTED CONTROL: the same card fourteen minutes old is fresh."""
    built = client(FORGE, Loopback(server))
    fresh = _card('box-g', 'windows', NOW - timedelta(minutes=14))
    gone = _card('ada/bob', 'linux', NOW - timedelta(minutes=16))
    answer('GET', f'{API}/issues', (200, [_issue(3, HOSTS_TITLE)]))
    answer('GET', f'{API}/issues/3/comments', (200, [_comment(1, fresh), _comment(2, gone)]))
    cards = read_cards(built)
    assert [(card.host, card.stale(NOW)) for card in cards] == [('box-g', False), ('ada/bob', True)]


def test_a_stale_hosts_supply_reads_as_none_and_its_holds_as_lapsing() -> None:
    """HOST1/2 2026-10-28: stale for days and still listed with jmag=1 and claims held. PLANTED CONTROL: a fresh one."""
    stale = _card('HOST2', 'windows', NOW - timedelta(days=1), supply={'jmag': 1}, holds=('abc tests/jmag',))
    fresh = _card('G', 'windows', NOW, supply={'jmag': 1}, holds=('def tests/jmag',))
    hosts = [{**asdict(c), 'holds': list(c.holds), 'alarms': [], 'stale': c.stale(NOW)} for c in (stale, fresh)]
    lines = forgequeueshow.render({'now': NOW.isoformat(), 'queue': [], 'in_flight': [], 'hosts': hosts, 'starved': []})
    host2, g = (next(line for line in lines if line.startswith(f'  {h}')) for h in ('HOST2', 'G'))
    assert 'jmag' not in host2.split('supply ', 1)[1].split('  holds', 1)[0]
    assert 'supply none (stale)' in host2
    assert 'holds abc tests/jmag (unrenewed: retaken once its lease lapses)' in host2
    assert 'supply jmag=1' in g
    assert g.endswith('holds def tests/jmag')


def test_a_stale_card_whose_tick_is_held_names_the_holder_instead_of_guessing(server) -> None:
    """Measured 2026-11-23: a held tick read STALE for three wrong reasons. PLANTED CONTROL: no held, STALE."""
    built = client(FORGE, Loopback(server))
    since = (NOW - timedelta(minutes=63)).isoformat()
    held = dataclasses.replace(
        _card('ada/alice', 'linux', NOW - timedelta(hours=1)), held={'pid': 4242, 'since': since, 'phase': 'serving a'}
    )
    gone = _card('ada/bob', 'linux', NOW - timedelta(hours=1))
    answer('GET', f'{API}/issues', (200, [_issue(3, HOSTS_TITLE)]))
    answer('GET', f'{API}/issues/3/comments', (200, [_comment(1, held), _comment(2, gone)]))
    cards = read_cards(built)
    assert cards[0].held == held.held, 'the holder round-trips through the comment'
    hosts = [{**asdict(c), 'holds': [], 'alarms': [], 'stale': c.stale(NOW)} for c in cards]
    lines = forgequeueshow.render({'now': NOW.isoformat(), 'queue': [], 'in_flight': [], 'hosts': hosts, 'starved': []})
    alice, bob = (next(line for line in lines if line.startswith(f'  {h}')) for h in ('ada/alice', 'ada/bob'))
    assert f'tick held 1 h 03 min in serving a (pid 4242 since {since})' in alice
    assert 'STALE' not in alice
    assert 'STALE' in bob


def test_a_cards_alarms_and_a_stale_cards_silence_are_shown_by_the_queue(server) -> None:
    """PLANTED CONTROL: a fresh card with no alarm shows no ALARM line and no STALE remedy."""
    built = client(FORGE, Loopback(server))
    alarm = {'kind': 'run', 'subject': 'the cluster run of abc cannot advance', 'body': 'sbatch refused'}
    loud = _card('ada/alice', 'linux', NOW, alarms=(alarm,))
    quiet = _card('box-g', 'windows', NOW)
    gone = _card('ada/bob', 'linux', NOW - timedelta(hours=1))
    answer('GET', f'{API}/issues', (200, [_issue(3, HOSTS_TITLE)]))
    answer('GET', f'{API}/issues/3/comments', (200, [_comment(i, c) for i, c in enumerate((loud, quiet, gone))]))
    cards = read_cards(built)
    assert cards[0].alarms == (alarm,), 'the alarm round-trips through the comment'
    hosts = [{**asdict(c), 'holds': list(c.holds), 'alarms': list(c.alarms), 'stale': c.stale(NOW)} for c in cards]
    lines = forgequeueshow.render({'now': NOW.isoformat(), 'queue': [], 'in_flight': [], 'hosts': hosts, 'starved': []})
    assert '    ALARM run: the cluster run of abc cannot advance -- sbatch refused' in lines
    assert sum('ALARM' in line for line in lines) == 1
    stale = [line for line in lines if 'STALE' in line]
    assert len(stale) == 1
    assert 'ada/bob' in stale[0]
    assert 'credential' in stale[0], 'a host that stopped publishing names the likely cause'


def _origin(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git', branch='main')
    (repo / 'pyproject.toml').write_text(
        '[tool.lab_commons.tests]\nproduce = ["x", "{part}"]\n'
        "[tool.dev_lab.integrator]\nintegration = 'integrate/main'\n",  # every repo declares it (D83)
        'utf-8',
    )
    tips = {}
    for branch in ('integrate/main', 'feat/a'):
        run_git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', branch)
        tips[branch] = git_out(repo, 'rev-parse', 'HEAD')
        run_git(repo, 'update-ref', f'refs/remotes/origin/{branch}', tips[branch])
    return repo, tips


def _pull(head: str, sha: str) -> dict[str, object]:
    return {
        **_issue(7, head),
        'head': {'ref': head, 'sha': sha},
        'base': {'ref': 'integrate/main'},
        'labels': [],
    }


def _forge_of(tips: dict[str, str], cards: list[HostCard]) -> None:
    running = Claim('login2', 'alice', NOW + timedelta(hours=6), 'ada/alice', 'running 40/93 done 12/93')
    claim = {'id': 1, 'context': 'tests/base', 'status': 'pending', 'description': running.description()}
    answer('GET', '/api/v1/user', (200, {'login': 'carol'}))
    answer('GET', f'{API}/pulls', (200, [_pull('feat/a', tips['feat/a'])]))
    answer('GET', f'{API}/issues', (200, [_issue(3, HOSTS_TITLE)]))
    answer('GET', f'{API}/issues/3/comments', (200, [_comment(i, card) for i, card in enumerate(cards)]))
    answer('GET', f'{API}/statuses/{tips["integrate/main"]}', (200, [claim]))
    answer('GET', f'{API}/statuses/{tips["feat/a"]}', (200, []))


def test_the_queue_shows_progress_hosts_and_why_work_waits(server, tmp_path: Path, monkeypatch) -> None:
    """Read from the forge alone. PLANTED CONTROL: a fresh windows card's reason replaces "no host serves"."""
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, tips = _origin(tmp_path)
    _forge_of(tips, [_card('box-g', 'windows', NOW - timedelta(hours=1))])
    built = client(FORGE, Loopback(server))
    seen = forgequeue.view(repo, built, fetch=lambda _root: None)
    assert seen['in_flight'] == [
        {
            'candidate': f'integrate/main@{tips["integrate/main"][:12]}:base',
            'sha': tips['integrate/main'],
            'owner': 'ada/alice',
            'login': 'alice',
            'progress': 'running 40/93 done 12/93',
            'until': (NOW + timedelta(hours=6)).isoformat(),
        }
    ]
    (waiting,) = seen['queue']
    assert (waiting['candidate'], waiting['class']) == (f'feat/a@{tips["feat/a"][:12]}:base', 'pr')
    assert waiting['blocked'] == 'no host serves it', 'the only card is stale'
    assert [(h['host'], h['stale']) for h in seen['hosts']] == [('box-g', True)]
    key = waiting['candidate']
    _forge_of(tips, [_card('box-g', 'windows', NOW, waiting={key: 'not admitted: lacking cpu'})])
    again = forgequeue.view(repo, built, fetch=lambda _root: None)
    assert again['queue'][0]['blocked'] == 'no host admits it -- box-g lacking cpu'
    lines = forgequeueshow.render(again)
    assert any('running 40/93 done 12/93' in line for line in lines)
    assert any(line.strip().startswith('pr') and 'box-g lacking cpu' in line for line in lines)


def test_a_card_kept_live_only_by_its_held_tick_says_it_is_not_serving_this_repo(
    server, tmp_path: Path, monkeypatch
) -> None:
    """Live 2026-12: a card unticked for 18 days read LIVE with full supply. PLANTED CONTROL: one ticked 1 min ago."""
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, tips = _origin(tmp_path)
    ticked, since, seen = NOW - timedelta(days=18), NOW - timedelta(hours=2), NOW - timedelta(minutes=1)
    held = {'pid': 4242, 'since': since.isoformat(), 'phase': 'serving other', 'seen': seen.isoformat()}
    busy = _card('ada/alice', 'linux', ticked, supply={'cpu': 64}, held=held)
    fresh = _card('box-g', 'windows', NOW - timedelta(minutes=1), supply={'cpu': 8})
    _forge_of(tips, [busy, fresh])
    seen_view = forgequeue.view(repo, client(FORGE, Loopback(server)), fetch=lambda _root: None)
    assert [(h['host'], h['stale'], h['held_only']) for h in seen_view['hosts']] == [
        ('ada/alice', False, True),
        ('box-g', False, False),
    ]
    lines = forgequeueshow.render(seen_view)
    alice, g = (next(line for line in lines if line.startswith(f'  {h}')) for h in ('ada/alice', 'box-g'))
    assert (
        f'ticked {ticked.isoformat()}  held since {since.isoformat()} in serving other (seen {seen.isoformat()})'
        in alice
    )
    assert 'own tick 432 h 00 min ago: alive, not serving this repo' in alice
    assert 'STALE' not in alice
    assert g == f'  {"box-g":<20} {"windows":<8} ticked {fresh.ticked}  supply cpu=8  holds nothing', 'as today'


def test_a_candidate_no_host_admits_names_each_host_and_what_it_lacks(server, tmp_path: Path, monkeypatch) -> None:
    """PLANTED CONTROL: one of the two hosts would admit it (it waits for another reason there) -- not starved."""
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, tips = _origin(tmp_path)
    built = client(FORGE, Loopback(server))
    key = f'feat/a@{tips["feat/a"][:12]}:base'
    g = _card('box-g', 'windows', NOW, waiting={key: 'not admitted: lacking cpu'}, supply={'cpu': 0.5})
    h = _card('box-h', 'windows', NOW, waiting={key: 'not admitted: lacking mem_gb'}, running=('gate measure',))
    _forge_of(tips, [g, h])
    seen = forgequeue.view(repo, built, fetch=lambda _root: None)
    blocked = next(row['blocked'] for row in seen['queue'] if row['candidate'] == key)
    assert blocked == 'no host admits it -- box-g lacking cpu; box-h lacking mem_gb'
    lines = forgequeueshow.render(seen)
    assert any('supply cpu=0.5' in line for line in lines)
    assert any(line.strip() == 'running gate measure' for line in lines)
    calm = dataclasses.replace(h, waiting={key: 'over budget: feat/a used 9 of 8 core-h in 24 h'})
    _forge_of(tips, [g, calm])
    again = forgequeue.view(repo, built, fetch=lambda _root: None)
    assert next(row['blocked'] for row in again['queue'] if row['candidate'] == key) == 'not admitted: lacking cpu'


def test_the_queue_reads_no_unbound_seat_and_names_the_door_that_retires_its_card(
    server, tmp_path: Path, monkeypatch
) -> None:
    """A seat the family binds no role of this repo to (a research account) is no host and no supply, listed once.

    The listing names the door that retires its card. PLANTED CONTROL: the family grants the same seat a role its
    roles bind, and the same card is a host row again.
    """
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    monkeypatch.setattr(forgehosts, 'machine_layer', seats_family)
    repo, tips = _origin(tmp_path)
    built = client(FORGE, Loopback(server))
    seat = _card('ada/rhea', 'linux', NOW - timedelta(days=19), tools={'femm': {'present': True}})
    _forge_of(tips, [_card('box-g', 'windows', NOW), seat])
    seen = forgequeue.view(repo, built, fetch=lambda _root: None)
    assert [h['host'] for h in seen['hosts']] == ['box-g']
    assert seen['unbound'] == ['ada/rhea']
    lines = forgequeueshow.render(seen)
    assert '  ada/rhea -- retire its card: python -m dev_lab.dev.forge hosts retire ada/rhea' in lines
    monkeypatch.setattr(forgehosts, 'machine_layer', lambda: seats_family('verification'))
    _forge_of(tips, [_card('box-g', 'windows', NOW), seat])
    again = forgequeue.view(repo, built, fetch=lambda _root: None)
    assert [h['host'] for h in again['hosts']] == ['box-g', 'ada/rhea']
    assert again['unbound'] == []
    assert not any('hosts retire' in line for line in forgequeueshow.render(again))


def test_the_queue_cli_prints_json(server, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, tips = _origin(tmp_path)
    _forge_of(tips, [])
    code = forgequeue.main(
        ['--json'], cwd=repo, env=credential_env(tmp_path), transport=Loopback(server), fetch=lambda _root: None
    )
    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    assert set(printed) == {'now', 'queue', 'in_flight', 'hosts', 'starved', 'branches', 'unbound'}
    assert printed['queue'][0]['blocked'] == 'no host serves it'


def test_a_card_states_why_its_host_cannot_write_the_artifact_store() -> None:
    """PLANTED CONTROL: a card whose store works says nothing about it."""
    why = 'the rclone remote hpc-data: is missing or unusable'
    assert f'artifacts: {why}' in _card('ada/alice', 'linux', NOW, artifacts=why).text()
    assert 'artifacts:' not in _card('ada/alice', 'linux', NOW).text()


def test_the_queue_shows_the_origin_branches_a_human_may_delete() -> None:
    """Prune off, a merged idle branch is printed DELETABLE; an unmerged one STALE with its age."""
    rows = [
        {'action': 'deletable', 'ref': 'lane/done', 'sha': 'a' * 40, 'rule': 'merged-idle', 'idle_h': 30.0},
        {'action': 'stale', 'ref': 'lane/left', 'sha': 'b' * 40, 'rule': 'unmerged-stale', 'idle_h': 96.0},
    ]
    view = {'now': NOW.isoformat(), 'queue': [], 'in_flight': [], 'hosts': [], 'starved': [], 'branches': rows}
    lines = forgequeueshow.render(view)
    assert f'  deletable lane/done  {"a" * 12}  merged-idle, idle 30 h' in lines
    assert f'  stale     lane/left  {"b" * 12}  unmerged-stale, idle 96 h' in lines


def test_a_cards_login_is_its_forge_recorded_author_never_what_its_body_says(server) -> None:
    """Anyone with a credential can post a card naming any login: the forge's record of the writer is read.

    PLANTED CONTROL: a comment the forge records no author for keeps the card's own login.
    """
    built = client(FORGE, Loopback(server))
    forged, plain = _card('box-g', 'windows', NOW), _card('box-h', 'windows', NOW)
    answer('GET', f'{API}/issues', (200, [_issue(3, HOSTS_TITLE)]))
    answer(
        'GET',
        f'{API}/issues/3/comments',
        (200, [{**_comment(1, forged), 'user': {'login': 'mallory'}}, _comment(2, plain)]),
    )
    cards = read_cards(built)
    assert [(c.host, c.login) for c in cards] == [('box-g', 'mallory'), ('box-h', 'alice')]
    assert card_owners(cards) == {'box-g': ('mallory',), 'box-h': ('alice',)}


def test_a_card_shows_probed_presence_with_the_evidence_a_tool_is_absent_on() -> None:
    """D21: the card is the probe's reading -- a tool is served only where its row says present.

    PLANTED CONTROL: the same card with the row present serves it and names no absence.
    """
    evidence = [{'source': 'version', 'value': 'declared 5.0', 'time': NOW.isoformat()}]
    absent = _card('ws-01', 'windows', NOW, tools={'femm': {'present': False, 'evidence': evidence}})
    assert absent.tools_present() == frozenset()
    assert 'tools absent: `femm` (version: declared 5.0)' in absent.text()
    present = _card('ws-01', 'windows', NOW, tools={'femm': {'present': True, 'evidence': evidence}})
    assert present.tools_present() == {'femm'}
    assert 'tools absent' not in present.text()
    assert '+ `femm`' in present.text()


def test_a_card_and_the_queue_show_a_hosts_claim_restriction() -> None:
    """PLANTED CONTROL: an unrestricted card says nothing about it."""
    card = _card('G', 'windows', NOW, serves='needs-a-resource')
    assert 'serves: only parts needing a resource (`[serve] parts = "needs-a-resource"`)' in card.text()
    assert 'serves:' not in _card('ada/alice', 'linux', NOW).text()
    row = {**dataclasses.asdict(card), 'holds': [], 'alarms': [], 'running': [], 'stale': False}
    view = {'now': NOW.isoformat(), 'queue': [], 'in_flight': [], 'hosts': [row], 'starved': [], 'branches': []}
    assert any(line.startswith('    serves only parts needing a resource') for line in forgequeueshow.render(view))


def test_the_queue_explains_a_part_every_live_host_skips_by_its_restriction() -> None:
    """``base`` with only one restricted box live names that box's rule.

    PLANTED CONTROL: an Ada card serving it is not skipped.
    """
    wanted = Candidate('o/r', 'integrate/main', 'a' * 40, 'base', 'integration', NOW, FULL)
    g = _card('G', 'windows', NOW, serves='needs-a-resource')
    why = forgequeue._why(wanted, [g], NOW)
    assert 'G skipped here' in why
    assert 'needs-a-resource' in why
    assert 'skipped' not in forgequeue._why(wanted, [g, _card('ada/alice', 'linux', NOW)], NOW)


def test_a_card_withholding_jmag_skips_a_jmag_part_and_round_trips_through_its_comment() -> None:
    """``[serve] withhold``: the queue names the kept resource; PLANTED CONTROL: a femm-only part is not skipped."""
    keeps = _card(
        'G', 'windows', NOW, withholds=('jmag',), tools={'jmag': {'present': True}, 'femm': {'present': True}}
    )
    assert 'withhold' in keeps.text()
    jmag_part = Candidate('o/r', 'integrate/main', 'a' * 40, 'femm+jmag', 'integration', NOW, FULL)
    femm_part = Candidate('o/r', 'integrate/main', 'b' * 40, 'femm', 'integration', NOW, FULL)
    assert 'jmag' in forgequeue._why(jmag_part, [keeps], NOW)
    assert 'skipped' not in forgequeue._why(femm_part, [keeps], NOW)
    raw = json.loads(keeps.text().split('```json\n', 1)[1].split('\n```', 1)[0])
    assert raw['withholds'] == ['jmag']


def test_a_pr_head_with_an_os_row_part_is_queued_not_refused(server, tmp_path: Path, monkeypatch) -> None:
    """A posted ``tests/base@windows`` is a ROW, not a part name: the queue reads its part, never raises on it.

    PLANTED CONTROL: the same head with a bare ``tests/base`` status reads too (the path that always worked).
    """
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, tips = _origin(tmp_path)
    built = client(FORGE, Loopback(server))
    for row in ('base', 'base@windows'):
        _forge_of(tips, [])
        posted = Part(row, 'full', Conclusion.PASS, 3).description()
        status = {'id': 2, 'context': f'tests/{row}', 'status': 'success', 'description': posted}
        answer('GET', f'{API}/statuses/{tips["feat/a"]}', (200, [status]))
        seen = forgequeue.view(repo, built, fetch=lambda _root: None)
        assert not [r for r in seen['queue'] if 'not a part name' in r['blocked']], row


def test_a_forge_that_never_answers_is_named_within_the_queues_bound(tmp_path: Path, monkeypatch, capsys) -> None:
    """NETWORK-RETRY-THEN-REPORT: a silent forge costs the queue its budget, then names the call it waited on.

    PLANTED CONTROL: the same budget against the answering forge prints the queue (test_the_queue_cli_prints_json).
    """
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, _tips = _origin(tmp_path)
    with socket.socket() as silent:
        silent.bind(('127.0.0.1', 0))
        silent.listen(8)  # accepts every connection, answers none
        host, port = silent.getsockname()
        address = f'{host}:{port}'
        began = time.monotonic()
        code = forgequeue.main(
            [], cwd=repo, env=credential_env(tmp_path), fetch=lambda _root: None, budget_s=1.0,
            transport=lambda _host, timeout: http.client.HTTPConnection(address, timeout=timeout),
        )  # fmt: skip
        took = time.monotonic() - began
    assert code == 1
    assert took < 10, f'the queue took {took:.1f} s against a 1 s budget'
    said = capsys.readouterr().err
    assert '/api/v1/' in said, f'the slow call is named: {said!r}'


def test_a_slow_fetch_spends_the_one_budget_the_reads_share(server, tmp_path: Path, monkeypatch, capsys) -> None:
    """ONE deadline covers fetch + reads: a fetch that eats the budget leaves the forge calls none, and says so.

    PLANTED CONTROL: the same answering forge with an instant fetch prints the queue (test_the_queue_cli_prints_json).
    """
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, _tips = _origin(tmp_path)
    began = time.monotonic()
    code = forgequeue.main(
        [], cwd=repo, env=credential_env(tmp_path), transport=Loopback(server), budget_s=0.5,
        fetch=lambda _root: time.sleep(0.6),
    )  # fmt: skip
    took = time.monotonic() - began
    assert code == 1
    assert took < 5, f'the queue took {took:.1f} s against a 0.5 s budget'
    assert 'spent its 0.5 s read budget' in capsys.readouterr().err


def test_a_spent_budget_names_the_phase_that_spent_it(server, tmp_path: Path, monkeypatch, capsys) -> None:
    """A "the forge is slow" answers itself: the budget message names the dominant phase, and a line totals them.

    The clock is injected, so the attribution rule is asserted, not machine speed: the fake fetch advances it 0.6 s
    and the real compute advances it nothing. PLANTED CONTROL: compute made slower than the fetch (the schedule
    load advancing the clock 0.9 s) is named compute -- the label follows the time.
    """
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, _tips = _origin(tmp_path)
    clock = _Clock()

    def run(fetch: Callable[[Path], None]) -> int:
        return forgequeue.main(
            [], cwd=repo, env=credential_env(tmp_path), transport=Loopback(server), budget_s=0.5, fetch=fetch,
            clock=clock,
        )  # fmt: skip

    assert run(lambda _root: clock.advance(0.6)) == 1
    said = capsys.readouterr().err
    assert 'most of it went to git fetch (0.6 s)' in said, said
    assert '[queue] time 0.6 s' in said, said
    monkeypatch.setattr(forgequeue, 'load_schedule', _slow(forgequeue.load_schedule, clock, 0.9))
    assert run(lambda _root: None) == 1
    assert 'most of it went to compute (0.9 s)' in capsys.readouterr().err


class _Clock:
    """A monotonic clock that moves only when told: phase timings independent of the machine's speed."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _slow[R](call: Callable[..., R], clock: _Clock, seconds: float) -> Callable[..., R]:
    def slow(*args: object, **kwargs: object) -> R:
        clock.advance(seconds)
        return call(*args, **kwargs)

    return slow


def test_the_queue_says_where_its_time_went(server, tmp_path: Path, monkeypatch, capsys) -> None:
    """A read that succeeds still ends with one line of its phases (PLANTED: the JSON on stdout stays JSON)."""
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, tips = _origin(tmp_path)
    _forge_of(tips, [])
    code = forgequeue.main(
        ['--json'], cwd=repo, env=credential_env(tmp_path), transport=Loopback(server), fetch=lambda _r: None
    )
    out = capsys.readouterr()
    assert code == 0
    json.loads(out.out)
    assert re.search(r'\[queue\] time [\d.]+ s -- .*forge HTTP [\d.]+ s', out.err), out.err


@pytest.fixture(autouse=True)
def _hpc_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    """These repos are served by an HPC executor: the family binds tests, merge and prune there (planted)."""
    carry(monkeypatch, HPC_REPO)


def test_a_request_is_declared_once_per_queue_read(server, tmp_path: Path, monkeypatch) -> None:
    """A request's declaration is read ONCE per queue read, though the listing and the refusal both need it.

    Each declaration reads git (the sha's pyproject and selected blobs) and the learned table; read twice it cost
    ``forge queue`` ~21 s of a 91 s read (2026-11-18). PLANTED CONTROL: the refusal the one read raised still
    blocks the request's row.
    """
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, tips = _origin(tmp_path)
    _forge_of(tips, [])
    status = {  # D525: the request is the PR head's ``request/tests`` status
        'id': 2, 'context': request_context('tests'), 'status': 'pending', 'creator': {'login': 'bob'},
        'description': request_line('bob', ('tests/test_x.py',)), 'created_at': NOW.isoformat(),
    }  # fmt: skip
    answer('GET', f'{API}/statuses/{tips["feat/a"]}', (200, [status]))
    asked: list[tuple[str, str, tuple[str, ...]]] = []
    sized: list[int] = []
    monkeypatch.setattr(forgequeue, 'Capacity', SimpleNamespace(read=lambda: sized.append(1)))

    def declared(_root: Path, sha: str, producer: str, paths=(), *, capacity=lambda: None) -> object:
        asked.append((sha, producer, tuple(paths)))
        capacity()
        refusal = 'planted: no such producer'
        raise UndeclaredRequest(refusal)

    monkeypatch.setattr(forgeschedule, 'declared_request', declared)
    monkeypatch.setattr(forgequeue, 'declared_request', declared)
    seen = forgequeue.view(repo, client(FORGE, Loopback(server)), fetch=lambda _root: None)
    assert asked == [(tips['feat/a'], 'tests', ('tests/test_x.py',))]
    assert sized == [1], 'the box size is read once per queue read, not per request (72 GPU probes, 2026-12-03)'
    blocked = next(row['blocked'] for row in seen['queue'] if row['candidate'].startswith('request/tests@'))
    assert blocked == 'planted: no such producer'


def test_an_in_flight_run_that_lost_ids_names_the_whole_command_that_reads_them() -> None:
    """Seen: ``lost 4649: forge run s`` -- the command cut mid-word by the description limit.

    PLANTED CONTROL: a run that lost nothing names no command.
    """
    sha = 'c' * 40
    row = {'candidate': f'integrate/main@{sha[:12]}:base', 'sha': sha, 'owner': 'ada/alice', 'login': 'alice'}
    lost = row | {'progress': 'running 1/1 done 0/1; 4600 red, 49 without an answer over 3 rounds'}
    clean = row | {'progress': 'running 1/1 done 0/1'}
    view_ = {'now': NOW.isoformat(), 'queue': [], 'in_flight': [lost, clean], 'hosts': [], 'starved': []}
    lines = forgequeueshow.render(view_)
    flying = lines[lines.index('in flight:') + 1 :][:2]
    door = f'python -m dev_lab.dev.forge run show {sha}'
    assert flying[0].endswith(f'4600 red, 49 without an answer over 3 rounds -- read them: {door}')
    assert flying[1].endswith('running 1/1 done 0/1')


def test_a_candidate_whose_commit_this_clone_lacks_waits_named_never_raises() -> None:
    """A PR head the serve clone never fetched is a WAIT naming its cause, never a crash of the whole queue read.

    Ada 2026-12-02: ``git ls-tree <pr head>`` exited 128 in the starved pass and the poller's later steps (security on
    the integration head among them) never ran. PLANTED CONTROL: a readable declaration still answers as before.
    """

    def unfetched() -> str:
        raise subprocess.CalledProcessError(128, ['git', 'ls-tree', 'f' * 40], stderr='fatal: not a tree object')

    said = forgequeue._refused(unfetched)
    assert 'not in this clone' in said
    assert 'ls-tree' in said, 'the failing git call is named'
    assert forgequeue._refused(lambda: '') == ''


def test_a_slow_local_judgment_is_not_judged_never_the_verb_deadline(server, tmp_path: Path, monkeypatch) -> None:
    """A consumer 2026-12-03: ``forge queue`` was stopped twice at its 900 s deadline in phase ``git``.

    The per-candidate git judgment has ITS OWN bound (as ``pr create``'s trial walk, #1923): a git read that times
    out, or a budget spent before a row is judged, leaves that row ``not judged (timed out after N s)`` and the
    read completes. PLANTED CONTROL: with the budget left and git answering, the same row is judged as before.
    """
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, tips = _origin(tmp_path)
    _forge_of(tips, [_card('box-g', 'windows', NOW)])
    built = client(FORGE, Loopback(server))
    judged = forgequeue.view(repo, built, fetch=lambda _root: None)
    assert [row['blocked'] for row in judged['queue']] == [''], 'control: judged, nothing blocks it'

    def stalled(*_args: object, **_kwargs: object) -> str:
        raise subprocess.TimeoutExpired(['git', 'merge-base'], 60)

    monkeypatch.setattr(forgequeue, 'behind', stalled)
    timed_out = forgequeue.view(repo, built, fetch=lambda _root: None)
    (said,) = [row['blocked'] for row in timed_out['queue']]
    assert said.startswith('not judged: a local git read timed out (git merge-base, 60 s)'), said
    assert 'door: python -m dev_lab.dev.netverb -- fetch --prune origin' in said, 'the door is named'
    assert '--judge-s' in said, 'the longer-budget flag is named'
    spent = forgequeue.view(repo, built, fetch=lambda _root: None, judge_s=0.0)
    (said,) = [row['blocked'] for row in spent['queue']]
    assert said.startswith('not judged: the local git budget ran out after 0 s ('), said
    assert 'door: python -m dev_lab.dev.netverb -- fetch --prune origin' in said
    assert 'timed out after' not in said, 'never a bare timeout'


def test_the_queue_says_each_phase_as_it_starts_and_ends(server, tmp_path: Path, monkeypatch) -> None:
    """v1 2026-12-05: ``forge queue`` printed nothing for 482 s, so a shorter wait saw a finished-looking blank.

    Each phase -- fetch, forge reads, local git, judge, compute -- is said as it starts and as it ends, with counts.
    """
    monkeypatch.setenv('LAB_COMMONS_CONFIG', str(tmp_path / 'home' / 'config.toml'))
    repo, tips = _origin(tmp_path)
    _forge_of(tips, [_card('box-g', 'windows', NOW)])
    said: list[str] = []
    forgequeue.view(repo, client(FORGE, Loopback(server)), fetch=lambda _root: None, say=said.append)
    starts = [line.split(' ', 2)[1] for line in said if line.startswith('[queue] ') and line.endswith('...')]
    assert starts == ['fetch', 'hosts', 'listing', 'judge', 'compute'], said
    assert any(line.startswith('[queue] judge done: 1 row') for line in said), said
    assert any(line.startswith('[queue] listing done: 2 candidate(s), 1 waiting, 1 in flight') for line in said), said


def test_a_branch_whose_idle_time_is_unknown_renders_unknown() -> None:
    """v1 #1433: a branch row with ``idle_h`` None (the forge could not date it) crashed the text view."""
    branch = {'action': 'delete', 'ref': 'pr/x/y', 'sha': 'a' * 40, 'rule': 'over-ahead', 'idle_h': None}
    lines = forgequeueshow.render(
        {'now': NOW.isoformat(), 'queue': [], 'in_flight': [], 'hosts': [], 'starved': [], 'branches': [branch]}
    )
    assert any('pr/x/y' in line and line.endswith(f'idle {UNKNOWN}') for line in lines), lines
