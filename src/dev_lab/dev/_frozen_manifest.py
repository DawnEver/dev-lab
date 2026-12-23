"""How a repo opts in to USER-FROZEN-FILES: its `pyproject.toml` table `[tool.dev_lab.freeze]` and the repo it names.

Read by :mod:`dev_lab.dev.frozen` (which publishes :func:`declared` and :func:`repo_name`); the repo name is half
every consent subject.
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING, Any, Final, cast

from dev_lab.dev.family import declared_table

if TYPE_CHECKING:
    from pathlib import Path

RULE_ID: Final = 'USER-FROZEN-FILES'
TABLE: Final = 'freeze'


def _manifest(root: Path) -> dict[str, Any] | None:
    try:
        return tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    except OSError:
        return None
    except ValueError:
        return {}


def declared(root: Path) -> bool:
    """Whether *root*'s ``pyproject.toml`` opts in with ``[tool.dev_lab.freeze]``; a broken manifest opts in."""
    data = _manifest(root)
    return data is not None and (not data or declared_table(data, TABLE) is not None)


class UnnamedRepoError(ValueError):
    """The repo declares no ``[tool.dev_lab.freeze] repo``; the message names the table to add."""


def repo_name(root: Path) -> str:
    """The repo name *root* declares in `[tool.dev_lab.freeze]`: half the consent subject; raises when unnamed."""
    table = cast('dict[str, object]', declared_table(_manifest(root) or {}, TABLE) or {})
    repo = table.get('repo')
    if not isinstance(repo, str) or not repo:
        msg = (
            f'{RULE_ID}: {root.as_posix()}/pyproject.toml names no repo in [tool.dev_lab.{TABLE}], half the consent '
            'subject, so no freeze can be requested or receipted.\nDoor: add to pyproject.toml the table '
            f'`[tool.dev_lab.{TABLE}]` with `repo = "<this repo name>"` (how a repo opts in), then run the frozen '
            'verb again.\ndetails: docs-src/dev/refusals.md#user-frozen-files (dev-lab)'
        )
        raise UnnamedRepoError(msg)
    return repo
