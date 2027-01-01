"""What a vendor program computed is held apart before anything of its run goes (integrator D292)."""

from __future__ import annotations

import json
import tarfile
from pathlib import Path

import pytest

from dev_lab.dev._accountruns import held_for_kit, vendor_results
from dev_lab.dev._retention_paths import Doomed, remove
from dev_lab.dev._retention_vendor import HELD, PACKED, hold, vendor_computed
from dev_lab.dev.retentionplan import runs

VENDOR, OWN = 'aa/v1', 'bb/n1'


def _run(root: Path) -> Path:
    """A run whose tree stores one result of a vendor program and one of this family's own code."""
    run = root / 'runs' / ('c' * 40)
    for name, program in ((VENDOR, 'femsolver'), (OWN, None)):
        one = run / 'tree' / 'output' / 'store' / name
        one.mkdir(parents=True)
        record = {'unit_hash': name, **({'program': program} if program else {})}
        (one / 'record.json').write_text(json.dumps(record), encoding='utf-8')
        (one / 'field.npz').write_bytes(name.encode())
    (run / 'base').mkdir()
    (run / 'base' / 'state.json').write_text('{}', encoding='utf-8')
    return run


def _names(tar: Path) -> set[str]:
    with tarfile.open(tar) as held:
        return {one.name for one in held if one.isfile()}


KEPT = {f'tree/output/store/{VENDOR}/{name}' for name in ('record.json', 'field.npz')}


@pytest.mark.parametrize('goes', ['tree', 'tree/output', '.'])
def test_a_tree_goes_and_its_vendor_results_alone_stay(tmp_path: Path, goes: str) -> None:
    run = _run(tmp_path)
    remove(Doomed(run / goes, 'tree-not-in-flight'))
    assert _names(run / HELD) == KEPT
    assert not (run / 'tree' / 'output').exists()


def test_a_pack_goes_and_its_vendor_results_alone_stay(tmp_path: Path) -> None:
    """Packed first, then deleted: held once at the pack, and not written a second time from the pack."""
    run = _run(tmp_path)
    remove(Doomed(run / 'tree', 'tree-packed', pack=True))
    assert _names(run / HELD) == KEPT
    written = (run / HELD).stat().st_mtime_ns
    remove(Doomed(run / PACKED, 'tree-not-in-flight'))
    assert not (run / PACKED).exists()
    assert _names(run / HELD) == KEPT
    assert (run / HELD).stat().st_mtime_ns == written


def test_a_pack_an_older_kit_wrote_with_its_results_gives_them_up_whole(tmp_path: Path) -> None:
    run = _run(tmp_path)
    with tarfile.open(run / PACKED, 'w') as tar:
        tar.add(run / 'tree', arcname='tree')
    remove(Doomed(run / 'tree' / 'output', 'build-cache-finished'))
    (run / HELD).unlink()
    remove(Doomed(run / PACKED, 'pack-slimmed', slim=True))
    assert _names(run / HELD) == KEPT
    with tarfile.open(run / HELD) as held:
        field = held.extractfile(f'tree/output/store/{VENDOR}/field.npz')
        assert field is not None
        assert field.read() == VENDOR.encode()


def test_a_run_without_a_vendor_result_leaves_nothing_behind(tmp_path: Path) -> None:
    """PLANTED CONTROL: the family's own result is made again, so it is neither named nor held."""
    run = _run(tmp_path)
    (run / 'tree' / 'output' / 'store' / VENDOR / 'record.json').unlink()
    assert vendor_computed(run / 'tree') == []
    assert hold(run / 'tree') == 0
    remove(Doomed(run, 'run-repo-retired'))
    assert not run.exists()


def test_what_is_held_is_no_part_of_a_run(tmp_path: Path) -> None:
    """Every rule that deletes a run deletes its parts: a run of held results alone is none."""
    run = _run(tmp_path)
    remove(Doomed(run, 'run-repo-retired'))
    assert [one.name for one in run.iterdir()] == [HELD]
    assert runs(tmp_path) == []


def test_the_streamed_sweep_leaves_a_tree_with_a_vendor_result_to_the_kit(tmp_path: Path) -> None:
    store = _run(tmp_path) / 'tree' / 'output' / 'store'
    assert vendor_results(store) == [store / 'aa' / 'v1']
    tree = store.parents[1]
    assert all(held_for_kit(one, tree) for one in (tree, tree / 'output'))
    assert not held_for_kit(tree / 'rust' / 'target', tree), 'PLANTED CONTROL: a build holds no result'
