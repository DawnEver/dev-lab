"""A module bound now and executed on its first attribute read, so a CLI verb imports only what it uses.

* :func:`lazy` ``(name) -> ModuleType`` -- *name* registered in :data:`sys.modules` behind
  :class:`importlib.util.LazyLoader`; a later ``import name`` gets the same object and the first attribute read runs
  the module. An unknown *name* raises :class:`ModuleNotFoundError` at bind time, never at first use.
"""

from __future__ import annotations

import importlib.util
import sys
from types import ModuleType

__all__ = ['lazy']


def lazy(name: str) -> ModuleType:
    """*name* bound without running it; its body runs on the first attribute read."""
    if (loaded := sys.modules.get(name)) is not None:
        return loaded
    spec = importlib.util.find_spec(name)
    if spec is None or spec.loader is None:
        msg = f'lazy: no module named {name!r}'
        raise ModuleNotFoundError(msg, name=name)
    loader = importlib.util.LazyLoader(spec.loader)
    spec.loader = loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    loader.exec_module(module)
    return module


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)
