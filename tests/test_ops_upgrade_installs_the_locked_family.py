"""``ops upgrade`` installs dev-lab WITH the family revisions its own ``uv.lock`` pins at the installed commit.

THE INCIDENT, 2026-11-08: every forge host carried a hand-written ``/opt/dev-lab/overrides.txt`` pinning lab-commons
at 01c8fb8 -- a second source of truth beside dev-lab's lock. The upgraded dev-lab imported ``lab_commons.home``,
which that old lab-commons lacks, so AMD-1's judge died on an ImportError; the same hosts also ran an ai-lab other
than the one the lock pins. The lock is the one source: the upgrade derives the overrides from it, and the
``overrides`` knob is retired (refused by name at load: tests/test_ops_config_refuses_retired_shapes.py).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from _ops_fixtures import unstaged

from dev_lab.ops import upgrade
from dev_lab.ops.config import OpsConfig, load

LOCK = """\
version = 1

[[package]]
name = "ai-lab"
version = "0.0.1"
source = { git = "https://github.com/DawnEver/ai-lab.git#869350998c64984e356a83acdea5f1f1ff8d6b47" }

[[package]]
name = "dev-lab"
version = "0.0.1"
source = { editable = "." }

[[package]]
name = "lab-commons"
version = "0.3.1"
source = { git = "https://github.com/DawnEver/lab-commons.git?rev=main#bfe89356f44449b3acd5cbcf18accfcdc1cb80cc" }

[[package]]
name = "numpy"
version = "2.3.0"
source = { registry = "https://pypi.org/simple" }
"""

TIP = '49bf43b17c5208cac3adeea9533a80b3058dcf19'
OLD = '6b470cd9206b0a0ef901cf2a2732b4d6ebf7242f'


def _config(tmp: Path, extra: str = '') -> OpsConfig:
    path = tmp / 'supervise.toml'
    path.write_text(
        f'[ops]\nhome = "{(tmp / "home").as_posix()}"\npython = "/opt/dev-lab/.venv/bin/python"\n'
        f'[ops.upgrade]\nsource = "https://github.com/DawnEver/dev-lab.git"\nextras = ["ops"]\n{extra}',
        encoding='utf-8',
    )
    return load(path, environ={})


def test_the_lock_names_every_git_family_package_but_dev_lab_itself() -> None:
    assert upgrade.locked_family(LOCK) == [
        'ai-lab @ git+https://github.com/DawnEver/ai-lab.git@869350998c64984e356a83acdea5f1f1ff8d6b47',
        'lab-commons @ git+https://github.com/DawnEver/lab-commons.git@bfe89356f44449b3acd5cbcf18accfcdc1cb80cc',
    ]


def test_an_override_keeps_every_extra_the_lock_asks_of_a_package() -> None:
    """2026-12-31: an override replaces its requirement whole, and a host built from nothing had no ``platformdirs``.

    The extras of every dependent count, an optional part's too; the repository's own lock is read as it stands.
    """
    asks = LOCK.replace(
        'source = { editable = "." }\n',
        'source = { editable = "." }\ndependencies = [{ name = "lab-commons", extra = ["paths", "io"] }]\n\n'
        '[package.optional-dependencies]\nops = [{ name = "lab-commons", extra = ["units"] }]\n',
    )
    ours = upgrade.locked_family((Path(__file__).parents[1] / 'uv.lock').read_text(encoding='utf-8'))
    for lines, extras in ((upgrade.locked_family(asks), 'io,paths,units'), (ours, 'io,paths,structured,units')):
        assert [line.partition(' @ ')[0] for line in lines if line.startswith('lab-commons')] == [
            f'lab-commons[{extras}]'
        ]


def test_the_upgrade_installs_the_tip_commit_with_its_own_locked_family(tmp_path: Path) -> None:
    host = _config(tmp_path)
    installs: list[list[str]] = []
    overrides: list[str] = []

    def install(argv: Sequence[str]) -> tuple[int, str]:
        line = list(argv)
        installs.append(line)
        overrides.append(Path(line[line.index('--override') + 1]).read_text(encoding='utf-8'))
        return 0, ''

    commits = iter([OLD, TIP])
    code, said = upgrade.run(
        host,
        stage=unstaged,
        install=install,
        probe=lambda argv: (0, next(commits)) if '-c' in argv and 'direct_url' in argv[-1] else (0, ''),
        fetch=lambda _source, _ref: (TIP, LOCK),
    )
    assert code == 0, said
    assert installs[0][-1] == f'dev-lab[ops] @ git+https://github.com/DawnEver/dev-lab.git@{TIP}'
    assert 'lab-commons @ git+https://github.com/DawnEver/lab-commons.git@bfe89356' in overrides[0]
    assert 'ai-lab @ git+https://github.com/DawnEver/ai-lab.git@86935099' in overrides[0]


def test_a_rollback_reinstalls_the_old_commit_with_the_old_commits_lock(tmp_path: Path) -> None:
    host = _config(tmp_path)
    installs: list[list[str]] = []
    fetched: list[str] = []

    def fetch(_source: str, ref: str) -> tuple[str, str]:
        fetched.append(ref)
        return (TIP, LOCK) if ref != OLD else (OLD, LOCK.replace('bfe89356', '01c8fb89'))

    commits = iter([OLD, TIP])

    def probe(argv: Sequence[str]) -> tuple[int, str]:
        if '-c' in argv and 'direct_url' in argv[-1]:
            return 0, next(commits, OLD)
        return (1, '') if len(installs) == 1 else (0, '')  # the tip fails its self-check, the rollback passes

    code, said = upgrade.run(
        host, stage=unstaged, install=lambda argv: (installs.append(list(argv)), (0, ''))[1], probe=probe, fetch=fetch
    )
    assert code == 1
    assert 'restored' in said
    assert fetched == ['integrate/main', OLD]
    assert installs[1][-1].endswith(f'@{OLD}')


def test_a_judge_host_installs_its_reviewer_at_the_locked_revision(tmp_path: Path) -> None:
    """A judge host installs ai-lab even when its ``[ops.upgrade]`` names no ``packages``.

    AMD-1, 2026-11-08: no package named ai-lab, so the lock's ai-lab override pinned nothing and the judge kept a
    stale reviewer. The judge role implies its reviewer.
    """
    judge = (
        f'[ops.judge]\nuser = "judge"\nschedule = "*:0/5"\nrepos = ["https://github.com/o/r"]\n'
        f'[ops.judge.apps]\n"github.com" = {{app_id = 7, key_file = "{(tmp_path / "app.pem").as_posix()}"}}\n'
    )
    line = upgrade.command(_config(tmp_path, judge), TIP, tmp_path / 'family.txt')
    assert 'ai-lab' in line, line


def test_a_host_without_a_judge_installs_no_reviewer(tmp_path: Path) -> None:
    line = upgrade.command(_config(tmp_path), TIP, tmp_path / 'family.txt')
    assert not any(part.startswith('ai-lab') for part in line), line


def _split_probe(
    installs: list[list[str]], live: str, *, candidate_loads: bool
) -> Callable[[Sequence[str]], tuple[int, str]]:
    """A probe whose tip refuses the LIVE file; the candidate file loads iff *candidate_loads*."""
    commits = iter([OLD, TIP])

    def probe(argv: Sequence[str]) -> tuple[int, str]:
        if '-c' in argv and 'direct_url' in argv[-1]:
            return 0, next(commits, OLD)
        if len(installs) != 1:
            return 0, ''  # the rolled-back commit loads everything
        if live in argv:
            return 1, 'ValueError: [ops.breakglass.tokens] github.com is a standing GitHub token'
        return (0, '') if candidate_loads else (1, 'ValueError: the candidate refuses too')

    return probe


def test_a_tip_the_live_file_refuses_is_admitted_when_its_candidate_loads(tmp_path: Path) -> None:
    host = _config(tmp_path)
    installs: list[list[str]] = []
    code, said = upgrade.run(
        host,
        stage=unstaged,
        install=lambda argv: (installs.append(list(argv)), (0, ''))[1],
        probe=_split_probe(installs, str(host.path), candidate_loads=True),
        fetch=lambda _source, ref: (TIP if ref != OLD else OLD, LOCK),
        candidate=lambda _config: '[ops]\n# the reviewed file the tip will run\n',
        follow=lambda _config, _probe: '',
    )
    assert code == 0
    assert 'config apply pending' in said
    assert 'standing GitHub token' in said  # the live refusal is named
    assert len(installs) == 1  # PLANTED CONTROL against a rollback: the tip stays


def test_a_tip_neither_the_live_file_nor_its_candidate_loads_under_is_restored(tmp_path: Path) -> None:
    host = _config(tmp_path)
    installs: list[list[str]] = []
    code, said = upgrade.run(
        host,
        stage=unstaged,
        install=lambda argv: (installs.append(list(argv)), (0, ''))[1],
        probe=_split_probe(installs, str(host.path), candidate_loads=False),
        fetch=lambda _source, ref: (TIP if ref != OLD else OLD, LOCK),
        candidate=lambda _config: '[ops]\n',
    )
    assert code == 1
    assert 'restored' in said
    assert 'standing GitHub token' in said  # the self-check names the key it refused
    assert installs[1][-1].endswith(f'@{OLD}')
