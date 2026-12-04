"""dev-lab declares its own hook adoption, as data, like every adopting repo (v1 #1195).

Without ``[tool.dev_lab.hook_adoption]`` in this pyproject, ``agent_guard --install`` in a dev-lab worktree
exits 1 "no adoption to render": the engine lands, ``deny-rules.json`` never does, and the bridge refuses even
``git status``. The kit repo is not special: its doors (verify, netverb, stoprun) live in this very tree.
"""

from __future__ import annotations

import json
import tomllib

from _arch_corpus import ROOT

from dev_lab.dev.hook_adoption import ADOPTION_TABLE, adoption_from_table, assert_shippable, needing, repo_rules
from dev_lab.dev.hooks import DENY_RULES
from dev_lab.dev.rules import tracked_files


def test_dev_lab_renders_its_rules_from_its_own_pyproject_table() -> None:
    text, source = repo_rules(ROOT)
    assert source == f'[{ADOPTION_TABLE}]'
    names = {row['name'] for row in json.loads(text)}
    assert {'BARE-TEST-INVOCATION', 'NETWORK-VERB'} <= names


def test_dev_lab_answers_every_needing_rule_with_a_door_it_tracks() -> None:
    table = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['tool']['dev_lab']['hook_adoption']
    adoption = adoption_from_table(table, app_name='dev-lab')
    assert set(adoption.remedies) | set(adoption.declared_absent) == needing(DENY_RULES)
    assert_shippable(adoption, tracked_files(ROOT))
