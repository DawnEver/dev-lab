"""The notice door normalizes licenses, refuses an unknown one by name, and takes the product only as data."""

from __future__ import annotations

import json
import sys
from functools import partial
from typing import TYPE_CHECKING

import pytest

from dev_lab.dev import _notices_npm, notices
from dev_lab.dev.notices import UNKNOWN, NoticeData, UnknownLicense, normalize_license, notice_data, refuse_unknown

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ('raw', 'spdx'),
    [
        ('MIT License', 'MIT'),
        ('License :: OSI Approved :: BSD License', 'BSD-3-Clause'),
        ('(MIT OR Apache-2.0) AND Unicode-3.0', '(MIT OR Apache-2.0) AND Unicode-3.0'),
        ('Apache-2.0', 'Apache-2.0'),
        ('MIT/Apache-2.0', 'MIT OR Apache-2.0'),
        ('Copyright (c) 2020 someone\nPermission is hereby granted', UNKNOWN),
        ('Dual License', UNKNOWN),
        ('', UNKNOWN),
    ],
)
def test_a_raw_license_normalizes_to_spdx_or_unknown(raw: str, spdx: str) -> None:
    assert normalize_license('pkg', raw, overrides={}) == spdx


def test_an_override_outranks_the_metadata() -> None:
    assert normalize_license('pkg', 'Dual License', overrides={'pkg': 'MIT'}) == 'MIT'


def test_an_unknown_license_is_refused_by_name_and_a_known_set_is_not() -> None:
    refuse_unknown([{'name': 'a', 'license': 'MIT'}])
    with pytest.raises(UnknownLicense, match='b, c'):
        refuse_unknown(
            [{'name': 'c', 'license': UNKNOWN}, {'name': 'a', 'license': 'MIT'}, {'name': 'b', 'license': UNKNOWN}]
        )


def test_the_product_is_data_and_its_absence_names_the_table(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text('[project]\nname = "x"\n', encoding='utf-8')
    with pytest.raises(ValueError, match=r'\[tool.dev_lab.notices\]'):
        notice_data(tmp_path)
    (tmp_path / 'pyproject.toml').write_text(
        '[tool.dev_lab.notices]\nentity = "Org"\nproduct = "P"\nin_tree = ["p"]\n'
        '[tool.dev_lab.notices.overrides]\nq = "MIT"\n',
        encoding='utf-8',
    )
    assert notice_data(tmp_path) == NoticeData(
        entity='Org', product='P', in_tree=frozenset({'p'}), overrides={'q': 'MIT'}
    )


def test_the_notice_lists_third_parties_and_never_the_product(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / 'pyproject.toml').write_text('[project]\nname = "p"\n', encoding='utf-8')
    rows = [{'name': 'numpy', 'version': '2.0', 'license': 'BSD-3-Clause', 'url': 'u'}]
    monkeypatch.setattr(notices, 'python_packages', lambda **_: rows)
    monkeypatch.setattr(notices, 'git_sources', lambda _declared: {})
    data = NoticeData(entity='Org', product='P', in_tree=frozenset({'p'}))
    notice = notices.build_notices(tmp_path, tmp_path / 'out', data)
    text = notice.read_text(encoding='utf-8')
    assert '| numpy | 2.0 | BSD-3-Clause | u |' in text
    assert 'P is © Org' in text
    assert (tmp_path / 'out' / 'index.html').is_file()


def _package(where: Path, manifest: dict, files: dict[str, str] | None = None) -> None:
    where.mkdir(parents=True)
    (where / 'package.json').write_text(json.dumps(manifest), encoding='utf-8')
    for name, text in (files or {}).items():
        (where / name).write_text(text, encoding='utf-8')


def _pnpm_tree(root: Path) -> None:
    """A pnpm layout: root links to .pnpm stores; apache depends on mit; a dev dependency beside them."""
    _package(
        root,
        {'name': 'gui', 'dependencies': {'apache': '1.0.0'}, 'devDependencies': {'devonly': '3.0.0'}},
    )
    store = root / 'node_modules' / '.pnpm'
    _package(
        store / 'apache@1.0.0' / 'node_modules' / 'apache',
        {'name': 'apache', 'version': '1.0.0', 'license': 'Apache-2.0', 'dependencies': {'mit': '2.0.0'}},
        {'LICENSE': 'Apache License 2.0 text', 'NOTICE': 'Apache notice: Copyright Apache Authors'},
    )
    _package(store / 'mit@2.0.0' / 'node_modules' / 'mit', {'name': 'mit', 'version': '2.0.0', 'license': 'MIT'})
    _package(
        store / 'devonly@3.0.0' / 'node_modules' / 'devonly',
        {'name': 'devonly', 'version': '3.0.0', 'license': 'MIT'},
    )
    # pnpm's links: the root sees its direct deps; mit is apache's sibling inside apache's store entry.
    _link(store / 'apache@1.0.0' / 'node_modules' / 'apache', root / 'node_modules' / 'apache')
    _link(store / 'devonly@3.0.0' / 'node_modules' / 'devonly', root / 'node_modules' / 'devonly')
    _link(store / 'mit@2.0.0' / 'node_modules' / 'mit', store / 'apache@1.0.0' / 'node_modules' / 'mit')


def _link(target: Path, link: Path) -> None:
    """A directory link as pnpm makes one: a symlink, or a junction where symlinks need privilege."""
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if sys.platform != 'win32':  # only Windows refuses an unprivileged symlink; elsewhere the error is real
            raise
        import _winapi  # noqa: PLC0415 -- Windows only, where an unprivileged symlink fails

        _winapi.CreateJunction(str(target), str(link))


_NORMALIZE = partial(normalize_license, overrides={})


def test_npm_production_closure_carries_texts_and_excludes_dev(tmp_path: Path) -> None:
    _pnpm_tree(tmp_path / 'gui')
    rows, skipped = _notices_npm.npm_packages(tmp_path / 'gui', normalize=_NORMALIZE)
    assert skipped == []
    by_name = {pkg.name: pkg for pkg in rows}
    assert set(by_name) == {'apache', 'mit'}
    assert by_name['apache'].license == 'Apache-2.0'
    assert by_name['apache'].texts == {
        'LICENSE': 'Apache License 2.0 text',
        'NOTICE': 'Apache notice: Copyright Apache Authors',
    }
    assert by_name['mit'].texts == {}


def test_a_root_without_node_modules_is_skipped_and_named(tmp_path: Path) -> None:
    _package(tmp_path / 'gui', {'name': 'gui', 'dependencies': {'x': '1'}})
    rows, skipped = _notices_npm.npm_packages(tmp_path / 'gui', normalize=_NORMALIZE)
    assert rows == []
    assert len(skipped) == 1
    assert 'no node_modules' in skipped[0]


def test_the_notice_carries_npm_rows_and_their_notice_texts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / 'pyproject.toml').write_text(
        '[project]\nname = "p"\n[tool.dev_lab.notices]\nentity = "Org"\nproduct = "P"\nnpm_roots = ["gui", "absent"]\n',
        encoding='utf-8',
    )
    _pnpm_tree(tmp_path / 'gui')
    _package(tmp_path / 'absent', {'name': 'absent'})
    monkeypatch.setattr(notices, 'python_packages', lambda **_: [])
    monkeypatch.setattr(notices, 'git_sources', lambda _declared: {})
    data = notice_data(tmp_path)
    assert data.npm_roots == ('gui', 'absent')
    text = notices.notices_markdown(tmp_path, data)
    assert '| apache | 1.0.0 | Apache-2.0 | https://www.npmjs.com/package/apache |' in text
    assert '| mit | 2.0.0 | MIT |' in text
    assert 'devonly' not in text
    assert 'Apache notice: Copyright Apache Authors' in text
    assert 'absent: no node_modules' in text
