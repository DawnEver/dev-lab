"""The tests a source file defines, by name and fingerprint: what :mod:`dev_lab.dev.mergeaudit` compares.

A Python test is a ``test*`` function, bare or on a ``Test*`` class, fingerprinted by its body without docstrings or
comments; a Rust test is a ``#[test]`` function, fingerprinted by its presence alone.
"""

from __future__ import annotations

import ast
import hashlib
import re
from collections import Counter
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

__all__ = ['MergeAuditError', 'is_test_file', 'keyed', 'read_tests', 'tests_in']

#: A Rust test: its ``#[test]`` (or ``#[tokio::test]``) line, any more attributes and comments, then its ``fn``.
_RUST_TEST: Final = re.compile(
    r'^[ \t]*#\[(?:\w+::)*test\b[^\n]*\n(?:[ \t]*(?:#\[|//)[^\n]*\n|[^\n{};]*\n)*?[^\n]*?\bfn\s+(\w+)', re.MULTILINE
)
#: Every Rust test's fingerprint: its presence is what is audited (the module docstring).
_PRESENT: Final = 'present'


class MergeAuditError(RuntimeError):
    """The audit could not read what it must judge -- refused, never read as a clean merge."""


def _is_test(name: str) -> bool:
    return name.startswith('test')


def _fingerprint(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    if ast.get_docstring(node, clean=False) is not None:
        node.body = node.body[1:]
    return hashlib.sha256(ast.dump(node).encode()).hexdigest()[:16]


def tests_in(path: str, source: bytes) -> list[tuple[str, str]]:
    """``(name, fingerprint)`` of each test the *source* of *path* defines."""
    if path.endswith('.rs'):
        return [(name, _PRESENT) for name in _RUST_TEST.findall(source.decode('utf-8', 'replace'))]
    try:
        module = ast.parse(source, filename=path)
    except (SyntaxError, ValueError) as error:
        msg = f'{path}: unparsable ({error}) -- the audit refuses rather than read it as holding no test'
        raise MergeAuditError(msg) from error
    found: list[tuple[str, str]] = []
    for node in module.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _is_test(node.name):
            found.append((node.name, _fingerprint(node)))
        elif isinstance(node, ast.ClassDef) and node.name.startswith('Test'):
            found.extend(
                (f'{node.name}::{item.name}', _fingerprint(item))
                for item in node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and _is_test(item.name)
            )
    return found


def is_test_file(path: str) -> bool:
    """Whether *path* may define tests: a pytest file by its name, any Rust file."""
    name = PurePosixPath(path).name
    return name.endswith(('.rs', '_test.py')) or (name.endswith('.py') and name.startswith('test_'))


def _scan(sources: Mapping[str, bytes]) -> list[tuple[str, str, str]]:
    return [
        (path, name, fp) for path in sorted(sources) if is_test_file(path) for name, fp in tests_in(path, sources[path])
    ]


def keyed(rows: Iterable[tuple[str, str, str]], shared: set[str]) -> dict[str, str]:
    """*rows* of ``(path, test, fingerprint)`` by test name; a name in *shared* by ``path::name``."""
    return {(f'{path}::{name}' if name in shared else name): fp for path, name, fp in rows}


def read_tests(sources: Mapping[str, bytes], *, shared: set[str] | None = None) -> dict[str, str]:
    """``{test identity: body fingerprint}`` for the test files in *sources* (``{posix path: bytes}``).

    *shared* names identities defined more than once across the trees being compared; when omitted,
    the duplicates within *sources* alone decide.
    """
    rows = _scan(sources)
    if shared is None:
        shared = {name for name, n in Counter(name for _, name, _ in rows).items() if n > 1}
    return keyed(rows, shared)


# ORIGINAL: split from the merge audit, 2026-12-22
__provenance__ = ('original',)
