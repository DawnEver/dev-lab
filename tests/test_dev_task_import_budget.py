"""VERBS-IN-SECONDS: ``import dev_lab.dev.task`` stays within a module budget and off the forge and consent clients.

On a box whose antivirus scans every file open, each imported module costs tens of milliseconds, so the module count
IS the startup time of every ``task`` verb (629 modules, 19 s, before the verb modules went lazy). The count is
measured in a fresh interpreter, so another test's imports cannot hide or inflate it.
"""

from __future__ import annotations

import json
import subprocess
import sys

MODULE_BUDGET = 300
FORBIDDEN = ('dev_lab.dev.forgeclient', 'dev_lab.ops.consent.client', 'dev_lab.dev.checkoutfollow')

_PROBE = """
import json, sys
before = set(sys.modules)
import dev_lab.dev.task
loaded = [n for n in set(sys.modules) - before if not type(sys.modules[n]).__name__.startswith('_Lazy')]
print(json.dumps(sorted(loaded)))
"""


def _loaded() -> list[str]:
    out = subprocess.run(
        [sys.executable, '-c', _PROBE], capture_output=True, text=True, encoding='utf-8', check=True, timeout=120
    )
    return json.loads(out.stdout)


def test_task_import_stays_within_the_module_budget_and_off_the_forge() -> None:
    """THE RATCHET: a top-level import that drags the forge back into every verb is caught by name and by count."""
    loaded = _loaded()
    assert [name for name in FORBIDDEN if name in loaded] == []
    assert len(loaded) <= MODULE_BUDGET, f'import dev_lab.dev.task loads {len(loaded)} modules > {MODULE_BUDGET}'
