"""Who is in the family: a checkout that declares itself one, and nothing kept here.

A repository joins by adopting the kit -- by carrying a ``[tool.dev_lab]`` or ``[tool.lab_commons]`` table
in its own ``pyproject.toml`` -- so membership has ONE source, the member's own manifest. A list of names
here would be a second source that drifts (a lab that adopts the kit and is missing from the list is
refused by every door that consults it), and it would put consumer names into the leaf, which
:mod:`dev_lab.dev.foreign` forbids.

dev-lab's own tables live under ``[tool.dev_lab.<name>]`` and are read through :func:`declared_table`, the
ONE place that spells the namespace; ``[tool.lab_commons.<name>]`` holds only what lab-commons reads.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from lab_commons.hpc.declared import RetiredTable

__all__ = ['NAMESPACE', 'declared_in', 'declared_table', 'declares_membership', 'is_member', 'retired_table_wall']

#: The ``[tool.<NAMESPACE>]`` dev-lab's own configuration tables live under.
NAMESPACE: Final = 'dev_lab'


def declared_table(data: Mapping[str, Any], name: str, default: Any = None) -> Any:  # noqa: ANN401 -- TOML is untyped
    """``[tool.dev_lab.<name>]`` of parsed pyproject *data*, else *default*.

    The old spelling is REFUSED, never read as absent: an unmigrated ``[tool.lab_commons.<name>]`` read as
    *default* would silently switch off what it declares (a hook row, an allowed skip, a door).

    Raises:
        RetiredTable: *data* still declares ``[tool.lab_commons.<name>]``; the message names the replacement.

    """
    tool = data.get('tool', {})
    if name in tool.get('lab_commons', {}):
        from lab_commons.hpc.declared import RetiredTable  # noqa: PLC0415 -- 0.3 s of imports, only to refuse

        msg = f'[tool.lab_commons.{name}] is retired: declare it as [tool.{NAMESPACE}.{name}]'
        raise RetiredTable(msg)
    return tool.get(NAMESPACE, {}).get(name, default)


def declared_in(text: str, name: str) -> dict[str, Any]:
    """``[tool.dev_lab.<name>]`` of pyproject *text*, after :func:`kit_tables` refuses a retired or unknown kit table.

    Raises:
        RetiredTable: *text* declares a retired ``[tool.lab_commons]`` table; the message names its replacement.
        OutdatedKit: *text* declares a ``[tool.lab_commons]`` table this kit does not know.

    """
    from lab_commons.hpc.declared import kit_tables  # noqa: PLC0415 -- 0.3 s of imports; declared_table never pays it

    kit_tables(text)
    return declared_table(tomllib.loads(text), name, {})


def is_member(root: Path) -> bool:
    """Whether the checkout at *root* declares a ``[tool.dev_lab]`` or ``[tool.lab_commons]`` table.

    No manifest, or one that is not TOML, is not a member: a door that cannot read the declaration
    has nothing to admit.
    """
    try:
        return declares_membership((root / 'pyproject.toml').read_text(encoding='utf-8'))
    except OSError:
        return False


def declares_membership(text: str) -> bool:
    """Whether manifest *text* declares a ``[tool.dev_lab]`` or ``[tool.lab_commons]`` table; non-TOML does not."""
    try:
        tool = tomllib.loads(text).get('tool', {})
    except tomllib.TOMLDecodeError:
        return False
    return isinstance(tool.get(NAMESPACE), dict) or isinstance(tool.get('lab_commons'), dict)


_RETIRED_CLAUSE: Final = re.compile(r'(\[tool\.[^\]]+\]) is retired: (.*)')
_DECLARE_AS: Final = re.compile(r'declare it as (\[tool\.[^\]]+\])')


def retired_table_wall(why: RetiredTable, root: Path) -> str:
    """The RETIRED-TABLE refusal of *why* raised reading *root*'s ``pyproject.toml``: cause, file and door, one line.

    Both raisers (:func:`declared_table` and lab-commons' ``kit_tables``) word each clause
    ``<table> is retired: <replacement>``; a clause in another shape is said whole rather than dropped.
    """
    manifest = (root / 'pyproject.toml').as_posix()
    said = []
    for clause in str(why).split('; '):
        if not (hit := _RETIRED_CLAUSE.fullmatch(clause)):
            said.append(f'RETIRED-TABLE: {manifest}: {clause}; door: migrate the table and commit')
            continue
        table, replacement = hit.groups()
        door = f'rename the table to {to[1]}' if (to := _DECLARE_AS.fullmatch(replacement)) else replacement
        said.append(f'RETIRED-TABLE: {manifest} declares {table}, retired; door: {door} and commit')
    return '\n'.join(said)
