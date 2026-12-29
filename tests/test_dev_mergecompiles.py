"""Break-glass compiles the merged result (:mod:`dev_lab.dev.mergecompiles`, user ruling mesh-discretization D60)."""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from _branch_repos import commit
from _cargo_probe import usable_cargo
from _forge_fake import git_out, run_git
from _forge_state import StateForge
from lab_commons.compute import learned

from dev_lab.dev import compileinputs, compilereceipt, forgedeadline, forgelanding, mergecompiles, throwawaytree
from dev_lab.dev.forgelanding import breakglass_landing  # the real door: conftest stubs the module attribute
from dev_lab.dev.mergecompiles import CACHE, RULE_ID, SHOWN, compiled, errors, problem, unimportable

BASE = 'integrate/main'
MANIFEST = 'rust/Cargo.toml'
CALLER = 'rust/src/caller.rs'
CALLEE = 'rust/src/callee.rs'


@pytest.fixture(autouse=True)
def _the_real_judge(monkeypatch: pytest.MonkeyPatch) -> None:
    """Conftest stubs the module's ``problem`` for every other suite; the door asks it, so here it is the real one."""
    monkeypatch.setattr(mergecompiles, 'problem', problem)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """The trunk renamed ``old`` to ``new``; the lane, cut before, adds a call of ``old``: each compiles, not both."""
    root = tmp_path / 'repo'
    root.mkdir()
    run_git(root, 'init', '-q', '-b', 'main')
    run_git(root, 'config', 'user.email', 't@t')
    run_git(root, 'config', 'user.name', 't')
    (root / 'rust' / 'src').mkdir(parents=True)
    commit(root, MANIFEST, '[workspace]\nmembers = []\n')
    commit(root, CALLEE, 'pub fn old() {}\n')
    run_git(root, 'checkout', '-q', '-b', 'lane')
    commit(root, CALLER, 'old();\n')
    run_git(root, 'checkout', '-q', 'main')
    commit(root, CALLEE, 'pub fn new() {}\n')
    run_git(root, 'update-ref', f'refs/remotes/origin/{BASE}', 'main')
    return root


def _fake(_root: Path, tree: Path, manifest: str) -> str:
    """Compiles when every function called is defined in the tree it is given."""
    assert manifest == MANIFEST
    calls = (tree / CALLER).read_text(encoding='utf-8') if (tree / CALLER).is_file() else ''
    broken = 'old()' in calls and 'fn old' not in (tree / CALLEE).read_text(encoding='utf-8')
    return 'cargo check: error[E0425]: cannot find function `old`' if broken else ''


def _problem(root: Path, head: str) -> str:
    return problem(root, BASE, head, fetch=lambda _root: None, compile_=_fake)


def _ahead(repo: Path) -> None:
    """The checkout at a commit with native work of its own; at the trunk itself nothing is compiled."""
    run_git(repo, 'checkout', '-q', '-b', 'ahead', 'main')
    commit(repo, CALLER, 'new();\n')


def _door(*, compile_: Callable[[Path, Path, str], str]) -> int:
    """The lane's door on HEAD, the base as it was fetched last."""
    return mergecompiles.main(['--base', BASE], fetch=lambda _root: None, compile_=compile_)


def test_a_clean_merge_that_does_not_compile_is_refused_by_its_first_error(repo: Path) -> None:
    """PLANTED CONTROL: the same head lands once it calls the new name; the checkout itself is never touched."""
    before = git_out(repo, 'rev-parse', 'HEAD')
    assert 'E0425' in _problem(repo, 'lane')
    run_git(repo, 'checkout', '-q', 'lane')
    commit(repo, CALLER, 'new();\n')
    assert _problem(repo, 'lane') == ''
    run_git(repo, 'checkout', '-q', 'main')
    assert git_out(repo, 'rev-parse', 'HEAD') == before
    assert git_out(repo, 'worktree', 'list').count('\n') == 0, 'its worktree is gone'


def test_each_merge_of_a_queue_is_judged_on_the_base_the_one_before_made(repo: Path) -> None:
    """The fetch is asked every time: the lane compiled against the old trunk and does not on the moved one."""
    moved = git_out(repo, 'rev-parse', 'main')
    run_git(repo, 'update-ref', f'refs/remotes/origin/{BASE}', 'main~1')
    assert _problem(repo, 'lane') == ''

    def fetch(root: Path) -> None:
        run_git(root, 'update-ref', f'refs/remotes/origin/{BASE}', moved)

    assert 'E0425' in problem(repo, BASE, 'lane', fetch=fetch, compile_=_fake)


_NAMED = compileinputs.Named(frozenset({'bars.py'}), ('data/standards/iec.toml',))


def test_only_a_merge_of_files_no_rust_build_reads_is_not_compiled(repo: Path) -> None:
    def never(*_a: object) -> str:
        pytest.fail('compiled')

    run_git(repo, 'checkout', '-q', '-b', 'prose', 'main')
    commit(repo, 'README.md', 'x\n')
    assert problem(repo, BASE, 'prose', fetch=lambda _root: None, compile_=never) == ''
    skipped = (
        'README.md', 'rust/m/README.md', 'docs-src/a.html', '.claude/rules/x.toml', 'tests/unit/test_a.py', 'uv.lock',
    )  # fmt: skip
    assert all(compileinputs.unread(path, _NAMED) for path in (*skipped, 'src/p/plan.py', 'data/projects/a/case.toml'))
    read = ('rust/m/src/a.rs', 'rust/Cargo.lock', 'src/p/schema/case.toml', 'src/p/bars.py', 'pyproject.toml',
            'data/standards/iec.toml', 'tests/data/mesh.json', 'rust-toolchain.toml')  # fmt: skip
    assert not any(compileinputs.unread(path, _NAMED) for path in read), 'a build or an include may read it'
    assert not compileinputs.unread('src/p/plan.py', compileinputs.Named(None, ())), (
        'any Python may be read: each is an input'
    )


def test_a_merge_that_touches_only_python_no_rust_names_compiles_nothing_again(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-25: one Python commit over a recorded tree compiled it all again and waited an hour for memory."""
    run_git(repo, 'checkout', '-q', '-b', 'inputs', 'main')
    commit(repo, 'rust/src/bars.rs', 'const BARS: &str = include_str!("../../src/p/bars.py");\n// see plan.py\n')
    (repo / 'src' / 'p').mkdir(parents=True)
    commit(repo, 'src/p/bars.py', 'BAR = 1\n')
    commit(repo, 'src/p/plan.py', 'x = 1\n')
    monkeypatch.chdir(repo)
    assert _door(compile_=_fake) == 0

    def again() -> int:
        seen: list[str] = []

        def counted(_root: Path, _tree: Path, manifest: str) -> str:
            seen.append(manifest)
            return ''

        assert _door(compile_=counted) == 0
        return len(seen)

    commit(repo, 'src/p/plan.py', 'x = 2\n')
    assert again() == 0, 'a comment names plan.py, no literal does'
    commit(repo, 'src/p/bars.py', 'BAR = 2\n')
    assert again() == 1, 'the crate includes it'
    commit(repo, 'src/p/schema.toml', 'a = 1\n')
    assert again() == 1, 'a build script may read any TOML'
    commit(repo, 'rust/build.rs', 'fn main() { walk(".py"); }\n')
    assert again() == 1
    commit(repo, 'src/p/plan.py', 'x = 3\n')
    assert again() == 1, 'a build script that picks Python by its suffix reads them all'


@pytest.mark.parametrize(
    ('text', 'read', 'left'),
    [
        ('include_str!("../../data/standards/iec.toml")', 'data/standards/iec.toml', 'data/projects/a/case.toml'),
        (
            'concat!(env!("CARGO_MANIFEST_DIR"), "/../data/parts/wire.toml")',
            'data/parts/wire.toml',
            'data/parts/b.toml',
        ),
        ('format!("data/projects/{name}/case.toml")', 'data/projects/a/case.toml', 'data/standards/iec.toml'),
        ('root.join("data").join(name)', 'data/projects/a/case.toml', ''),
        ('record.set_item("data", 1)', '', 'data/projects/a/case.toml'),
    ],
)
def test_the_data_tree_is_read_only_where_a_string_reaches_it(repo: Path, text: str, read: str, left: str) -> None:
    run_git(repo, 'checkout', '-q', '-b', 'data', 'main')
    commit(repo, 'rust/src/tables.rs', f'{text}\n')
    names = compileinputs.named(repo, 'HEAD')
    assert not read or not compileinputs.unread(read, names)
    assert not left or compileinputs.unread(left, names)


def test_a_landings_bookkeeping_moves_no_key_and_a_declaration_does(repo: Path) -> None:
    """2026-12-25: a build script generates from a table of pyproject.toml, so only the test budget is left out."""
    run_git(repo, 'checkout', '-q', '-b', 'kept', 'main')

    def key(budget: int, schema: str, pin: str) -> str:
        text = f'[tool.dev_lab.tests.budget]\napi = {{ items = {budget} }}\n[tool.dev_lab.ir]\nschema = "{schema}"\n'
        (repo / 'pyproject.toml').write_text(text, encoding='utf-8')
        commit(repo, 'freeze.toml', f'[frozen]\na = "{pin}"\n')
        run_git(repo, 'add', 'pyproject.toml')
        run_git(repo, 'commit', '-q', '--allow-empty', '-m', 'x')
        return compileinputs.digest(repo, 'HEAD')

    first = key(1, 'a.toml', '1')
    assert key(2, 'a.toml', '2') == first
    assert key(2, 'b.toml', '3') != first


def test_what_could_not_be_judged_is_refused_and_says_so(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def down(_root: Path) -> None:
        msg = 'the forge did not answer'
        raise OSError(msg)

    assert _problem(repo, 'f' * 40).startswith('NOT judged')
    said = problem(repo, BASE, 'lane', fetch=down, compile_=_fake)
    assert said == 'NOT judged: the forge did not answer'
    monkeypatch.setattr(mergecompiles.shutil, 'which', lambda _name: None)
    assert compiled(repo, repo, MANIFEST).startswith('NOT judged: no cargo')


def test_an_import_the_merge_breaks_is_said_without_a_build(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said = {'main': {}, 'lane': {'a binds no b': 'c.py:1'}}
    monkeypatch.setattr(mergecompiles, 'unbound', lambda _r, tree: said['main' if 'refs/' in tree else 'lane'])
    monkeypatch.setattr(mergecompiles, '_changed', lambda *_a: ['c.py'])
    asked = unimportable(repo, BASE, 'lane', fetch=lambda _root: None)
    assert asked == 'python import: a binds no b, asked at c.py:1'
    monkeypatch.setattr(mergecompiles, '_changed', lambda *_a: ['a.rs'])
    assert unimportable(repo, BASE, 'lane', fetch=lambda _root: None) == asked, 'Rust registers what Python takes'
    monkeypatch.setattr(mergecompiles, '_changed', lambda *_a: ['a.md'])
    assert unimportable(repo, BASE, 'lane', fetch=lambda _root: None) == '', 'PLANTED CONTROL: neither side changed'
    assert unimportable(repo, BASE, 'f' * 40, fetch=lambda _root: None).startswith('NOT judged')


def test_one_refusal_names_the_broken_import_and_the_lost_test_and_compiles_nothing(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-24: a landing was refused for a lost test, then for an import, each after the whole audit again."""
    asked: list[str] = []
    monkeypatch.setattr(mergecompiles, 'unimportable', lambda *_a: asked.append('imports') or 'python import: a')
    monkeypatch.setattr(forgelanding, 'landing_losses', lambda *_a: (asked.append('losses') or ('test t',), ''))
    monkeypatch.setattr(mergecompiles, 'problem', lambda *_a: asked.append('compile') or '')
    walls = forgelanding.merged_walls(repo, BASE, 'lane', 'lane')
    assert [wall.rule for wall in walls] == [RULE_ID, forgelanding.LOST_TEST]
    assert asked == ['imports', 'losses']


def test_break_glass_asks_it_last_and_refuses_by_its_rule(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A PR another wall holds is not compiled: minutes spent on a head that cannot land."""
    asked: list[str] = []
    monkeypatch.setattr(mergecompiles, 'problem', lambda _r, _b, head: asked.append(head) or 'cargo check: error: x')
    monkeypatch.setattr(forgelanding, 'landing_losses', lambda *_a: ((), ''))
    monkeypatch.setattr(forgelanding, 'landing_walls', lambda *_a, **_k: [])
    forge = StateForge()
    pull = forge.pr_view(forge.add_pull('pr/t/integration', BASE, sha=git_out(repo, 'rev-parse', 'lane')))
    (wall,) = breakglass_landing(repo, forge, pull)
    assert wall.rule == RULE_ID
    assert 'error: x' in wall.cause
    monkeypatch.setattr(forgelanding, 'landing_walls', lambda *_a, **_k: [forgelanding.Wall('OTHER', 'held', 'door')])
    assert [one.rule for one in breakglass_landing(repo, forge, pull)] == ['OTHER']
    assert len(asked) == 1


@pytest.fixture
def boxed(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, float]]:
    """The box reaches 10.3 GB and records each claim it is asked; cargo itself never runs."""
    asked: list[dict[str, float]] = []

    def box(argv: list[str], _command: str, *, outcome: Path, cost: dict[str, float], **_k: object) -> tuple:
        asked.append(cost)
        return argv, outcome

    monkeypatch.setattr(mergecompiles.shutil, 'which', lambda _name: 'cargo')
    monkeypatch.setattr(mergecompiles.buildidentity, 'identity', lambda _where: f'merged{len(asked)}')
    monkeypatch.setattr(mergecompiles, '_origin', lambda _root: 'https://forge/o/r.git')
    monkeypatch.setattr(mergecompiles.heavybox, 'reach_mem_gb', lambda: 10.3)
    monkeypatch.setattr(mergecompiles.heavybox, 'boxed', box)
    monkeypatch.setattr(mergecompiles.heavybox, 'unboxed', lambda _command: False)
    monkeypatch.setattr(mergecompiles.heavybox, 'learn_cargo', lambda *_a, **_k: None)
    monkeypatch.setattr(mergecompiles._door, 'run', lambda argv, **_k: subprocess.CompletedProcess(argv, 0, '', None))
    return asked


def test_the_check_is_priced_as_a_check_never_as_the_linked_test_binaries(
    repo: Path, boxed: list[dict[str, float]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-23: a learned ``cargo test`` peak asked 13.5 GB for the landing's check, and no landing got through."""
    linked = learned.Run(9.0, 60.0, 60.0)
    monkeypatch.setitem(mergecompiles.heavybox.CARGO_COST, 'cpu', float(mergecompiles.heavybox.CARGO_CPUS))
    monkeypatch.setattr(learned, 'run_of', lambda _repo, _who, needs: linked if set(needs) == {MANIFEST} else None)
    monkeypatch.setattr(mergecompiles.heavybox, 'refused', lambda _record: ())
    assert compiled(repo, repo, MANIFEST) == ''
    assert [one['mem_gb'] for one in boxed] == [pytest.approx(mergecompiles.heavybox.CARGO_CHECK_MEM_GB, abs=1e-9)]
    linked_price = mergecompiles.heavybox.cargo_cost(repo='r', crate=MANIFEST, source='s', cap_gb=99)['mem_gb']
    assert linked_price == pytest.approx(13.5, abs=1e-9), 'PLANTED CONTROL: the price it asked before'


def test_a_refusal_out_of_reach_is_answered_by_fewer_jobs_once(
    repo: Path, boxed: list[dict[str, float]], monkeypatch: pytest.MonkeyPatch
) -> None:
    said = {'never': False}

    def refused(_record: Path) -> tuple[str, ...]:
        return ('OUT OF REACH, needs 5 GB',) if said['never'] or len(boxed) == 1 else ()

    lower = {'cpu': 1.0, 'mem_gb': 2.0}
    monkeypatch.setattr(mergecompiles.heavybox, 'refused', refused)
    monkeypatch.setattr(mergecompiles.cargobox, 'again', lambda *_a: (lower, 'lowered'))
    assert compiled(repo, repo, MANIFEST) == ''
    assert boxed[1] == lower
    said['never'] = True
    boxed.clear()
    assert compiled(repo, repo, MANIFEST).startswith('NOT judged: OUT OF REACH')
    assert len(boxed) == 2, 'one re-run, then it says so'


def test_a_box_that_cannot_reach_even_one_job_is_said_at_once(
    repo: Path, boxed: list[dict[str, float]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mergecompiles.heavybox, 'reach_mem_gb', lambda: 0.5)
    assert 'even -j 1' in compiled(repo, repo, MANIFEST)
    assert boxed == []
    monkeypatch.setattr(mergecompiles.heavybox, 'unboxed', lambda _command: True)
    monkeypatch.setattr(mergecompiles.heavybox, 'refused', lambda _record: ())
    assert compiled(repo, repo, MANIFEST) == '', 'no box here (macOS, a held claim): its reach refuses nothing'
    assert len(boxed) == 1


def test_an_error_carries_its_place() -> None:
    output = (
        '   Compiling a v0.1.0\nwarning: unused\n  --> src/w.rs:1:1\n'
        'error[E0425]: cannot find function `old` in this scope\n --> crates/a/src/b.rs:7:5\n  |\n'
        'error: could not compile `a` (lib) due to 1 previous error\n'
    )
    assert errors(output) == 'error[E0425]: cannot find function `old` in this scope at crates/a/src/b.rs:7:5'
    assert errors('x\nKilled\n') == 'Killed'
    assert errors('error: could not compile `a` (lib)\n') == 'error: could not compile `a` (lib)', 'alone, it is told'


def test_every_error_is_listed_once_and_the_rest_counted() -> None:
    """A landing took one compile for each error, for each run named its first alone (2026-12-24)."""

    def said(count: int) -> str:
        return ''.join(f'error[E0062]: field `f{n}` twice\n --> src/a.rs:{n}:1\n' for n in range(count))

    assert errors(said(2) + said(2)) == (
        '2 errors: error[E0062]: field `f0` twice at src/a.rs:0:1 | error[E0062]: field `f1` twice at src/a.rs:1:1'
    )
    assert errors(said(SHOWN + 3)).endswith('| and 3 more')


def test_the_verb_that_compiles_is_not_cut_by_the_forge_verb_deadline() -> None:
    """PLANTED CONTROL: another verb of the same noun still is."""
    stopped: list[int] = []

    def verb() -> int:

        time.sleep(0.3)
        return 0

    assert forgedeadline.bounded(verb, ['pr', 'breakglass', '7'], deadline_s=0.05, stop=stopped.append) == 0
    assert stopped == []
    forgedeadline.bounded(verb, ['pr', 'view', '7'], deadline_s=0.05, stop=stopped.append)
    assert stopped == [1]


def test_the_real_cargo_names_a_broken_merge(repo: Path) -> None:
    if (missing := usable_cargo())[0] is None:
        pytest.xfail(f'{missing[1]}: the Rust half cannot be built on this host')
    tree = repo / 'crate'
    (tree / 'src').mkdir(parents=True)
    (tree / 'Cargo.toml').write_text('[package]\nname = "a"\nversion = "0.1.0"\nedition = "2021"\n[workspace]\n')
    (tree / 'Cargo.lock').write_text('version = 3\n\n[[package]]\nname = "a"\nversion = "0.1.0"\n')
    (tree / 'src' / 'lib.rs').write_text('pub fn new() {}\n')
    assert compiled(repo, tree, 'Cargo.toml') == ''
    assert (repo / CACHE).is_dir(), 'the cache is the checkout`s'
    (tree / 'src' / 'lib.rs').write_text('pub fn new() {}\n#[test]\nfn t() { old(); }\n')
    said = compiled(repo, tree, 'Cargo.toml')
    assert 'E0425' in said, said
    assert 'lib.rs:3' in said


def test_a_checkout_cut_off_is_named_as_such_and_leaves_no_tree(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-23: the refusal said "Updating files 8%", and each attempt left a locked worktree behind."""
    real = cast('Callable[..., object]', throwawaytree._door.run)
    walls: list[float] = []

    def cut(argv: list[str], **kwargs: object) -> object:
        if 'worktree' in argv and 'add' in argv:
            real(argv, **kwargs)
            walls.append(cast('float', kwargs['timeout']))
            raise subprocess.TimeoutExpired(argv, walls[-1], stderr='Updating files:   8% (187/2322)')
        return real(argv, **kwargs)

    monkeypatch.setattr(throwawaytree._door, 'run', cut)
    said = _problem(repo, 'lane')
    assert said.startswith('NOT judged: TimeoutExpired, cut off after 1800 s: '), said
    assert 'worktree add' in said
    assert 'Updating files' not in said
    assert walls == [throwawaytree.TREE_WALL_S]
    assert not list((repo / '.git' / 'relock').iterdir())
    assert git_out(repo, 'worktree', 'list').count('\n') == 0


def test_a_tree_its_lane_compiled_lands_without_compiling_again(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The lane holds the trunk's tip, so the merge IS its tree. PLANTED: a new commit compiles; a red never lasts."""
    seen: list[str] = []

    def counted(root: Path, tree: Path, manifest: str) -> str:
        seen.append(manifest)
        return _fake(root, tree, manifest)

    def landing(head: str) -> str:
        return problem(repo, BASE, head, fetch=lambda _root: None, compile_=counted)

    run_git(repo, 'checkout', '-q', '-b', 'landing', 'main')
    commit(repo, CALLER, 'old();\n')
    monkeypatch.chdir(repo)
    assert _door(compile_=counted) == 1
    assert 'E0425' in landing('landing'), 'a red is no receipt'
    assert len(seen) == 2
    commit(repo, CALLER, 'new();\n')
    (repo / CALLER).write_text('old();\n', encoding='utf-8')
    assert _door(compile_=counted) == 0, 'the commit is judged, never the dirty file'
    assert landing('landing') == ''
    assert len(seen) == 3
    assert 'gives a build what compiled' in capsys.readouterr().out
    run_git(repo, 'checkout', '-q', '--', CALLER)
    commit(repo, CALLER, 'new(); new();\n')
    assert landing('landing') == ''
    assert len(seen) == 4


def test_a_lane_cut_before_the_trunk_moved_records_the_merge_the_landing_judges(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-25: a version bump on the trunk stood between the recorded head and the merged tree; 25 min again."""
    run_git(repo, 'checkout', '-q', '-b', 'behind', 'main')
    commit(repo, CALLER, 'new();\n')
    run_git(repo, 'checkout', '-q', 'main')
    commit(repo, 'rust/VERSION.toml', 'a = 2\n')
    run_git(repo, 'update-ref', f'refs/remotes/origin/{BASE}', 'main')
    run_git(repo, 'checkout', '-q', 'behind')
    monkeypatch.chdir(repo)
    assert _door(compile_=_fake) == 0
    again = problem(repo, BASE, 'behind', fetch=lambda _root: None, compile_=lambda *_a: pytest.fail('compiled again'))
    assert again == ''


def test_a_receipt_answers_for_its_own_key_only(repo: Path) -> None:
    asked = compilereceipt.key(repo, 'a' * 40, MANIFEST, ('check', '--tests'))
    compilereceipt.write(repo, asked)
    assert compilereceipt.held(repo, asked)
    for name, other in (
        ('inputs', 'b' * 40),
        ('command', ['check']),
        ('rustc', 'rustc 0'),
        ('manifest', 'x/Cargo.toml'),
    ):
        assert not compilereceipt.held(repo, {**asked, name: other}), name
    compilereceipt.path_of(repo, asked).write_text('{', encoding='utf-8')
    assert not compilereceipt.held(repo, asked), 'an unreadable receipt is no pass'


@pytest.fixture
def shelf(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    """The forge's records home as one dict every host sees."""
    held: dict[str, bytes] = {}
    monkeypatch.setattr(compilereceipt, 'unprompted_client', lambda _root: held)
    monkeypatch.setattr(compilereceipt, 'read_named', lambda home, name: home.get(name))
    monkeypatch.setattr(compilereceipt, 'listing', lambda home: [SimpleNamespace(name=name) for name in home])
    monkeypatch.setattr(compilereceipt, 'replace_named', lambda home, name, content: home.update({name: content}))
    return held


def _forget(repo: Path) -> None:
    """Make this host one that never compiled: its own receipts go."""
    for path in (repo / '.git' / 'dev-lab' / 'compiled').iterdir():
        path.unlink()


def test_a_pass_on_another_host_lands_here_without_compiling(
    repo: Path, shelf: dict[str, bytes], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """2026-12-26: a landing waited over an hour for memory while hosts with room could have compiled it."""
    _ahead(repo)
    monkeypatch.chdir(repo)
    assert _door(compile_=_fake) == 0
    assert len(shelf) == 1, 'the pass is given to every host'
    _forget(repo)
    assert _door(compile_=lambda *_a: pytest.fail('compiled again')) == 0
    assert 'compiled on another host' in capsys.readouterr().out
    shelf.clear()
    assert _door(compile_=lambda *_a: pytest.fail('asked the forge again')) == 0, 'and is held here from now on'


def test_the_day_a_python_was_built_is_no_part_of_the_key_and_what_the_build_reads_is(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-27: two hosts with CPython 3.14.10, built on different days, did not take each other's pass."""

    def asked() -> dict[str, object]:
        return compilereceipt.key(repo, 'a' * 40, MANIFEST, ('check',))

    here = asked()
    with monkeypatch.context() as other:
        rebuilt = re.sub(r'\([^)]*, \d\d:\d\d:\d\d\)', '(main, Nov 11 2099, 00:19:45)', compilereceipt.sys.version)
        assert rebuilt != compilereceipt.sys.version, 'PLANTED: the same Python, built on another day'
        other.setattr(compilereceipt.sys, 'version', rebuilt)
        assert asked() == here
        # 2026-12-29: a pass under 3.14.7 did not count under 3.14.10; PyO3's build asks for major and minor alone
        other.setattr(compilereceipt.sys, 'version_info', (*compilereceipt.sys.version_info[:2], 99, 'final', 0))
        assert asked() == here
    real = compilereceipt.sysconfig.get_config_var
    for flag in ('Py_GIL_DISABLED', 'Py_DEBUG', 'EXT_SUFFIX'):
        with monkeypatch.context() as other:
            other.setattr(
                compilereceipt.sysconfig, 'get_config_var', lambda name, f=flag: 'other' if name == f else real(name)
            )
            assert asked() != here, f'PLANTED CONTROL: {flag}'
    for owner, name, value in (
        (compilereceipt.sys, 'version_info', (3, 15, 0, 'final', 0)),
        (compilereceipt.platform, 'python_implementation', lambda: 'PyPy'),
        (compilereceipt.platform, 'machine', lambda: 'ARM64'),
        (compilereceipt.struct, 'calcsize', lambda _code: 4),
    ):
        with monkeypatch.context() as other:
            other.setattr(owner, name, value)
            assert asked() != here, f'PLANTED CONTROL: {name}'


def test_a_pass_the_forge_never_took_is_given_to_it_when_it_is_next_relied_on(
    repo: Path, shelf: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-27: a lane held a pass recorded before the forge was asked, and its rerun sent nothing."""
    _ahead(repo)
    monkeypatch.chdir(repo)
    assert _door(compile_=_fake) == 0
    (sent,) = shelf.items()
    shelf.clear()  # as a pass older than the shared records, or one written while the forge did not answer
    assert _door(compile_=lambda *_a: pytest.fail('compiled again')) == 0
    assert shelf == dict([sent])
    monkeypatch.setattr(compilereceipt, 'replace_named', lambda *_a: pytest.fail('PLANTED CONTROL: sent twice'))
    assert _door(compile_=lambda *_a: pytest.fail('compiled again')) == 0


def test_a_pass_of_another_toolchain_answers_nothing_here(repo: Path, shelf: dict[str, bytes]) -> None:
    """PLANTED CONTROL: the right name over another key's content, then content no one can read."""
    asked = compilereceipt.key(repo, 'a' * 40, MANIFEST, ('check',))
    other = {**asked, 'rustc': 'rustc 0'}
    compilereceipt.write(repo, other)
    compilereceipt.publish(repo, other)
    assert not compilereceipt.fetched(repo, asked), 'another toolchain has another name'
    text = shelf.pop(next(iter(shelf)))
    for planted in (text, b'{', b'[]'):
        shelf[f'compiled-{"a" * 12}-{compilereceipt.path_of(repo, asked).name}'] = planted
        assert not compilereceipt.fetched(repo, asked)
        assert not compilereceipt.held(repo, asked)


def test_a_pass_of_the_same_inputs_that_does_not_count_here_is_named_with_what_differs(
    repo: Path, shelf: dict[str, bytes], capsys: pytest.CaptureFixture[str]
) -> None:
    """2026-12-29: "no record of inputs" sent four seats looking for six hours while the forge held one."""
    asked = compilereceipt.key(repo, 'a' * 40, MANIFEST, ('check',))
    python = {**cast('dict[str, object]', asked['python']), 'version': '3.99'}
    for other in ({**asked, 'python': python}, {**asked, 'manifest': 'x/Cargo.toml'}, {**asked, 'inputs': 'b' * 40}):
        compilereceipt.write(repo, other)
        compilereceipt.publish(repo, other)
    assert len(shelf) == 3
    assert not compilereceipt.fetched(repo, asked)
    (said,) = [line for line in capsys.readouterr().out.splitlines() if 'the same inputs compiled' in line]
    assert "python.version '3.99' there" in said
    assert 'rustc' not in said, 'only what differs is named'


def test_a_red_is_never_given_to_another_host(
    repo: Path, shelf: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    run_git(repo, 'checkout', '-q', 'lane')
    monkeypatch.chdir(repo)
    assert _door(compile_=_fake) == 1
    assert shelf == {}


def test_a_forge_that_does_not_answer_leaves_the_compile_to_judge(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def down(_root: Path) -> object:
        msg = 'timed out'
        raise OSError(msg)

    monkeypatch.setattr(compilereceipt, 'unprompted_client', down)
    _ahead(repo)
    monkeypatch.chdir(repo)
    ran: list[str] = []
    assert _door(compile_=lambda _root, _tree, manifest: ran.append(manifest) or '') == 0
    assert ran == [MANIFEST]
    said = capsys.readouterr().err
    assert 'no other host asked' in said
    assert 'recorded on this host alone' in said


def test_a_tree_is_checked_out_only_once_the_run_before_it_left_the_cache(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A tree older than another tree's artifacts was judged by them: the first waits while the second writes.

    PLANTED: a live holder; at the first look it writes its artifact and leaves. Every source must then be newer.
    """
    _ahead(repo)
    lock, artifact = repo / f'{CACHE}.lock', repo / CACHE / 'other.rmeta'
    artifact.parent.mkdir(parents=True)
    lock.write_text(f'{os.getpid()}\n', encoding='ascii')
    looks: list[float] = []

    def look(seconds: float) -> None:
        looks.append(seconds)
        assert git_out(repo, 'worktree', 'list').count('\n') == 0, 'nothing is checked out while it waits'
        artifact.write_text('another tree', encoding='utf-8')
        lock.unlink()

    def newer(root: Path, tree: Path, manifest: str) -> str:
        assert lock.is_file(), 'the cache is held through the compile'
        assert (tree / CALLEE).stat().st_mtime_ns >= artifact.stat().st_mtime_ns
        return _fake(root, tree, manifest)

    monkeypatch.setattr(mergecompiles, '_sleep', look)
    monkeypatch.chdir(repo)
    assert _door(compile_=newer) == 0
    assert len(looks) == 1
    assert not lock.exists(), 'and let go'
    assert 'WAITING for the build cache' in capsys.readouterr().out


def test_a_tree_another_run_compiled_while_this_one_waited_is_not_compiled_again(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ahead(repo)
    lock = repo / f'{CACHE}.lock'
    lock.parent.mkdir(parents=True)
    lock.write_text(f'{os.getpid()}\n', encoding='ascii')

    def look(_seconds: float) -> None:
        tree = git_out(repo, 'rev-parse', 'HEAD^{tree}').strip()
        inputs = compileinputs.digest(repo, tree)
        compilereceipt.write(repo, compilereceipt.key(repo, inputs, MANIFEST, mergecompiles._CHECK))
        lock.unlink()

    monkeypatch.setattr(mergecompiles, '_sleep', look)
    monkeypatch.chdir(repo)
    assert _door(compile_=lambda *_a: pytest.fail('compiled')) == 0


def test_a_cache_held_past_the_turn_is_not_judged(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _ahead(repo)
    lock = repo / f'{CACHE}.lock'
    lock.parent.mkdir(parents=True)
    lock.write_text(f'{os.getpid()}\n', encoding='ascii')
    monkeypatch.setattr(mergecompiles, 'TURN_S', -1.0)
    monkeypatch.chdir(repo)
    assert _door(compile_=_fake) == 1
    assert 'NOT judged' in capsys.readouterr().err
