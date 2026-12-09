"""learn (torch) hosts are chosen by the box's probed GPU memory, never a declared capability (ruling 2026-12-06)."""

from __future__ import annotations

from pathlib import Path

import pytest
from lab_commons.box import Capacity
from lab_commons.compute.model import Resources, Supply

from dev_lab.dev import forgerounds, gpuneeds, localpart, needs
from dev_lab.ops.configcheck import check_host

#: Each fleet GPU as the box probe floors it (``nvidia-smi`` MiB // 1024): the threshold picks exactly the 16+ GB ones.
FLEET = {'RTX 5080 Laptop': 15, 'RTX PRO 4000 Blackwell': 23, 'RTX A2000 12GB': 11, 'Quadro P400': 1}


def _box(vram: int, **blind: str) -> Capacity:
    seats = {'gpu': 1, 'vram_gb': vram} if vram else {}
    return Capacity(cpu=8.0, mem_bytes=1 << 34, seats=seats, blind=blind)


def test_the_threshold_selects_every_gpu_of_10_gb_or_more() -> None:
    chosen = {host for host, vram in FLEET.items() if gpuneeds.present(_box(vram)) == gpuneeds.NEEDS}
    assert chosen == {'RTX 5080 Laptop', 'RTX PRO 4000 Blackwell', 'RTX A2000 12GB'}


def test_a_failing_host_names_its_reading_and_door() -> None:
    why = gpuneeds.shortfall(_box(1))
    assert why is not None
    assert 'vram_gb 1' in why
    assert f'vram_gb >= {gpuneeds.MIN_VRAM_GB}' in why
    assert 'push' in why
    blind = gpuneeds.shortfall(_box(0, gpu='nvidia: nvidia-smi not found'))
    assert blind is not None
    assert 'nvidia-smi not found' in blind


def test_presences_are_card_rows_with_the_reading() -> None:
    rows = gpuneeds.presences(lambda: _box(23))
    assert set(rows) == {'learn'}
    assert all(one.present for one in rows.values())
    assert not any(one.present for one in gpuneeds.presences(lambda: _box(1)).values())
    assert 'vram_gb 23' in rows['learn'].row()['evidence'][0]['value']


def test_a_declared_learn_or_symbolic_capability_is_refused() -> None:
    assert gpuneeds.declared_defects({'jmag': {'seats': 4}}) == []
    found = gpuneeds.declared_defects({'learn': {}, 'symbolic': {}, 'jmag': {}})
    assert len(found) == 2
    assert all('delete the row' in line for line in found)
    assert 'vram_gb' in found[0]  # learn is GPU-probed; symbolic needs no host at all


def test_configcheck_refuses_a_declared_learn_capability(tmp_path: Path) -> None:
    host = tmp_path / 'G.toml'
    host.write_text('[dev]\nos = "windows"\n\n[capabilities.learn]\n', encoding='utf-8')
    assert [line for line in check_host(host) if '[capabilities.learn] is retired' in line]


def test_a_round_supplies_the_needs_only_on_a_qualifying_box(monkeypatch: pytest.MonkeyPatch) -> None:
    class Engine:
        def available(self, _scope: str) -> Supply:
            return Supply('box', Resources({'cpu': 8.0, 'mem_gb': 16.0}))

    monkeypatch.setattr(forgerounds, 'box_engine', lambda **_k: Engine())
    monkeypatch.setattr(forgerounds, 'cached', dict)
    for vram, want in ((23, gpuneeds.NEEDS), (1, frozenset())):
        supply = forgerounds.supply_now((), name='h', standing=None, capacity=lambda v=vram: _box(v))
        assert supply.present & gpuneeds.NEEDS == want
        assert {'cpu', 'mem_gb'} <= supply.present


def test_the_local_host_presents_the_needs_by_its_gpu(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(localpart, 'section', lambda _name: {})
    monkeypatch.setattr(localpart, 'refresh', lambda _versions: {})
    for vram, want in ((15, gpuneeds.NEEDS), (1, frozenset())):
        monkeypatch.setattr(localpart, 'Capacity', type('C', (), {'read': staticmethod(lambda v=vram: _box(v))}))
        assert localpart.present_here(tmp_path) & gpuneeds.NEEDS == want


def test_a_learn_marked_test_on_a_small_gpu_names_the_reading(tmp_path: Path) -> None:
    host = needs.Host('windows', lambda _t: True, lambda _d: True, gpu=lambda: _box(1))
    why = host.missing(needs.Need('gpu', 'learn'), root=tmp_path)
    assert why is not None
    assert 'vram_gb 1' in why
    assert (
        needs.Host('windows', lambda _t: True, lambda _d: True, gpu=lambda: _box(23)).missing(
            needs.Need('gpu', 'learn'), root=tmp_path
        )
        is None
    )


def test_a_bare_learn_marker_is_a_gpu_need(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[tool.lab_commons.tests]\nresources = ["learn"]\n', encoding='utf-8')
    assert needs._marker_need('learn', tmp_path) == needs.Need('gpu', 'learn')
    assert needs.Need('gpu', 'learn').marker == 'learn'
