"""A REQUEST IS A JOB ON THE PART PATH: admitted by its need-set, run through its DECLARED producer only.

End to end against a REAL loopback forge and a REAL git repository (the declaration is read AT the
request's sha), and through :func:`forgeproduce.produce` for the result a request posts.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
import test_dev_forgetick
from _box_fake import ended, record
from _forge_fake import Recorder, answer, git_out, run_git
from _roles_fixtures import HPC_REPO, carry
from lab_commons.box import Capacity
from lab_commons.compute.learned import LOCAL, Run, run_of
from lab_commons.compute.model import REQUEST, Candidate, Demand, Ranked, Resources, Supply
from lab_commons.hpc.declared import OutdatedKit
from test_dev_forgetick import (  # the autouse fixture applies here too: a request is judged beside one tip
    API,
    LATER,
    PRODUCE,
    RETIRED_TABLE,
    _declare,
    _origin,
    _tick,
)

from dev_lab.dev import _forgeproduce_box, forgeclaim, forgeproduce, forgerequesthost
from dev_lab.dev._forgebackends import GITEA, GITHUB
from dev_lab.dev._forgeschedule_issues import labeled_issues
from dev_lab.dev._forgeschedule_requests import requests_on
from dev_lab.dev.forgeclaim import MINE, REFUSED_AT_COMMIT, Claim, Work
from dev_lab.dev.forgehosts import HostCard
from dev_lab.dev.forgepublish import RequestRefused, publish
from dev_lab.dev.forgerequest import (
    CASE,
    TESTS,
    UndeclaredRequest,
    case_of,
    case_paths,
    declared_request,
    git_sources,
    parse_line,
    request_context,
    request_line,
    unreachable_source,
    unserved,
)
from dev_lab.dev.forgerequesthost import UNADMITTED, remind
from dev_lab.dev.forgeschedule import NOT_ADMITTED, SLICE_SPENT
from dev_lab.dev.forgestatus import CommitStatus, _status, status_post
from dev_lab.dev.platformparts import origin_url
from dev_lab.dev.producer import Owner, owned
from dev_lab.dev.statuscontinuation import joined

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

server = test_dev_forgetick.server  # the loopback forge fixture, shared

ME = Claim('G', 'alice', LATER)
ARGV = ('-m', 'solver', 'golden', 'regenerate', '--reference', 'femm')
GOLDENS = (
    PRODUCE
    + '[tool.dev_lab.requests.femm_goldens]\n'
    + 'argv = ["-m", "solver", "golden", "regenerate", "--reference", "femm"]\n'
    + 'needs = ["femm", "windows"]\n'
    + 'cpu = 2\n'
    + 'mem = "3.5 GiB"\n'
    + 'wall = "72 h"\n'
)
FEMM_HOST = Supply(
    'G', Resources(cpu=4.0, mem_gb=16.0, femm=1.0, windows=1.0), frozenset({'cpu', 'mem_gb', 'femm', 'windows'})
)
PLAIN_HOST = Supply('G', Resources(cpu=4.0), frozenset({'cpu', 'windows'}))


@pytest.fixture(autouse=True)
def _tests_on_hpc(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bind tests on hpc: only an HPC-bound repo offers its parts and requests to a serve host (D70-D73)."""
    carry(monkeypatch, HPC_REPO)


@pytest.fixture(autouse=True)
def _a_checkout(tmp_path: Path) -> None:
    """Serve runs in a checkout: its run journal and outbox live in the main checkout git names."""
    run_git(tmp_path, 'init', '-q')


def _one_core(_wanted: object, needs: frozenset[str]) -> Demand:
    """A request measured at one core, one seat of each need: it fits a four-core host."""
    return Demand({'cpu': 1, **dict.fromkeys(needs, 1.0)})


def _locked(repo: Path) -> None:
    """Stage a ``uv.lock``: the next declared commit pins every dependency revision (R1)."""
    (repo / 'uv.lock').write_text('version = 1', encoding='utf-8')
    run_git(repo, 'add', 'uv.lock')


#: The head's own part, settled: only the request is left to claim on it.
DONE = {'id': 1, 'context': 'tests/base', 'status': 'success', 'description': 'scope=full ran=1'}


def _asked(producer: str, *, author: str = 'bob', host: str = '') -> dict:
    """The request status *author* posted on a head: ``request/<producer>``, pending, its asker line."""
    return {
        'id': 2,
        'context': request_context(producer),
        'status': 'pending',
        'description': request_line(author, host=host),
        'creator': {'login': author},
        'created_at': '2026-10-10T00:00:00Z',
    }


def _request(repo: Path, tips: dict[str, str], producer: str, *, locked: bool = True, declared: str = GOLDENS) -> str:
    """A request for *producer* on the integration head declaring *declared* (D525: a status on its head)."""
    if locked:
        _locked(repo)
    pinned = _declare(repo, tips, declared)
    _ask(producer, pinned)
    answer('GET', '/api/v1/user', (200, {'login': 'alice'}))
    return pinned


def _ask(producer: str, sha: str, *later: list, author: str = 'bob', host: str = '') -> None:
    """*sha*'s statuses: its own part done and *author*'s request for *producer*; then each of *later* added."""
    asked = [DONE, _asked(producer, author=author, host=host)]
    answer('GET', f'{API}/statuses/{sha}', (200, asked), *((200, [*asked, *more]) for more in later))


def _mine(producer: str = 'femm_goldens') -> dict:
    return {'id': 3, 'context': request_context(producer), 'status': 'pending', 'description': ME.description()}


def test_a_declared_request_is_admitted_and_claimed_where_its_needs_are_present(server, tmp_path: Path) -> None:
    repo, tips = _origin(tmp_path)
    sha = _request(repo, tips, 'femm_goldens')
    context = request_context('femm_goldens')
    _ask('femm_goldens', sha, [_mine()])
    answer('POST', f'{API}/statuses/{sha}', (201, {}))
    report = _tick(repo, server, supply=FEMM_HOST, demand=_one_core)
    (claimed,) = report.claimed
    assert (claimed.ref, claimed.sha, claimed.state, claimed.context) == (context, sha, MINE, context)
    assert claimed.platform == 'femm+windows', 'its need-set, spelled as a part is'
    assert claimed.argv == ARGV
    posted = next(r for r in Recorder.received if r['method'] == 'POST')
    assert posted['body'] == {'state': 'pending', 'context': context, 'description': ME.description()}
    assert any(line.startswith(f'produce {context}:') for line in report.lines)


def test_a_host_lacking_a_needed_resource_does_not_admit_it(server, tmp_path: Path) -> None:
    """PLANTED CONTROL: the request above, on a host where femm is not present."""
    repo, tips = _origin(tmp_path)
    _request(repo, tips, 'femm_goldens')
    report = _tick(repo, server, supply=PLAIN_HOST, demand=_one_core)
    assert report.claimed == ()
    assert not [r for r in Recorder.received if r['method'] == 'POST']
    (waiting,) = [item for item in report.queue if item.candidate.kind == REQUEST]
    assert waiting.blocked == f'{NOT_ADMITTED}: lacking femm'


def test_an_undeclared_producer_name_is_refused_not_run(server, tmp_path: Path) -> None:
    """A request names a producer; it never carries a command. A name the sha does not declare is refused.

    The defect is the commit's own, so it is settled ONCE on the request's own context, never claimed or
    left waiting. PLANTED CONTROL: a declared name is claimed (the test above).
    """
    repo, tips = _origin(tmp_path)
    sha = _request(repo, tips, 'rm_rf')
    answer('POST', f'{API}/statuses/{sha}', (201, {}))
    report = _tick(repo, server, supply=FEMM_HOST, demand=_one_core)
    assert report.claimed == ()
    assert report.queue == ()
    (posted,) = [r for r in Recorder.received if r['method'] == 'POST']
    assert (posted['body']['state'], posted['body']['context']) == ('error', request_context('rm_rf'))
    assert posted['body']['description'].startswith(REFUSED_AT_COMMIT)
    assert '[tool.dev_lab.requests.rm_rf]' in posted['body']['description']


_FEMM_LOCAL = GOLDENS + '[tool.dev_lab.parts]\noptional_needs = ["femm", "jmag"]\n'


def test_a_request_needing_an_optional_need_is_refused_naming_its_local_door(tmp_path: Path) -> None:
    """User ruling 2026-12-04: the forge never runs femm/jmag -- an ``optional_needs`` resource is a LOCAL need.

    PLANTED CONTROL: the same row where only jmag is optional is declared as before.
    """
    repo, tips = _origin(tmp_path)
    local = _declare(repo, tips, _FEMM_LOCAL)
    with pytest.raises(UndeclaredRequest, match=r'femm.*local need.*dev_lab\.dev\.verify'):
        declared_request(repo, local, 'femm_goldens')
    served = _declare(repo, tips, GOLDENS + '[tool.dev_lab.parts]\noptional_needs = ["jmag"]\n')
    assert declared_request(repo, served, 'femm_goldens').part == 'femm+windows'


def test_a_seen_optional_need_request_is_refused_at_its_commit_never_left_unadmitted(server, tmp_path: Path) -> None:
    """A filed femm request is settled ONCE as refused on its own context, naming the local door; never queued.

    PLANTED CONTROL: without the optional declaration the same request is claimed (the size test below).
    """
    repo, tips = _origin(tmp_path)
    sha = _request(repo, tips, 'femm_goldens', declared=_FEMM_LOCAL)
    answer('POST', f'{API}/statuses/{sha}', (201, {}))
    report = _tick(repo, server, supply=FEMM_HOST)
    assert report.claimed == ()
    assert report.queue == ()
    (posted,) = [r for r in Recorder.received if r['method'] == 'POST']
    assert (posted['body']['state'], posted['body']['context']) == ('error', request_context('femm_goldens'))
    assert posted['body']['description'].startswith(REFUSED_AT_COMMIT)
    assert 'local need' in posted['body']['description']


def test_a_request_is_admitted_at_the_size_its_row_declares_never_the_whole_host(server, tmp_path: Path) -> None:
    """S1 (live 2026-10-16): three requests each asked a host's WHOLE card and admitted nowhere busy.

    No demand is injected: the tick sizes the request from its own row (``cpu``, ``mem``).
    """
    repo, tips = _origin(tmp_path)
    sha = _request(repo, tips, 'femm_goldens')
    _ask('femm_goldens', sha, [_mine()])
    answer('POST', f'{API}/statuses/{sha}', (201, {}))
    (claimed,) = _tick(repo, server, supply=FEMM_HOST).claimed
    assert dict(claimed.demand) == {'cpu': 2, 'mem_gb': 3.5, 'femm': 1.0, 'windows': 1.0}
    assert claimed.wall_s == 72 * 3600, 'S5: the wall its row declares, not the 24 h every box part gets'
    size = Capacity(cpu=8, mem_bytes=32 * 1024**3, seats={})
    held = _forgeproduce_box.boxed(claimed, ['py'], size, tmp_path / 'o.json')
    assert held[held.index('--wall') + 1] == str(72 * 3600)


def test_an_unsized_request_row_is_refused_by_name(tmp_path: Path) -> None:
    """PLANTED CONTROL: the row above without its size is refused, never sized as the whole host."""
    repo, tips = _origin(tmp_path)
    unsized = _declare(repo, tips, GOLDENS.replace('cpu = 2\n', ''))
    with pytest.raises(UndeclaredRequest, match=r'unsized.*cpu'):
        declared_request(repo, unsized, 'femm_goldens')
    zero = _declare(repo, tips, GOLDENS.replace('mem = "3.5 GiB"', 'mem = "0 GiB"'))
    with pytest.raises(UndeclaredRequest, match=r'unsized.*mem'):
        declared_request(repo, zero, 'femm_goldens')
    bare = _declare(repo, tips, GOLDENS.replace('mem = "3.5 GiB"', 'mem = 3.5'))
    with pytest.raises(UndeclaredRequest, match=r'unsized.*mem = 3.5 is a bare number'):
        declared_request(repo, bare, 'femm_goldens')
    unbounded = _declare(repo, tips, GOLDENS.replace('wall = "72 h"', ''))
    with pytest.raises(UndeclaredRequest, match=r'unsized.*wall'):
        declared_request(repo, unbounded, 'femm_goldens')


def test_a_unit_suffixed_request_row_is_refused_with_its_new_line(tmp_path: Path) -> None:
    """FORMATS-MIGRATE-ONCE (user ruling 2026-11-25): ``mem_gb``/``wall_h`` are never read; the refusal is the line."""
    repo, tips = _origin(tmp_path)
    old = _declare(repo, tips, GOLDENS.replace('mem = "3.5 GiB"', 'mem_gb = 3.5'))
    with pytest.raises(UndeclaredRequest, match=r'mem_gb = 3.5 is retired.*write mem = "3.5 GiB"'):
        declared_request(repo, old, 'femm_goldens')


def test_a_declaration_is_read_at_the_sha_and_refuses_a_malformed_row(tmp_path: Path) -> None:
    repo, tips = _origin(tmp_path)
    sha = _declare(repo, tips, GOLDENS)
    found = declared_request(repo, sha, 'femm_goldens')
    assert (found.argv, found.needs, found.part) == (ARGV, frozenset({'femm', 'windows'}), 'femm+windows')
    bad = _declare(repo, tips, '[tool.dev_lab.requests.x]\nargv = "rm -rf /"\n')
    with pytest.raises(UndeclaredRequest, match=r'argv'):
        declared_request(repo, bad, 'x')
    with pytest.raises(UndeclaredRequest, match=r'declares no'):
        declared_request(repo, sha, 'x')


class _Forge:
    def __init__(self) -> None:
        self.posts: list[tuple[str, str, str]] = []

    def post(self, _client, _sha, *, context, state, description, target_url='') -> None:
        self.posts.append((context, state, description))

    def history(self, _client, _sha) -> tuple[SimpleNamespace, ...]:
        return tuple(SimpleNamespace(context=c, state=s, description=d, created=None) for c, s, d in self.posts)


class _Proc:
    def __init__(self, code: int) -> None:
        self.code, self.pid = code, None
        self.stdout = iter(['regenerated 45 goldens\n'])

    def wait(self, timeout: float | None = None) -> int:
        return self.code


_GOLDENS_CONTEXT = request_context('femm_goldens')


def _produce(monkeypatch, tmp_path: Path, code: int, kept: tuple = ()) -> tuple[_Forge, list]:
    forge, said, comments = _Forge(), [], []
    client = SimpleNamespace(
        answered='Sat, 10 Oct 2026 12:00:00 GMT', whoami=lambda: 'alice',
        issue_comment=lambda n, body: comments.append(('comment', n, body)),
        issue_close=lambda n: comments.append(('close', n)),
    )  # fmt: skip
    sha = 'a' * 40
    forge.post(None, sha, context=_GOLDENS_CONTEXT, state='pending', description=ME.description())
    for module in (forgeproduce, forgeclaim):  # the producer's own seams, and the claim gate a result passes
        monkeypatch.setattr(module, 'status_post', forge.post)
        monkeypatch.setattr(module, 'status_history', forge.history)
    monkeypatch.setattr(forgeproduce, 'open_tree', lambda _r, _s, _c: SimpleNamespace(path=tmp_path, python='py'))
    monkeypatch.setattr(forgeproduce, 'close_tree', lambda _r, _s, _c, **_kw: 'removed')
    monkeypatch.setattr(forgeproduce, 'record_manifest', lambda _r, _s, _c: kept or (KEPT, (('goldens.csv', DIGEST),)))
    monkeypatch.setattr(forgeproduce, 'record_files', lambda _r, _s, _c: () if kept else (tmp_path / 'goldens.csv',))
    item = Work(_GOLDENS_CONTEXT, sha, 'femm+windows', MINE, ME, argv=ARGV, request=_GOLDENS_CONTEXT)
    forgeproduce.produce(
        tmp_path, item, client=lambda _r: client, spawn=lambda argv, **_k: record(argv, ended(code)) or _Proc(code),
        clock=lambda: LATER,
        say=said.append, lease=LATER - LATER, renew_s=1.0, fetch=lambda _r: None,
    )  # fmt: skip
    return forge, comments


KEPT = 'output/26/10/16/parts/' + 'a' * 40
DIGEST = 'ab' * 32


def test_a_finished_request_says_where_its_record_is_on_its_own_status(monkeypatch, tmp_path: Path) -> None:
    """O1-O3: the requester learns the host, the record path and each file's sha256 -- on the request's status.

    D525: the verdict overwrites the request's own context; no issue is commented, labeled or closed.
    """
    forge, comments = _produce(monkeypatch, tmp_path, 0)
    context, state, said = forge.posts[-1]
    assert (context, state) == (_GOLDENS_CONTEXT, 'success')
    assert comments == [], 'no issue is touched'
    assert f'record {KEPT} on {ME.machine}' in said
    assert f'goldens.csv sha256 {DIGEST}' in said


def test_a_failed_request_is_a_failure_on_record_never_silent(monkeypatch, tmp_path: Path) -> None:
    forge, comments = _produce(monkeypatch, tmp_path, 1)
    assert forge.posts[-1][:2] == (_GOLDENS_CONTEXT, 'failure')
    assert comments == []
    crashed, _ = _produce(monkeypatch, tmp_path, -9)
    assert crashed.posts[-1][:2] == (_GOLDENS_CONTEXT, 'error')
    assert crashed.posts[-1][2].startswith('released: producer crashed (exit -9) class=environment')


def test_a_run_that_wrote_no_record_names_the_missing_record(monkeypatch, tmp_path: Path) -> None:
    """W1.4: an inconclusive run whose tree declares no record says so; the exit code alone gave nothing to act on.

    PLANTED CONTROL: the same exit with its record written posts the bare reason -- the record decides it.
    """
    missing, _ = _produce(monkeypatch, tmp_path, 3, kept=('', ()))
    assert missing.posts[-1][:2] == (_GOLDENS_CONTEXT, 'error')
    assert 'the run wrote no record' in missing.posts[-1][2]
    written, _ = _produce(monkeypatch, tmp_path, 3)
    assert 'the run wrote no record' not in written.posts[-1][2]


def test_a_request_is_named_by_its_producer_and_its_line_names_no_command() -> None:
    """D525: one ``request/<producer>`` context per head; the asker line carries who, paths and until -- no argv."""
    assert request_context('femm_goldens') == 'request/femm_goldens'
    assert request_context('unit', 'ab12') == 'request/unit:ab12', 'a unit is its own job'
    until = datetime(2026, 12, 5, 10, tzinfo=UTC)
    line = request_line('alice', ('tests/test_a.py', 'tests/test_b.py'), deadline=until, seat='rsa1', task='t')
    assert line == (
        'asked by alice; paths tests/test_a.py,tests/test_b.py; until 2026-12-05T10:00:00+00:00; seat rsa1; task t'
    )
    asked = parse_line(line)
    assert asked is not None
    assert (asked.asker, asked.paths, asked.deadline, asked.labels) == (
        'alice', ('tests/test_a.py', 'tests/test_b.py'), until, ('seat:rsa1', 'task:t')
    )  # fmt: skip
    assert parse_line('asked by x; argv rm -rf /') is None, 'an unknown field is no request'
    assert parse_line(ME.description()) is None, 'a claim is no asker line'
    with pytest.raises(ValueError, match='may not'):
        request_line('alice', ('tests/a.py,tests/b.py',))


def test_a_table_this_kit_does_not_know_is_the_readers_defect_never_the_requests(tmp_path: Path) -> None:
    """PLANTED CONTROL: a retired table is the commit's own defect -- refused as an undeclared request."""
    repo, tips = _origin(tmp_path)
    newer = _declare(repo, tips, GOLDENS + '[tool.lab_commons.tomorrow]\nrows = 1\n')
    with pytest.raises(OutdatedKit):
        declared_request(repo, newer, 'femm_goldens')
    older = _declare(repo, tips, GOLDENS + f'{RETIRED_TABLE}\nrows = 1\n')
    with pytest.raises(UndeclaredRequest, match='retired'):
        declared_request(repo, older, 'femm_goldens')


def test_a_request_run_is_learned_under_its_producer_name(tmp_path: Path) -> None:
    """S1: what a request's run measured sizes ITS next run, never the test part of its need-set."""
    item = Work(_GOLDENS_CONTEXT, 'a' * 40, 'femm+windows', MINE, ME, argv=ARGV, request=_GOLDENS_CONTEXT,
                producer='femm_goldens')  # fmt: skip
    repo, _tips = _origin(tmp_path)
    _forgeproduce_box.learn_box_run(repo, item, Run(peak_mem_gb=4.0, cpu_s=7200.0, wall_s=3600.0), ended='exit')
    url = origin_url(repo)
    assert run_of(url, 'femm_goldens', {'femm', 'windows'}) == Run(4.0, 7200.0, 3600.0)
    assert run_of(url, LOCAL, {'femm', 'windows'}) is None


def test_planted_a_request_run_the_wall_cut_is_never_learned(tmp_path: Path) -> None:
    """O53: only a run that ended by itself (or a memory kill) is a price; a wall-cut run teaches nothing."""
    item = Work(_GOLDENS_CONTEXT, 'a' * 40, 'femm+windows', MINE, ME, argv=ARGV, request=_GOLDENS_CONTEXT,
                producer='femm_goldens')  # fmt: skip
    repo, _tips = _origin(tmp_path)
    _forgeproduce_box.learn_box_run(repo, item, Run(peak_mem_gb=40.0, cpu_s=7200.0, wall_s=3600.0), ended='wall')
    assert run_of(origin_url(repo), 'femm_goldens', {'femm', 'windows'}) is None


def test_a_request_at_a_sha_without_a_lock_is_refused_by_name(server, tmp_path: Path) -> None:
    """R1: an unlocked sha builds whatever its floating dependencies resolve to that day -- not reproducible.

    PLANTED CONTROL: the same request at a locked sha is claimed (the first test of this file).
    """
    repo, tips = _origin(tmp_path)
    sha = _request(repo, tips, 'femm_goldens', locked=False)
    answer('POST', f'{API}/statuses/{sha}', (201, {}))
    report = _tick(repo, server, supply=FEMM_HOST, demand=_one_core)
    assert report.claimed == ()
    (posted,) = [r for r in Recorder.received if r['method'] == 'POST']
    assert (posted['body']['state'], posted['body']['context']) == ('error', request_context('femm_goldens'))
    assert posted['body']['description'].startswith(f'{REFUSED_AT_COMMIT} {sha[:12]} commits no uv.lock')


def _orphan(repo: Path, sha: str) -> str:
    """A commit of *sha*'s tree on no ref origin keeps: a requester's unpushed (or since deleted) work."""
    return git_out(repo, 'commit-tree', f'{sha}^{{tree}}', '-m', 'unpushed')


def test_a_request_at_a_sha_origin_does_not_serve_is_never_read(server, tmp_path: Path) -> None:
    """R4: a serve host fetches origin; a sha no origin ref contains is one it can never build.

    D525: discovery reads only served heads, so a request status on such a sha is never a candidate (and
    ``forge request`` refuses to post it). PLANTED CONTROL: the same tree at a served head is claimed (the first test).
    """
    repo, tips = _origin(tmp_path)
    sha = _orphan(repo, _request(repo, tips, 'femm_goldens'))
    _ask('femm_goldens', sha)
    assert unserved(repo, sha) == f'origin serves no ref containing {sha[:12]}: push it where origin keeps it'
    report = _tick(repo, server, supply=PLAIN_HOST, demand=_one_core)
    assert all(item.candidate.sha != sha for item in report.queue)
    assert unserved(repo, tips['topic/a']) == ''


def _sourced(repo: Path, tips: dict[str, str], *urls: str) -> str:
    """A declared, locked commit whose lock fetches each of *urls* by git."""
    pinned = '0' * 40
    rows = ''.join(
        f'[[package]]\nname = "p{n}"\nsource = {{ git = "{url}?rev=main#{pinned}" }}\n' for n, url in enumerate(urls)
    )
    (repo / 'uv.lock').write_text(rows, encoding='utf-8')
    run_git(repo, 'add', 'uv.lock')
    return _declare(repo, tips, GOLDENS)


def test_every_git_source_a_locked_sha_fetches_is_probed_before_a_claim(server, tmp_path: Path) -> None:
    """R2: a host without the credential a private source needs cannot build the tree; it says so, unclaimed.

    The refusal is THIS host's, not the commit's: another host holding the credential serves it, so the
    request waits naming the source. PLANTED CONTROL: a source this host reaches does not block it.
    """
    repo, tips = _origin(tmp_path)
    missing = (tmp_path / 'no-such-repo.git').as_uri()
    sha = _sourced(repo, tips, repo.as_uri(), missing)
    assert git_sources(repo, sha) == (repo.as_uri(), missing)
    why = unreachable_source(repo, sha)
    assert why.startswith(f'this host cannot fetch {missing}: ')
    _ask('femm_goldens', sha)  # the head's own part is done
    answer('GET', '/api/v1/user', (200, {'login': 'alice'}))
    report = _tick(repo, server, supply=FEMM_HOST, demand=_one_core)
    assert report.claimed == ()
    assert not [r for r in Recorder.received if r['method'] == 'POST'], 'nothing refused on the commit'
    (waiting,) = [item for item in report.queue if item.candidate.kind == REQUEST]
    assert waiting.blocked == why
    assert unreachable_source(repo, _sourced(repo, tips, repo.as_uri())) == ''


def test_a_submodule_is_a_git_source_and_a_relative_one_resolves_against_origin(tmp_path: Path) -> None:
    repo, tips = _origin(tmp_path)
    modules = (
        '[submodule "a"]\n\tpath = a\n\turl = ../dep.git\n[submodule "b"]\n\tpath = b\n\turl = https://h/x/b.git\n'
    )
    (repo / '.gitmodules').write_text(modules, encoding='utf-8')
    run_git(repo, 'add', '.gitmodules')
    sha = _sourced(repo, tips)
    assert git_sources(repo, sha) == ('https://forge.example.org/o/dep.git', 'https://h/x/b.git')


def _branch(repo: Path, sha: str, ref: str) -> str:
    """A commit of *sha*'s tree on origin's *ref* alone: served, but on neither integrate/main nor main."""
    off = git_out(repo, 'commit-tree', f'{sha}^{{tree}}', '-m', 'lane work')
    run_git(repo, 'update-ref', f'refs/remotes/origin/{ref}', off)
    return off


def test_a_request_off_the_trunks_runs_only_for_an_author_this_host_allows(server, tmp_path: Path) -> None:
    """X1: a request runs a sha's code on someone else's box; only reviewed code, or a trusted author, may.

    PLANTED CONTROL: the same sha is claimed once its author is in this host's ``[requests] authors``.
    """
    repo, tips = _origin(tmp_path)
    pinned = _request(repo, tips, 'femm_goldens')
    answer('GET', f'{API}/statuses/{pinned}', (200, [DONE]))  # the request rides the lane's head alone
    sha = _branch(repo, pinned, 'feat/x')
    _ask('femm_goldens', sha, author='mallory')  # its own part, as a served branch, is done
    report = _tick(repo, server, supply=FEMM_HOST, demand=_one_core, authors=())
    assert report.claimed == ()
    assert not [r for r in Recorder.received if r['method'] == 'POST'], 'another host may allow the author'
    (waiting,) = [item for item in report.queue if item.candidate.kind == REQUEST]
    assert waiting.blocked == (
        f"{sha[:12]} is on neither integrate/main nor main, and mallory is not in this host's [requests] authors: "
        "land it on integrate/main, or add mallory to [requests] authors in this account's hosts/<cluster>-<user>.toml"
    )
    _ask('femm_goldens', sha, [_mine()], author='mallory')
    answer('POST', f'{API}/statuses/{sha}', (201, {}))
    (claimed,) = _tick(repo, server, supply=FEMM_HOST, demand=_one_core, authors=('mallory',)).claimed
    assert claimed.sha == sha


class _Commenter:
    """A forge holding one PR's comments: what :func:`remind` reads and writes."""

    def __init__(self) -> None:
        self.repo, self.held, self.posted = '/r', [], []

    def call(self, method: str, path: str) -> list:
        assert (method, path) == ('GET', '/r/issues/9/comments')
        return [{'body': body} for body in self.held]

    def issue_comment(self, number: int, body: str) -> None:
        self.posted.append((number, body))
        self.held.append(body)


def _waiting(number: int) -> Ranked:
    one = Candidate(
        'o/r', request_context('femm_goldens'), 'a' * 40, 'femm+windows', REQUEST, LATER, 'full', number=number,
        producer='femm_goldens',
    )  # fmt: skip
    return Ranked(one, 1.0, 1.0, 1.0, wait_h=7.0, blocked='not admitted: lacking femm')


def test_a_request_no_host_admits_is_said_once_on_its_pr() -> None:
    """S2: a request waiting past the declared hours gets ONE comment on its PR naming why, never silence.

    PLANTED CONTROL: once the PR carries that comment, the next tick posts nothing; a request on a head with no PR
    (the integration tip, number 0) has nowhere to be told.
    """
    forge = _Commenter()

    def cause(_one: Candidate) -> str:
        return 'no live host has its needs (femm, windows)'

    said = remind(forge, [_waiting(9)], hours=6.0, host='G', cause=cause)  # type: ignore[arg-type]
    ((number, body),) = forge.posted
    assert number == 9
    assert said == ['told PR #9 its request/femm_goldens waited 7 h unadmitted']
    assert UNADMITTED in body
    assert 'G: not admitted: lacking femm' in body
    assert 'no live host has its needs (femm, windows)' in body, 'why NO host took it'
    assert remind(forge, [_waiting(9)], hours=6.0, host='G', cause=cause) == []  # type: ignore[arg-type]
    assert len(forge.posted) == 1, 'said once'
    assert remind(_Commenter(), [_waiting(0)], hours=6.0, host='G') == []  # type: ignore[arg-type]


class _Publisher:
    """A forge that records every call the request publishing makes; an issue call fails the test (D525)."""

    def __init__(self) -> None:
        self.backend, self.repo, self.calls = GITEA, '/r', []

    def whoami(self) -> str:
        return 'alice'

    def call(self, method: str, path: str, body: dict | None = None, durable: object = None) -> object:
        self.calls.append((method, path, body))
        if '/pulls' in path:
            return []
        assert '/issues' not in path, 'D525: a request never touches an issue'
        return {**(body or {}), 'id': len(self.calls), 'status': (body or {}).get('state', '')}


def test_a_request_is_published_only_when_a_host_could_reproduce_it(tmp_path: Path) -> None:
    """P3: the verb validates the producer at the sha, its lock, origin's reach, and that a served ref heads it.

    D525: it posts exactly ONE statuses POST -- ``request/<producer>``, pending, the asker line -- and no issue
    call. PLANTED CONTROL: each defect is refused by name and NOTHING is published.
    """
    repo, tips = _origin(tmp_path)
    sha = _request(repo, tips, 'femm_goldens')
    run_git(repo, 'rm', '-q', 'uv.lock')
    unlocked = _request(repo, tips, 'femm_goldens', locked=False)  # the integration head moved on: sha heads nothing
    forge = _Publisher()
    for producer, at, why in (
        ('femm_goldens', sha[:12], 'full 40-hex commit SHA'),
        ('rm_rf', unlocked, 'declares no'),
        ('femm_goldens', _orphan(repo, sha), 'origin serves no ref'),
        ('femm_goldens', unlocked, 'commits no uv.lock'),
        ('femm_goldens', sha, 'no served ref heads'),
    ):
        with pytest.raises(RequestRefused, match=why):
            publish(repo, forge, producer, at)
    assert [call for call in forge.calls if call[0] == 'POST'] == []
    _locked(repo)
    head = _declare(repo, tips, GOLDENS)
    posted = publish(repo, forge, 'femm_goldens', head)
    (only,) = [call for call in forge.calls if call[0] == 'POST']
    assert only == (
        'POST', f'/r/statuses/{head}',
        {'state': 'pending', 'context': 'request/femm_goldens', 'description': 'asked by alice'},
    )  # fmt: skip
    assert posted.context == 'request/femm_goldens'


def test_a_long_asker_line_continues_on_both_forges_never_cut() -> None:
    """A 300-path line is posted within each backend's description limit and joined back whole (D525)."""
    paths = tuple(f'tests/unit/test_module_{n:03d}.py' for n in range(300))
    line = request_line('alice', paths)
    for backend in (GITEA, GITHUB):
        sent: list[dict] = []

        def call(_method: str, _path: str, body: dict | None = None, sent: list[dict] = sent, **_kw: object) -> dict:
            sent.append({**(body or {}), 'id': len(sent) + 1})
            return sent[-1]

        client = SimpleNamespace(backend=backend, repo='/r', call=call)
        status_post(client, 'a' * 40, context=request_context(TESTS), state='pending', description=line)  # type: ignore[arg-type]
        limit = backend.description_limit
        assert limit is None or all(len(one['description']) <= limit for one in sent), backend.name
        assert limit is None or len(sent) > 1, f'{backend.name}: continued past {limit}'
        (whole,) = joined([_status(one) for one in sent])
        asked = parse_line(whole.description)
        assert asked is not None
        assert asked.paths == paths, backend.name


def test_every_page_of_labeled_issues_is_read() -> None:
    """P1: only the first 50 open issues were read, so request #51 was invisible."""
    pages = {
        1: [{'number': n, 'labels': [{'name': 'forge:request'}]} for n in range(50)],
        2: [{'number': 50, 'labels': [{'name': 'forge:request'}]}],
    }

    def call(_method: str, path: str) -> list:
        return pages.get(int(path.rsplit('page=', 1)[1]), [])

    client = SimpleNamespace(backend=GITEA, repo='/r', call=call)
    assert [raw['number'] for raw in labeled_issues(client, 'forge:request')] == list(range(51))


def test_a_host_pin_its_author_does_not_publish_is_refused_by_name(server, tmp_path: Path) -> None:
    """S6: a ``host`` pin the forge cannot vouch for was dropped SILENTLY; it is now refused, named."""
    repo, tips = _origin(tmp_path)
    sha = _request(repo, tips, 'femm_goldens')
    _ask('femm_goldens', sha, author='bob', host='H2')
    answer('POST', f'{API}/statuses/{sha}', (201, {}))
    report = _tick(repo, server, supply=FEMM_HOST, demand=_one_core, owners={'H2': {'carol'}})
    assert report.claimed == ()
    (posted,) = [r for r in Recorder.received if r['method'] == 'POST']
    assert posted['body']['description'] == owned(
        Owner.CODE,
        f'{REFUSED_AT_COMMIT} host = "H2" pins a host card bob does not publish (published by carol): '
        'drop the pin, or ask its publisher',
    )


def test_a_request_a_busy_host_could_take_is_said_to_wait_for_a_slot() -> None:
    """G-REQ-STARVE: the once-comment names WHY no host took it -- here, every host with its needs is busy.

    PLANTED CONTROL: a live host lacking one of its needs is no host that could take it.
    """
    now = datetime.now(UTC)
    live = HostCard('femm-box', 'bob', 'windows', now.isoformat(), supply={'cpu': 4, 'femm': 1})
    needs, here = frozenset({'femm', 'windows'}), frozenset({'cpu', 'windows'})
    busy = forgerequesthost.unclaimed_cause(needs, (live,), here=here, me='G', now=now)
    assert busy == 'all slots busy on every live host with its needs (femm-box)'
    lacking = dataclasses.replace(live, supply={'cpu': 4})
    assert forgerequesthost.unclaimed_cause(needs, (lacking,), here=here, me='G', now=now) == (
        'no live host has its needs (femm, windows)'
    )


def test_a_spent_time_slice_still_reaches_the_requests(server, tmp_path: Path) -> None:
    """G-REQ-STARVE: a 25 min serve pass never reached its requests; past its time slice a request is still claimed.

    PLANTED CONTROL: the integration part, ranked first, is not considered once the slice is spent -- it waits,
    named, and nothing is posted for it.
    """
    repo, tips = _origin(tmp_path)
    sha = _request(repo, tips, 'femm_goldens')
    context = request_context('femm_goldens')
    asked = _asked('femm_goldens')
    answer('GET', f'{API}/statuses/{sha}', (200, [asked]), (200, [asked, _mine()]))  # its base part is open
    answer('POST', f'{API}/statuses/{sha}', (201, {}))
    report = _tick(repo, server, supply=FEMM_HOST, demand=_one_core, slice_s=0.0)
    (claimed,) = report.claimed
    assert claimed.context == context
    (cut,) = [row for row in report.queue if row.candidate.ref == 'integrate/main']
    assert cut.blocked.startswith(SLICE_SPENT)
    assert [r['body']['context'] for r in Recorder.received if r['method'] == 'POST'] == [context]


def test_a_free_text_need_verify_issue_is_told_the_request_door_once() -> None:
    """A ``kind:need verify`` issue in free text gets ONE reply naming the request door (D525: a status, no issue).

    PLANTED CONTROL: a second tick finds the marked reply and says nothing.
    """
    posted: dict[int, str] = {}

    def upsert(_client: object, number: int, *, kind: object, text: str) -> tuple[str, object]:
        done = 'unchanged' if number in posted else 'created'
        posted[number] = f'{kind}:{text}'
        return done, None

    free = {'number': 7, 'body': 'please verify tests/test_x.py on HEAD', 'labels': [{'name': 'kind:need verify'}]}
    said = forgerequesthost.answer_malformed(object(), [free], upsert=upsert)  # type: ignore[arg-type]
    assert said == ['told issue/7 the request door (a request is a status, D525)']
    assert posted[7].startswith('request-form:')
    assert 'forge try <paths>' in posted[7]
    assert '`request/<producer>` status on a PR head' in posted[7]
    assert forgerequesthost.answer_malformed(object(), [free], upsert=upsert) == []  # type: ignore[arg-type]


def test_a_claim_and_a_verdict_keep_the_asker_line_readable() -> None:
    """D525: a claim, then a verdict, overwrite the head's LATEST status; the asker line stays in its history.

    PLANTED CONTROL: before the claim the request is unclaimed; after it, claimed; after the failure, failed --
    each still naming its asker and paths, and the claim parsed by :meth:`Claim.parse` as before.
    """
    context = request_context(TESTS)
    asked = CommitStatus(context, 'pending', request_line('bob', ('tests/test_a.py',)), '', 1, 'bob')
    claimed = CommitStatus(context, 'pending', ME.description(), '', 2, 'alice')
    failed = CommitStatus(context, 'failure', 'request failed: exit 1 on host-g', '', 3, 'alice')
    for history, unclaimed, fails in (
        ([asked], True, False), ([asked, claimed], False, False), ([asked, claimed, failed], False, True),
    ):  # fmt: skip
        (one,) = requests_on(history)
        assert (one.unclaimed, one.failed, one.asked.asker, one.asked.paths) == (
            unclaimed, fails, 'bob', ('tests/test_a.py',)
        )  # fmt: skip
    assert Claim.parse(claimed.description) is not None


def test_an_undeclared_producer_is_refused_with_the_table_to_add(tmp_path: Path) -> None:
    """EVERY-WALL-TEACHES: the refusal is the door -- the row shape, its wall the repo's own verify wall."""
    repo, tips = _origin(tmp_path)
    sha = _declare(repo, tips, GOLDENS + '\n[tool.dev_lab.verify]\nwall = "3 h"\n')
    with pytest.raises(UndeclaredRequest) as refused:
        declared_request(repo, sha, 'goldens')
    said = str(refused.value)
    assert 'declares no [tool.dev_lab.requests.goldens]' in said
    for line in ('[tool.dev_lab.requests.goldens]', 'argv = [', 'needs = [', 'cpu = ', 'mem = "', 'wall = "3 h"'):
        assert line in said, f'the door names {line!r}: {said}'


def test_a_part_asked_as_a_producer_names_the_requeue_door(tmp_path: Path) -> None:
    """EVERY-WALL-TEACHES: ``forge request tests/base`` is a part, not a producer -- the refusal names its door."""
    repo, tips = _origin(tmp_path)
    sha = _declare(repo, tips, GOLDENS)
    with pytest.raises(RequestRefused) as refused:
        publish(repo, cast('Client', SimpleNamespace()), 'tests/base', sha)
    said = str(refused.value)
    assert 'tests/base is a part, not a producer' in said
    assert 'forge request full --pr <N>' in said


#: A repository's declared case entry (its console entry through the tree python), D9 PROPOSED.
CASE_ENTRY = ('-c', 'import sys; from solver.cli import main; sys.exit(main())', 'case', 'run')
CASES = (
    PRODUCE
    + '[tool.dev_lab.requests.case]\n'
    + 'argv = ["-c", "import sys; from solver.cli import main; sys.exit(main())", "case", "run"]\n'
    + 'needs = ["linux"]\n'
    + 'cpu = 4\n'
    + 'mem = "16 GiB"\n'
    + 'wall = "2 h"\n'
    + 'outputs = ["output/logs/**/*.jsonl", "output/store/**"]\n'
)


def test_a_case_request_runs_the_declared_case_entry_over_its_case_and_selection(tmp_path: Path) -> None:
    """D9: ``forge request case --case <id> --select <s>`` runs the repo's OWN declared entry, the case appended."""
    repo, tips = _origin(tmp_path)
    sha = _declare(repo, tips, CASES)
    found = declared_request(repo, sha, CASE, case_paths('machines/ipm_48v', 'fea,quad'))
    assert found.name == CASE
    assert found.argv == (*CASE_ENTRY, 'machines/ipm_48v', '--select', 'fea,quad')
    assert (found.needs, found.cpu) == (frozenset({'linux'}), 4.0)
    assert found.outputs == ('output/logs/**/*.jsonl', 'output/store/**'), 'its records and store ship as artifacts'
    bare = declared_request(repo, sha, CASE, case_paths('machines/ipm_48v'))
    assert bare.argv == (*CASE_ENTRY, 'machines/ipm_48v'), 'no selection: the entry chooses its own'


def test_a_case_request_says_its_case_and_selection_in_the_asker_line_and_reads_back() -> None:
    paths = case_paths('machines/ipm_48v', 'fea,quad')
    asked = parse_line(request_line('alice', paths, seat='ezzls2', task='system-level'))
    assert asked is not None
    assert case_of(asked.paths) == ('machines/ipm_48v', 'fea,quad')


@pytest.mark.parametrize(
    ('case', 'select', 'said'),
    [
        ('', '', r'names one case'),
        ('-rf', '', r'case id'),
        ('machines/../secrets', '', r'case id'),
        ('machines/ipm 48v', '', r'case id'),
        ('machines/ipm_48v', '--all', r'selection'),
        ('machines/ipm_48v', 'fea,,quad', r'selection'),
    ],
)
def test_planted_a_case_id_or_selection_is_refused(tmp_path: Path, case: str, select: str, said: str) -> None:
    """PLANTED CONTROL: a case id or selection that could steer the entry is refused by name, never run."""
    repo, tips = _origin(tmp_path)
    sha = _declare(repo, tips, CASES)
    with pytest.raises(UndeclaredRequest, match=said):
        declared_request(repo, sha, CASE, (case, *select.split(',')) if select else ((case,) if case else ()))


def test_a_repo_declaring_no_case_entry_is_refused_with_the_row_to_add(tmp_path: Path) -> None:
    repo, tips = _origin(tmp_path)
    sha = _declare(repo, tips, PRODUCE)
    with pytest.raises(UndeclaredRequest, match=r'declares no \[tool\.dev_lab\.requests\.case\][\s\S]*argv'):
        declared_request(repo, sha, CASE, case_paths('machines/ipm_48v'))


def test_planted_a_declared_producer_other_than_case_still_takes_no_paths(tmp_path: Path) -> None:
    repo, tips = _origin(tmp_path)
    sha = _declare(repo, tips, GOLDENS)
    with pytest.raises(UndeclaredRequest, match=r'take paths'):
        declared_request(repo, sha, 'femm_goldens', ('x',))


def test_a_case_request_is_published_as_one_status_whose_line_names_its_case(tmp_path: Path) -> None:
    """D9: ``forge request case`` posts ONE ``request/case`` status; the line carries the case, never a command."""
    repo, tips = _origin(tmp_path)
    _locked(repo)
    head = _declare(repo, tips, CASES)
    forge = _Publisher()
    posted = publish(repo, forge, CASE, head, paths=case_paths('machines/ipm_48v', 'fea,quad'))
    assert posted.context == 'request/case'
    (only,) = [call for call in forge.calls if call[0] == 'POST']
    assert only[2]['description'] == 'asked by alice; paths machines/ipm_48v,fea,quad'


@pytest.mark.parametrize(
    'argv',
    [
        ['case', '--sha', 'a' * 40],
        ['case', '--sha', 'a' * 40, '--case', 'x', '--paths', 'tests/test_a.py'],
        ['femm_goldens', '--sha', 'a' * 40, '--case', 'x'],
        ['tests', '--sha', 'a' * 40, '--select', 'fea'],
    ],
)
def test_planted_case_flags_belong_to_the_case_producer_alone(argv: list[str], tmp_path: Path) -> None:
    from dev_lab.dev import forgepublish  # noqa: PLC0415 -- its argparse door, reached as the verb reaches it

    with pytest.raises(SystemExit) as refused:
        forgepublish.main(argv, cwd=tmp_path, fetch=lambda _r: pytest.fail('a refused line fetches nothing'))
    assert refused.value.code == 2
