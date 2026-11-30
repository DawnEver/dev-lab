"""ONE NEED REGISTRY (T2, 2026-11-24): a test declares its needs; a declared need found missing FAILS by name."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_lab.dev import needs
from dev_lab.dev.producer import PRODUCING_VAR

pytest_plugins = ['pytester']

_MANIFEST = (
    '[project]\nname="example"\nversion="0"\n'
    '[project.optional-dependencies]\nplot=["matplotlib"]\nfast-io=["orjson"]\n'
    '[tool.lab_commons.tests]\nresources=["jmag", "windows", "extra_plot", "extra_fast_io", "data_meas"]\n'
    '[tool.dev_lab.needs]\ndata={meas="MEAS_ROOT"}\n'
)


def _root(tmp_path: Path, text: str = _MANIFEST) -> Path:
    (tmp_path / 'pyproject.toml').write_text(text, encoding='utf-8')
    return tmp_path


@pytest.mark.parametrize(
    ('spelled', 'kind', 'name', 'marker'),
    [
        ('jmag', 'tool', 'jmag', 'jmag'),
        ('os:windows', 'os', 'windows', 'windows'),
        ('extra:fast-io', 'extra', 'fast-io', 'extra_fast_io'),
        ('data:meas', 'data', 'meas', 'data_meas'),
    ],
)
def test_every_kind_parses_to_its_resource_marker(
    tmp_path: Path, spelled: str, kind: str, name: str, marker: str
) -> None:
    need = needs.parse(spelled, root=_root(tmp_path))
    assert (need.kind, need.name, need.marker) == (kind, name, marker)


@pytest.mark.parametrize(
    ('spelled', 'named'),
    [
        ('jmagg', "'jmagg'"),  # a typo of a tool: no CHECKS row
        ('os:beos', "'beos'"),
        ('extra:nope', "'nope'"),  # not in [project.optional-dependencies]
        ('data:attic', "'attic'"),  # not in [tool.dev_lab.needs] data
        ('gpu:a100', "'gpu'"),  # an unknown kind
    ],
)
def test_an_unregistered_need_is_refused_by_name(tmp_path: Path, spelled: str, named: str) -> None:
    with pytest.raises(needs.UnregisteredNeed, match=named):
        needs.parse(spelled, root=_root(tmp_path))


def test_a_registered_need_whose_marker_the_repo_does_not_declare_is_refused(tmp_path: Path) -> None:
    """Its test would land in ``base`` and run on every host: refused, naming the resources row to add."""
    root = _root(tmp_path)
    with pytest.raises(needs.UnregisteredNeed, match=r'femm.*\[tool\.lab_commons\.tests\] resources'):
        needs.parse('femm', root=root)


def test_presence_reads_each_kind(tmp_path: Path) -> None:
    """Each probe answers present AND absent -- the PLANTED CONTROL for every kind."""
    root = _root(tmp_path)
    store = tmp_path / 'store'
    store.mkdir()
    host = needs.Host(
        system='windows',
        tool=lambda tool: tool == 'jmag',
        installed=lambda dist: dist == 'matplotlib',
        environ={'MEAS_ROOT': str(store)},
    )
    assert host.missing(needs.parse('jmag', root=root), root=root) is None
    assert host.missing(needs.parse('os:windows', root=root), root=root) is None
    assert host.missing(needs.parse('extra:plot', root=root), root=root) is None
    assert host.missing(needs.parse('data:meas', root=root), root=root) is None
    bare = needs.Host(system='linux', tool=lambda _t: False, installed=lambda _d: False, environ={})
    assert 'jmag' in (bare.missing(needs.parse('jmag', root=root), root=root) or '')
    assert 'windows' in (bare.missing(needs.parse('os:windows', root=root), root=root) or '')
    assert 'matplotlib' in (bare.missing(needs.parse('extra:plot', root=root), root=root) or '')
    assert 'MEAS_ROOT' in (bare.missing(needs.parse('data:meas', root=root), root=root) or '')


_RUNNER_MANIFEST = (
    '[project]\nname="example"\nversion="0"\n[tool.lab_commons.tests]\nresources=["windows", "linux", "macos"]\n'
)


def _elsewhere(pytester: pytest.Pytester) -> str:
    """A suite with one test needing another OS and one needing this one; the other OS's name."""
    pytester.makefile('.toml', pyproject=_RUNNER_MANIFEST)
    here = needs.Host.this().system
    other = next(name for name in ('windows', 'linux', 'macos') if name != here)
    pytester.makepyfile(
        f'import pytest\nfrom dev_lab.dev.needs import needs\n'
        f'@needs("os:{other}")\ndef test_elsewhere():\n    pass\n'
        f'@pytest.mark.{other}\ndef test_bare_marker_elsewhere():\n    pass\n'
        f'@needs("os:{here}")\ndef test_here():\n    pass\n'
    )
    return other


def test_a_produced_test_missing_its_need_fails_never_skips(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In the forge producer's run (routing put it here) a missing need FAILS naming it; a present one passes."""
    monkeypatch.setenv(PRODUCING_VAR, 'tests/base@host')
    other = _elsewhere(pytester)
    result = pytester.runpytest('-p', 'no:cacheprovider')
    result.assert_outcomes(passed=1, failed=2)
    result.stdout.fnmatch_lines([f'*need os:{other}*missing on this host*'])


def test_a_measured_test_missing_its_need_is_not_runnable_here_never_failed(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-11-30: a targeted verify of a FEMM test on a host without FEMM failed it as if broken.

    Outside a producer nothing routed it: each test missing a need -- by ``@needs`` or a bare declared resource
    marker -- is a skip NAMING the need and the door, never a red. PLANTED CONTROL: the present need still runs.
    """
    monkeypatch.delenv(PRODUCING_VAR, raising=False)
    other = _elsewhere(pytester)
    result = pytester.runpytest('-p', 'no:cacheprovider', '-rs')
    result.assert_outcomes(passed=1, skipped=2)
    result.stdout.fnmatch_lines([f'*not runnable here: needs os:{other}*forge routes it*'])


def test_an_unregistered_need_on_a_test_is_refused_at_collection(pytester: pytest.Pytester) -> None:
    pytester.makefile('.toml', pyproject=_RUNNER_MANIFEST)
    pytester.makepyfile('from dev_lab.dev.needs import needs\n@needs("os:beos")\ndef test_x():\n    pass\n')
    result = pytester.runpytest('-p', 'no:cacheprovider')
    result.stderr.fnmatch_lines(["*test_x*'beos'*"])
    assert result.ret != 0


def test_a_test_needing_an_extra_not_installed_is_refused_by_name_never_skipped(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """v1 #13 65208: an extra is installable here, so its lack is a named refusal with the door, on every run.

    Both spellings: ``@needs("extra:...")`` and a resource marker ``[tool.dev_lab.dep] needs`` maps to an extra.
    PLANTED CONTROL: a test needing an installed extra runs.
    """
    monkeypatch.delenv(PRODUCING_VAR, raising=False)
    pytester.makefile(
        '.toml',
        pyproject=(
            '[project]\nname="example"\nversion="0"\n'
            '[project.optional-dependencies]\nheavy=["no-such-dist-xyz"]\nlight=["pytest"]\n'
            '[tool.lab_commons.tests]\nresources=["learn", "extra_heavy", "extra_light"]\n'
            '[tool.dev_lab.dep]\nextras=[]\nneeds={learn="heavy"}\n'
        ),
    )
    pytester.makepyfile(
        'import pytest\nfrom dev_lab.dev.needs import needs\n'
        '@needs("extra:heavy")\ndef test_spelled():\n    pass\n'
        '@pytest.mark.learn\ndef test_marked():\n    pass\n'
        '@needs("extra:light")\ndef test_present():\n    pass\n'
    )
    result = pytester.runpytest('-p', 'no:cacheprovider')
    result.assert_outcomes(passed=1, failed=2)
    result.stdout.fnmatch_lines(['*needs extra `heavy` -- door: python -m dev_lab.dev.dep --sync --with heavy*'])
