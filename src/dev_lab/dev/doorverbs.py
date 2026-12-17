"""DOORS-NAME-LIVE-VERBS: a door spelling ``python -m dev_lab.dev.<module> <verb>`` names a verb that module accepts.

A door is text a refusal hands an agent; when the module behind it renames or drops a verb, nothing re-reads the
text, so the wall keeps pointing at a dead command (2026-12-14: a consumer's ``[tool.dev_lab.doors]`` RECURSIVE-DELETE
named ``scratch clear <NAME> --yes`` long after ``scratch`` replaced ``clear`` with ``discard <NAME> --as <reason>``).

A module's verbs are read from its SOURCE, never by importing it: every ``add_parser('<verb>', ...)`` call and a
module-level ``_VERBS``/``VERBS`` literal set. A module declaring neither takes no verb, so its door is not judged.
"""

from __future__ import annotations

import ast
import re
from functools import cache
from importlib.resources import files
from typing import Final

__all__ = ['dead_verbs', 'verbs_of']

#: A door naming a dev module and the word after it: a verb when it is a bare lowercase word.
_DOOR: Final = re.compile(r'\bdev_lab\.dev\.([a-z_][\w.]*)\s+([a-z][\w-]*)\b')
_VERB_SETS: Final = frozenset({'_VERBS', 'VERBS'})


def _strings(node: ast.expr) -> frozenset[str]:
    if isinstance(node, ast.Call) and node.args:
        return _strings(node.args[0])
    if isinstance(node, ast.Set | ast.Tuple | ast.List):
        return frozenset(e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str))
    return frozenset()


@cache
def verbs_of(module: str) -> frozenset[str] | None:
    """The verbs ``dev_lab.dev.<module>`` accepts; ``None`` when it is no module or declares no verb."""
    *package, name = module.split('.')
    source = files('dev_lab.dev').joinpath(*package, f'{name}.py')
    if not source.is_file():
        return None
    verbs: set[str] = set()
    for node in ast.walk(ast.parse(source.read_text(encoding='utf-8'))):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == 'add_parser'
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            verbs.add(node.args[0].value)
        if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id in _VERB_SETS for t in targets):
                verbs.update(_strings(node.value))
    return frozenset(verbs) or None


def dead_verbs(text: str) -> list[str]:
    """Each ``dev_lab.dev.<module> <verb>`` in *text* whose module declares verbs and not that one, with them."""
    dead: list[str] = []
    for match in _DOOR.finditer(text):
        module, verb = match.groups()
        known = verbs_of(module)
        if known is not None and verb not in known:
            dead.append(f'dev_lab.dev.{module} has no verb {verb!r} (its verbs: {", ".join(sorted(known))})')
    return dead


# ORIGINAL: no check read a door's text against the verbs its module accepts (2026-12-14, RECURSIVE-DELETE).
__provenance__ = ('original',)
