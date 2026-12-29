"""The scratch census: every entry classified, its owner told where it can be, each new record reported ONCE.

RECORDS-NEVER-LAND-IN-SCRATCH (PROPOSED) is refused at the write by hooks; where hooks are off (D500) this census is
the line that still finds the records. Planted controls: an experiment holding code is never a record entry, and no
file is ever moved or deleted by any caller.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from dev_lab.dev import _scratch_objects, scratchcensus
from dev_lab.dev.scratch import scratch_reminder
from dev_lab.dev.scratchcensus import EVERY_S, census, main, summary, tick
from dev_lab.dev.scratchrecords import RULE_ID


def _write(path: Path, text: str = 'x', *, mtime: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / 'repo'
    (root / '.git').mkdir(parents=True)
    scratch = root / 'scratch'
    _write(scratch / 'README.md', 'the anchor')
    _write(scratch / 'w-walls.md', '[WS5·1] Two refusals named no door\n' + 'y' * 100)
    _write(scratch / 'f2-verify.log', 'SLF001 ...' * 50)
    _write(scratch / 'ws5-handoffs' / 'a.txt', '[WS7 · claude] handoff\n')
    _write(scratch / 'ws5-handoffs' / 'queue.json', '[]')
    _write(scratch / 'probe' / 'run.py', 'print(1)')
    _write(scratch / 'probe' / 'run.log', 'ran')
    _write(scratch / 'probe' / 'out.csv', '1,2')
    _write(scratch / 'magnetics-refs' / 'table.csv', 'z' * 5000)
    monkeypatch.setattr(scratchcensus, 'owners', lambda _root: {})
    monkeypatch.setattr(scratchcensus, 'feed_dir', lambda: tmp_path / 'feed')
    return root


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob('*')) if p.is_file()}


def test_each_entry_is_classified_and_sorted_by_size(checkout: Path) -> None:
    entries = {one.rel: one for one in census(checkout)}
    assert 'scratch/README.md' not in entries, 'the anchor is no entry'
    assert entries['scratch/w-walls.md'].kind == 'record'
    assert entries['scratch/f2-verify.log'].kind == 'record'
    assert entries['scratch/ws5-handoffs'].kind == 'record'
    assert entries['scratch/probe'].kind == 'experiment', 'code makes an experiment, its log notwithstanding'
    assert entries['scratch/probe'].records == (('scratch/probe/run.log', 3),)
    assert entries['scratch/magnetics-refs'].kind == 'unknown'
    sizes = [one.size for one in census(checkout)]
    assert sizes == sorted(sizes, reverse=True)


def test_the_owner_is_the_owner_record_else_the_seat_tag(checkout: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entries = {one.rel: one for one in census(checkout)}
    assert entries['scratch/w-walls.md'].owner == 'WS5·1'
    assert entries['scratch/ws5-handoffs'].owner == 'WS7 · claude'
    assert entries['scratch/magnetics-refs'].owner == '-'
    owner = type('Owner', (), {'session': '0b5e5510-0000-4000-8000-000000000001'})()
    monkeypatch.setattr(scratchcensus, 'owners', lambda _root: {'magnetics-refs': owner})
    entries = {one.rel: one for one in census(checkout)}
    assert entries['scratch/magnetics-refs'].owner == 'session 0b5e5510-0000-4000-8000-000000000001'


def test_the_cli_lists_and_summarizes_and_moves_nothing(checkout: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _files(checkout)
    assert main([str(checkout), '--top', '2']) == 0
    out = capsys.readouterr().out
    assert 'scratch/magnetics-refs' in out
    assert 'record    ' in out
    assert 'experiment' in out
    assert f'{RULE_ID} (PROPOSED): ' in out
    assert 'output/logs/<yy>/<mm>/<dd>/<kind>/' in out
    assert _files(checkout) == before, 'READ-ONLY'


def test_the_summary_counts_every_record_file(checkout: Path) -> None:
    last = summary(census(checkout))[-1]
    assert '4 record file(s)' in last, last


def test_the_tick_tells_each_new_record_once_and_only_to_the_integrators(checkout: Path) -> None:
    said: list[tuple[str, str]] = []
    deliver = lambda session, line: said.append((session, line))  # noqa: E731
    before = _files(checkout)
    assert tick([checkout], sessions=lambda: ['integ'], deliver=deliver, now=10_000.0) == 4
    assert len(said) == 1
    assert said[0][0] == 'integ'
    assert 'scratch/w-walls.md' in said[0][1]
    assert 'Door: ' in said[0][1]
    assert tick([checkout], sessions=lambda: ['integ'], deliver=deliver, now=10_000.0 + EVERY_S) == 0, 'told once'
    _write(checkout / 'scratch' / 'b-fault.md', 'new')
    assert tick([checkout], sessions=lambda: ['integ'], deliver=deliver, now=10_000.0 + 1.5 * EVERY_S) == 0, 'paced'
    assert tick([checkout], sessions=lambda: ['integ'], deliver=deliver, now=10_000.0 + 2 * EVERY_S) == 1
    assert 'scratch/b-fault.md' in said[-1][1]
    assert 'w-walls.md' not in said[-1][1]
    assert _files(checkout) == {**before, 'scratch/b-fault.md': b'new'}, 'READ-ONLY'


def test_with_no_integrator_nothing_is_marked_told(checkout: Path) -> None:
    said: list[tuple[str, str]] = []
    assert tick([checkout], sessions=list, deliver=lambda s, line: said.append((s, line)), now=10_000.0) == 0
    assert said == []
    assert tick([checkout], sessions=lambda: ['integ'], deliver=lambda s, line: said.append((s, line)),
                now=10_000.0 + EVERY_S) == 4  # fmt: skip


def test_each_repo_is_asked_once_for_the_whole_scratch(checkout: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Asked once an entry, 631 entries and fifteen repos held verify for hours before its first test."""
    asked: list[Path] = []
    real = cast('Callable[..., object]', _scratch_objects.run_bounded)

    def counting(argv: list[str], **options: object) -> object:
        if 'cat-file' in argv:
            asked.append(Path(argv[2]))
        return real(argv, **options)

    siblings = [checkout.parent / name for name in ('a', 'b')]
    for one in siblings:
        one.mkdir()
    monkeypatch.setattr(_scratch_objects.home, 'repos', lambda: {one.name: one for one in siblings})
    monkeypatch.setattr(_scratch_objects, 'run_bounded', counting)
    assert len(census(checkout)) > 1
    assert sorted(asked) == siblings


def test_a_checkout_without_scratch_is_skipped(tmp_path: Path) -> None:
    (tmp_path / 'bare' / '.git').mkdir(parents=True)
    assert census(tmp_path / 'bare') == []


def test_the_session_start_notice_names_the_records(checkout: Path) -> None:
    notice = scratch_reminder(checkout)
    assert notice is not None
    assert RULE_ID in notice
    assert 'scratch/w-walls.md' in notice
    assert 'python -m dev_lab.dev.scratchcensus' in notice
