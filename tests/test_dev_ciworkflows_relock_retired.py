"""NO FORGE RUNS A RELOCK WORKFLOW (user ruling 2026-12-09): the ops host's ``[ops.relock]`` is the ONE producer.

GitHub Actions skipped the scheduled ``relock.yml`` for weeks, silently; it is retired. The base renders none, a
render deletes a consumer's stamped copy (nothing declares it), and a repo still declaring one is refused by name.
"""

from __future__ import annotations

import pytest

from dev_lab.dev import ciworkflows
from dev_lab.dev.roles import ROLES, Roles

_GITHUB = '[project]\nname = "x"\n'
_EVERY_CI = Roles.of_kinds(**dict.fromkeys(ROLES, 'ci'))


@pytest.mark.parametrize('forge', ['github', 'gitea'])
def test_no_forge_renders_a_relock_workflow(forge: str) -> None:
    assert 'relock.yml' not in ciworkflows.placed(_GITHUB, 'pyproject.toml', forge, _EVERY_CI)


def test_a_repo_declaring_the_relock_workflow_is_refused_naming_the_host_duty() -> None:
    stale = _GITHUB + '\n[tool.dev_lab.ci."relock.yml"]\nforge = "github"\n'
    with pytest.raises(ValueError, match=r'retired workflow -- relock\.yml: .*\[ops\.relock\]'):
        ciworkflows.placed(stale, 'pyproject.toml', 'github', _EVERY_CI)
