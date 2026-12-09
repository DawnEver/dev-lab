"""The ledger publish pushes as the netverb door pushes: the same spelling, the deadline as its only bound.

v1 2026-12-06/07: the publish's ``git push -q origin HEAD`` was killed at its 60 s per-attempt bound 3 of 3 times
(``taskpublish`` "was not published") while ``netverb -- git push origin HEAD`` from the same clone succeeded at
once. A push the client kills may still be landing on the forge; a retry 5 s later then queues behind it. The door
pushes with no per-attempt bound, so the publish does too, under its one whole-publish deadline that keeps it from
hanging silently. The origin is a LOCAL bare repository: no test reaches the network.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from _task_ledger import plant_ledger

from dev_lab.dev import _task_io, netverb, taskpublish
from dev_lab.dev._netverb_argv import no_followed_tags, spelled

_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, '-C', str(root), *args], check=True, capture_output=True, text=True, encoding='utf-8'
    ).stdout.strip()


@pytest.fixture
def clone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(taskpublish, '_sleep', lambda _s: None)
    origin = tmp_path / 'origin.git'
    subprocess.run([_GIT, 'init', '-q', '--bare', str(origin)], check=True, capture_output=True)
    root = plant_ledger()
    _git(root, 'remote', 'add', 'origin', str(origin))
    (root / 'seed.md').write_text('seed\n', encoding='utf-8')
    _git(root, 'add', 'seed.md')
    _git(root, 'commit', '-q', '-m', 'seed')
    _git(root, 'push', '-q', 'origin', 'HEAD')
    (root / 'mine.md').write_text('mine\n', encoding='utf-8')
    _git(root, 'add', 'mine.md')
    _git(root, 'commit', '-q', '-m', 'mine')
    return root


Seen = list[tuple[list[str], Mapping[str, str] | None, float | None, float | None]]


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> Seen:
    """Every network step the publish runs: ``(argv, env, timeout, deadline)``, each still run for real."""
    steps: Seen = []
    real = netverb.run_network_verb

    def spy(
        argv: list[str],
        *,
        cwd: Path,
        env: Mapping[str, str] | None,
        sleep: Callable[[float], None],
        timeout: float | None,
        deadline: float | None,
    ) -> netverb.Report:
        steps.append((list(argv), env, timeout, deadline))
        return real(argv, cwd=cwd, env=env, sleep=sleep, timeout=timeout, deadline=deadline)

    monkeypatch.setattr(netverb, 'run_network_verb', spy)
    return steps


def _push(seen: Seen) -> tuple[list[str], Mapping[str, str] | None, float | None, float | None]:
    (push,) = [step for step in seen if 'push' in step[0]]
    return push


def test_the_publish_push_is_spelled_as_the_netverb_door_spells_it(clone: Path, seen: Seen) -> None:
    assert taskpublish.publish(clone) is None
    argv, _, _, _ = _push(seen)
    refspec = taskpublish._refspec(clone)  # the full destination main's publish pushes
    assert refspec is not None
    ran = no_followed_tags(list(argv))  # what run_network_verb runs: the door pins every push it is handed
    assert ran == spelled([_task_io.GIT, 'push', taskpublish.REMOTE, refspec])
    assert '--no-follow-tags' in ran, 'the control: the door pins a push to the tags it names'
    assert no_followed_tags(ran) == ran, 'pinning twice adds nothing'


def test_the_publish_push_is_bounded_by_the_whole_publish_deadline_alone(clone: Path, seen: Seen) -> None:
    assert taskpublish.publish(clone) is None
    _, _, timeout, deadline = _push(seen)
    assert timeout is None, 'no per-attempt kill of a push the forge may still be landing'
    assert deadline is not None, 'the publish never hangs silently'
    fetches = [step for step in seen if 'fetch' in step[0]]
    assert fetches
    assert all(timeout == taskpublish.PUBLISH_TIMEOUT_S for _, _, timeout, _ in fetches), 'a fetch keeps its bound'


def test_every_publish_network_step_runs_non_interactive(clone: Path, seen: Seen) -> None:
    """A credential helper's prompt with no reader is a hang the bound only reports: closed off as local git is."""
    assert taskpublish.publish(clone) is None
    assert seen
    for _, env, _, _ in seen:
        assert env is not None
        assert {key: env.get(key) for key in _task_io.NON_INTERACTIVE} == dict(_task_io.NON_INTERACTIVE)
        assert 'GIT_DIR' not in env
