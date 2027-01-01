"""``forge land N...``: each PR gated, checked, merged and re-checked, one outcome line each, resumable and bounded.

The reference is the integrator's landing script (consumer, 2026-12-04): the pass skips the same PRs for the same
reasons -- hold, closed, a conflict, the L7/L10 lenses (declared
here as skip rules), frozen files, a red pre-merge check -- merges the rest one at a time, and stops when a landing
breaks integration.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest
from _forge_state import StateForge

from dev_lab.dev import _forgeland_checks, forgecli, forgedeadline, forgeland
from dev_lab.dev._forgeland_checks import (
    OWNER_DAG,
    TYPES,
    Checked,
    DeadlineSpent,
    commands,
    findings,
    run_checks,
    rust_touched,
    typed_at,
)
from dev_lab.dev.codeplace import PlacementNotDeclared
from dev_lab.dev.forgegates import Wall
from dev_lab.dev.forgehold import hold
from dev_lab.dev.forgeland import Doors, land, main
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.forgework import PullRequest
from dev_lab.dev.prcatchup import CatchUp
from dev_lab.dev.privatemarkers import added_lines
from dev_lab.dev.verifysteps import LINT_STEPS

TIP = 'b' * 40
PYPROJECT = """
[tool.dev_lab.parts]
output = "output/logs"

[[tool.dev_lab.land.skip]]
rule = "L7-pyfunction"
paths = ["*.rs"]
added = '#\\[pyfunction\\]'
door = "no new pybind exit (D435 (2)): route it through the one native exit"

[[tool.dev_lab.land.skip]]
rule = "L10-started"
added = '^status = "started"'
door = "no invented inventory status: keep the row open with a progress note"
"""


def _reds(*said: str) -> Checked:
    """A red :class:`Checked` from ``name (finding)`` lines, one check's findings joined."""
    reds: dict[str, frozenset[str]] = {}
    for one in said:
        name, _, finding = one.partition(' (')
        reds[name] = reds.get(name, frozenset()) | {finding.removesuffix(')')}
    return Checked(reds)


def _diff(path: str, *lines: str) -> str:
    body = '\n'.join(f'+{line}' for line in lines)
    return f'diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,0 +1,{len(lines)} @@\n{body}\n'


@dataclass
class Fake:
    """Every door the pass composes, answered in memory; what it was asked is kept."""

    forge: StateForge = field(default_factory=StateForge)
    conflicts: dict[int, tuple[str, ...]] = field(default_factory=dict)
    diffs: dict[int, str] = field(default_factory=dict)
    paths: dict[int, tuple[str, ...]] = field(default_factory=dict)
    frozen: set[int] = field(default_factory=set)
    red: set[str] = field(default_factory=set)  # the shas whose checks fail
    slow: set[str] = field(default_factory=set)  # the shas whose checks spend the deadline
    refuse: set[int] = field(default_factory=set)  # the PRs the merge door refuses
    checked: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    merged_now: list[int] = field(default_factory=list)
    tip_sha: str = TIP
    # --batch: what each folded commit holds, the pairs whose fold conflicts, the PRs that turn a tree holding them red
    holds: dict[str, frozenset[str]] = field(default_factory=dict)
    clash: set[frozenset[str]] = field(default_factory=set)
    poison: dict[str, str] = field(default_factory=dict)  # merge sha -> the check it fails
    folds: int = 0
    found: dict[str, dict[str, frozenset[str]]] = field(default_factory=dict)  # sha -> its findings by check
    refused: dict[str, PlacementNotDeclared] = field(default_factory=dict)  # sha -> what its check setup raises

    def merge_sha(self, pull: PullRequest) -> str:
        return f'm{pull.number:039d}'

    def merged(self, _root: Path, pull: PullRequest) -> CatchUp:
        if found := self.conflicts.get(pull.number):
            return CatchUp(pull.head_sha, conflicts=found)
        return CatchUp(self.merge_sha(pull))

    def walls(self, _root: Path, _client: object, pull: PullRequest) -> Sequence[Wall]:
        if pull.number in self.frozen:
            return [Wall('USER-FROZEN-FILES', f'#{pull.number}: layout.toml changed unreceipted', 'cite the receipt')]
        return []

    def check(self, _root: Path, sha: str, paths: tuple[str, ...], _until: float, _scratch: str | None) -> Checked:
        self.checked.append((sha, paths))
        if sha in self.refused:
            raise self.refused[sha]
        if sha in self.slow:
            msg = f'in the check `pyright` of {sha[:12]}'
            raise DeadlineSpent(msg)
        if sha in self.found:
            return Checked(self.found[sha])
        if failed := sorted(self.poison[one] for one in self.holds.get(sha, ()) if one in self.poison):
            return _reds(*failed)
        return _reds('pyright (1 regression)') if sha in self.red else Checked()

    def fold(self, _root: Path, onto: str, head: str) -> CatchUp:
        held = self.holds.get(onto, frozenset())
        if any(frozenset({head, one}) in self.clash for one in held):
            return CatchUp(onto, conflicts=('src/a.py',))
        self.folds += 1
        sha = f'f{self.folds:039d}'
        self.holds[sha] = held | {head}
        return CatchUp(sha)

    def merge(self, number: int) -> int:
        if number in self.refuse:
            return 2
        self.merged_now.append(number)
        self.forge.pulls[number] |= {'state': 'closed', 'merged': True, 'merge_commit_sha': f'{number:040d}'}
        self.tip_sha = f'{number:040d}'
        return 0

    def doors(self) -> Doors:
        return Doors(
            client=self.forge,
            fetch=lambda _root: None,
            merged=self.merged,
            diff=lambda _root, pull: self.diffs.get(pull.number, ''),
            touched=lambda _root, pull: self.paths.get(pull.number, ('src/a.py',)),
            walls=self.walls,
            check=self.check,
            merge=self.merge,
            tip=lambda _root, _branch: self.tip_sha,
            fold=self.fold,
            now=lambda: 0.0,
        )

    def pull(self, name: str, **raw: object) -> int:
        number = self.forge.add_pull(f'pr/t/{name}', 'integrate/main', title=name, sha=f'{name[:1]}' * 40)
        self.forge.pulls[number] |= raw
        return number


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / 'pyproject.toml').write_text(PYPROJECT, encoding='utf-8')
    return tmp_path


def _lines(capsys: pytest.CaptureFixture[str]) -> dict[int, str]:
    out = capsys.readouterr().out
    return {int(line.split()[0][1:]): line for line in out.splitlines() if line.startswith('#')}


def _records(root: Path) -> list[dict[str, str]]:
    (found,) = root.glob('output/logs/*/*/*/land')
    return [json.loads(line) for one in sorted(found.glob('*.jsonl')) for line in one.read_text().splitlines()]


def test_the_pass_skips_what_the_script_skipped_and_lands_the_rest(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    planted = {
        'held': fake.pull('held'),
        'gone': fake.pull('gone', state='closed'),
        'draft': fake.pull('draft', draft=True),
        'conflict': fake.pull('conflict'),
        'l7': fake.pull('l7'),
        'l10': fake.pull('l10'),
        'frozen': fake.pull('frozen'),
        'red': fake.pull('red'),
        'ok': fake.pull('ok'),
    }
    hold(fake.forge, planted['held'])  # the label the merge tick and break-glass honor
    fake.conflicts[planted['conflict']] = ('src/a.py',)
    fake.diffs[planted['l7']] = _diff('rust/pybind/src/lib.rs', '#[pyfunction]', 'fn area() {}')
    fake.diffs[planted['l10']] = _diff('migration/maps/inventory.toml', 'status = "started"')
    fake.frozen.add(planted['frozen'])
    fake.red.add(fake.merge_sha(fake.forge.pr_view(planted['red'])))

    assert land(root, list(planted.values()), fake.doors()) == 0

    lines = _lines(capsys)
    expected = {
        'held': 'SKIPPED held', 'gone': 'SKIPPED closed unmerged', 'draft': 'SKIPPED a draft',
        'conflict': 'SKIPPED conflict with integrate/main on src/a.py', 'l7': 'SKIPPED L7-pyfunction: rust/pybind',
        'l10': 'SKIPPED L10-started: migration/maps/inventory.toml:1', 'frozen': 'SKIPPED USER-FROZEN-FILES',
        'red': 'SKIPPED pre-merge check red: pyright', 'ok': f'LANDED {planted["ok"]:040d}'[:19],
    }  # fmt: skip
    for name, said in expected.items():
        assert lines[planted[name]].startswith(f'#{planted[name]} {said}'), lines[planted[name]]
        assert ' -- door: ' in lines[planted[name]] or name == 'ok'
    assert fake.merged_now == [planted['ok']]
    assert [sha for sha, _ in fake.checked][-1] == f'{planted["ok"]:040d}'  # the post-merge check judged the new tip
    assert {row['kind'] for row in _records(root)} == {'SKIPPED', 'LANDED'}


def test_dry_run_merges_nothing_and_a_green_check_is_reused_on_the_rerun(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    number = fake.pull('ok')
    assert land(root, [number], fake.doors(), dry_run=True) == 0
    assert _lines(capsys)[number] == f'#{number} WOULD-LAND {fake.merge_sha(fake.forge.pr_view(number))[:12]}'
    assert fake.merged_now == []
    assert len(fake.checked) == 1

    assert land(root, [number], fake.doors()) == 0  # resumed: the same head and tip, the green check not rerun
    assert fake.merged_now == [number]
    assert len(fake.checked) == 2  # only the post-merge check
    assert land(root, [number], fake.doors()) == 0  # rerun again: already merged, nothing merged twice
    assert fake.merged_now == [number]
    assert _lines(capsys)[number].startswith(f'#{number} LANDED')


def test_a_spent_deadline_refuses_that_pr_and_the_pass_goes_on(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake()
    slow, ok = fake.pull('slow'), fake.pull('ok')
    fake.slow.add(fake.merge_sha(fake.forge.pr_view(slow)))
    assert land(root, [slow, ok], fake.doors()) == 2
    lines = _lines(capsys)
    assert 'REFUSED its 3600 s deadline ran out in the check `pyright`' in lines[slow]
    assert '--deadline-s' in lines[slow]
    assert lines[ok].startswith(f'#{ok} LANDED')


def test_a_landing_that_breaks_integration_stops_the_pass(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake()
    first, second = fake.pull('first'), fake.pull('second')
    fake.red.add(f'{first:040d}')  # integration's tip once the first landed
    fake.paths[first] = ('rust/crates/a/src/lib.rs',)
    assert land(root, [first, second], fake.doors()) == 3
    captured = capsys.readouterr()
    assert f'#{first} LANDED' in captured.out
    assert f'#{second} SKIPPED the pass stopped: #{first} broke integration' in captured.out
    assert f'#{first} BROKE integrate/main' in captured.err
    assert fake.merged_now == [first]
    after, before = fake.checked[-2:]  # the red tip, then the tip it merged onto: is the red one it added?
    assert after == (f'{first:040d}', ('rust/crates/a/src/lib.rs',))  # the paths decide the cargo check
    assert before == (TIP, ('rust/crates/a/src/lib.rs',))


def test_a_refused_merge_is_said_with_its_door(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake()
    number = fake.pull('ok')
    fake.refuse.add(number)
    assert land(root, [number], fake.doors()) == 2
    assert 'REFUSED the merge door did not merge it (exit 2' in _lines(capsys)[number]


def test_a_malformed_skip_row_is_refused_naming_the_key(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (root / 'pyproject.toml').write_text(
        '[tool.dev_lab.parts]\noutput = "output/logs"\n[[tool.dev_lab.land.skip]]\nrule = "L7"\nadded = "x"\n',
        encoding='utf-8',
    )
    assert main(['1'], cwd=root, doors=Fake().doors()) == 2
    assert 'row 1 lacks door' in capsys.readouterr().err


def test_land_is_a_forge_noun_bounded_per_pr() -> None:
    door = forgecli.NOUNS['land']
    assert isinstance(door, forgecli.Door)
    assert door.target() is forgeland.main
    assert 'land' in forgedeadline.WAITS


def test_the_check_set_is_verify_static_judges_and_cargo_only_for_rust(tmp_path: Path) -> None:
    names = [name for name, _ in commands(tmp_path, rust=False)]
    assert names == [OWNER_DAG, *(name for name, _ in LINT_STEPS)]
    assert rust_touched(['rust/Cargo.toml'])
    assert rust_touched(['a/b.rs'])
    assert not rust_touched(['a.py'])


def _git(at: Path, *argv: str) -> str:
    git = shutil.which('git') or 'git'
    who = ['-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false']
    done = subprocess.run([git, *who, *argv], cwd=at, capture_output=True, text=True, encoding='utf-8', check=True)
    return done.stdout.strip()


@pytest.fixture
def merged(tmp_path: Path) -> dict[str, str]:
    """A trunk, a head over it, the merge of both (the head's very tree), and a commit that changes one file more."""
    _git(tmp_path, 'init', '-q', '-b', 'main')
    shas: dict[str, str] = {}
    for name in ('trunk', 'head'):
        (tmp_path / 'a.py').write_text(f'x = {name!r}\n', encoding='utf-8')
        _git(tmp_path, 'add', 'a.py')
        _git(tmp_path, 'commit', '-q', '-m', name)
        shas[name] = _git(tmp_path, 'rev-parse', 'HEAD')
    tree = _git(tmp_path, 'rev-parse', 'HEAD^{tree}')
    parents = ('-p', shas['trunk'], '-p', shas['head'])
    shas['merge'] = _git(tmp_path, 'commit-tree', tree, *parents, '-m', 'merge')
    other = _git(tmp_path, 'rev-parse', f'{shas["trunk"]}^{{tree}}')
    shas['other'] = _git(tmp_path, 'commit-tree', other, *parents, '-m', 'another tree')
    return shas


_FULL = 'scope=full ran=3 hands=- env=aaaaaaaa policy=bbbbbbbb'


def test_the_servers_type_check_is_taken_only_of_the_very_tree_it_checked(
    tmp_path: Path, merged: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Toolchain D316: the one step that needs gigabytes of the box ran on the server already, over the same tree."""

    def taken(at: str, state: str = 'success', said: str = _FULL, kind: str = 'ci') -> str:
        monkeypatch.setattr(_forgeland_checks, 'tests_kind', lambda _root: kind)
        held = {merged['head']: [CommitStatus('tests/base', state, said, '')]}
        return typed_at(tmp_path, merged[at], lambda sha: held.get(sha, []))

    assert taken('head') == merged['head']
    assert taken('merge') == merged['head'], 'the merge the forge makes of a head that holds the trunk'
    for left in (
        taken('other'),  # another tree: not what the server checked
        taken('merge', 'failure', f'{_FULL} failing=1: ::verify::pyright'),
        taken('merge', said=_FULL.replace('full', 'incremental')),
        taken('merge', said=f'{_FULL} carried from {"c" * 12}: docs-only'),
        taken('merge', kind='hpc'),  # a serve host runs the tests alone, never the type check
        taken('merge', 'pending', 'claim machine=m'),
    ):
        assert not left, 'PLANTED CONTROL: the step runs on the box as before'


def test_a_tree_typed_on_the_server_runs_every_check_but_the_types(
    tmp_path: Path, merged: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ran: list[str] = []

    def one(name: str) -> tuple[str, list[str]]:
        return name, [name]

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        ran.append(argv[0])
        return subprocess.CompletedProcess(argv, 0, '', '')

    monkeypatch.setattr(_forgeland_checks, 'commands', lambda *_a, **_k: [one('ruff'), one(TYPES), one('typos')])
    monkeypatch.setattr(_forgeland_checks, '_door', SimpleNamespace(run=run))
    monkeypatch.setattr(_forgeland_checks, 'detached_worktree', lambda *_: contextlib.nullcontext(tmp_path))
    for typed in ('', merged['head']):
        ran.clear()
        assert run_checks(tmp_path, merged['merge'], rust=False, until=9e9, now=lambda: 0.0, scratch='s',
                          typed=typed).green  # fmt: skip
        assert ran == (['ruff', 'typos'] if typed else ['ruff', TYPES, 'typos'])
    assert f'pyright of {merged["merge"][:12]}: taken from' in capsys.readouterr().out


# JUDGED BY WHAT IT ADDS (user ruling D13): a red the trunk already carries skips no PR; it is said as carried, and only
# a finding new to the merge tree skips it. Live: a TOML-table move was skipped for a typo already on the trunk.
OLD_TYPO = 'hosts/forge-a1.toml: `alpha` should be `beta`'


def test_a_red_the_base_already_carries_skips_no_pr_and_is_said_as_carried(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    number = fake.pull('move')
    fake.found[TIP] = {'typos': frozenset({OLD_TYPO})}
    fake.found[fake.merge_sha(fake.forge.pr_view(number))] = {'typos': frozenset({OLD_TYPO})}
    assert land(root, [number], fake.doors(), dry_run=True) == 0
    out = capsys.readouterr().out
    assert f'#{number} WOULD-LAND' in out
    (carried,) = [line for line in out.splitlines() if 'carried' in line]
    assert OLD_TYPO in carried
    assert TIP[:12] in carried
    assert [sha for sha, _ in fake.checked] == [fake.merge_sha(fake.forge.pr_view(number)), TIP]


def test_a_new_finding_inside_a_carried_red_skips_the_pr_naming_only_the_new_one(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    adds, fails = fake.pull('adds'), fake.pull('fails')
    new_typo = 'hosts/forge-b2.toml: `gamma` should be `delta`'
    fake.found[TIP] = {'typos': frozenset({OLD_TYPO})}
    fake.found[fake.merge_sha(fake.forge.pr_view(adds))] = {'typos': frozenset({OLD_TYPO, new_typo})}
    fails_with = {'typos': frozenset({OLD_TYPO}), OWNER_DAG: frozenset({'x'})}
    fake.found[fake.merge_sha(fake.forge.pr_view(fails))] = fails_with
    assert land(root, [adds, fails], fake.doors(), dry_run=True) == 0
    lines = _lines(capsys)
    assert lines[adds].startswith(f'#{adds} SKIPPED pre-merge check red: typos ({new_typo})')
    assert 'alpha' not in lines[adds]
    assert lines[fails].startswith(f'#{fails} SKIPPED pre-merge check red: {OWNER_DAG} (x)')


# THE SAME RULE AFTER THE MERGE. Live (2026-12-17): a config repo's `forge land 207` merged a PR whose pre-merge check
# carried 18 typos findings, then the post-merge check said `#207 BROKE main` for those same findings and stopped.
def test_a_landing_that_adds_no_red_to_a_carried_one_does_not_stop_the_pass(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    first, second = fake.pull('first'), fake.pull('second')
    fake.found[TIP] = {'typos': frozenset({OLD_TYPO})}
    fake.found[fake.merge_sha(fake.forge.pr_view(first))] = {'typos': frozenset({OLD_TYPO})}
    fake.found[f'{first:040d}'] = {'typos': frozenset({OLD_TYPO})}  # integration's tip once the first landed
    assert land(root, [first, second], fake.doors()) == 0
    captured = capsys.readouterr()
    assert 'BROKE' not in captured.err
    assert fake.merged_now == [first, second]
    (after,) = [line for line in captured.out.splitlines() if 'post-merge check' in line and 'carried' in line]
    assert after.startswith(f'[land] post-merge check of {f"{first:040d}"[:12]}: carried red, already on {TIP[:12]}')
    assert OLD_TYPO in after


def test_a_landing_that_adds_a_red_to_a_carried_one_breaks_integration_naming_only_the_new_one(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    first, second = fake.pull('first'), fake.pull('second')
    new_typo = 'hosts/forge-b2.toml: `gamma` should be `delta`'
    fake.found[TIP] = {'typos': frozenset({OLD_TYPO})}
    fake.found[f'{first:040d}'] = {'typos': frozenset({OLD_TYPO, new_typo})}
    assert land(root, [first, second], fake.doors()) == 3
    captured = capsys.readouterr()
    (broke,) = [line for line in captured.err.splitlines() if 'BROKE' in line]
    assert broke.startswith(
        f'#{first} BROKE integrate/main at {f"{first:040d}"[:12]}: typos ({new_typo}) -- door: fix '
    )
    assert f'#{second} SKIPPED the pass stopped: #{first} broke integration' in captured.out
    assert fake.merged_now == [first]


def test_a_batch_that_adds_no_red_to_a_carried_one_does_not_break_the_trunk(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    numbers = _batch(fake, 2)
    fake.found[TIP] = {'typos': frozenset({OLD_TYPO})}
    fake.found[f'{numbers[-1]:040d}'] = {'typos': frozenset({OLD_TYPO})}  # the trunk once the batch landed
    assert land(root, numbers, fake.doors(), batch=True) == 0
    captured = capsys.readouterr()
    assert 'BROKE' not in captured.err
    assert fake.merged_now == numbers
    assert (
        f'[land] post-merge check of {f"{numbers[-1]:040d}"[:12]}: carried red, already on {TIP[:12]}' in captured.out
    )


# A BASE MEASURED WITH THE MERGE'S CONFIGURATION. Live (#2068): a config repo's PR migrating [tool.dev_lab.placement]
# to layout.toml could never land -- the base run read the base's retired placement and refused the whole land.
_GIT = shutil.which('git') or 'git'
_RETIRED_PLACEMENT = "[tool.dev_lab.placement]\nscratch = 'work/sink/'\n"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(repo), *args], check=True, capture_output=True, text=True, encoding='utf-8', timeout=60
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str]) -> str:
    for rel, text in files.items():
        (repo / rel).write_text(text, encoding='utf-8')
    _git(repo, 'add', '-A')
    _git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--no-verify', '-m', 'c')
    return _git(repo, 'rev-parse', 'HEAD')


@pytest.mark.parametrize('adds', [False, True], ids=['migrates', 'migrates-and-adds-a-typo'])
def test_a_base_still_on_the_retired_placement_is_checked_with_the_merge_trees_sink(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, *, adds: bool
) -> None:
    repo = root / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q')
    base = _commit(repo, {'pyproject.toml': _RETIRED_PLACEMENT, 'notes.txt': 'alpha\n'})
    migrated = {'pyproject.toml': '', 'layout.toml': "scratch = 'work/sink/'\n"}
    merge = _commit(repo, migrated | ({'more.txt': 'gamma\n'} if adds else {}))
    ran: list[tuple[Path, list[str]]] = []

    def run(argv: list[str], *, cwd: Path, **_: object) -> subprocess.CompletedProcess[str]:
        ran.append((Path(cwd), argv))
        said = ''
        if 'dev_lab.dev.spelling' in argv:
            typos = sorted(Path(cwd).glob('*.txt'))
            said = '\n'.join(f'{one.name}:1:1: `{one.read_text().strip()}` should be `beta`' for one in typos)
        return subprocess.CompletedProcess(argv, 1 if said else 0, said, '')

    monkeypatch.setattr(_forgeland_checks, '_door', SimpleNamespace(run=run))
    fake = Fake()
    number = fake.pull('migrate')
    doors = dataclasses.replace(
        fake.doors(),
        merged=lambda _root, _pull: CatchUp(merge),
        tip=lambda _root, _branch: base,
        check=lambda _root, sha, _paths, until, scratch: run_checks(
            repo, sha, rust=False, until=until, now=lambda: 0.0, scratch=scratch
        ),
    )
    assert land(root, [number], doors, dry_run=True) == 0
    out = capsys.readouterr().out
    (carried,) = [line for line in out.splitlines() if 'carried' in line]
    assert '`alpha`' in carried
    if adds:  # PLANTED CONTROL: a typo the PR adds is still the red
        assert f'#{number} SKIPPED pre-merge check red: typos (more.txt: `gamma` should be `beta`)' in out
    else:
        assert f'#{number} WOULD-LAND' in out
    excluded = {argv[-1] for cwd, argv in ran if cwd.name == base[:12] and 'ruff' in argv}
    assert excluded == {(repo / '.git' / 'relock' / base[:12] / 'work' / 'sink').resolve().as_posix()}


def test_a_base_whose_check_setup_refuses_is_said_in_one_line_and_the_merge_tree_judged_whole(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    number = fake.pull('migrate')
    fake.found[fake.merge_sha(fake.forge.pr_view(number))] = {'typos': frozenset({OLD_TYPO})}
    fake.refused[TIP] = PlacementNotDeclared('pyproject.toml still holds [tool.dev_lab.placement]\nmigrate it once')
    assert land(root, [number], fake.doors(), dry_run=True) == 0
    out = capsys.readouterr().out
    (said,) = [line for line in out.splitlines() if 'cannot be checked' in line]
    assert said.endswith(
        f'base {TIP[:12]} cannot be checked: PLACEMENT-NOT-DECLARED: pyproject.toml still holds '
        '[tool.dev_lab.placement]; judging the merge tree whole'
    )
    assert f'#{number} SKIPPED pre-merge check red: typos ({OLD_TYPO})' in out


def test_a_finding_is_fingerprinted_without_its_line_so_a_shift_is_no_new_red() -> None:
    old = findings('hosts/forge-a1.toml:169:55: `alpha` should be `beta`\n')
    assert old == findings('hosts/forge-a1.toml:171:55: `alpha` should be `beta`\n') == {OLD_TYPO}
    ruff = 'F401 [*] `os` imported but unused\n --> src/a.py:1:8\n  |\n1 | import os\n  |\nFound 1 error.\n'
    assert findings(ruff) == {'src/a.py: F401 [*] `os` imported but unused'}
    assert findings('the owner graph has a cycle: a -> b -> a\n') == {'the owner graph has a cycle: a -> b -> a'}
    assert findings('E   failure-subject: src/big.py\nother text') == {'src/big.py'}


def test_added_lines_reads_only_the_added_side() -> None:
    text = _diff('a.rs', 'one', 'two') + 'diff --git a/b b/b\n--- a/b\n+++ b/b\n@@ -3 +3 @@\n-old\n+new\n'
    assert added_lines(text) == [('a.rs', 1, 'one'), ('a.rs', 2, 'two'), ('b', 3, 'new')]


def _batch(fake: Fake, count: int) -> list[int]:
    return [fake.pull(f'{chr(ord("c") + at)}{at}') for at in range(count)]


def test_a_green_batch_is_checked_once_on_one_combined_tree_and_judged_once_after(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    numbers = _batch(fake, 4)
    fake.paths[numbers[1]] = ('rust/crates/a/src/lib.rs',)
    assert land(root, numbers, fake.doors(), batch=True) == 0
    lines = _lines(capsys)
    assert all(lines[number].startswith(f'#{number} LANDED') for number in numbers)
    assert fake.merged_now == numbers
    (pre, _), post = fake.checked[0], fake.checked[1]
    assert len(fake.checked) == 2, 'one check of the combined tree, one of the trunk after the batch'
    assert fake.holds[pre] == {fake.merge_sha(fake.forge.pr_view(number)) for number in numbers}
    assert post == (f'{numbers[-1]:040d}', ('src/a.py', 'rust/crates/a/src/lib.rs'))
    assert {row['combined'] for row in _records(root)} == {pre}
    assert {row['precheck'] for row in _records(root)} == {forgeland.BATCH_GREEN}


def test_a_red_batch_is_bisected_to_the_culprit_with_its_evidence_and_the_rest_lands(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    numbers = _batch(fake, 5)
    culprit = numbers[3]
    fake.poison[fake.merge_sha(fake.forge.pr_view(culprit))] = 'ownerdag (a cycle)'
    assert land(root, numbers, fake.doors(), batch=True) == 0
    lines = _lines(capsys)
    rest = [number for number in numbers if number != culprit]
    assert lines[culprit].startswith(f'#{culprit} SKIPPED it turns the batch red: ownerdag (a cycle)')
    assert f'with {" ".join(f"#{one}" for one in numbers[:3])}, green without it)' in lines[culprit]
    assert fake.merged_now == rest
    assert all(lines[number].startswith(f'#{number} LANDED') for number in rest)
    landed_in = {row['combined'] for row in _records(root) if row['kind'] == 'LANDED'}
    assert len(landed_in) == 1
    assert {sha for sha, _ in fake.checked[:-1]} >= landed_in, 'the landed set was itself checked green'
    assert not fake.check(root, landed_in.pop(), (), 0.0, None).failed


def test_two_culprits_are_both_named_and_no_green_pr_is_blamed(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake()
    numbers = _batch(fake, 4)
    for culprit in (numbers[0], numbers[2]):
        fake.poison[fake.merge_sha(fake.forge.pr_view(culprit))] = f'pyright (#{culprit})'
    assert land(root, numbers, fake.doors(), batch=True, dry_run=True) == 0
    lines = _lines(capsys)
    assert lines[numbers[0]].startswith(f'#{numbers[0]} SKIPPED it turns the batch red: pyright (#{numbers[0]}) (on')
    assert lines[numbers[0]].endswith(' alone) -- door: fix it on pr/t/c0, push, then rerun')
    assert lines[numbers[2]].startswith(f'#{numbers[2]} SKIPPED it turns the batch red: pyright (#{numbers[2]})')
    assert lines[numbers[1]].startswith(f'#{numbers[1]} WOULD-LAND')
    assert lines[numbers[3]].startswith(f'#{numbers[3]} WOULD-LAND')
    assert fake.merged_now == []


def test_a_conflict_with_the_batch_so_far_is_set_aside_and_the_batch_goes_on(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    numbers = _batch(fake, 3)
    shas = [fake.merge_sha(fake.forge.pr_view(number)) for number in numbers]
    fake.clash.add(frozenset({shas[0], shas[1]}))
    assert land(root, numbers, fake.doors(), batch=True) == 0
    lines = _lines(capsys)
    assert lines[numbers[1]].startswith(
        f'#{numbers[1]} SKIPPED conflict with the batch so far (#{numbers[0]}) on src/a.py'
    )
    assert fake.merged_now == [numbers[0], numbers[2]]


def test_a_batch_gates_each_pr_before_the_check_and_stops_when_it_breaks_the_trunk(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    held, *numbers = _batch(fake, 3)
    hold(fake.forge, held)
    fake.red.add(f'{numbers[-1]:040d}')  # the trunk once the batch landed
    assert land(root, [held, *numbers], fake.doors(), batch=True) == 3
    captured = capsys.readouterr()
    assert f'#{held} SKIPPED held' in captured.out
    assert f'the batch {" ".join(f"#{one}" for one in numbers)} BROKE integrate/main' in captured.err
    assert fake.merged_now == numbers


def test_a_spent_batch_deadline_refuses_every_undecided_pr(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake()
    numbers = _batch(fake, 2)
    fake.slow.add('f' + '0' * 37 + '02')  # the combined commit of both
    assert land(root, numbers, fake.doors(), batch=True) == 2
    lines = _lines(capsys)
    assert all('REFUSED the batch check ran out' in lines[number] for number in numbers)
    assert fake.merged_now == []


# THE JUDGE'S FINDINGS (user ruling D173): the seat first review is retired; a security finding holds the PR at the
# landing gate, and every design or correctness finding is filed into the PR's task backlog, never holding it.


def test_a_pr_with_no_seat_verdict_lands_and_its_judge_findings_are_filed(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake()
    number = fake.pull('task')
    asked: list[tuple[int, ...]] = []

    def filed(pull: PullRequest, *flags: bool) -> list[str]:
        asked.append((pull.number, *flags))
        return [f'#{pull.number}: judge finding F-1 filed as t B1']

    doors = dataclasses.replace(fake.doors(), filed=filed)
    assert land(root, [number], doors, dry_run=True) == 0
    out = capsys.readouterr().out
    assert f'#{number} WOULD-LAND' in out
    assert f'[land] #{number}: judge finding F-1 filed as t B1' in out
    assert land(root, [number], doors) == 0
    assert asked == [(number, True), (number, False)]  # a dry run files nothing; the real pass files
    assert fake.merged_now == [number]


def test_a_judge_security_finding_holds_the_pr_and_files_nothing(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PLANTED CONTROL: the landing gate's security wall is the one finding that holds the PR."""
    fake = Fake()
    number = fake.pull('task')
    asked: list[int] = []
    wall = Wall('LANDING-HELD-BY-SECURITY-FINDING', f'#{number}: the judge found a security finding', 'fix it')
    doors = dataclasses.replace(
        fake.doors(), walls=lambda *_a: [wall], filed=lambda pull, _dry: asked.append(pull.number) or []
    )
    assert land(root, [number], doors) == 0
    assert f'#{number} SKIPPED LANDING-HELD-BY-SECURITY-FINDING' in capsys.readouterr().out
    assert asked == []
    assert fake.merged_now == []
