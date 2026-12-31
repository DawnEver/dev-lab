"""Every test reserves on a box of its own: the box ledger file is under the test's ``tmp_path``.

A test that falls through to the default root shares the HOST's live seats (a sibling's verdict, a
stranger's directory on a cluster node) and its result then depends on who else is on the box. A
test that means the default root says so with ``monkeypatch.delenv``. The machine config is the
test's own for the same reason, and so is the machine home: a finished run LEARNS into its ``state``
(:mod:`lab_commons.compute.learned`). That machine file declares the test box's free-space floor: the box
refuses a hold on a volume under the machine's floor, and a host's free disk never decides a test's result
(test_a_test_box_keeps_its_own_floor).
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import pytest
from _box_fake import TEST_MACHINE
from _roles_fixtures import EVERY_CI, carry
from lab_commons.box import BOX_ENV, CPU_ENV, INSIDE_ENV
from lab_commons.config import CONFIG_ENV, config_path
from lab_commons.hostenv import HOME_ENV

from dev_lab.dev import (
    _dep_project,
    forgegates,
    forgelanding,
    forgemerge,
    forgeserve,
    mergecompiles,
    metrics,
    reviewruntime,
    sessionlanes,
    uvfollow,
)
from dev_lab.dev.lockcheck import uv_version
from dev_lab.dev.netverb import Attempt, Diagnosis, Report
from dev_lab.dev.ostiers import RECORDS_VAR, SHARD_VAR
from dev_lab.dev.producer import OUTCOME_VAR
from dev_lab.dev.reviewgitauth import FORGE_TOKEN_ENVS
from dev_lab.dev.storage import ROOTS_ENV

#: The machine file this session would read before any test isolates it: a test that reads the LIVE family (a
#: ``hostsconfig`` test, through ``[devhost] source``) asks for :func:`live_machine_file`, never the test box's.
_LIVE_MACHINE_FILE: Final = config_path()


@pytest.fixture
def live_machine_file(monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the machine file back at the one this session started with (the test box keeps its HOME and ledger)."""
    monkeypatch.setenv(CONFIG_ENV, str(_LIVE_MACHINE_FILE))
    return _LIVE_MACHINE_FILE


@pytest.fixture(autouse=True)
def _a_box_of_its_own(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(BOX_ENV, str(tmp_path / 'lab-commons-box' / 'box.sqlite'))
    # BESIDE tmp_path, never in it: the file exists before the test runs, and a test's tmp_path starts empty
    # (several hand it whole to a reader that refuses an entry it does not know).
    machine = tmp_path_factory.mktemp('lab-commons-machine') / 'config.toml'
    machine.write_text(TEST_MACHINE, encoding='utf-8')
    monkeypatch.setenv(CONFIG_ENV, str(machine))
    monkeypatch.setenv(HOME_ENV, str(tmp_path / 'lab-commons-home'))
    # The roots this machine PUBLISHED for the guard engine (storage publish): a test plants its own, never reads ours.
    monkeypatch.setenv(ROOTS_ENV, str(tmp_path / 'lab-commons-storage' / 'storage-roots.json'))
    monkeypatch.delenv(INSIDE_ENV, raising=False)  # the verify running these tests is boxed; a test is not
    monkeypatch.delenv(CPU_ENV, raising=False)
    monkeypatch.delenv('CLAUDE_CODE_SESSION_ID', raising=False)  # a test plants the session it means
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'claude-config'))  # the harness's transcripts too
    monkeypatch.delenv('CODEX_THREAD_ID', raising=False)
    monkeypatch.delenv('CODEX_SESSION_ID', raising=False)
    monkeypatch.delenv('ANTIGRAVITY_CONVERSATION_ID', raising=False)
    monkeypatch.delenv('ANTIGRAVITY_TRAJECTORY_ID', raising=False)
    # the serve running this suite named ITS outcome record here: a test's planted outage must never declare it
    monkeypatch.delenv(OUTCOME_VAR, raising=False)


#: What a CI job's environment carries that no test may inherit: the run id (every simulated review host would
#: share one run, and a claim naming the reader's own run reads as a killed re-run's), the forge tokens (the
#: review door refuses them in its environment) and the workflow's ``GIT_CONFIG_COUNT``/``KEY_n``/``VALUE_n``
#: auth header, and a sharded job's slice (:mod:`dev_lab.dev.partshards`: an in-process ``verify.main`` without
#: ``--part`` refuses a shard). A test that means one plants it with ``monkeypatch.setenv``.
_CI_JOB_ENV: Final = re.compile(
    r'GITHUB_RUN_ID|GIT_CONFIG_(COUNT|KEY_\d+|VALUE_\d+)|' + '|'.join((SHARD_VAR, RECORDS_VAR, *FORGE_TOKEN_ENVS))
)


@pytest.fixture(autouse=True)
def _roles_carried(monkeypatch: pytest.MonkeyPatch) -> None:
    """No family layer here (the machine file is empty): every test carries every role on CI unless it plants others."""
    carry(monkeypatch, EVERY_CI)


@pytest.fixture(autouse=True)
def _the_landing_gate_admits(monkeypatch: pytest.MonkeyPatch) -> None:
    """A merge-decision or break-glass test judges its own condition, never admission or the HPC binding.

    The landing gate (:mod:`dev_lab.dev.forgelanding`) is pinned on its own in test_dev_forgelanding, which imports
    its functions before this stub; break-glass keeps its opt-in walls here.
    """
    monkeypatch.setattr(forgemerge, 'landing_walls', lambda *_a, **_k: [])
    monkeypatch.setattr(forgemerge.seatreview, 'unlanded', lambda *_a: '')  # D269: pinned in test_dev_seatreview
    monkeypatch.setattr(forgelanding, 'breakglass_landing', forgegates.breakglass_walls)
    monkeypatch.setattr(mergecompiles, 'unimportable', lambda *_a, **_k: '')
    monkeypatch.setattr(mergecompiles, 'problem', lambda *_a, **_k: '')  # compiles for real; test_dev_mergecompiles


@pytest.fixture(autouse=True)
def _a_stop_reads_no_forge(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Stop hook test never counts THIS seat's open PRs on the real forge; the census is pinned in its own test."""
    monkeypatch.setattr(sessionlanes, 'own_open_prs', lambda: ('', None))


@pytest.fixture(autouse=True)
def _the_session_is_the_integrator(monkeypatch: pytest.MonkeyPatch) -> None:
    """Break-glass is the integrator's alone; its refusal is pinned in test_dev_forgebreakglass, which plants none."""
    monkeypatch.setattr('dev_lab.dev.forgebreakglass.roles', lambda: frozenset({'integrator'}))


@pytest.fixture(autouse=True)
def _not_inside_a_ci_job(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [k for k in os.environ if _CI_JOB_ENV.fullmatch(k)]:
        monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def _a_serve_tick_measures_no_real_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """A ``forge serve`` test never reads THIS host's pressure: a workstation's reading averages psutil over seconds.

    The call from serve is pinned in test_dev_forgeserve (which re-stubs it with a recorder); the step itself, on
    fixtures, in test_dev_hostalarm.
    """
    monkeypatch.setattr(forgeserve, 'pressed', lambda *_a, **_k: None)


@pytest.fixture(autouse=True)
def locked_ai_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A review test never builds THIS host's locked ai-lab: :func:`reviewruntime.review_runtimes` gets a stub.

    The kit pins ai-lab ``ab12...`` from ``https://forge/o/dev-lab.git``; the runtime is a planted interpreter path.
    test_dev_reviewruntime drives the real :func:`~reviewruntime.kit` and :func:`~reviewruntime.ensure` by seam.
    """
    python = tmp_path / 'locked-ai-lab' / 'python'
    lock = '[[package]]\nname = "ai-lab"\nsource = { git = "https://forge/o/ai-lab.git#ab12cd34ef56ab12" }\n'
    monkeypatch.setattr(reviewruntime, 'kit', lambda _home: (lock, 'https://forge/o/dev-lab.git'))
    monkeypatch.setattr(reviewruntime, 'ensure', lambda *_a: python)
    return python


#: Git and Git Credential Manager never ask a person: a fake forge host once popped a GCM dialog on a
#: workstation. ``credential.interactive=never`` rides as command-level config, so it survives a test's
#: own ``GIT_CONFIG_GLOBAL``. It rides in ``GIT_CONFIG_PARAMETERS`` (what ``git -c`` itself exports), never
#: the numbered ``GIT_CONFIG_COUNT`` set: a test that plants its own numbered set would otherwise have its
#: ``KEY_0`` completed by ours (``git-env-repair``'s poison arm went quietly harmless).
#: No askpass is set: git consults askpass BEFORE ``GIT_TERMINAL_PROMPT``,
#: and an ``echo`` askpass would ANSWER a prompt with a fake credential instead of refusing it.
NO_PROMPT: Final = {
    'GIT_TERMINAL_PROMPT': '0',
    'GCM_INTERACTIVE': 'never',
    'GIT_CONFIG_PARAMETERS': "'credential.interactive'='never'",
}
ASKPASS: Final = ('GIT_ASKPASS', 'SSH_ASKPASS')


@pytest.fixture(autouse=True)
def _git_never_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in NO_PROMPT.items():
        monkeypatch.setenv(name, value)
    for name in ASKPASS:
        monkeypatch.delenv(name, raising=False)


#: Every commit a test makes has an author: a CI runner has no global ``user.name``/``user.email``, and a
#: ``commit``/``commit-tree`` there exits 128. The environment outranks any config, so a test is never
#: carried by the host's own identity either. A test that means another identity sets its own.
IDENTITY: Final = {
    f'GIT_{role}_{what}': value
    for role in ('AUTHOR', 'COMMITTER')
    for what, value in (('NAME', 'test'), ('EMAIL', 'test@example.invalid'))
}


@pytest.fixture(autouse=True)
def _a_git_identity_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in IDENTITY.items():
        monkeypatch.setenv(name, value)


#: The checkout this repository's live metrics log lives in, resolved once per session.
_LIVE_CHECKOUT: list[Path] = []


@pytest.fixture(autouse=True)
def _a_metrics_log_of_its_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A test never appends to the LIVE metrics log: a root resolving to this repository's checkout is its own.

    The writers take their root explicitly and most tests hand them a tmp tree; this catches the rest (a
    ``Path.cwd()`` at a CLI entry, a hook run against this checkout). Planted control: test_dev_metrics.
    """
    resolve = metrics.checkout
    if not _LIVE_CHECKOUT:
        _LIVE_CHECKOUT.append(resolve(Path(__file__).resolve().parent))
    own = tmp_path / 'metrics-checkout'
    monkeypatch.setattr(metrics, 'checkout', lambda root: own if (at := resolve(root)) == _LIVE_CHECKOUT[0] else at)


@pytest.fixture(autouse=True)
def _the_declared_uv(monkeypatch: pytest.MonkeyPatch) -> None:
    """The host's uv is never what a test measures: every lock-writing door sees the declared one.

    A test that means another uv says so itself. Planted control: test_one_uv_writes_every_lock.
    """
    monkeypatch.setattr(_dep_project, 'installed_uv_version', lambda _uv: uv_version())
    monkeypatch.setattr(uvfollow, 'run_network_verb', _no_installer)


def _invoking_stands_in(_root: Path, python: str) -> str:
    return python if Path(python).is_file() else sys.executable


@pytest.fixture(autouse=True)
def _an_env_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test's tmp project has no venv, so the invoking interpreter stands in as its own; every uv run is faked.

    Planted control, restoring the real refusal: test_dev_sync_owns_its_env.
    """
    monkeypatch.setattr(_dep_project, 'own_interpreter', _invoking_stands_in)


def _no_installer(argv: Sequence[str], **_kwargs: object) -> Report:
    """No test reaches an installer or the network: the uv update fails, so a stale uv stays stale and is refused."""
    said = 'no installer runs in a test; inject `run` into dev_lab.dev.uvfollow.follow'
    return Report(argv=tuple(argv), attempts=(Attempt(1, 1, said, Diagnosis.UNCLASSIFIED),), allowed_attempts=1)
