"""Every process a shipped node file starts opens no window (user ruling D232).

INCIDENT 2026-12-14 (MEASURED by a window-show hook): every refusal of the agent guard flashed a Windows Terminal
window. ``deny-commands.cjs`` started its wall-ledger interpreter ``detached`` -- on Windows ``DETACHED_PROCESS``, a
child with no console, beside which ``windowsHide``'s ``CREATE_NO_WINDOW`` is ignored -- so the real interpreter the
venv's ``python.exe`` starts got a new, visible console.

The node files are rendered into every adopting repo as standalone copies, so each carries its own spawns. Two rules
hold for every ``spawn``/``spawnSync``/``execFile``/``execFileSync``/``exec``/``execSync``/``fork`` call in them:

* the call passes ``windowsHide: true``;
* a ``detached`` call starts the windowless trampoline (``process.execPath, ['-e', TRAMPOLINE, ...]`` on Windows),
  never the target itself.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from _arch_corpus import ROOT, _tracked

#: The child_process calls that start a process.
SPAWNERS = ('spawnSync', 'spawn', 'execFileSync', 'execFile', 'execSync', 'exec', 'fork')
#: A spawner called by name (not a method such as ``regex.exec``).
CALL = re.compile(r'(?<![\w.$])(' + '|'.join(SPAWNERS) + r')\s*\(')
#: The trampoline spelling a detached call must use on Windows.
TRAMPOLINE = re.compile(r"process\.execPath,\s*\['-e',\s*TRAMPOLINE")
#: The shipped node files; MEASURED 2026-12-14: six (three sources, three rendered copies).
NODE_FLOOR = 6


#: A planted detached spawn that starts the trampoline: the shape the scan passes.
PLANTED_TRAMPOLINE = (
    'function spawnDetached(file, args, options) {\n'
    "  const [command, argv] = process.platform === 'win32'\n"
    "    ? [process.execPath, ['-e', TRAMPOLINE, JSON.stringify([file, args])]] : [file, args];\n"
    '  spawn(command, argv, { ...options, detached: true, windowsHide: true }).unref();\n}\n'
)


def node_files() -> list[Path]:
    return [ROOT / n for n in _tracked() if re.search(r'\.(c|m)?js$', n) and (ROOT / n).is_file()]


def _call_text(text: str, open_at: int) -> str:
    """The argument text of the call whose ``(`` is at *open_at*, through its balanced ``)``; strings are skipped."""
    depth, i, quote = 0, open_at, ''
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == '\\':
                i += 1
            elif ch == quote:
                quote = ''
        elif ch in '\'"`':
            quote = ch
        elif ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth -= 1
            if depth == 0:
                return text[open_at : i + 1]
        i += 1
    return text[open_at:]


def violations(text: str) -> list[str]:
    """Each spawn in *text* that may open a window, as ``<line>:<name>: <why>``."""
    found = []
    for match in CALL.finditer(text):
        if re.search(r'\bfunction\s*$', text[: match.start()]):
            continue
        args = _call_text(text, match.end() - 1)
        line = text.count('\n', 0, match.start()) + 1
        if 'windowsHide: true' not in args:
            found.append(f'{line}:{match[1]}: no windowsHide: true')
        if re.search(r'\bdetached\s*:\s*true', args) and not _starts_trampoline(text, match.start()):
            found.append(f'{line}:{match[1]}: detached without the windowless trampoline')
    return found


def _starts_trampoline(text: str, at: int) -> bool:
    """Whether the function holding the call at *at* starts the trampoline on Windows."""
    start = text.rfind('\nfunction ', 0, at)
    return start != -1 and bool(TRAMPOLINE.search(text, start, at))


def test_every_node_spawn_opens_no_window() -> None:
    files = node_files()
    assert len(files) >= NODE_FLOOR, f'scanned only {len(files)} node files: the corpus moved'
    found = [f'{p.relative_to(ROOT).as_posix()}:{v}' for p in files for v in violations(p.read_text(encoding='utf-8'))]
    assert found == [], f'start these with windowsHide: true, and a detached child through the trampoline: {found}'


@pytest.mark.parametrize(
    ('body', 'flagged'),
    [
        ("spawnSync(python, ['-c', 'x']);\n", True),
        ("spawnSync(python, ['-c', 'x'], { windowsHide: true });\n", False),
        ("execFileSync('git', ['status'], {\n  cwd: here,\n  windowsHide: true,\n});\n", False),
        ("spawn(python, argv, { detached: true, stdio: 'ignore', windowsHide: true }).unref();\n", True),
        (PLANTED_TRAMPOLINE, False),
        ('const m = /x/.exec(text);\n', False),
        ("const { spawn, spawnSync } = require('child_process');\n", False),
    ],
)
def test_a_planted_windowed_spawn_is_refused(body: str, *, flagged: bool) -> None:
    """THE PLANTED CONTROL: a spawn without windowsHide, or detached around the trampoline, is flagged."""
    assert bool(violations(body)) is flagged
