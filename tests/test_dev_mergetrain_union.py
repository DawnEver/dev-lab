"""THE UNION CHECK (dev-lab #1368): one check on the union of admissible heads, bisection names the culprit.

Planted controls: a green union is checked once; a red union of four bisects to exactly its culprit; a red some
member puts ON RECORD, or one the base already stands on, refuses nobody (integration may be red); and, over REAL
git, two PRs green alone whose union fails refuse the later one at the landing gate -- never the earlier.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

from _branch_repos import advance, clone_pair
from _forge_fake import git_out, run_git
from _forge_state import StateForge

from dev_lab.dev import _mergetrain_check
from dev_lab.dev._mergetrain_check import (
    CARGO_PART,
    UNION,
    build_candidate,
    checks,
    failing_line,
    touched_crates,
    union_walls,
)
from dev_lab.dev._mergetrain_core import GREEN, RED, UNDECIDED, Candidate, Check, Rider, Verdict, judge_union

INTEGRATION = 'integrate/main'
_GIT = shutil.which('git') or 'git'


def _riders(count: int) -> tuple[Rider, ...]:
    return tuple(Rider(n, f'pr/t/f{n}', f'{n:040x}') for n in range(1, count + 1))


def _candidate(count: int) -> Candidate:
    return Candidate('base', _riders(count), tuple(f'c{k}' for k in range(count)))


def _fake(*, red_from: int | None = None, base_red: bool = False, undecided: bool = False) -> tuple[Check, list[str]]:
    """``chain[k]`` is ``c<k>``; *red_from* is the first rider index whose merge turns it red on ``tests/cargo``."""
    seen: list[str] = []

    def check(sha: str, _riders: Sequence[Rider]) -> Verdict:
        seen.append(sha)
        if undecided:
            return Verdict(UNDECIDED, 'no tree')
        if sha == 'base':
            return Verdict(RED, 'old', (CARGO_PART,)) if base_red else Verdict(GREEN)
        if red_from is not None and int(sha[1:]) >= red_from:
            return Verdict(RED, f'error[E0061] at {sha}', (CARGO_PART,))
        return Verdict(GREEN)

    return check, seen


def test_a_green_union_is_checked_once() -> None:
    check, seen = _fake()
    done = judge_union(_candidate(4), check, recorded=())
    assert seen == ['c3']
    assert done.culprit is None


def test_a_red_union_of_four_bisects_to_exactly_its_culprit() -> None:
    check, seen = _fake(red_from=2)
    done = judge_union(_candidate(4), check, recorded=())
    assert done.culprit is not None
    assert done.culprit[0].number == 3
    assert done.culprit[1] == 'error[E0061] at c2'
    assert done.new == (CARGO_PART,)
    assert seen == ['c3', 'base', 'c1', 'c2']


def test_the_first_rider_can_be_the_culprit() -> None:
    check, _seen = _fake(red_from=0)
    done = judge_union(_candidate(4), check, recorded=())
    assert done.culprit is not None
    assert done.culprit[0].number == 1


def test_a_red_on_a_member_s_record_refuses_nobody() -> None:
    """RED-INTEGRATION-MERGES: integration may be red; a residual on record is no new red."""
    check, seen = _fake(red_from=1)
    done = judge_union(_candidate(3), check, recorded={CARGO_PART})
    assert done.culprit is None
    assert seen == ['c2']


def test_a_red_the_base_already_stands_on_is_not_new() -> None:
    check, _seen = _fake(red_from=1, base_red=True)
    done = judge_union(_candidate(3), check, recorded=())
    assert done.culprit is None
    assert done.new == ()


def test_an_undecided_check_blames_nobody() -> None:
    check, _seen = _fake(undecided=True)
    assert judge_union(_candidate(3), check, recorded=()).culprit is None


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


# --- REAL git: the union chain and dev-lab #1368's union failure at the landing gate ------------------------------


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
            return Verdict(RED, f'error[E0061]: f takes {arity} arguments, call.txt supplies {call}', (CARGO_PART,))
        return Verdict(GREEN)

    return check


def _union_repo(tmp_path: Path) -> tuple[Path, StateForge, int, int]:
    """A arity change (#1) and B calling the old form (#2), each green on its base; their union is not."""
    _bare, work = clone_pair(tmp_path)
    (work / 'pyproject.toml').write_text("[tool.dev_lab.integrator]\nintegration = 'integrate/main'\n", 'utf-8')
    advance(work, INTEGRATION, 'def.txt', '1\n')
    run_git(work, 'fetch', '-q', 'origin')
    base = git_out(work, 'rev-parse', f'origin/{INTEGRATION}')
    run_git(work, 'push', '-q', '--no-verify', 'origin', f'{base}:refs/heads/main')  # the heads branch from it
    run_git(work, 'fetch', '-q', 'origin')
    forge = StateForge()
    arity = forge.add_pull('pr/t/f1', INTEGRATION, sha=advance(work, 'pr/t/f1', 'def.txt', '2\n'))
    caller = forge.add_pull('pr/t/f2', INTEGRATION, sha=advance(work, 'pr/t/f2', 'call.txt', '1\n'))
    return work, forge, arity, caller


def _walls(work: Path, forge: StateForge, number: int) -> list[str]:
    _mergetrain_check._judged.clear()  # each judgment fresh, never the memory of the last test
    pull = forge.pr_view(number)
    return [w.rule for w in union_walls(work, forge, pull, check=lambda root, _base: _compiles(root))]


def test_two_prs_green_alone_whose_union_fails_refuse_the_later_at_the_gate(tmp_path: Path) -> None:
    work, forge, arity, caller = _union_repo(tmp_path)
    assert _walls(work, forge, caller) == [UNION]
    assert _walls(work, forge, arity) == [], 'one order for every judgment: the earlier lands, never both refused'


def test_the_same_union_red_on_record_lands(tmp_path: Path) -> None:
    work, forge, _arity, caller = _union_repo(tmp_path)
    forge.pulls[caller]['body'] = f'Red-On-Record: {CARGO_PART} -- f arity follow-up #9'
    assert _walls(work, forge, caller) == []


def test_a_draft_is_no_member_of_the_union(tmp_path: Path) -> None:
    work, forge, arity, caller = _union_repo(tmp_path)
    forge.pulls[arity]['draft'] = True
    assert _walls(work, forge, caller) == []


def test_a_real_conflict_keeps_its_rider_out(tmp_path: Path) -> None:
    _bare, work = clone_pair(tmp_path)
    base = git_out(work, 'rev-parse', f'origin/{INTEGRATION}')
    first = Rider(1, 'pr/t/f1', advance(work, 'pr/t/f1', 'same.txt', 'one\n'))
    clash = Rider(2, 'pr/t/f2', advance(work, 'pr/t/f2', 'same.txt', 'two\n'))
    done = build_candidate(work, base, [first, clash])
    assert [one.number for one in done.merged] == [1]
    assert [rider.number for rider, _ in done.conflicted] == [2]


def test_a_lock_conflict_takes_the_chain_side_and_merges(tmp_path: Path) -> None:
    _bare, work = clone_pair(tmp_path)
    base = git_out(work, 'rev-parse', f'origin/{INTEGRATION}')
    first = Rider(1, 'pr/t/f1', advance(work, 'pr/t/f1', 'uv.lock', 'one\n'))
    second = Rider(2, 'pr/t/f2', advance(work, 'pr/t/f2', 'uv.lock', 'two\n'))
    candidate = build_candidate(work, base, [first, second])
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
