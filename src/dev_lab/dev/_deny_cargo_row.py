"""The BOXED-CARGO deny row -- pure DATA.

Consumer #705 (comment 101384): an agent ran ``cargo test -j 2 --release -p <crate> --lib -- planar
--test-threads=1`` straight from a lane worktree; it held 17.6 GB outside the box ledger and starved every verify on
the machine. A compiling cargo verb runs through :mod:`dev_lab.dev.cargobox` (or verify's cargo steps), which claim
the box; ``cargo fmt`` compiles nothing and stays open.
"""

from __future__ import annotations

from dev_lab.dev._deny_forge_rows import VENV_PYTHONS

__all__ = ['BOXED_CARGO']

#: ``cargo`` by any path (``.exe`` in any case), an optional ``+toolchain``, then a verb that compiles.
_CARGO = r'(?:\S*[/\\])?cargo(?:\.[eE][xX][eE])?(?:\s+\+\S+)?\s+(?:test|build|clippy|bench|run)\b'

BOXED_CARGO: dict[str, object] = {
    'id': 'BOXED-CARGO',
    'pattern': _CARGO,
    'matches': 'command',
    'hazard': 'a bare cargo build compiles on every core and memory it finds, outside the box ledger every '
    'verify on the machine queues through.',
    'remedy': 'Run it in the box at its learned cost: {python} -m dev_lab.dev.cargobox -- cargo <command> [args...] '
    '(or measure through {python} -m dev_lab.dev.verify -- <paths>); cargo fmt stays open.',
    'needs': None,
    'refuses': (
        'cargo test -j 2 --release -p mesh-core --lib -- planar --test-threads=1',
        'cargo build --release',
        'cargo clippy --all-targets -- -D warnings',
        'cargo bench',
        'cargo run -p tool',
        'cargo +nightly test',
        'C:/x/cargo.EXE test',
    ),
    'permits': (
        'cargo fmt --check',
        'cargo metadata --format-version 1',
        f'{VENV_PYTHONS[0]} -m dev_lab.dev.cargobox -- cargo test --release',
        'git commit -m "cargo test is boxed"',
    ),
}
