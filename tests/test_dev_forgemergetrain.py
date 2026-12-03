"""THE MERGE TRAIN (D452, dev-lab #1372/#1368): batch -> candidate chain -> ONE check -> fast-forward, or bisect.

Planted controls: a green batch fast-forwards; a red batch of four with one culprit bisects to exactly it in
1 + log2(4) checks; and, over REAL git, two PRs each green on its own base whose UNION fails are caught, the later one
named. The forge and the check runner are fakes; the candidate is built by the real git door.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, cast

from _branch_repos import advance, clone_pair
from _forge_fake import git_out, run_git

from dev_lab.dev._mergetrain_check import checks, failing_line, forge_parts
from dev_lab.dev._mergetrain_core import GREEN, RED, UNDECIDED, Candidate, Check, Doors, Rider, Verdict, run_train
from dev_lab.dev._mergetrain_git import build_candidate, touched_crates

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

INTEGRATION = 'integrate/main'
_GIT = shutil.which('git') or 'git'


def _riders(count: int) -> list[Rider]:
    return [Rider(n, f'pr/t/f{n}', f'{n:040x}') for n in range(1, count + 1)]


class _Fake:
    """Fake doors over a fake chain: ``chain[k]`` is ``c<k>``; *red_from* is the first rider index that breaks it."""

    def __init__(self, *, red_from: int | None = None, undecided: bool = False) -> None:
        self.red_from, self.undecided = red_from, undecided
        self.checked: list[str] = []
        self.landed: list[str] = []
        self.reports: list[tuple[int, str]] = []
        self.finished = 0

    def build(self, riders: Sequence[Rider]) -> Candidate:
        return Candidate('base', tuple(riders), tuple(f'c{k}' for k in range(len(riders))))

    def check(self, sha: str, riders: Sequence[Rider]) -> Verdict:
        self.checked.append(sha)
        assert sha == f'c{len(riders) - 1}'
        if self.undecided:
            return Verdict(UNDECIDED, 'deadline')
        if self.red_from is not None and int(sha[1:]) >= self.red_from:
            return Verdict(RED, f'error[E0061] at {sha}')
        return Verdict(GREEN)

    def land(self, sha: str, riders: Sequence[Rider]) -> str:
        self.landed.append(sha)
        return f'landed {len(riders)}'

    def report(self, number: int, line: str) -> None:
        self.reports.append((number, line))

    def finish(self) -> None:
        self.finished += 1

    def doors(self) -> Doors:
        return Doors(build=self.build, check=self.check, land=self.land, report=self.report, finish=self.finish)


def test_a_green_batch_is_checked_once_and_fast_forwards_to_the_candidate() -> None:
    fake = _Fake()
    done = run_train(_riders(4), fake.doors())
    assert fake.checked == ['c3']
    assert fake.landed == ['c3']
    assert [one.number for one in done.landed] == [1, 2, 3, 4]
    assert fake.reports == []
    assert fake.finished == 1


def test_a_red_batch_of_four_bisects_to_exactly_its_culprit() -> None:
    fake = _Fake(red_from=2)
    done = run_train(_riders(4), fake.doors())
    assert done.culprit is not None
    assert done.culprit[0].number == 3
    assert done.culprit[1] == 'error[E0061] at c2'
    assert done.checks == 3
    assert fake.landed == []
    assert [number for number, _ in fake.reports] == [3]
    assert 'merged after #1 #2' in fake.reports[0][1]
    assert [one.number for one in done.requeued] == [1, 2, 4]


def test_the_first_rider_can_be_the_culprit() -> None:
    fake = _Fake(red_from=0)
    done = run_train(_riders(4), fake.doors())
    assert done.culprit is not None
    assert done.culprit[0].number == 1


def test_an_undecided_check_blames_nobody_and_requeues_every_rider() -> None:
    fake = _Fake(undecided=True)
    done = run_train(_riders(3), fake.doors())
    assert done.culprit is None
    assert fake.reports == []
    assert fake.landed == []
    assert len(done.requeued) == 3


def test_a_dry_run_builds_and_never_checks_lands_or_reports() -> None:
    fake = _Fake()
    done = run_train(_riders(2), fake.doors(), dry_run=True)
    assert fake.checked == fake.landed == []
    assert fake.reports == []
    assert 'not checked' in done.lines[-1]


def test_checks_stop_at_the_first_non_green() -> None:
    seen: list[str] = []

    def red(_sha: str, _riders: Sequence[Rider]) -> Verdict:
        seen.append('red')
        return Verdict(RED, 'boom')

    def never(_sha: str, _riders: Sequence[Rider]) -> Verdict:
        seen.append('never')
        return Verdict(GREEN)

    assert checks(red, never)('x', ()) == Verdict(RED, 'boom')
    assert seen == ['red']


def test_failing_line_is_the_first_cargo_error() -> None:
    assert failing_line('Compiling x\nerror[E0061]: wrong arity\nerror: aborting\n') == 'error[E0061]: wrong arity'


def test_forge_parts_publishes_then_reads_the_watched_verdict() -> None:
    published: list[str] = []

    def publish(sha: str) -> str:
        published.append(sha)
        return ''

    green = forge_parts(cast('Client', object()), publish, deadline_s=1, wait=lambda *_a, **_k: 0)
    late = forge_parts(cast('Client', object()), publish, deadline_s=1, wait=lambda *_a, **_k: 3)
    assert green('a' * 40, ()).state == GREEN
    assert late('b' * 40, ()).state == UNDECIDED
    assert published == ['a' * 40, 'b' * 40]


# --- REAL git: the candidate chain and dev-lab #1368's union failure -----------------------------------------------


def _show(work: Path, sha: str, path: str) -> str:
    done = subprocess.run(
        [_GIT, 'show', f'{sha}:{path}'], cwd=work, capture_output=True, text=True, encoding='utf-8', check=False
    )
    return done.stdout if done.returncode == 0 else ''


def _compiles(work: Path) -> Check:
    """The planted build: a call of ``f`` must match the arity ``def.txt`` declares."""

    def check(sha: str, _riders: Sequence[Rider]) -> Verdict:
        arity, call = _show(work, sha, 'def.txt').strip(), _show(work, sha, 'call.txt').strip()
        if call and call != arity:
            return Verdict(RED, f'error[E0061]: f takes {arity} arguments, call.txt supplies {call}')
        return Verdict(GREEN)

    return check


def _pr(work: Path, number: int, name: str, text: str) -> Rider:
    branch = f'pr/t/f{number}'
    return Rider(number, branch, advance(work, branch, name, text))


def _real_doors(work: Path, base: str, landed: list[str], reports: list[tuple[int, str]]) -> Doors:
    def land(sha: str, _riders: Sequence[Rider]) -> str:
        run_git(work, 'push', '-q', '--no-verify', 'origin', f'{sha}:refs/heads/{INTEGRATION}')
        landed.append(sha)
        return 'landed'

    return Doors(
        build=lambda riders: build_candidate(work, base, riders, integration=INTEGRATION),
        check=_compiles(work),
        land=land,
        report=lambda number, line: reports.append((number, line)),
    )


def test_two_prs_green_alone_whose_union_fails_are_caught_naming_the_later(tmp_path: Path) -> None:
    """dev-lab #1368: A changes f's arity, B calls the old form; each is green on its base, the union is not."""
    _bare, work = clone_pair(tmp_path)
    advance(work, INTEGRATION, 'def.txt', '1\n')
    run_git(work, 'fetch', '-q', 'origin')
    base = git_out(work, 'rev-parse', f'origin/{INTEGRATION}')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{base}:refs/heads/main')
    arity = _pr(work, 1, 'def.txt', '2\n')
    caller = _pr(work, 2, 'call.txt', '1\n')
    check = _compiles(work)
    assert check(arity.head, ()).state == GREEN
    assert check(caller.head, ()).state == GREEN
    landed: list[str] = []
    reports: list[tuple[int, str]] = []
    done = run_train([arity, caller], _real_doors(work, base, landed, reports))
    assert done.culprit is not None
    assert done.culprit[0].number == 2
    assert 'E0061' in done.culprit[1]
    assert [number for number, _ in reports] == [2]
    assert 'merged after #1' in reports[0][1]
    assert landed == []
    assert git_out(work, 'ls-remote', 'origin', INTEGRATION).split()[0] == base


def test_a_green_real_batch_fast_forwards_integration_holding_every_head(tmp_path: Path) -> None:
    _bare, work = clone_pair(tmp_path)
    base = git_out(work, 'rev-parse', f'origin/{INTEGRATION}')
    one, two = _pr(work, 1, 'a.txt', 'a\n'), _pr(work, 2, 'b.txt', 'b\n')
    landed: list[str] = []
    done = run_train([one, two], _real_doors(work, base, landed, []))
    assert len(done.candidate.chain) == 2
    run_git(work, 'fetch', '-q', 'origin')
    tip = git_out(work, 'rev-parse', f'origin/{INTEGRATION}')
    assert landed == [tip]
    for head in (base, one.head, two.head):
        run_git(work, 'merge-base', '--is-ancestor', head, tip)


def test_a_real_conflict_keeps_its_rider_out_and_tells_it(tmp_path: Path) -> None:
    _bare, work = clone_pair(tmp_path)
    base = git_out(work, 'rev-parse', f'origin/{INTEGRATION}')
    first, clash = _pr(work, 1, 'same.txt', 'one\n'), _pr(work, 2, 'same.txt', 'two\n')
    reports: list[tuple[int, str]] = []
    done = run_train([first, clash], _real_doors(work, base, [], reports))
    assert [one.number for one in done.landed] == [1]
    assert [rider.number for rider, _ in done.candidate.conflicted] == [2]
    assert reports[0][0] == 2
    assert 'same.txt' in reports[0][1]


def test_a_lock_conflict_takes_the_chain_side_and_merges(tmp_path: Path) -> None:
    _bare, work = clone_pair(tmp_path)
    base = git_out(work, 'rev-parse', f'origin/{INTEGRATION}')
    first, second = _pr(work, 1, 'uv.lock', 'one\n'), _pr(work, 2, 'uv.lock', 'two\n')
    candidate = build_candidate(work, base, [first, second], integration=INTEGRATION)
    assert [one.number for one in candidate.merged] == [1, 2]
    assert _show(work, candidate.tip, 'uv.lock') == 'one\n'


def test_touched_crates_name_the_nearest_manifest(tmp_path: Path) -> None:
    _bare, work = clone_pair(tmp_path)
    base = git_out(work, 'rev-parse', f'origin/{INTEGRATION}')
    (work / 'rust' / 'core' / 'src').mkdir(parents=True)
    (work / 'rust' / 'core' / 'Cargo.toml').write_text('[package]\n', encoding='utf-8')
    run_git(work, 'add', 'rust')
    head = advance(work, 'pr/t/rs', 'rust/core/src/lib.rs', 'fn f() {}\n')
    assert touched_crates(work, base, head) == ('rust/core/Cargo.toml',)
    assert touched_crates(work, base, base) == ()
