"""``python -m dev_lab.dev.forgehost reinstall``: a consented ``ops install`` of the forge host, from a workstation.

The entry point only; the client is :mod:`dev_lab.ops.reinstallclient` (beside the consent client it drives), the
host half :mod:`dev_lab.ops.reinstall`.
"""

from __future__ import annotations

from dev_lab.ops.reinstallclient import main

__all__ = ['main']

__provenance__ = ('original',)  # a consented reinstall of the forge host's role files from a workstation (2026-11-27)

if __name__ == '__main__':
    raise SystemExit(main())
