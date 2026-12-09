"""A process keeps the environment it started in (user ruling 2026-12-09).

``.venv`` links to an immutable ``.venvs/<name>``; a process started through the link resolves it ONCE, when
``dev_lab`` is first imported, so a later swap (:func:`dev_lab.dev.venvpointer.swap`) never serves it a lazy import
from the new environment.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import dev_lab
from dev_lab.dev import venvpointer

#: A reader started "through" *link*: its prefix and one site directory run through the link, as a
#: ``.venv/Scripts/python.exe`` launch has them; it imports ``dev_lab`` (the pin), then imports ``probe`` on demand.
READER = """
import sys
link = sys.argv[1]
sys.prefix = sys.exec_prefix = link
sys.path.insert(0, link + '/site')
if sys.argv[2] == 'pin':
    import dev_lab
print('ready', flush=True)
sys.stdin.readline()
import probe
print(probe.WHO, flush=True)
"""


def _env(root: Path, name: str) -> Path:
    env = root / venvpointer.HOME / name
    (env / 'site').mkdir(parents=True)
    (env / 'site' / 'probe.py').write_text(f'WHO = {name!r}\n', encoding='utf-8')
    return env


def _read_after_swap(tmp_path: Path, mode: str) -> str:
    first, second = _env(tmp_path, 'A'), _env(tmp_path, 'B')
    link = tmp_path / venvpointer.POINTER
    venvpointer.swap(link, first)
    reader = subprocess.Popen(
        [sys.executable, '-c', READER, str(link), mode],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding='utf-8',
    )
    assert reader.stdout is not None
    assert reader.stdout.readline().strip() == 'ready'
    venvpointer.swap(link, second)
    out, _ = reader.communicate('go\n', timeout=60)
    return out.strip()


def test_a_reader_started_through_the_link_still_imports_from_its_env_after_a_swap(tmp_path: Path) -> None:
    assert _read_after_swap(tmp_path, 'pin') == 'A'


def test_without_the_pin_the_same_reader_imports_from_the_new_env(tmp_path: Path) -> None:
    assert _read_after_swap(tmp_path, 'none') == 'B'


def test_pin_leaves_a_prefix_that_is_no_link_alone(tmp_path: Path, monkeypatch) -> None:
    plain = tmp_path / 'env'
    plain.mkdir()
    monkeypatch.setattr(sys, 'prefix', str(plain))
    monkeypatch.setattr(sys, 'path', [str(plain / 'site')])
    dev_lab.pin_started_env()
    assert sys.prefix == str(plain)
    assert sys.path == [str(plain / 'site')]
