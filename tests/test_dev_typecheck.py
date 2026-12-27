"""TYPES-RATCHET: pyright's error counts per owner never rise; integration alone lowers the record."""

from __future__ import annotations

import contextlib
import io
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest
from lab_commons.box import NotAdmitted, Refused
from lab_commons.proc import SystemMemory

from dev_lab.dev import _typecheck_room, typecheck
from dev_lab.dev._ownerdag_tree import PythonTree
from dev_lab.dev.verifysteps import LINT_STEPS

TREE = PythonTree('pkg', 'src/pkg', 'pkg_native')


@pytest.fixture(autouse=True)
def _a_box_with_room(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every claim is admitted: whether this host has 4 GB free now is no fact of these tests."""
    monkeypatch.setattr(_typecheck_room, 'hold', lambda *_a, **_k: contextlib.nullcontext())


@pytest.mark.parametrize(
    ('rel', 'expected'),
    [
        ('src/pkg/alpha/x.py', 'alpha'),
        ('src/pkg/alpha/deep/y.py', 'alpha'),
        ('src/pkg/__init__.py', 'pkg'),
        ('tests/unit/test_a.py', 'tests'),
        ('scripts/tool.py', 'scripts'),
    ],
)
def test_each_file_counts_against_its_owner(rel: str, expected: str) -> None:
    assert typecheck.owner(TREE, rel) == expected


def test_counts_read_errors_only_per_owner(tmp_path: Path) -> None:
    report = {
        'generalDiagnostics': [
            {'file': str(tmp_path / 'src/pkg/alpha/x.py'), 'severity': 'error'},
            {'file': str(tmp_path / 'src/pkg/alpha/y.py'), 'severity': 'error'},
            {'file': str(tmp_path / 'tests/test_a.py'), 'severity': 'error'},
            {'file': str(tmp_path / 'tests/test_a.py'), 'severity': 'warning'},
        ]
    }
    assert typecheck.counts(report, tmp_path, TREE) == {'alpha': 2, 'tests': 1}


def test_above_refuses_and_below_passes_with_info() -> None:
    """PLANTED CONTROL: a rise and a new owner refuse; equal, below and a stale owner pass, the slack named."""
    assert typecheck.problems({'alpha': 3}, {'alpha': 3}) == []
    assert 'a regression of 1' in typecheck.problems({'alpha': 4}, {'alpha': 3})[0]
    assert 'record has no beta' in typecheck.problems({'alpha': 3, 'beta': 1}, {'alpha': 3})[0]
    assert typecheck.problems({'alpha': 2}, {'alpha': 3}) == []
    assert typecheck.problems({}, {'alpha': 3}) == []
    assert typecheck.slack({'alpha': 3}, {'alpha': 3}) == []
    assert typecheck.slack({'alpha': 2}, {'alpha': 3}) == ['alpha: 1 below its recorded 3']
    assert typecheck.slack({}, {'alpha': 3}) == ['alpha: 3 below its recorded 3']


def test_the_running_platform_names_its_record() -> None:
    assert typecheck.platform_key('win32') == 'windows'
    assert typecheck.platform_key('linux') == 'linux'
    assert typecheck.platform_key('darwin') == 'darwin'
    with pytest.raises(ValueError, match='no types record'):
        typecheck.platform_key('cygwin')


def _repo(root: Path, records: str) -> None:
    (root / 'src/pkg/alpha').mkdir(parents=True, exist_ok=True)
    (root / 'src/pkg/__init__.py').write_text('', encoding='utf-8')
    (root / 'src/pkg/alpha/__init__.py').write_text('', encoding='utf-8')
    (root / 'src/pkg/alpha/bad.py').write_text('def f() -> int:\n    return "no"\n', encoding='utf-8')
    (root / 'pyproject.toml').write_text(
        '[project]\nname = "pkg"\n\n[tool.pyright]\ninclude = ["src"]\nstrict = ["src"]\ntypeCheckingMode = "basic"\n'
        f'\n[tool.dev_lab.typecheck.errors]\n{records}\n',
        encoding='utf-8',
    )


def _text(root: Path) -> str:
    return (root / 'pyproject.toml').read_text(encoding='utf-8')


def test_the_real_checker_judges_each_platform_against_its_own_record(tmp_path: Path) -> None:
    """THE PLANTED CONTROL through pyright itself: each platform's record judges only that platform."""
    assert typecheck.command() is not None, 'pyright is in the `test` extra: python -m dev_lab.dev.dep --sync <tree>'
    _repo(tmp_path, 'linux = { alpha = 1 }\nwindows = { alpha = 7 }')
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == typecheck.CLEAN, out.getvalue()
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='windows') == typecheck.CLEAN, out.getvalue()
    assert 'alpha: 6 below its recorded 7' in out.getvalue()
    assert 'integration lowers it at landing' in out.getvalue()
    assert 'windows = { alpha = 7 }' in _text(tmp_path), 'a judged run never edits the record'
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == typecheck.CLEAN
    assert 'below' not in out.getvalue()
    assert typecheck.check(tmp_path, handle=io.StringIO(), platform='windows', write=True) == typecheck.CLEAN
    assert 'windows = {alpha = 1}' in _text(tmp_path).replace('{ ', '{').replace(' }', '}')
    assert 'linux = {alpha = 1}' in _text(tmp_path).replace('{ ', '{').replace(' }', '}')


def test_write_never_raises_and_touches_only_its_platform(tmp_path: Path) -> None:
    _repo(tmp_path, 'linux = { alpha = 0 }\nwindows = { alpha = 5 }')
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux', write=True) == typecheck.FOUND
    assert 'never raises' in out.getvalue()
    assert 'windows = { alpha = 5 }' in _text(tmp_path)
    assert 'linux = { alpha = 0 }' in _text(tmp_path)


def test_a_platform_without_a_record_is_refused_with_its_door(tmp_path: Path) -> None:
    """A first record is written only through --record-platform, never by --write and never over a record."""
    _repo(tmp_path, 'windows = { alpha = 1 }')
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == typecheck.FOUND
    assert 'no linux record' in out.getvalue()
    assert '--record-platform' in out.getvalue()
    assert typecheck.check(tmp_path, handle=io.StringIO(), platform='linux', write=True) == typecheck.FOUND
    assert 'linux' not in _text(tmp_path)
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='windows', record_platform=True) == typecheck.FOUND
    assert 'already records' in out.getvalue()
    assert typecheck.check(tmp_path, handle=io.StringIO(), platform='linux', record_platform=True) == typecheck.CLEAN
    assert 'linux = {alpha = 1}' in _text(tmp_path).replace('{ ', '{').replace(' }', '}')
    assert typecheck.check(tmp_path, handle=io.StringIO(), platform='linux') == typecheck.CLEAN


def test_a_flat_record_is_refused_as_unkeyed_with_its_door(tmp_path: Path) -> None:
    """EVERY-WALL-TEACHES: the pre-D137 flat record names the nesting to write and the rule's details."""
    _repo(tmp_path, 'alpha = 1')
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == typecheck.ERRORED
    text = out.getvalue()
    assert 'platform -> { owner -> count' in text
    assert 'nest it under the platform it was measured on: linux = { alpha = 1 }' in text
    assert typecheck._DETAILS in text


def test_a_repo_without_the_base_is_not_judged_and_says_so(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[project]\nname = "pkg"\n', encoding='utf-8')
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out) == typecheck.CLEAN
    assert 'not judged' in out.getvalue()


@pytest.mark.parametrize(
    ('stderr', 'cause'),
    [
        ('Config file "pyproject.toml" could not be parsed', 'its configuration'),
        ("'node' is not recognized as an internal or external command", 'its Node.js runtime'),
        ("ModuleNotFoundError: No module named 'nodeenv'", 'an import'),
        ('something else entirely', 'an unclassified crash'),
    ],
)
def test_a_crashed_pyright_shows_its_stderr_cause_and_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stderr: str, cause: str
) -> None:
    """EVERY-WALL-TEACHES: exit 2+ is pyright crashing, never a count -- its own words, a named cause, a door."""
    import subprocess  # noqa: PLC0415

    _repo(tmp_path, 'linux = { alpha = 1 }')
    monkeypatch.setattr(
        typecheck._door,
        'run',
        lambda argv, **_: subprocess.CompletedProcess(argv, 3, stdout='', stderr=f'{stderr}\nsecond line\n'),
    )
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == typecheck.ERRORED
    text = out.getvalue()
    assert 'pyright exited 3' in text
    assert stderr in text
    assert cause in text
    assert 'Door:' in text


def test_a_darwin_only_type_error_is_refused_by_the_verify_lint_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A PR's ``tests/base`` runs on linux alone, so its pyright lint step judges every platform's record.

    PLANTED CONTROL: an error only ``sys.platform == 'darwin'`` reaches passes the linux judgment, and verify's own
    pyright step (its declared module arguments, no flag) refuses it, naming darwin.
    """
    _repo(tmp_path, 'linux = { alpha = 1 }\nwindows = { alpha = 1 }\ndarwin = { alpha = 1 }')
    (tmp_path / 'src/pkg/alpha/mac.py').write_text(
        'import sys\n\nif sys.platform == "darwin":\n    WIDTH: int = "wide"\n', encoding='utf-8'
    )
    assert typecheck.check(tmp_path, handle=io.StringIO(), platform='linux') == typecheck.CLEAN
    [(module, *arguments)] = [step for name, step in LINT_STEPS if name == 'pyright']
    assert module == typecheck.__name__
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    monkeypatch.setattr('sys.stdout', out)
    assert typecheck.main(arguments) == typecheck.FOUND
    assert 'TYPES-RATCHET: 1 darwin refusal(s)' in out.getvalue()
    assert 'alpha: 2 type error(s), above its recorded 1' in out.getvalue()
    assert 'linux type error(s), no owner above its record' in out.getvalue()
    assert 'windows type error(s), no owner above its record' in out.getvalue()


def _clean_report(argv: list[str], **_: object) -> object:
    import subprocess  # noqa: PLC0415

    return subprocess.CompletedProcess(argv, 0, stdout='{"generalDiagnostics": []}', stderr='')


def test_only_the_first_shard_runs_the_all_platform_judgment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ONCE PER PART: the all-platform judgment is a fact about the tree, not about a shard's slice of the tests.

    MEASURED (dev-lab nightly 2026-12-15..17): each of a sharded part's N jobs ran it, and four macOS shards each
    timed it out, so no nightly promoted. PLANTED CONTROL: shard 2/4 runs no pyright and names the shard that does;
    shard 1/4 and an unsharded run judge.
    """
    _repo(tmp_path, 'linux = { alpha = 0 }\nwindows = { alpha = 0 }\ndarwin = { alpha = 0 }')
    monkeypatch.chdir(tmp_path)
    ran: list[list[str]] = []

    def recorded(argv: list[str], **kwargs: object) -> object:
        ran.append(argv)
        return _clean_report(argv, **kwargs)

    monkeypatch.setattr(typecheck._door, 'run', recorded)
    monkeypatch.setattr(typecheck, 'free_memory', lambda: None)  # macOS asks two programs for it
    monkeypatch.setenv('DEV_LAB_SHARD', '2/4')
    out = io.StringIO()
    monkeypatch.setattr('sys.stdout', out)
    assert typecheck.main([]) == typecheck.CLEAN
    assert ran == []
    assert 'shard 1/4' in out.getvalue()
    monkeypatch.setenv('DEV_LAB_SHARD', '1/4')
    assert typecheck.main([]) == typecheck.CLEAN
    assert len(ran) == 3
    monkeypatch.delenv('DEV_LAB_SHARD')
    assert typecheck.main([]) == typecheck.CLEAN
    assert len(ran) == 6


@pytest.mark.parametrize(
    ('memory', 'workers'),
    [(None, 1), (7 * 1024**3, 1), (8 * 1024**3, 2), (16 * 1024**3, 3), (64 * 1024**3, 3)],
)
def test_concurrent_platforms_are_bounded_by_the_free_memory(memory: int | None, workers: int) -> None:
    """Concurrency is what is free now, one run on an unknown host.

    MEASURED: three concurrent pyright runs took ~3 min on a 16 GB runner and each passed 1200 s on a 7 GB macOS one,
    where one alone took ~4 min.
    """
    assert _typecheck_room.platform_workers(memory, 3) == workers


def test_what_other_programs_hold_is_not_free(monkeypatch: pytest.MonkeyPatch) -> None:
    """PLANTED: a 32 GB box with 10 GB free and a 4 GB margin runs one, where its total would have said three."""
    held = SystemMemory(total_bytes=32 * 1024**3, available_bytes=10 * 1024**3)
    monkeypatch.setattr(_typecheck_room, 'system_memory', lambda: held)
    monkeypatch.setattr(_typecheck_room, 'reserve_mem_gb', lambda: 4.0)
    assert _typecheck_room.platform_workers(_typecheck_room.free_memory(), 3) == 1


def test_a_timed_out_pyright_is_refused_with_its_cause_and_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """EVERY-WALL-TEACHES: a pyright past its bound is a named refusal with a door, never a traceback."""
    import subprocess  # noqa: PLC0415

    _repo(tmp_path, 'linux = { alpha = 1 }')

    def stalled(argv: list[str], **_: object) -> object:
        raise subprocess.TimeoutExpired(argv, 1200)

    monkeypatch.setattr(typecheck._door, 'run', stalled)
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == typecheck.ERRORED
    text = out.getvalue()
    assert 'TYPES-RATCHET: pyright did not finish within 1200 s' in text
    assert 'Door:' in text


def test_each_pyright_run_holds_its_memory_on_the_box_while_it_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three runs of 3.8 GB stood on no ledger (2026-12-27), so the box named no holder to the build it refused."""
    _repo(tmp_path, 'linux = { alpha = 1 }')
    held: list[Mapping[str, float]] = []
    seen: list[int] = []

    @contextlib.contextmanager
    def hold(demand: Mapping[str, float], *_a: object, **_k: object) -> Iterator[None]:
        held.append(demand)
        yield
        held.pop()

    def ran(argv: list[str], **_: object) -> object:
        seen.append(len(held))
        assert held[0]['mem_gb'] == _typecheck_room.MEMORY_GB
        return _clean_report(argv)

    monkeypatch.setattr(_typecheck_room, 'UNENFORCED_PLATFORMS', frozenset())
    monkeypatch.setattr(_typecheck_room, 'hold', hold)
    monkeypatch.setattr(typecheck._door, 'run', ran)
    assert typecheck.check(tmp_path, handle=io.StringIO(), platform='linux') == typecheck.CLEAN
    assert seen == [1]
    assert held == [], 'the claim ends with the run'


@pytest.mark.parametrize(
    ('refusal', 'verdict', 'said'),
    [
        (NotAdmitted('not admitted: memory, held by verify:other'), typecheck.ERRORED, 'held by verify:other'),
        (Refused('pyright: larger than this box, refused at once'), typecheck.CLEAN, 'no owner above its record'),
    ],
)
def test_a_box_without_room_is_named_and_one_too_small_still_judges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refusal: Refused, verdict: int, said: str
) -> None:
    """A full box is a refusal naming its holder; a box smaller than one run judges unclaimed, as before."""
    _repo(tmp_path, 'linux = { alpha = 1 }')

    @contextlib.contextmanager
    def hold(*_a: object, **_k: object) -> Iterator[None]:
        raise refusal
        yield

    monkeypatch.setattr(_typecheck_room, 'UNENFORCED_PLATFORMS', frozenset())
    monkeypatch.setattr(_typecheck_room, 'hold', hold)
    monkeypatch.setattr(typecheck._door, 'run', lambda argv, **_: _clean_report(argv))
    out = io.StringIO()
    assert typecheck.check(tmp_path, handle=out, platform='linux') == verdict
    assert said in out.getvalue()
