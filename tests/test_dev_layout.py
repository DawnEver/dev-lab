"""DECLARED-LAYOUT and NO-BACKUP-COPIES: the whole tree is an allow-list, and output/ and scratch/ hold no copy.

User rulings 2026-11-23. Every check carries its planted control: each refused shape (an undeclared directory, a
format a row does not allow, a clone, a worktree, an exported tree, a bundle, a patch, a write into a read-only
input) is planted and must be NAMED; each admitted shape must not be; an empty root reds on the floor; the
incremental scan must see a file planted after a clean journalled scan; and the write hook refuses exactly what
the scan refuses.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import codeplace, datedlog, floors, layout, layout_table
from dev_lab.dev.agent_wiring import KIT_INSTALLED
from dev_lab.dev.codeplace import main
from dev_lab.dev.famtests.layout import assert_layout_holds
from dev_lab.dev.layout import layout_violations, refuse_layout, scan_refusal
from dev_lab.dev.layout_table import REQUIRED, LayoutNotDeclared, declared_layout

_HOMES = """'.' = ['.toml', '.md']
src = ['.py']
'src/*' = ['.py']
tests = ['.py']
scratch = ['*']
'scratch/*' = ['*']
'scratch/*/*' = ['*']
'scratch/*/*/*' = ['*']
'.claude' = ['.json']
'.claude/memory' = ['.md']
'docs-src' = ['.md']
output = []
'output/logs' = []
'output/logs/[0-9][0-9]' = []
'output/logs/[0-9][0-9]/[0-9][0-9]' = []
'output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]' = []
'output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/*' = ['.csv', '.json']
"""
_TABLE = f"""pruned_paths = ['.claude/worktrees']
read_only = ['temp']
[layout]
{_HOMES}rust = ['.rs', '.toml']
'rust/crates' = []
'rust/crates/*' = []
'rust/crates/*/src' = ['.rs']
'rust/crates/*/tests' = []
'rust/crates/*/tests/goldens' = ['.bundle']
temp = ['*']
"""


def _checkout(root: Path, body: str = _TABLE) -> Path:
    (root / '.git').mkdir(parents=True)
    (root / 'layout.toml').write_text(body, encoding='utf-8')
    for top in ('src', 'rust', 'output/logs/26/11/23/run'):
        (root / top).mkdir(parents=True)
    return root


def _plant(root: Path, rel: str) -> Path:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text('x', encoding='utf-8')
    return root / rel


def test_the_family_homes_are_required() -> None:
    assert {'src', 'tests', 'scratch', '.claude', 'docs-src', 'output'} == REQUIRED


def test_a_scripts_dir_is_no_family_home_and_undeclared_is_refused(tmp_path) -> None:
    """User ruling 2026-11-24: dev mechanisms live in dev-lab, so scripts/ is just an undeclared directory."""
    assert 'scripts/' not in codeplace.FAMILY_HOMES.values()
    root = _checkout(tmp_path)
    assert layout_violations(root)[1] == []
    _plant(root, 'scripts/tool.py')
    assert layout_violations(root)[1] == [f'scripts/: {layout._undeclared("scripts")}']


def test_a_subdirectory_with_no_row_of_its_own_is_refused_by_name(tmp_path) -> None:
    """NO INHERITANCE (ruling 2026-11-24): `src/*` declares src/pkg, never src/pkg/sub below it."""
    root = _checkout(tmp_path)
    _plant(root, 'src/pkg/x.py')
    assert layout_violations(root)[1] == []
    _plant(root, 'src/pkg/sub/y.py')
    assert layout_violations(root)[1] == [f'src/pkg/sub/: {layout._undeclared("src/pkg/sub")}']
    assert 'src/pkg/sub/ is not declared' in (refuse_layout(root / 'src' / 'pkg' / 'sub' / 'z.py') or '')


_MIRRORED = f"""[layout]
{_HOMES}rust = []
apps = []
'apps/motor' = ['.py']
'apps/motor/sim' = ['.py']
'tests/unit' = {{ mirror = 'apps', allow = ['.py'], extra = ['verification'] }}
'tests/baselines' = {{ mirror = 'tests/unit', allow = ['.json'] }}
"""


def test_declares_reads_the_rows_never_the_disk(tmp_path) -> None:
    """A row declares a path whether it exists or not; an undeclared one is refused (PLANTED CONTROLS both ways)."""
    table = declared_layout(_checkout(tmp_path, _MIRRORED))
    assert layout_table.declares('apps/motor/sim', table)  # declared, never created
    assert layout_table.declares('tests/unit/motor/sim', table)  # a mirrored twin
    assert layout_table.declares('apps/motor/sim/run.py', table)  # a file its directory allows
    assert not layout_table.declares('apps/pump', table)  # no row
    assert not layout_table.declares('apps/motor/sim/run.json', table)  # a format the row does not allow
    assert not layout_table.declares('tests/unit/pump', table)  # a twin of nothing


def test_a_mirror_row_declares_exactly_the_twins_of_its_mirrored_root(tmp_path) -> None:
    """MIRROR rows (ruling D43/T9): a directory under the row is declared iff its twin under the mirror is.

    PLANTED CONTROL: tests/unit/ghost has no twin under apps/ and is refused by name; the explicit extra name and a
    mirror of a mirror pass, and each mirrored directory is judged by the mirror row's own allow list.
    """
    root = _checkout(tmp_path, _MIRRORED)
    for rel in (
        'apps/motor/sim/m.py',
        'tests/unit/motor/test_m.py',
        'tests/unit/motor/sim/test_s.py',
        'tests/unit/verification/test_v.py',
        'tests/baselines/motor/sim/s.json',
        'tests/baselines/verification/v.json',
    ):
        _plant(root, rel)
    assert layout_violations(root)[1] == []
    _plant(root, 'tests/unit/ghost/test_g.py')
    _plant(root, 'tests/baselines/motor/m.py')
    assert layout_violations(root)[1] == [
        "tests/baselines/motor/m.py: .py is not allowed under tests/baselines (allowed: ['.json'])",
        f'tests/unit/ghost/: {layout._undeclared("tests/unit/ghost")}',
    ]


_SHALLOW = f"""[layout]
{_HOMES}rust = []
apps = []
'apps/motor' = ['.py']
'apps/motor/sim' = ['.py']
'cases/*/*' = ['.toml']
'cases-deep' = {{ mirror = 'apps', allow = ['.toml'], depth = 1 }}
'cases' = {{ mirror = 'apps', allow = ['.toml'], depth = 1 }}
"""


def test_a_mirror_row_with_a_depth_requires_twins_only_that_deep(tmp_path) -> None:
    """``depth = N`` (D55): the twin requirement binds the first N levels; deeper ones are the ordinary rows'.

    PLANTED CONTROLS: a free-named dir under a twinned one is admitted by ``cases/*/*``; an untwinned first-level
    dir is still refused; and under ``cases-deep`` (no ordinary row) a TWINNED second-level dir is refused, so the
    depth really stops the mirror rather than the ordinary row merely winning.
    """
    root = _checkout(tmp_path, _SHALLOW)
    for rel in ('apps/motor/sim/m.py', 'cases/motor/c.toml', 'cases/motor/free-run/r.toml', 'cases-deep/motor/c.toml'):
        _plant(root, rel)
    assert layout_violations(root)[1] == []
    _plant(root, 'cases/ghost/g.toml')
    _plant(root, 'cases-deep/motor/sim/s.toml')
    assert layout_violations(root)[1] == [
        f'cases-deep/motor/sim/: {layout._undeclared("cases-deep/motor/sim")}',
        f'cases/ghost/: {layout._undeclared("cases/ghost")}',
    ]


@pytest.mark.parametrize('depth', ['0', "'1'", 'true'])
def test_a_mirror_depth_that_is_no_positive_integer_is_REFUSED(tmp_path, depth) -> None:
    root = _checkout(tmp_path, f"[layout]\n{_HOMES}'tests/unit' = {{ mirror = 'apps', allow = [], depth = {depth} }}\n")
    with pytest.raises(LayoutNotDeclared, match='depth'):
        declared_layout(root)


@pytest.mark.parametrize(
    'row', ["{ mirror = 'apps' }", "{ mirror = 'apps', allow = ['.py'], extras = [] }", "{ allow = ['.py'] }"]
)
def test_a_malformed_mirror_row_is_REFUSED(tmp_path, row) -> None:
    root = _checkout(tmp_path, f"[layout]\n{_HOMES}'tests/unit' = {row}\n")
    with pytest.raises(LayoutNotDeclared, match='mirror'):
        declared_layout(root)


def test_the_retired_pyproject_table_is_refused_by_name_with_its_migration(tmp_path) -> None:
    """FORMATS-MIGRATE-ONCE: layout.toml is the one place; a leftover [tool.dev_lab.placement] is never read."""
    root = _checkout(tmp_path)
    assert declared_layout(root).rows
    (root / 'pyproject.toml').write_text("[tool.dev_lab.placement.layout]\nsrc = ['.py']\n", encoding='utf-8')
    with pytest.raises(LayoutNotDeclared, match=r'(?s)still holds \[tool\.dev_lab\.placement\].*FORMATS-MIGRATE-ONCE'):
        declared_layout(root)
    with pytest.raises(codeplace.PlacementNotDeclared, match=r'layout\.toml'):
        codeplace.declared_placement(root)


@pytest.mark.parametrize('name', ['!x', '#x', '(x'])
def test_an_explicit_name_beats_a_glob_at_equal_depth_whatever_it_sorts_as(tmp_path, name) -> None:
    """THE PLANTED CONTROL: each name sorts below '*' in ASCII, so a max() over the pattern text would pick the glob."""
    body = f"[layout]\n{_HOMES}rust = []\n'rust/*' = ['.rs']\n'rust/{name}' = ['.md']\n"
    root = _checkout(tmp_path, body)
    _plant(root, f'rust/{name}/a.md')
    _plant(root, 'rust/other/a.rs')
    assert layout_violations(root)[1] == []
    _plant(root, f'rust/{name}/b.rs')
    assert layout_violations(root)[1] == [f"rust/{name}/b.rs: .rs is not allowed under rust/{name} (allowed: ['.md'])"]


def test_fewer_wildcards_win_and_an_equal_tie_is_refused_as_ambiguous(tmp_path) -> None:
    body = (
        f"[layout]\n{_HOMES}rust = []\n'rust/a?' = ['.rs']\n'rust/??' = ['.md']\n"
        "'rust/b?' = ['.rs']\n'rust/?c' = ['.md']\n"
    )
    root = _checkout(tmp_path, body)
    _plant(root, 'rust/ab/x.rs')
    _plant(root, 'rust/bc/x.rs')
    found = layout_violations(root)[1]
    assert len(found) == 1, found
    assert found[0].startswith("rust/bc/x.rs: rows ['rust/?c', 'rust/b?'] judge rust/bc equally"), found
    assert 'ambiguous' in found[0], found


def test_a_clean_tree_reads_no_violation(tmp_path) -> None:
    root = _checkout(tmp_path)
    for rel in (
        'output/logs/26/11/23/run/data.csv',
        'rust/crates/x/tests/goldens/g.bundle',
        'src/pkg/x.py',
        'README.md',
        'temp/anything.xlsx',
        'scratch/26/11/23/probe.py',
    ):
        _plant(root, rel)
    assert layout_violations(root)[1] == []


@pytest.mark.parametrize(
    ('rel', 'named'),
    [
        (
            'output/logs/26/11/23/run/probe.py',
            'output/logs/26/11/23/run/probe.py: .py is not allowed under output/logs/',
        ),
        ('output/logs/26/11/23/run/notes.md', 'output/logs/26/11/23/run/notes.md: .md is not allowed'),
        ('output/logs/legacy/a/b/c/x.csv', 'output/logs/legacy/: output/logs/legacy/ is not declared'),
        ('output/stray.csv', 'output/stray.csv: .csv is not allowed under output '),
        ('rust/crates/x/src/x.bundle', 'rust/crates/x/src/x.bundle: .bundle is not allowed under rust/crates/*/src '),
        ('tmp/a.txt', 'tmp/: tmp/ is not declared'),
        ('run.ps1', 'run.ps1: .ps1 is not allowed under .'),
        ('output/logs/26/11/23/lane/lane.bundle', 'output/logs/26/11/23/lane/lane.bundle: NO-BACKUP-COPIES'),
        ('scratch/uncommitted.patch', 'scratch/uncommitted.patch: NO-BACKUP-COPIES'),
        ('output/logs/26/11/23/wt/.git', 'output/logs/26/11/23/wt/: NO-BACKUP-COPIES: holds .git'),
        ('scratch/clone/.git/HEAD', 'scratch/clone/: NO-BACKUP-COPIES: holds .git'),
        ('src/pkg/.claude/memory/note.md', 'src/pkg/.claude/: a .claude/ below the repo root'),
        ('output/lane-copy/x/src/a.py', 'output/lane-copy/: output/lane-copy/ is not declared'),
    ],
)
def test_a_planted_violation_is_NAMED(tmp_path, rel, named) -> None:
    root = _checkout(tmp_path)
    _plant(root, rel)
    found = layout_violations(root)[1]
    assert len(found) == 1, found
    assert found[0].startswith(named), found


def test_an_exported_tree_is_a_copy_and_is_not_descended(tmp_path) -> None:
    root = _checkout(tmp_path)
    for rel in ('pyproject.toml', 'src/a.py', 'src/b.py', 'tests/t.py'):
        _plant(root, f'output/logs/26/11/23/base_tree/{rel}')
    assert layout_violations(root)[1] == [
        (
            f'output/logs/26/11/23/base_tree/: NO-BACKUP-COPIES: holds pyproject.toml beside src/: an exported copy '
            f'of a tree. {layout.COPY_DOOR}'
        )
    ]


def test_many_files_of_one_cause_are_one_line(tmp_path) -> None:
    root = _checkout(tmp_path)
    for n in range(5):
        _plant(root, f'output/logs/26/11/23/run/p{n}.py')
    assert layout_violations(root)[1] == [
        (
            'output/logs/26/11/23/run/ (5 files, e.g. p0.py): .py is not allowed under '
            "output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/* (allowed: ['.csv', '.json'])"
        )
    ]


def test_pruned_trees_and_tool_state_are_not_judged(tmp_path) -> None:
    root = _checkout(tmp_path)
    _plant(root, '.claude/worktrees/lane/output/x.py')
    _plant(root, '.venv/Lib/site.py')
    _plant(root, 'output/.pytest_cache/x.py')
    assert layout_violations(root)[1] == []


def test_the_incremental_scan_sees_a_file_planted_after_a_clean_scan(tmp_path) -> None:
    root = _checkout(tmp_path)
    assert layout_violations(root, incremental=True)[1] == []
    journal = root / '.git' / 'dev-lab' / 'layout-scan.json'
    assert journal.is_file(), 'PLANTED CONTROL: the clean scan journalled its directories'
    planted = _plant(root, 'output/logs/26/11/23/run/probe.py')
    folder = planted.parent
    os.utime(folder, ns=(folder.stat().st_atime_ns, folder.stat().st_mtime_ns + 10**9))
    assert [line.split(':', 1)[0] for line in layout_violations(root, incremental=True)[1]] == [
        'output/logs/26/11/23/run/probe.py'
    ]


def test_an_unchanged_directory_is_read_from_the_journal(tmp_path, monkeypatch) -> None:
    root = _checkout(tmp_path)
    layout_violations(root, incremental=True)
    listed: list[Path] = []
    real = layout._listing
    monkeypatch.setattr(layout, '_listing', lambda folder: listed.append(folder) or real(folder))
    layout_violations(root, incremental=True)
    assert listed == [], 'no directory changed, so none is listed again'
    (root / 'layout.toml').write_text(_TABLE + "docs = ['.md']\n", encoding='utf-8')
    layout_violations(root, incremental=True)
    assert listed, 'PLANTED CONTROL: a changed declaration rescans every directory'


@pytest.mark.parametrize(
    'body',
    [
        'read_only = []\n',
        f"[layout]\n{_HOMES}rust = 'x'\n",
        "[layout]\nsrc = ['.py']\n",
        f"[layout]\n{_HOMES}'output/cache' = ['.py']\n",
        f"[layout]\n{_HOMES}'output/cache' = ['*']\n",
    ],
)
def test_an_absent_malformed_or_code_admitting_table_is_REFUSED(tmp_path, body) -> None:
    root = _checkout(tmp_path, body)
    with pytest.raises(LayoutNotDeclared):
        declared_layout(root)


@pytest.mark.parametrize('row', ["'src/pkg' = ['.py', '.yaml']", "config = ['.ini']", "'docs-src/x' = ['.cfg']"])
def test_a_second_configuration_format_is_REFUSED_by_name(tmp_path, row) -> None:
    """ONE-FORMAT-PER-NEED: configuration is TOML; a row allowing another config format refuses the declaration."""
    root = _checkout(tmp_path, f'[layout]\n{_HOMES}{row}\n')
    with pytest.raises(LayoutNotDeclared, match='ONE-FORMAT-PER-NEED'):
        declared_layout(root)


def test_a_forge_workflow_directory_and_output_may_hold_their_own_formats(tmp_path) -> None:
    """PLANTED CONTROL for the refusal above: the forge dictates its workflows' format; output holds what is written."""
    body = f"[layout]\n{_HOMES}'.github/workflows' = ['.yml']\n'output/run' = ['.yaml']\n"
    assert declared_layout(_checkout(tmp_path, body)).rows['.github/workflows'] == frozenset({'.yml'})


def test_the_famtest_floor_refuses_a_walk_that_read_nothing(tmp_path) -> None:
    root = tmp_path / 'empty'
    root.mkdir()
    (root / 'layout.toml').write_text(_TABLE, encoding='utf-8')
    with pytest.raises(floors.FloorUnmet):
        assert_layout_holds(root=root, floor=3, headroom=5)


def test_the_famtest_names_every_violation_and_passes_a_clean_tree(tmp_path) -> None:
    root = _checkout(tmp_path)
    assert_layout_holds(root=root, floor=4, headroom=5)
    _plant(root, 'output/logs/p.py')
    _plant(root, 'vendor-dump/x.log')
    with pytest.raises(AssertionError, match=r'(?s)output/logs/p\.py.*vendor-dump/'):
        assert_layout_holds(root=root, floor=4, headroom=5)


def test_the_run_entry_refusal_names_the_violation_and_stays_silent_when_clean(tmp_path) -> None:
    root = _checkout(tmp_path)
    assert scan_refusal(root) is None
    _plant(root, 'scratch/old/.git')
    refusal = scan_refusal(root)
    assert refusal is not None
    assert 'scratch/old/: NO-BACKUP-COPIES' in refusal
    assert 'MERGE-OR-DELETE' in refusal


def test_the_cli_exits_one_on_a_violation_and_two_when_undeclared(tmp_path) -> None:
    root = _checkout(tmp_path)
    assert layout.main(['--root', str(root), '--full']) == 0
    _plant(root, 'tmp/x.txt')
    assert layout.main(['--root', str(root), '--full']) == 1
    (root / 'layout.toml').write_text('', encoding='utf-8')
    assert layout.main(['--root', str(root)]) == 2


@pytest.mark.parametrize(
    ('rel', 'refused'),
    [
        ('output/logs/26/11/23/run/probe.py', 'DECLARED-LAYOUT: '),
        ('rust/crates/x/src/x.bundle', 'DECLARED-LAYOUT: '),
        ('tmp/probe.txt', 'DECLARED-LAYOUT: '),
        ('temp/derived.csv', 'DECLARED-LAYOUT: '),
        ('scratch/lane.patch', 'NO-BACKUP-COPIES: '),
        ('rust/.claude/memory/x.md', 'DECLARED-LAYOUT: '),
        ('output/logs/26/11/23/run/data.csv', None),
        ('src/pkg/x.py', None),
        ('README.md', None),
        ('.claude/worktrees/lane/tmp/x.py', None),
    ],
)
def test_the_write_hook_refuses_exactly_what_the_scan_refuses(tmp_path, rel, refused) -> None:
    root = _checkout(tmp_path)
    reason = refuse_layout(root / rel)
    assert (reason is None) is (refused is None)
    if refused:
        assert reason.startswith(refused)
        assert 'details: ' in reason


def test_a_checkout_without_a_layout_table_is_not_judged_by_the_hook(tmp_path) -> None:
    root = _checkout(tmp_path, '')
    assert refuse_layout(root / 'tmp' / 'x.txt') is None
    assert scan_refusal(root) is None


def test_the_hook_entry_denies_a_write_into_an_undeclared_directory(tmp_path, capsys, monkeypatch) -> None:
    # tmp_path lies under the OS temp dir, which WRITES-STAY-IN-THE-TREE refuses first; this test is about the layout.
    monkeypatch.setattr(codeplace, 'refuse_outside_tree', lambda _path: None)
    root = _checkout(tmp_path)
    bad = json.dumps({'tool_name': 'Write', 'tool_input': {'file_path': str(root / 'tmp' / 'x.txt')}})
    assert main(stdin=io.StringIO(bad)) == 0
    decision = json.loads(capsys.readouterr().out)['hookSpecificOutput']
    assert decision['permissionDecision'] == 'deny'
    assert 'DECLARED-LAYOUT' in decision['permissionDecisionReason']


# ---------------------------------------------------- read-only inputs and named tool caches (rulings 2026-11-24)

_BARE = f"""read_only = ['temp']
tool_caches = ['pytest', 'ruff']
[layout]
{_HOMES}rust = ['.rs', '.toml']
'output/cache' = []
"""


def test_a_read_only_path_is_never_format_checked_but_still_never_written(tmp_path) -> None:
    """Ruling 5: ``temp/`` holds user input of any format, judged by no row; the write hook still refuses it.

    PLANTED CONTROL: the same file in a directory that is not read_only is named as undeclared.
    """
    root = _checkout(tmp_path, _BARE)
    _plant(root, 'temp/deep/input.weird')
    assert layout_violations(root)[1] == []
    _plant(root, 'notes/input.weird')
    assert [line for line in layout_violations(root)[1] if 'notes' in line] != []
    assert 'read_only' in (refuse_layout(root / 'temp' / 'new.txt') or '')


def test_a_named_tool_cache_is_exempt_and_an_unnamed_one_is_judged(tmp_path) -> None:
    """Ruling 4: ``output/cache/<tool>/`` of a NAMED tool holds whatever that tool writes; no other tool's does.

    PLANTED CONTROL: ``output/cache/mypy/`` is not named, so its file is refused like any undeclared one.
    """
    root = _checkout(tmp_path, _BARE)
    _plant(root, 'output/cache/pytest/v/cache/nodeids')
    _plant(root, 'output/cache/ruff/0.9.0/12345')
    assert layout_violations(root)[1] == []
    assert refuse_layout(root / 'output' / 'cache' / 'pytest' / 'lastfailed') is None
    _plant(root, 'output/cache/mypy/3.12/x.data.json')
    assert [line for line in layout_violations(root)[1] if 'output/cache/mypy' in line] != []


@pytest.mark.parametrize('entry', ['*', 'py*', 'pytest/v', '', '[pr]uff'])
def test_a_tool_cache_entry_that_is_not_one_named_tool_is_refused(tmp_path, entry) -> None:
    """Named tools only, never a wildcard: a glob, a path or an empty name reds at the declaration."""
    body = _BARE.replace("tool_caches = ['pytest', 'ruff']", f"tool_caches = ['pytest', {entry!r}]")
    root = _checkout(tmp_path, body)
    with pytest.raises(LayoutNotDeclared, match='tool_caches'):
        declared_layout(root)


#: The family homes with nothing under ``output/`` but the home itself (and the ``rust/`` :func:`_checkout` makes).
_HOMES_ONLY_OUTPUT = _HOMES.split("'output/logs' = []", 1)[0] + 'rust = []\n'
#: A repo that declares its dated tree down to the day and then only its OWN kinds -- a CLOSED list like v1's.
_CLOSED = f"""[layout]
{_HOMES_ONLY_OUTPUT}'output/logs' = []
'output/logs/[0-9][0-9]' = []
'output/logs/[0-9][0-9]/[0-9][0-9]' = []
'output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]' = []
'output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/run' = ['.jsonl', '.csv']
"""
#: One file of every family kind's every sub-shape, each a format its writer writes.
_FAMILY_FILES = (
    'ci/0123456789ab-tests_base-1.log',  # forgeci: a job's whole log
    'ci/0123456789ab-verify-log-base-1-2/verify-20261125T000000Z.log',  # forgeci: an unpacked artifact
    'ci/0123456789ab-verify-log-base-1-2/verify-20261125T000000Z.outcomes/parallel/cells-gw0.jsonl',
    'ci/0123456789ab-measurement-1-1/receipt.json',
    'verify/verify-20261125T000000Z.log',
    'verify/verify-20261125T000000Z.outcome.json',
    'verify/verify-20261125T000000Z.outcomes/parallel/cells-gw0.jsonl',
    'coverage/verify-20261125T000000Z.coverage.md',
    'coverage/verify-20261125T000000Z.coverage',
    'durations/durations-gw0.json',
    'parts/abc123/run-abc123-linux-1.json.gz',
    'measurement/0f0f/receipt.json',
    'metrics/refusal.jsonl',
    'walls/walls.jsonl',
    'consent/admit-ws.plan.json',
)


def test_every_family_kind_is_admitted_in_a_repo_that_declares_nothing_for_it(tmp_path) -> None:
    """The family's kinds are declared ONCE (``datedlog.FAMILY_KINDS``): a repo admits them under ``output = []``."""
    root = _checkout(tmp_path, f'[layout]\n{_HOMES_ONLY_OUTPUT}')
    (root / 'output/logs/26/11/23/run').rmdir()  # a repo kind, which this repo does not declare
    for rel in _FAMILY_FILES:
        _plant(root, f'output/logs/26/11/25/{rel}')
    assert layout_violations(root)[1] == []
    assert set(datedlog.FAMILY_KINDS) >= {rel.split('/', 1)[0] for rel in _FAMILY_FILES}


def test_a_family_kind_admits_only_its_own_formats_and_shapes_PLANTED(tmp_path) -> None:
    """THE PLANTED CONTROL for the admission above: a family kind is no open door."""
    root = _checkout(tmp_path, _CLOSED)
    _plant(root, 'output/logs/26/11/25/verify/plot.png')
    _plant(root, 'output/logs/26/11/25/verify/stray/x.log')
    _plant(root, 'output/logs/26/11/25/parts/loose.gz')
    _plant(root, 'output/logs/26/11/25/ci/job.py')
    _plant(root, 'output/logs/26/11/25/ci/artifact/deep/x.log')
    found = layout_violations(root)[1]
    assert [line.split(':', 1)[0] for line in found] == [
        'output/logs/26/11/25/ci/artifact/deep/',
        'output/logs/26/11/25/ci/job.py',
        'output/logs/26/11/25/parts/loose.gz',
        'output/logs/26/11/25/verify/plot.png',
        'output/logs/26/11/25/verify/stray/',
    ], found


def test_an_undeclared_non_family_kind_in_a_closed_list_is_still_refused(tmp_path) -> None:
    root = _checkout(tmp_path, _CLOSED)
    _plant(root, 'output/logs/26/11/25/run/run.jsonl')
    _plant(root, 'output/logs/26/11/25/verify/verify-x.log')
    assert layout_violations(root)[1] == []
    _plant(root, 'output/logs/26/11/25/census/census.log')
    assert layout_violations(root)[1] == [
        f'output/logs/26/11/25/census/: {layout._undeclared("output/logs/26/11/25/census")}'
    ]


@pytest.mark.parametrize(
    'row',
    [
        "'output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/verify' = ['.log', '.json', '.png']",
        "'output/logs/*/*/*/coverage' = ['.md', '.coverage']",
        "'output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/verify/*.outcomes/*' = ['.jsonl', '.csv']",
    ],
)
def test_a_repo_row_naming_a_family_kind_is_REFUSED_by_name(tmp_path, row) -> None:
    """A repo never re-declares a family kind -- widened, equal or narrowed, it would be a second copy of the fact."""
    root = _checkout(tmp_path, f'{_CLOSED}{row}\n')
    with pytest.raises(LayoutNotDeclared, match=r'family kind .*FAMILY_KINDS'):
        declared_layout(root)


def test_a_repo_glob_row_cannot_widen_a_family_kind(tmp_path) -> None:
    """A repo's open rows (``<day>/*``, ``<day>/*/*``) judge its own kinds; in a family kind, only the family."""
    body = (
        f"{_CLOSED}'output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/*' = ['.png', '.jsonl']\n"
        "'output/logs/[0-9][0-9]/[0-9][0-9]/[0-9][0-9]/*/*' = ['.png']\n"
    )
    root = _checkout(tmp_path, body)
    _plant(root, 'output/logs/26/11/25/report/plot.png')
    _plant(root, 'output/logs/26/11/25/report/figs/plot.png')
    assert layout_violations(root)[1] == []
    _plant(root, 'output/logs/26/11/25/verify/plot.png')
    _plant(root, 'output/logs/26/11/25/verify/figs/plot.png')
    found = layout_violations(root)[1]
    assert [line.split(':', 1)[0] for line in found] == [
        'output/logs/26/11/25/verify/figs/',
        'output/logs/26/11/25/verify/plot.png',
    ], found


@pytest.mark.parametrize('name', ['work.bundle', 'work.diff', 'work.patch'])
def test_a_backup_in_the_salvage_kind_is_refused_and_its_record_is_not(tmp_path: Path, name: str) -> None:
    """#1039 (user ruling A, 2026-11-27): salvaged work is branches; the ``salvage`` kind holds a ``.json`` record.

    No family kind is an exemption from NO-BACKUP-COPIES. PLANTED CONTROLS: the record is admitted, a bundle,
    diff or patch beside it is refused by that rule, and a repo row allowing ``.py`` under output/ is still refused.
    """
    root = _checkout(tmp_path)
    _plant(root, 'output/logs/26/11/27/salvage/20261127T000000Z-u1+src.json')
    assert layout_violations(root)[1] == []
    _plant(root, f'output/logs/26/11/27/salvage/{name}')
    found = layout_violations(root)[1]
    assert [line.split(':', 1)[0] for line in found] == [f'output/logs/26/11/27/salvage/{name}'], found
    assert 'NO-BACKUP-COPIES' in found[0]
    coded = _TABLE.replace("'output/logs' = []", "'output/logs' = ['.py']")
    with pytest.raises(LayoutNotDeclared, match='never holds'):
        declared_layout(_checkout(tmp_path / 'coded', coded))


def test_setuptools_egg_info_beside_the_package_is_build_output_and_a_stray_dir_is_not(tmp_path) -> None:
    """#1031: every setuptools editable install (dep --bootstrap, verify's seats) writes src/<pkg>.egg-info/.

    It is regenerable build metadata, never judged; the planted control is a stray src/ directory and an egg-info
    anywhere but directly under src/, both still named.
    """
    root = _checkout(tmp_path)
    _plant(root, 'src/pkg.egg-info/PKG-INFO')
    _plant(root, 'src/pkg.egg-info/SOURCES.txt')
    assert layout_violations(root)[1] == []
    assert refuse_layout(root / 'src/pkg.egg-info/PKG-INFO') is None
    _plant(root, 'src/stray/notes.txt')
    _plant(root, 'rust/pkg.egg-info/PKG-INFO')
    assert layout_violations(root)[1] == [
        f'rust/pkg.egg-info/: {layout._undeclared("rust/pkg.egg-info")}',
        f'src/stray/notes.txt: .txt is not allowed under src/* (allowed: {sorted([".py"])})',
    ]


def test_the_rendered_editor_settings_are_a_family_row(tmp_path) -> None:
    """#1031: the family renders .vscode/settings.json into every checkout, so .vscode/ is the family's row."""
    root = _checkout(tmp_path)
    _plant(root, '.vscode/settings.json')
    assert layout_violations(root)[1] == []
    _plant(root, '.vscode/launch.py')
    assert layout_violations(root)[1] == [
        f'.vscode/launch.py: .py is not allowed under .vscode (allowed: {sorted([".json"])})'
    ]


_NO_DEEP_SCRATCH = _TABLE.replace("'scratch/*' = ['*']\n'scratch/*/*' = ['*']\n'scratch/*/*/*' = ['*']\n", '')


def test_scratch_content_is_the_declared_sink_at_any_depth_and_the_same_tree_outside_is_refused(tmp_path) -> None:
    """#1034: an agent's experiment dir under scratch/ is never an undeclared directory nor a refused format."""
    assert _NO_DEEP_SCRATCH != _TABLE
    root = _checkout(tmp_path, _NO_DEEP_SCRATCH)
    _plant(root, 'scratch/hbprobe1/a/b/c/d/probe.py')
    _plant(root, 'scratch/hbprobe1/data.weird')
    assert layout_violations(root)[1] == []
    assert refuse_layout(root / 'scratch/x/y/z/w/v.py') is None
    _plant(root, 'hbprobe1/a/probe.py')  # PLANTED CONTROL: the same experiment outside scratch is still judged
    assert layout_violations(root)[1] == [f'hbprobe1/: {layout._undeclared("hbprobe1")}']


def test_a_declared_scratch_elsewhere_is_the_sink_and_the_family_name_is_then_judged(tmp_path) -> None:
    body = _NO_DEEP_SCRATCH.replace('[layout]', "scratch = 'sink/'\n[layout]") + "sink = ['*']\n"
    root = _checkout(tmp_path, body)
    _plant(root, 'sink/exp/deep/x.py')
    _plant(root, 'scratch/exp/x.py')
    assert layout_violations(root)[1] == [f'scratch/exp/: {layout._undeclared("scratch/exp")}']


def test_a_copy_deep_in_scratch_is_still_named_with_the_discard_door_of_its_entry(tmp_path) -> None:
    root = _checkout(tmp_path, _NO_DEEP_SCRATCH)
    _plant(root, 'scratch/hbprobe1/a/b/.git')
    refusal = scan_refusal(root)
    assert refusal is not None
    assert 'scratch/hbprobe1/a/b/: NO-BACKUP-COPIES' in refusal
    assert 'python -m dev_lab.dev.scratch discard scratch/hbprobe1' in refusal
    assert '--as repro-repo' not in refusal  # PLANTED CONTROL: a repo deep in an entry is not the entry's own repo


def test_a_scratch_entry_that_is_its_own_repo_names_the_repro_repo_reason(tmp_path) -> None:
    root = _checkout(tmp_path, _NO_DEEP_SCRATCH)
    _plant(root, 'scratch/zhrepro/.git/HEAD')
    refusal = scan_refusal(root)
    assert refusal is not None
    assert 'python -m dev_lab.dev.scratch discard scratch/zhrepro --as repro-repo' in refusal


def test_a_scratch_entry_that_is_a_pristine_upstream_clone_names_the_dependency_clone_reason(tmp_path) -> None:
    """2026-12-12: a build-tool fetch's upstream clone in scratch was pointed at repro-repo, which refused it."""
    root = _checkout(tmp_path / 'co', _NO_DEEP_SCRATCH)
    upstream = tmp_path / 'upstream'
    git = ['git', '-c', 'user.name=t', '-c', 'user.email=t@t', '-c', 'init.defaultBranch=main']
    subprocess.run([*git, 'init', '-q', str(upstream)], check=True)
    _plant(upstream, 'lib.lean')
    subprocess.run([*git, '-C', str(upstream), 'add', 'lib.lean'], check=True)
    subprocess.run([*git, '-C', str(upstream), 'commit', '-qm', 'upstream'], check=True)
    subprocess.run([*git, 'clone', '-q', str(upstream), str(root / 'scratch' / 'mathlib')], check=True)
    refusal = scan_refusal(root)
    assert refusal is not None
    assert 'python -m dev_lab.dev.scratch discard scratch/mathlib --as dependency-clone' in refusal
    assert '--as repro-repo' not in refusal  # PLANTED CONTROL: its origin refuses repro-repo


def test_the_kit_installed_hook_files_pass_whatever_suffix_the_consumer_row_still_spells(tmp_path) -> None:
    """A kit-installed .claude/hooks file passes whatever suffix the consumer's frozen row spells.

    Their names are a KIT fact (agent_guard): a kit rename (.js -> .cjs) never reds a consumer's frozen layout.toml
    row, while a non-kit file of a suffix the row does not allow is still refused.
    """
    hooks = "'.claude/hooks' = ['deny-commands.js', 'venv_resolver.js', 'py.js', 'deny-rules.json']\n"
    root = _checkout(tmp_path, _TABLE + hooks)
    assert any(rel.endswith('.cjs') for rel in KIT_INSTALLED)
    for rel in KIT_INSTALLED:
        _plant(root, rel)
    assert layout_violations(root)[1] == []
    _plant(root, '.claude/hooks/stray.cjs')
    found = layout_violations(root)[1]
    assert len(found) == 1, found
    assert found[0].startswith('.claude/hooks/stray.cjs: .cjs is not allowed under .claude/hooks'), found


def test_a_journalled_verdict_of_an_older_kit_is_never_replayed(tmp_path, monkeypatch) -> None:
    """A verdict journalled by an older kit is rescanned once the kit changes (v1 #891, 2026-12-02).

    A scan by the pre-#1262 kit journalled `.cjs is not allowed under .claude/hooks`; once the venv took the new
    kit, the unchanged directory replayed that verdict, so one worktree refused and its sibling (never scanned by
    the old kit) passed. The journal is keyed by the judge too, not only by the declaration.
    """
    hooks = "'.claude/hooks' = ['deny-commands.js', 'venv_resolver.js', 'py.js', 'deny-rules.json']\n"
    root = _checkout(tmp_path, _TABLE + hooks)
    for rel in KIT_INSTALLED:
        _plant(root, rel)
    monkeypatch.setattr(layout, 'KIT_INSTALLED', frozenset())
    assert layout_violations(root, incremental=True)[1], 'PLANTED CONTROL: the old kit refused the .cjs files'
    monkeypatch.setattr(layout, 'KIT_INSTALLED', KIT_INSTALLED)
    assert layout_violations(root, incremental=True)[1] == []


def test_an_undeclared_directory_alone_is_refused_under_declared_layout_only(tmp_path) -> None:
    """v1 #1473: ".claude/hooks/ is not declared" was headed DECLARED-LAYOUT/NO-BACKUP-COPIES -- no copy was there."""
    root = _checkout(tmp_path)
    _plant(root, 'vendor-dump/x.log')
    refusal = scan_refusal(root) or ''
    assert refusal.startswith('DECLARED-LAYOUT: 1 violation(s)'), refusal
    assert 'NO-BACKUP-COPIES' not in refusal
    assert 'MERGE-OR-DELETE' not in refusal, 'the copy door is said only for a copy'
    _plant(root, 'scratch/old.patch')  # PLANTED CONTROL: a parked backup beside it names both rules
    assert (scan_refusal(root) or '').startswith('DECLARED-LAYOUT/NO-BACKUP-COPIES: 2 violation(s)')


def test_a_stale_consent_tree_names_its_door(tmp_path) -> None:
    """v1 c165012: frozen once drafted under output/consent/; the leftover names what to do."""
    root = _checkout(tmp_path)
    _plant(root, 'output/consent/freeze-draft/freeze.toml')
    refusal = scan_refusal(root) or ''
    assert 'output/consent/' in refusal, refusal
    assert 'delete the directory' in refusal
    assert 'frozen draft' in refusal


def test_a_linked_worktree_in_scratch_names_the_worktree_removal_door(tmp_path) -> None:
    """#2001: a session's detached baseline tree under scratch blocked verify naming no door that removes it."""
    root = _checkout(tmp_path, _NO_DEEP_SCRATCH)
    _plant(root, 'scratch/base/.git')  # a linked worktree's .git is a FILE naming its admin directory
    _plant(root, 'scratch/snap/pyproject.toml')
    _plant(root, 'scratch/snap/src/x.py')
    refusal = scan_refusal(root)
    assert refusal is not None
    assert 'scratch/base/: NO-BACKUP-COPIES' in refusal
    assert '-m dev_lab.dev.worktrees --remove base (at once for the session that made it' in refusal, refusal
    assert 'scratch discard scratch/snap --as promoted' in refusal, refusal  # PLANTED CONTROL: a copy is no worktree
    assert 'worktrees --remove snap' not in refusal
