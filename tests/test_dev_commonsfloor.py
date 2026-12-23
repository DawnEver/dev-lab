"""COMMONS-BELOW-FLOOR: a missing lab_commons module names the heal; any other import failure passes through."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from _venv_fake import uv_child
from lab_commons.storage import StorageError

from dev_lab.dev import _dep_project, commonsfloor, dep
from dev_lab.dev._deny_rows import NETWORK_VERB_PATTERN
from dev_lab.dev._dep_project import own_interpreter
from dev_lab.dev.commonsfloor import RULE, CommonsBelowFloor, importing
from dev_lab.dev.lockcheck import uv_version
from dev_lab.dev.venvpath import VENV_LAYOUTS

ROOT = Path(__file__).resolve().parents[1]


def _missing(name: str) -> None:
    said = f"No module named '{name}'"
    raise ModuleNotFoundError(said, name=name)


def _import_under_guard(root: Path, name: str) -> None:
    with importing(root):
        _missing(name)


def test_a_missing_lab_commons_module_names_the_heal(tmp_path: Path) -> None:
    with pytest.raises(CommonsBelowFloor) as refused:
        _import_under_guard(tmp_path, 'lab_commons.storage')
    message = str(refused.value)
    assert RULE in message
    assert 'lab_commons.storage' in message
    assert f'--lock-upgrade {tmp_path} --upgrade-package lab-commons' in message


def test_an_overlay_whose_lender_is_gone_names_the_lender_and_the_bootstrap_door(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live 2026-12-17: a borrowed env's lender was removed; verify died on a bare ``No module named 'lab_commons'``.

    PLANTED CONTROL: the same overlay while its lender stands meets the floor's own heal, no lender named.
    """
    tree = tmp_path / 'borrower'
    overlay = tree / '.venvs' / 'k-2'
    overlay.mkdir(parents=True)
    lent = tmp_path / 'lender' / '.venvs' / 'k-1'
    (overlay / 'borrowed-env.txt').write_text(str(lent), encoding='utf-8')
    monkeypatch.setattr(sys, 'prefix', str(overlay))
    with pytest.raises(CommonsBelowFloor) as refused:
        _import_under_guard(tree, 'lab_commons')
    message = str(refused.value)
    assert RULE in message
    assert f'borrowing {lent}, which is gone' in message, message
    assert message.endswith(f'-m dev_lab.dev.dep --bootstrap {tree}'), message
    lent.mkdir(parents=True)
    with pytest.raises(CommonsBelowFloor) as floor:
        _import_under_guard(tree, 'lab_commons')
    assert 'gone' not in str(floor.value)


def test_any_other_missing_module_is_not_reworded(tmp_path: Path) -> None:
    """Planted control: the wall speaks only for lab-commons; an unrelated missing module keeps its own error."""
    with pytest.raises(ModuleNotFoundError) as raised:
        _import_under_guard(tmp_path, 'numpy')
    assert not isinstance(raised.value, CommonsBelowFloor)


def test_the_floor_carries_lab_commons_storage() -> None:
    """dev-lab imports lab_commons.storage at load, so its floor is at least the first lab-commons carrying it."""
    manifest = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    (requirement,) = (dep for dep in manifest['project']['dependencies'] if dep.startswith('lab-commons'))
    floor = re.search(r'>=0\.3\.1\.dev(\d+)', requirement)
    assert floor is not None, requirement
    assert int(floor.group(1)) >= 1579, requirement


def test_the_floor_carries_the_run_spec_entry_and_items() -> None:
    """The cluster submits the cargo part as ``RunSpec(entry=, items=)`` (:func:`dev_lab.dev.forgeslurm.entry_of`).

    lab-commons pr/toolchain/arch-part-entry (0.3.1.dev1822) added both fields. A relock moving dev-lab alone left a
    consumer on dev1818 (2026-11-28), where that call raises: the floor names the first lab-commons it works on.
    """
    manifest = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    (requirement,) = (dep for dep in manifest['project']['dependencies'] if dep.startswith('lab-commons'))
    floor = re.search(r'>=0\.3\.1\.dev(\d+)', requirement)
    assert floor is not None, requirement
    assert int(floor.group(1)) >= 1822, requirement


def test_the_named_heal_runs_from_a_foreign_kit_against_a_skewed_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The heal COMMONS-BELOW-FLOOR names is not itself a wall: SYNC-OWNS-ITS-ENV admits a foreign INVOKER.

    The skewed checkout keeps its own (broken) environment; the healthy kit that runs the door is another
    checkout's. The lock and the sync after it run under the TARGET's own interpreter, never the invoker's.
    """
    monkeypatch.setattr(_dep_project, 'own_interpreter', own_interpreter)  # the real guard, not conftest's stand-in
    root = tmp_path / 'skewed'
    root.mkdir()
    (root / 'pyproject.toml').write_text('[project]\nname="skewed"\nversion="0"\n', encoding='utf-8')
    own = root.joinpath('.venv', *VENV_LAYOUTS[os.name][1:])
    own.parent.mkdir(parents=True)
    own.write_text('the skewed kit', encoding='utf-8')
    healthy = tmp_path / 'healthy' / '.venv' / 'python'
    healthy.parent.mkdir(parents=True)
    healthy.write_text('a healthy dev-lab', encoding='utf-8')
    monkeypatch.setattr(sys, 'executable', str(healthy))
    monkeypatch.setattr(_dep_project, 'installed_uv_version', lambda _uv: uv_version())
    # The target snapshot reads the env key with the standard library alone (dep._snapshot), so a skewed kit
    # answers it; the stub stands in for running the target's real interpreter.
    monkeypatch.setattr(dep, '_snapshot', lambda python: (str(Path(python or '').parent.parent), 'key'))
    calls: list[tuple[str, ...]] = []

    def run(command, **kwargs: object) -> SimpleNamespace:
        calls.append(tuple(str(part) for part in command))
        return uv_child([str(part) for part in command], kwargs)

    assert dep.main(['--lock-upgrade', str(root), '--upgrade-package', 'lab-commons'], cwd=tmp_path, run=run) == 0
    (lock,) = [call for call in calls if call[1:2] == ('lock',)]
    assert lock[2:4] == ('--upgrade-package', 'lab-commons')
    assert lock[lock.index('--python') + 1] == str(own)
    assert all(str(healthy) not in call for call in calls if call[1:2] in {('lock',), ('sync',)})


def _older_commons(tmp_path: Path) -> Path:
    """A fake lab-commons 0.0.1 shadowing the real one: a package without ``extras`` (or any submodule)."""
    site = tmp_path / 'site'
    (site / 'lab_commons').mkdir(parents=True)
    (site / 'lab_commons' / '__init__.py').write_text('', encoding='utf-8')
    info = site / 'lab_commons-0.0.1.dist-info'
    info.mkdir()
    (info / 'METADATA').write_text('Metadata-Version: 2.1\nName: lab-commons\nVersion: 0.0.1\n', encoding='utf-8')
    return site


def _dep_entry(site: Path | None) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, [str(site) if site else '', str(ROOT / 'src')]))}
    command = [sys.executable, '-m', 'dev_lab.dev.dep', '--help']
    return subprocess.run(command, capture_output=True, text=True, encoding='utf-8', env=env, cwd=ROOT, check=False)


def test_a_venv_behind_its_checkout_is_refused_with_the_sync_door(tmp_path: Path) -> None:
    """The 2026-11-22 wall: an older installed lab-commons makes the dep entry exit 2 naming the dep sync door.

    The door is ``dep --root <checkout> --sync`` run by ANOTHER interpreter: this one is below the floor, so its own
    ``dep`` is refused the same way, and a raw ``uv sync`` is refused by NETWORK-VERB.
    """
    ran = _dep_entry(_older_commons(tmp_path))
    assert ran.returncode == 2, ran.stderr
    assert 'Traceback' not in ran.stderr
    assert 'holds lab_commons 0.0.1, older than its code needs' in ran.stderr
    assert f'-m dev_lab.dev.dep --root {ROOT} --sync' in ran.stderr
    assert re.search(NETWORK_VERB_PATTERN, ran.stderr) is None, ran.stderr


def test_the_sync_door_stays_shut_on_a_current_venv() -> None:
    """Planted control: the same entry against the venv's own lab-commons is not refused."""
    ran = _dep_entry(None)
    assert ran.returncode == 0, ran.stderr
    assert RULE not in ran.stderr


def test_a_missing_name_in_lab_commons_is_walled_like_a_missing_module(tmp_path: Path) -> None:
    """``from lab_commons import extras`` fails as ImportError (not ModuleNotFoundError); the wall still speaks."""
    said = "cannot import name 'extras' from 'lab_commons'"
    with pytest.raises(CommonsBelowFloor) as refused, importing(tmp_path):
        raise ImportError(said, name='lab_commons')
    assert "cannot import name 'extras'" in str(refused.value)


def test_every_door_the_wall_names_passes_the_network_verb_guard(tmp_path: Path) -> None:
    """A remedy the NETWORK-VERB guard refuses is a wall with no door (2026-11-26): none of ours matches it."""
    doors = (commonsfloor.sync_door(tmp_path), commonsfloor.heal(tmp_path))
    for door in doors:
        assert re.search(NETWORK_VERB_PATTERN, door) is None, door


def test_the_guard_would_refuse_the_door_this_wall_used_to_name() -> None:
    """Planted control: the old remedy ``uv sync --frozen`` IS refused, so the check above can say no."""
    assert re.search(NETWORK_VERB_PATTERN, 'run `uv sync --frozen` in /x, then this again') is not None


def test_the_door_is_run_by_the_first_other_interpreter_that_passes_the_floor(tmp_path: Path) -> None:
    """Derived, not hard-coded: this kit is skipped, a candidate below the floor too, the first passing one named."""
    own, stale, healthy = (tmp_path / name for name in ('own', 'stale', 'healthy'))
    passing = {healthy}
    chosen = commonsfloor.healthy_interpreter([own, stale, healthy], passes=passing.__contains__, own=own)
    assert chosen == str(healthy)


def test_with_no_passing_interpreter_the_door_says_what_it_needs(tmp_path: Path) -> None:
    """Planted control: no candidate passes, so the door names the interpreter it needs instead of a wrong path."""
    chosen = commonsfloor.healthy_interpreter([tmp_path / 'stale'], passes=lambda _python: False, own=None)
    assert chosen == commonsfloor.ANY_HEALTHY


def test_a_kit_whose_lab_commons_predates_the_family_file_refuses_with_the_runnable_bootstrap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Incident 2026-11-30: ``dep --bootstrap .`` from an older venv died on a bare StorageError.

    ``the family file: [storage] runs is not a storage key; allowed: ['remotes']`` -- a traceback, no cause, no door.
    """
    said = "the family file: [storage] runs is not a storage key; allowed: ['remotes']"

    def old_schema(*_a: object, **_k: object) -> int:
        raise StorageError(said)

    healthy = tmp_path / 'sibling' / 'python.exe'
    monkeypatch.setattr(dep._dep_project, 'target_or_refused', lambda *_a: tmp_path)
    monkeypatch.setattr(dep, '_run', old_schema)
    monkeypatch.setattr(commonsfloor, '_sibling_interpreters', lambda _root: [healthy])
    monkeypatch.setattr(commonsfloor, '_reads_family', lambda python: python == healthy)
    assert dep.main(['--bootstrap', str(tmp_path), '--dry-run']) == 2
    out = capsys.readouterr()
    text = out.out + out.err
    assert RULE in text
    assert said in text, "lab-commons' own words are the cause"
    assert 'predates the family' in text
    assert f'{healthy} -m dev_lab.dev.dep --bootstrap {tmp_path}' in text, 'the door is runnable, its path named'
