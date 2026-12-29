"""RUN RECORDS as forge attachments: one closed issue holds them, and prune keeps only live shas' records."""

from __future__ import annotations

import functools
import gzip
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from _forge_fake import Loopback, Recorder, answer, client, credential_env, git_out, make_repo, run_git, serve

from dev_lab.dev import forgerecordkeep, forgerecordpurge, forgerecords
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgealarm import STORAGE
from dev_lab.dev.forgepulls import ListingIncomplete
from dev_lab.dev.forgerecordkeep import RECORDS_PER_ROW, kept_shas, sha_of
from dev_lab.dev.forgerecords import (
    RECORDS_TITLE,
    attach,
    listing,
    prune,
    read_named,
    records_issue,
    remove_named,
    replace_named,
)
from dev_lab.dev.forgework import GITHUB
from dev_lab.dev.retentionplan import Policy

FORGE = Forge('forge.example.org', 'o', 'r')
API = '/api/v1/repos/o/r'
DECLARED = "[tool.dev_lab.integrator]\nintegration = 'integrate/main'\n"
LIVE, DEAD = 'a' * 40, 'b' * 40


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


def _asset(asset_id: int, name: str) -> dict[str, object]:
    return {'id': asset_id, 'name': name, 'browser_download_url': f'https://forge.example.org/attachments/{asset_id}'}


def test_a_record_name_carries_its_sha_and_nothing_else_is_a_record() -> None:
    assert sha_of(f'run-{LIVE}-linux-r1.json.gz') == LIVE
    assert sha_of('notes.txt') is None
    assert sha_of(f'run-{LIVE[:12]}-linux-r1.json.gz') is None


def test_the_records_issue_is_created_once_and_closed(server) -> None:
    answer('GET', f'{API}/issues', (200, []))
    answer(
        'POST',
        f'{API}/issues',
        (201, {'number': 5, 'title': RECORDS_TITLE, 'state': 'open', 'html_url': 'u', 'user': {'login': 'me'}}),
    )
    answer(
        'PATCH',
        f'{API}/issues/5',
        (200, {'number': 5, 'title': RECORDS_TITLE, 'state': 'closed', 'html_url': 'u', 'user': {'login': 'me'}}),
    )
    built = client(FORGE, Loopback(server))
    assert records_issue(built, create=False) is None
    assert records_issue(built, create=True) == 5
    assert [r['method'] for r in Recorder.received] == ['GET', 'GET', 'POST', 'PATCH']
    assert Recorder.received[-1]['body'] == {'state': 'closed'}


def test_attach_uploads_the_bytes_under_the_attachment_field(server, tmp_path: Path) -> None:
    record = tmp_path / f'run-{LIVE}-linux-r1.json.gz'
    record.write_bytes(b'gz-bytes')
    answer('GET', f'{API}/issues', (200, [{'number': 3, 'title': RECORDS_TITLE}]))
    answer('GET', f'{API}/issues/3/assets', (200, []))
    answer('POST', f'{API}/issues/3/assets', (201, _asset(7, record.name)))
    found = attach(client(FORGE, Loopback(server)), record)
    assert found.url.endswith('/7')
    sent = Recorder.received[-1]
    assert sent['path'] == f'{API}/issues/3/assets?name={record.name}'
    assert sent['headers']['Content-Type'].startswith('multipart/form-data; boundary=')
    assert b'name="attachment"' in sent['raw']
    assert b'gz-bytes' in sent['raw']


def test_attach_sends_nothing_the_forge_already_holds_under_the_name(server, tmp_path: Path) -> None:
    """Idempotent by name -- and a result's name is its content hash: a replayed upload stores nothing twice."""
    record = tmp_path / f'run-{LIVE}-linux-r1-0123456789abcdef.json.gz'
    record.write_bytes(b'gz-bytes')
    answer('GET', f'{API}/issues', (200, [{'number': 3, 'title': RECORDS_TITLE}]))
    answer('GET', f'{API}/issues/3/assets', (200, [_asset(7, record.name)]))
    assert attach(client(FORGE, Loopback(server)), record).url.endswith('/7')
    assert [r['method'] for r in Recorder.received] == ['GET', 'GET'], 'read, never uploaded'


def test_prune_deletes_only_records_of_shas_nobody_keeps(server) -> None:
    """PLANTED CONTROL: a dead sha's record goes, a live sha's record and a non-record file stay."""
    answer('GET', f'{API}/issues', (200, [{'number': 3, 'title': RECORDS_TITLE}]))
    assets = [_asset(1, f'run-{LIVE}-linux-r1.json.gz'), _asset(2, f'run-{DEAD}-linux-r1.json.gz'), _asset(3, 'x.txt')]
    answer('GET', f'{API}/issues/3/assets', (200, assets))
    answer('DELETE', f'{API}/issues/3/assets/2', (204, None))
    built = client(FORGE, Loopback(server))
    assert [a.id for a in listing(built)] == [1, 2, 3]
    dry = prune(built, {LIVE}, unit_results=1, dry_run=True)
    assert [a.id for a in dry] == [2]
    assert not [r for r in Recorder.received if r['method'] == 'DELETE'], 'a dry run deletes nothing'
    assert [a.id for a in prune(built, {LIVE}, unit_results=1)] == [2]
    assert [r['path'] for r in Recorder.received if r['method'] == 'DELETE'] == [f'{API}/issues/3/assets/2']


def test_github_records_live_on_the_prerelease_never_an_issue(server) -> None:
    answer('GET', '/repos/o/r/releases', (200, [{'id': 9, 'tag_name': forgerecords.RECORDS_TAG}]))
    answer('GET', '/repos/o/r/releases/9/assets', (200, [_asset(4, f'run-{LIVE}-linux-r1.json.gz')]))
    assert [a.id for a in listing(client(Forge('github.com', 'o', 'r'), Loopback(server)))] == [4]
    assert not [r for r in Recorder.received if '/issues' in r['path']], 'GitHub never reads an issue for records'


def _history(tmp_path: Path) -> tuple[Path, list[str]]:
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git', branch='main')
    (repo / 'pyproject.toml').write_text(DECLARED, encoding='utf-8')  # every repo names its integration branch
    run_git(repo, 'add', 'pyproject.toml')
    shas = []
    for name in ('one', 'two', 'three'):
        (repo / name).write_text(name, encoding='utf-8')
        run_git(repo, 'add', name)
        run_git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', name)
        shas.append(git_out(repo, 'rev-parse', 'HEAD'))
    run_git(repo, 'update-ref', 'refs/remotes/origin/main', shas[-1])
    run_git(repo, 'update-ref', 'refs/remotes/origin/lane/x', shas[0])
    return repo, shas


def test_kept_shas_are_every_origin_tip_and_the_newest_trunk_commits(tmp_path: Path) -> None:
    repo, shas = _history(tmp_path)
    assert kept_shas(repo, lines=('main',), keep_trunk=1) == {shas[2], shas[0]}
    assert kept_shas(repo, lines=('main',), keep_trunk=3) == set(shas)
    assert kept_shas(repo, lines=('absent',), keep_trunk=3) == {shas[2], shas[0]}


def test_a_landed_head_keeps_its_record_after_its_branch_is_gone(tmp_path: Path) -> None:
    """2026-12-29: head 86's record went with its branch, while head 87 was still being compared against it."""
    repo, shas = _history(tmp_path)
    run_git(repo, 'checkout', '-q', '-b', 'pr/x/integration')
    who = ('-c', 'user.name=t', '-c', 'user.email=t@t')
    for name in ('early', 'head'):
        run_git(repo, *who, 'commit', '-q', '--allow-empty', '-m', name)
    head, early = git_out(repo, 'rev-parse', 'HEAD'), git_out(repo, 'rev-parse', 'HEAD~1')
    run_git(repo, 'checkout', '-q', 'main')
    run_git(repo, *who, 'merge', '-q', '--no-ff', '-m', 'land', 'pr/x/integration')
    run_git(repo, 'update-ref', 'refs/remotes/origin/main', 'main')
    kept = kept_shas(repo, lines=('main',), keep_trunk=1)
    assert kept == {git_out(repo, 'rev-parse', 'main'), head, shas[0]}
    assert early not in kept, 'PLANTED CONTROL: no commit under the head was run as one'


def test_a_superseded_integration_commit_keeps_its_record_while_main_stands_far_behind(tmp_path: Path) -> None:
    """2026-12-23: a five-hour run's record was deleted minutes after it was published: integration had moved on."""
    repo, shas = _history(tmp_path)
    run_git(repo, 'update-ref', 'refs/remotes/origin/main', shas[0])
    run_git(repo, 'update-ref', 'refs/remotes/origin/integrate/main', shas[2])
    run_git(repo, 'update-ref', '-d', 'refs/remotes/origin/lane/x')
    assert kept_shas(repo, lines=('main', 'integrate/main'), keep_trunk=2) >= {shas[2], shas[1]}
    assert shas[1] not in kept_shas(repo, lines=('main',), keep_trunk=2), 'PLANTED CONTROL: main alone loses it'


def test_the_prune_cli_fetches_then_keeps_live_tips(server, tmp_path: Path, capsys) -> None:
    repo, shas = _history(tmp_path)
    answer('GET', f'{API}/issues', (200, [{'number': 3, 'title': RECORDS_TITLE}]))
    assets = [_asset(1, f'run-{shas[1]}-linux-r1.json.gz'), _asset(2, f'run-{shas[2]}-linux-r1.json.gz')]
    answer('GET', f'{API}/issues/3/assets', (200, assets))
    answer('DELETE', f'{API}/issues/3/assets/1', (204, None))
    fetched: list[Path] = []
    argv = ['prune', '--keep-trunk', '1']
    env = credential_env(tmp_path)
    code = forgerecords.main(argv, cwd=repo, env=env, transport=Loopback(server), fetch=fetched.append)
    assert code == 0
    assert fetched == [repo]
    assert f'deleted run-{shas[1]}' in capsys.readouterr().out


def test_prune_keeps_only_the_newest_unit_results_the_retention_policy_allows(server) -> None:
    """PLANTED CONTROL: unit results (D16) beyond ``[retention] unit_results`` go oldest first; records unaffected."""
    assert Policy().unit_results > 0, 'the one retention policy declares the budget'
    unit = [_asset(i, f'unit-{c * 64}-g0-{"f" * 64}.tar.gz') for i, c in ((4, 'a'), (5, 'b'), (6, 'c'))]
    legacy = _asset(2, f'unit-{"d" * 64}-g0-{"f" * 64}.tar.zst')
    answer('GET', f'{API}/issues', (200, [{'number': 3, 'title': RECORDS_TITLE}]))
    answer('GET', f'{API}/issues/3/assets', (200, [_asset(1, f'run-{LIVE}-linux-r1.json.gz'), legacy, *unit]))
    built = client(FORGE, Loopback(server))
    assert [a.id for a in prune(built, {LIVE}, unit_results=2, dry_run=True)] == [2, 4]
    assert [a.id for a in prune(built, {LIVE}, unit_results=0, dry_run=True)] == [2, 4, 5, 6]


def test_prune_keeps_only_the_newest_compile_receipts(server, monkeypatch) -> None:
    """A pass of the merged compile is a cache: the oldest go, and no other file of the home with them."""
    monkeypatch.setattr(forgerecordkeep, 'COMPILE_RECEIPTS', 1)
    held = [_asset(i, f'compiled-{c * 64}.json') for i, c in ((2, 'a'), (3, 'b'))]
    answer('GET', f'{API}/issues', (200, [{'number': 3, 'title': RECORDS_TITLE}]))
    answer('GET', f'{API}/issues/3/assets', (200, [_asset(1, 'compiled-notes.json'), *held]))
    assert [a.id for a in prune(client(FORGE, Loopback(server)), {LIVE}, unit_results=9, dry_run=True)] == [2]


def test_the_serve_prune_runs_at_most_once_per_interval_with_the_retention_budget(monkeypatch, tmp_path: Path) -> None:
    """Rate-limited by a stamp: a tick inside PRUNE_EVERY of the last prune does nothing; a failure alarms."""
    calls: list[tuple[frozenset[str], int]] = []
    monkeypatch.setattr(forgerecords, 'kept_shas', lambda _root, **_k: frozenset({LIVE}))
    monkeypatch.setattr(
        forgerecords, 'prune', lambda _c, keep, *, unit_results, **_k: calls.append((keep, unit_results)) or ()
    )
    alarms: list = []
    stamp, now = tmp_path / 'stamp', datetime(2026, 10, 17, tzinfo=UTC)
    run = functools.partial(
        forgerecords.serve_prune, tmp_path, SimpleNamespace(forge=FORGE, backend=None), stamp=stamp,
        table={'unit_results': 3}, say=lambda _l: None, alarm=alarms.append, lines=('main',),
    )  # fmt: skip
    run(now=now)
    run(now=now + forgerecords.PRUNE_EVERY / 2)
    assert calls == [(frozenset({LIVE}), 3)], 'once per interval, with the [retention] budget'
    run(now=now + forgerecords.PRUNE_EVERY)
    assert len(calls) == 2
    monkeypatch.setattr(forgerecords, 'prune', lambda *_a, **_k: (_ for _ in ()).throw(OSError('down')))
    run(now=now + 2 * forgerecords.PRUNE_EVERY)
    assert [a.kind for a in alarms] == [STORAGE]


def test_a_named_file_is_replaced_never_duplicated_and_read_back(server) -> None:
    """The one mutable record (``hpc-allocation.json``): put deletes the old copy, get reads the newest."""
    answer('GET', f'{API}/issues', (200, [{'number': 3, 'title': RECORDS_TITLE}]))
    held = [_asset(4, 'hpc-allocation.json'), _asset(5, f'run-{LIVE}-linux-r1.json.gz')]
    answer('GET', f'{API}/issues/3/assets', (200, held))
    answer('DELETE', f'{API}/issues/3/assets/4', (204, None))
    answer('POST', f'{API}/issues/3/assets', (201, _asset(6, 'hpc-allocation.json')))
    answer('GET', '/attachments/4', (200, {'expires': 'x'}))
    built = client(FORGE, Loopback(server))
    assert read_named(built, 'hpc-allocation.json') == b'{"expires": "x"}'
    assert read_named(built, 'absent.json') is None
    assert replace_named(built, 'hpc-allocation.json', b'{}').id == 6
    deleted = [r['path'] for r in Recorder.received if r['method'] == 'DELETE']
    assert deleted == [f'{API}/issues/3/assets/4'], 'only the named file goes; a run record stays'
    assert remove_named(built, 'absent.json') == 0


def test_the_listing_reads_every_page_so_prune_sees_every_record(server) -> None:
    """The listing reads every page, so prune sees every record.

    2026-11-09: GitHub answers 30 assets a page; the listing read one page, so prune saw 30 of 1000 and the
    release filled to GitHub's 1000-asset cap -- every later upload was refused (422) and its status dropped.

    PLANTED CONTROL: a dead record on the SECOND page is listed and pruned.
    """
    answer('GET', '/repos/o/r/releases', (200, [{'id': 9, 'tag_name': forgerecords.RECORDS_TAG}]))
    live = {f'{i:040x}' for i in range(1, 51)}  # one record per live sha, so no row is superseded
    first = [_asset(i, f'run-{i:040x}-linux-r1.json.gz') for i in range(1, 51)]
    answer('GET', '/repos/o/r/releases/9/assets', (200, first), (200, [_asset(51, f'run-{DEAD}-linux-r1.json.gz')]))
    built = client(Forge('github.com', 'o', 'r'), Loopback(server))
    assert [a.id for a in prune(built, live, unit_results=1, dry_run=True)] == [51]


def _full_github(names: list[str]) -> None:
    """A GitHub records home holding *names* (ids from 1, oldest first), in pages of 50 then an empty page."""
    answer('GET', '/repos/o/r/releases', (200, [{'id': 9, 'tag_name': forgerecords.RECORDS_TAG}]))
    held = [_asset(i, name) for i, name in enumerate(names, start=1)]
    listed = [(200, held[i : i + 50]) for i in range(0, len(held), 50)]
    answer('GET', '/repos/o/r/releases/9/assets', *listed, (200, []))
    for item in held:
        answer('DELETE', f'/repos/o/r/releases/assets/{item["id"]}', (204, None))


def _deleted() -> list[int]:
    return [int(r['path'].rsplit('/', 1)[1]) for r in Recorder.received if r['method'] == 'DELETE']


def test_a_full_records_home_whose_every_record_is_live_refuses_by_name_and_sends_nothing(
    server, tmp_path: Path, monkeypatch
) -> None:
    """A full records home refuses the upload by name -- and only when nothing on it is prunable.

    GitHub caps a release at 1000 assets; past it the upload's 422 was read as a FINAL refusal and the outbox
    dropped the verdict. Now the refusal comes first and is a ValueError, which the outbox keeps queued.
    """
    monkeypatch.setattr(forgerecords, '_budget', lambda _t: 10)
    _full_github([f'run-{i:040x}-linux-r1.json.gz' for i in range(1, forgerecords.GITHUB_ASSET_CAP + 1)])
    record = tmp_path / f'run-{DEAD}-linux-r1.json.gz'
    record.write_bytes(b'x')
    built = client(Forge('github.com', 'o', 'r'), Loopback(server))
    with pytest.raises(forgerecords.RecordsHomeFull, match='every record on it is live'):
        attach(built, record)
    assert not [r for r in Recorder.received if r['method'] in {'POST', 'DELETE'}], 'nothing is sent to a full home'


def test_get_prints_a_gzipped_record_decompressed_and_refuses_binary_by_name(monkeypatch, capsys) -> None:
    """2026-12-22: ``records get <name>.json.gz`` printed ``'utf-8' codec can't decode byte 0x8b``."""
    name = f'run-{LIVE}-cargo-cargo-1.json.gz'
    stored = {name: gzip.compress(b'{"cells": {}}'), 'plain.json': b'{}', 'unit.tar.zst': b'\x28\xb5\x2f\xfd\xff'}
    monkeypatch.setattr(forgerecords, 'client_for', lambda *_a, **_k: object())
    monkeypatch.setattr(forgerecords, 'read_named', lambda _client, held: stored.get(held))
    assert forgerecords.main(['get', name]) == 0
    assert capsys.readouterr().out.strip() == '{"cells": {}}'
    assert forgerecords.main(['get', 'plain.json']) == 0
    assert capsys.readouterr().out.strip() == '{}'
    assert forgerecords.main(['get', 'unit.tar.zst']) == 1
    assert 'unit.tar.zst is binary' in capsys.readouterr().err


def test_a_record_of_an_os_row_carries_its_sha_so_prune_sees_it() -> None:
    """2026-11-15: ``run-<sha>-base@windows-verify-...`` matched no record name, so no prune ever deleted one.

    875 such records of 808 shas filled a records home to GitHub's cap. PLANTED CONTROL: a row naming an
    unknown OS, or a part the grammar refuses, is still not a record.
    """
    assert sha_of(f'run-{LIVE}-base@windows-verify-20261030T041724Z-076dc7d44a4f48ee.json.gz') == LIVE
    assert sha_of(f'run-{LIVE}-base+gpu@macos-r1.json.gz') == LIVE
    assert sha_of(f'run-{LIVE}-base@amiga-r1.json.gz') is None
    assert sha_of(f'run-{LIVE}-Base-r1.json.gz') is None


def test_prune_deletes_os_row_records_of_dead_shas_and_superseded_records_of_live_ones(server) -> None:
    """A re-run never grows the home: each sha's row keeps its newest *per_row* records; a dead sha keeps none."""
    rows = [f'run-{DEAD}-base@windows-verify-{i}.json.gz' for i in range(3)]
    live = [f'run-{LIVE}-base@macos-verify-{i}.json.gz' for i in range(4)]
    answer('GET', f'{API}/issues', (200, [{'number': 3, 'title': RECORDS_TITLE}]))
    answer('GET', f'{API}/issues/3/assets', (200, [_asset(i, n) for i, n in enumerate(rows + live, start=1)]))
    built = client(FORGE, Loopback(server))
    doomed = prune(built, {LIVE}, unit_results=1, per_row=2, dry_run=True)
    assert [a.id for a in doomed] == [1, 2, 3, 4, 5], 'every dead record, and the two oldest of the live row'
    assert [a.id for a in prune(built, {LIVE}, unit_results=1, per_row=4, dry_run=True)] == [1, 2, 3]


def test_attach_to_a_full_home_prunes_the_dead_and_superseded_records_then_uploads(
    server, tmp_path: Path, monkeypatch
) -> None:
    """Attach never refuses a post while prunable records exist: it prunes the home, then posts."""
    monkeypatch.setattr(forgerecords, '_budget', lambda _t: 10)
    monkeypatch.setattr(forgerecords, 'fetch_origin', lambda _root: None)
    monkeypatch.setattr(forgerecords, 'kept_shas', lambda _root, **_k: frozenset({LIVE}))
    monkeypatch.setattr(
        forgerecords, 'load_policy', lambda _root: SimpleNamespace(trunk='main', integration='integrate/main')
    )
    cap = forgerecords.GITHUB_ASSET_CAP
    _full_github([f'run-{DEAD}-base@windows-verify-{i}.json.gz' for i in range(cap - 3)] + [
        f'run-{LIVE}-base@windows-verify-{i}.json.gz' for i in range(3)
    ])  # fmt: skip
    record = tmp_path / f'run-{LIVE}-base@windows-verify-new.json.gz'
    record.write_bytes(b'x')
    answer('POST', '/repos/o/r/releases/9/assets', (201, _asset(cap + 1, record.name)))
    built = client(Forge('github.com', 'o', 'r'), Loopback(server))
    assert attach(built, record, root=tmp_path).id == cap + 1
    per_row = RECORDS_PER_ROW
    assert _deleted() == list(range(1, cap - per_row + 1)), 'the dead, and the live row down to its newest'


def test_attach_without_a_checkout_still_prunes_what_needs_no_liveness(server, tmp_path: Path, monkeypatch) -> None:
    """With no checkout to read live shas from, superseded records still go: a re-run cannot fill the home."""
    monkeypatch.setattr(forgerecords, '_budget', lambda _t: 10)
    cap = forgerecords.GITHUB_ASSET_CAP
    _full_github([f'run-{i:040x}-base@windows-r1.json.gz' for i in range(1, cap - 4)] + [
        f'run-{DEAD}-base@windows-verify-{i}.json.gz' for i in range(5)
    ])  # fmt: skip
    record = tmp_path / f'unit-{"a" * 64}-g0-{"f" * 64}.tar.gz'
    record.write_bytes(b'x')
    answer('POST', '/repos/o/r/releases/9/assets', (201, _asset(cap + 1, record.name)))
    built = client(Forge('github.com', 'o', 'r'), Loopback(server))
    assert attach(built, record).id == cap + 1
    per_row = RECORDS_PER_ROW
    assert _deleted() == list(range(cap - 4, cap + 1 - per_row)), 'only the superseded records of the one row'


def test_the_serve_prune_alarms_storage_well_before_the_cap(monkeypatch, tmp_path: Path) -> None:
    """An alarm at ALARM_AT of the cap, so the home is pruned before it refuses. PLANTED CONTROL: below, none."""
    monkeypatch.setattr(forgerecords, 'kept_shas', lambda _root, **_k: frozenset({LIVE}))
    monkeypatch.setattr(forgerecords, 'prune', lambda *_a, **_k: ())
    alarms: list = []
    built = SimpleNamespace(forge=Forge('github.com', 'o', 'r'), backend=GITHUB)
    cap = forgerecords.GITHUB_ASSET_CAP
    line = int(cap * forgerecords.ALARM_AT)
    assert line < cap
    for held, stamp in ((line - 1, 'below'), (line, 'at')):
        monkeypatch.setattr(forgerecords, 'listing', lambda _c, n=held: tuple(range(n)))
        forgerecords.serve_prune(
            tmp_path, built, now=datetime(2026, 11, 15, tzinfo=UTC), stamp=tmp_path / stamp,
            table={'unit_results': 3}, say=lambda _l: None, alarm=alarms.append, lines=('main',),
        )  # fmt: skip
    assert [(a.kind, a.subject) for a in alarms] == [(STORAGE, f'the records home holds {line} of {cap} assets')]


def test_a_records_home_past_the_page_bound_is_listed_whole(server) -> None:
    """O20: a gitea records home sets no cap, so it outgrows ``pages``' 100-page bound; its listing reads on to the end.

    2026-11-17 one repo's home passed 5,000 attachments and ``records list`` (and so every prune) refused it.
    """
    answer('GET', '/repos/o/r/releases', (200, [{'id': 9, 'tag_name': forgerecords.RECORDS_TAG}]))
    held = [_asset(i, f'run-{i:040x}-linux-r1.json.gz') for i in range(1, 101 * 50 + 8)]
    listed = [(200, held[i : i + 50]) for i in range(0, len(held), 50)]
    answer('GET', '/repos/o/r/releases/9/assets', *listed)
    built = client(Forge('github.com', 'o', 'r'), Loopback(server))
    assert [a.id for a in listing(built)] == [item['id'] for item in held]


def test_a_forge_that_ignores_paging_is_refused_not_read_forever(server) -> None:
    """PLANTED CONTROL: a full page answered again for the next page is a forge ignoring ``page``, not more records.

    The forge HONORS the page size (asked for one item it answers one), so the page it repeats is a truncated one.
    """
    answer('GET', '/repos/o/r/releases', (200, [{'id': 9, 'tag_name': forgerecords.RECORDS_TAG}]))
    same = [_asset(i, f'run-{i:040x}-linux-r1.json.gz') for i in range(1, 51)]
    answer('GET', '/repos/o/r/releases/9/assets', (200, same))
    answer('GET', '/repos/o/r/releases/9/assets?per_page=1&page=1', (200, same[:1]))
    built = client(Forge('github.com', 'o', 'r'), Loopback(server))
    with pytest.raises(ListingIncomplete, match='answered page 2 with page 1'):
        listing(built)


@pytest.mark.parametrize('count', [50, 73])
def test_a_listing_the_forge_pages_nothing_of_is_read_whole_once(server, count: int) -> None:
    """MEASURED 2026-11-22: ``issues/<n>/assets answered page 2 with page 1 ... refusing a partial read`` on a tick.

    That endpoint pages nothing: it answers the WHOLE listing whatever page and page size are asked. Asked for one
    item it answers them all again, so nothing is missing -- a complete read, each asset once.
    """
    answer('GET', '/repos/o/r/releases', (200, [{'id': 9, 'tag_name': forgerecords.RECORDS_TAG}]))
    whole = [_asset(i, f'run-{i:040x}-linux-r1.json.gz') for i in range(1, count + 1)]
    answer('GET', '/repos/o/r/releases/9/assets', (200, whole))
    built = client(Forge('github.com', 'o', 'r'), Loopback(server))
    assert [a.id for a in listing(built)] == [item['id'] for item in whole]


def test_a_listing_the_forge_pages_nothing_of_is_read_whole_while_it_grows(server) -> None:
    """MEASURED 2026-12-19 on both cluster accounts: a growing unpaged listing was refused as partial.

    ``issues/79/assets answered page 3 with page 2 ... refusing a partial read`` held every cargo run in 'publishing'
    for hours. The endpoint pages nothing, but runs upload records between the reads: page 1, page 2 and the
    one-item probe each answered a LONGER whole listing, so the probe never matched the repeated page and the read
    was refused.
    Asked for one item, a forge that pages answers at most one; answering more is the whole listing, read once.
    PLANTED CONTROL: test_a_forge_that_ignores_paging_is_refused_not_read_forever still refuses a truncated page.
    """
    answer('GET', '/repos/o/r/releases', (200, [{'id': 9, 'tag_name': forgerecords.RECORDS_TAG}]))
    held = [_asset(i, f'run-{i:040x}-linux-r1.json.gz') for i in range(1, 53)]
    answer('GET', '/repos/o/r/releases/9/assets', (200, held[:50]), (200, held[:51]), (200, held[:51]))
    answer('GET', '/repos/o/r/releases/9/assets?per_page=1&page=1', (200, held))
    built = client(Forge('github.com', 'o', 'r'), Loopback(server))
    assert [a.id for a in listing(built)] == [item['id'] for item in held]


def _purge(server, tmp_path: Path, mode: str) -> int:
    old = {**_asset(2, f'unit-{"d" * 64}-{"f" * 64}.tar.gz'), 'size': 300}
    kept = [
        _asset(1, f'run-{LIVE}-linux-r1.json.gz'),
        _asset(3, f'unit-{"a" * 64}-g4-{"f" * 64}.tar.gz'),  # PLANTED CONTROL: a generation-keyed result stays
        _asset(4, 'hpc-allocation.json'),
        _asset(5, f'grave-{"a" * 64}-3.json'),
    ]
    answer('GET', f'{API}/issues', (200, [{'number': 3, 'title': RECORDS_TITLE}]))
    answer('GET', f'{API}/issues/3/assets', (200, [*kept, old]))
    answer('DELETE', f'{API}/issues/3/assets/2', (204, None))
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git', branch='main')
    return forgerecordpurge.main([mode], cwd=repo, env=credential_env(tmp_path), transport=Loopback(server))


def test_purge_old_format_dry_run_names_only_unkeyed_unit_results_and_deletes_nothing(
    server, tmp_path: Path, capsys
) -> None:
    """A stored format migrates once: a result named without ``-g<n>-`` is the old format; nothing else is."""
    assert _purge(server, tmp_path, '--dry-run') == 0
    out = capsys.readouterr().out
    assert f'would delete unit-{"d" * 64}-{"f" * 64}.tar.gz  300' in out
    assert '-g4-' not in out
    assert 'grave-' not in out
    assert 'hpc-allocation' not in out
    assert 'would delete 1 old-format result(s), 300 bytes' in out
    assert 'DELETE' not in [r['method'] for r in Recorder.received]


def test_purge_old_format_apply_deletes_exactly_the_old_format_results(server, tmp_path: Path, capsys) -> None:
    assert _purge(server, tmp_path, '--apply') == 0
    deleted = [r['path'] for r in Recorder.received if r['method'] == 'DELETE']
    assert deleted == [f'{API}/issues/3/assets/2']
    assert 'deleted 1 old-format result(s)' in capsys.readouterr().out


def test_purge_old_format_names_its_mode_or_refuses(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        forgerecordpurge.main([], cwd=tmp_path, env={})
