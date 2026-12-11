"""FAMILY-KEY-DECLARED, the retiring side: :mod:`dev_lab.ops.familykeys`."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.ops.familykeys import required_key_defects

if TYPE_CHECKING:
    from pathlib import Path


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding='utf-8')
    return path


def test_a_family_file_retiring_a_required_key_is_refused_naming_it(tmp_path: Path) -> None:
    """FAMILY-KEY-DECLARED, the retiring side: a key the locked lab-commons still requires stays declared."""
    kept = _write(tmp_path / 'family.toml', '[storage]\nobjects = "r:b"\nobjects_cap = "20 GiB"\n')
    assert required_key_defects(kept) == []
    retired = _write(tmp_path / 'retired.toml', '[storage]\nobjects = "r:b"\n')
    (line,) = required_key_defects(retired)
    assert line.startswith('retired.toml: storage.objects_cap is required by the locked lab-commons')
