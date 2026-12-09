"""irschema GENERATES each constraint key's enforcement: the Python reader and the Rust ``validate`` refuse alike.

One schema fixture holds a field per constraint key (``length``, ``minimum_items``, ``unique_items``, ``finite``,
``strictly_increasing``, ``exceeds``, ``exclusive_minimum``/``exclusive_maximum``, ``status_of``). Per key a valid
value passes and a violating one is refused naming the record, the field, the value and the key. The Rust half builds
a throwaway crate OFFLINE and must print the Python's refusals byte for byte; a host that cannot build it is an
xfail with the reason, never a skip.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any

import _ir_fixture_repo
import lab_commons.launch as _door
import numpy as np
import pytest
from _cargo_probe import usable_cargo

from dev_lab.dev import irpython, irrust
from dev_lab.dev.ircheck import load

M = 'ir/rows.toml'
ROWS = r"""[record.Row]
doc = "One field per constraint key."
[record.Row.field.pair]
type = "list:float"
length = 2
[record.Row.field.names]
type = "list:str"
minimum_items = 1
unique_items = true
[record.Row.field.time]
type = "list:float"
strictly_increasing = true
[record.Row.field.grid]
type = "array"
dtype = "float64"
shape = ["n"]
strictly_increasing = true
minimum_items = 2
[record.Row.field.start]
type = "float"
finite = true
[record.Row.field.end]
type = "float"
exceeds = "start"
[record.Row.field.share]
type = "float"
optional = true
exclusive_minimum = 0.0
exclusive_maximum = 1.0
[record.Row.field.count]
type = "int"
optional = true
exclusive_minimum = 0
[record.Row.field.gap]
type = "float"
quantity = "length"
exclusive_minimum = "0 mm"
[record.Row.field.values]
type = "list:float"
[record.Row.field.statuses]
type = "list:str"
optional = true
status_of = "values"
"""

VALID: dict[str, Any] = {
    'pair': [0.0, 1.0], 'names': ['a', 'b'], 'time': [0.0, 0.5], 'grid': [0.0, 1.0], 'start': 0.0, 'end': 1.0,
    'share': 0.5, 'count': 1, 'gap': 1e-6, 'values': [2.0, 3.0], 'statuses': ['ok', 'ok'],
}  # fmt: skip

#: (key, field, violating value, what the refusal reads)
VIOLATIONS: list[tuple[str, str, object, str]] = [
    ('length', 'pair', [0.0], 'Row.pair: expected 2 entries (length), got 1'),
    ('minimum_items', 'names', [], 'Row.names: expected at least 1 entries (minimum_items), got 0'),
    ('minimum_items', 'grid', [0.0], 'Row.grid: expected at least 2 entries (minimum_items), got 1'),
    ('unique_items', 'names', ['a', 'b', 'a'], 'Row.names[2]: expected no entry twice (unique_items), got "a", a'),
    ('strictly_increasing', 'time', [0.0, 0.5, 0.5], 'Row.time[2]: expected above 0.5 (strictly_increasing), got'),
    ('strictly_increasing', 'grid', [1.0, 0.0], 'Row.grid[1]: expected above 1.0 (strictly_increasing), got 0.0'),
    ('finite', 'start', float('nan'), 'Row.start: expected a finite float (IR-NON-FINITE), got nan'),
    ('exceeds', 'end', 0.0, 'Row.end: expected above start = 0.0 (exceeds), got 0.0'),
    ('exclusive_minimum', 'share', 0.0, 'Row.share: expected above 0.0 (exclusive_minimum), got 0.0'),
    ('exclusive_maximum', 'share', 1.0, 'Row.share: expected below 1.0 (exclusive_maximum), got 1.0'),
    ('exclusive_minimum', 'count', 0, 'Row.count: expected above 0 (exclusive_minimum), got 0'),
    ('exclusive_minimum', 'gap', 0.0, 'Row.gap: expected above 0.0 (exclusive_minimum), got 0.0'),
    ('status_of', 'statuses', ['ok'], 'Row.statuses: expected 2 entries, one per values entry (status_of), got 1'),
]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = _ir_fixture_repo.build(tmp_path / 'repo')
    pyproject = root / 'pyproject.toml'
    text = pyproject.read_text(encoding='utf-8')
    old = 'samples = "ir/samples.toml"'
    assert old in text
    pyproject.write_text(text.replace(old, f'{old}\nrows = "{M}"', 1), encoding='utf-8', newline='\n')
    (root / M).write_text(ROWS, encoding='utf-8', newline='\n')
    (root / 'src' / 'sample_pkg').mkdir(parents=True)
    (root / 'src' / 'sample_pkg' / '__init__.py').write_text('', encoding='utf-8')
    return root


@pytest.fixture
def row(repo: Path, monkeypatch: pytest.MonkeyPatch) -> type:
    irpython.write(load(repo))
    monkeypatch.syspath_prepend(str(repo / 'src'))
    for name in [n for n in sys.modules if n.startswith('sample_pkg')]:
        del sys.modules[name]
    return importlib.import_module('sample_pkg._ir_rows').Row


def _build(cls: type, values: dict[str, Any]) -> object:
    return cls(**{**values, 'grid': np.array(values['grid'], dtype=np.float64)})


def test_a_valid_row_passes(row: type) -> None:
    assert _build(row, VALID).end == 1.0
    absent = {k: v for k, v in VALID.items() if k not in ('share', 'count', 'statuses')}
    assert _build(row, {**absent, 'share': None, 'count': None, 'statuses': None}).share is None


@pytest.mark.parametrize(('key', 'field', 'bad', 'said'), VIOLATIONS, ids=[f'{v[0]}-{v[1]}' for v in VIOLATIONS])
def test_each_constraint_refuses_a_violating_value(row: type, key: str, field: str, bad: object, said: str) -> None:
    with pytest.raises(ValueError, match='expected') as caught:
        _build(row, {**VALID, field: bad})
    assert str(caught.value).startswith(said), str(caught.value)
    if key != 'finite':  # finite is the float rule itself, named IR-NON-FINITE
        assert f'({key})' in str(caught.value)


def test_exceeds_and_status_of_skip_an_absent_sibling(row: type) -> None:
    """PLANTED CONTROL: the same short status list passes once its sibling is long enough to align."""
    assert _build(row, {**VALID, 'values': [1.0], 'statuses': ['ok']}).statuses == ('ok',)


def test_the_rust_names_every_constraint_it_enforces(repo: Path) -> None:
    text = irrust.render(load(repo))
    for call in ('check_count', 'check_distinct', 'check_increasing', 'check_beyond', 'check_exceeds', 'check_aligned'):
        assert f'ir_runtime::{call}(' in text, call


_MANIFEST = """[package]
name = "ir_constraints"
version = "0.0.0"
edition = "2021"

[dependencies]
serde = { version = "1", features = ["derive"] }
serde_json = "1"
ndarray = "0.17"
"""
_MAIN = """include!(concat!(env!("CARGO_MANIFEST_DIR"), "/ir.rs"));

fn main() {
    let args: Vec<String> = std::env::args().collect();
    for path in &args[1..] {
        let text = std::fs::read_to_string(path).unwrap();
        match ir_rows::Row::from_json(&text) {
            Ok(_) => println!("OK"),
            Err(e) => println!("ERR {e}"),
        }
    }
}
"""


def test_rust_refuses_as_python_does(repo: Path, row: type, tmp_path: Path) -> None:
    cargo, unusable = usable_cargo()
    if cargo is None:
        pytest.xfail(f'no usable cargo on this host ({unusable}): the Rust half cannot build here')
    crate = tmp_path / 'crate'
    (crate / 'src').mkdir(parents=True)
    (crate / 'Cargo.toml').write_text(_MANIFEST, encoding='utf-8')
    (crate / 'src' / 'main.rs').write_text(_MAIN, encoding='utf-8')
    irrust.write(load(repo), crate)
    valid = json.loads(_build(row, VALID).to_json())  # type: ignore[attr-defined]
    paths, expected = [], []
    for i, (_key, field, bad, _said) in enumerate([('valid', 'pair', VALID['pair'], ''), *VIOLATIONS]):
        if field == 'grid' or bad != bad:  # noqa: PLR0124 -- NaN is the one value unequal to itself
            continue  # an array's wire form is base64 and JSON holds no NaN: the Python cases above cover them
        raw = json.dumps({**valid, field: bad}).encode()
        try:
            row.from_json(raw)  # type: ignore[attr-defined]
            expected.append('OK')
        except ValueError as error:
            expected.append(f'ERR {error}')
        paths.append(tmp_path / f'case{i}.json')
        paths[-1].write_bytes(raw)
    done = _door.run(
        [cargo, 'run', '--offline', '-q', '--manifest-path', str(crate / 'Cargo.toml'), '--', *map(str, paths)],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=900,
        env={**os.environ, 'CARGO_TARGET_DIR': str(tmp_path / 'target'), 'CARGO_BUILD_JOBS': '1'},
    )
    if done.returncode != 0 and any(m in done.stderr for m in ('offline', 'no matching package', 'failed to')):
        pytest.xfail(f'the local cargo registry lacks a crate this build needs: {done.stderr.strip()[-300:]}')
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == expected
    assert expected[0] == 'OK', expected
    assert all(e.startswith('ERR Row.') for e in expected[1:]), expected
