"""A seat FETCHES the prebuilt native keyed by its tree's build identity, behind a switch that defaults off.

Consumer v1, 2026-12-08: after every Rust land the shared venv's native was stale -- verify refused, production verbs
crashed on a missing symbol, and a seat that never builds native (D73) had no door but a build it may not run.
"""

import hashlib
import json
from pathlib import Path
from typing import cast

import pytest

from dev_lab.dev import _dep_bootstrap, buildidentity, lockpins, nativelane, nativeprebuilt
from dev_lab.dev.liverun import Census

_WIN = frozenset({'win_amd64'})
_WHEEL = 'example_native-0.0.0-cp313-abi3-win_amd64.whl'


def _native_tree(root: Path, *, prebuilt: bool | None) -> Path:
    """A project whose editable native path source is a cargo crate, with the switch as given."""
    switch = '' if prebuilt is None else f'[tool.dev_lab.native]\nprebuilt = {str(prebuilt).lower()}\n'
    (root / 'pyproject.toml').write_text(
        '[project]\nname="example"\nversion="0"\n'
        '[tool.uv]\npackage = false\n'
        '[tool.uv.sources]\nexample_native = { path = "native", editable = true }\n' + switch,
        encoding='utf-8',
    )
    (root / 'native').mkdir(exist_ok=True)
    (root / 'native' / 'Cargo.toml').write_text('[package]\nname="n"\n', encoding='utf-8')
    (root / 'native' / 'pyproject.toml').write_text('[build-system]\nbuild-backend="maturin"\n', encoding='utf-8')
    return root


def _asset(identity: str, content: bytes, wheel: str = _WHEEL) -> str:
    return nativeprebuilt.asset_name(identity, hashlib.sha256(content).hexdigest(), wheel)


def test_the_switch_defaults_off(tmp_path: Path) -> None:
    assert not nativeprebuilt.enabled(_native_tree(tmp_path, prebuilt=None))
    assert nativeprebuilt.enabled(_native_tree(tmp_path, prebuilt=True))


def test_an_asset_name_carries_identity_digest_and_wheel_and_parses_back() -> None:
    """Stored as ``.zip`` (a wheel is one): Gitea refuses a ``.whl`` attachment (422, forbidden extension)."""
    name = nativeprebuilt.asset_name('abcd', 'f' * 64, _WHEEL)
    assert name == f'native-abcd-{"f" * 16}-{_WHEEL}.zip'
    assert nativeprebuilt.parsed(name) == ('abcd', 'f' * 16, _WHEEL)
    assert nativeprebuilt.parsed('run-123-base.json.gz') is None


@pytest.mark.parametrize(
    ('wheel', 'fits'),
    [
        ('n-0.0.0-cp313-abi3-win_amd64.whl', True),  # abi3 at or below the running Python
        ('n-0.0.0-cp399-abi3-win_amd64.whl', False),  # abi3 above it
        ('n-0.0.0-cp313-abi3-linux_x86_64.whl', False),  # another system
        ('n-0.0.0-cp313-cp313-win_amd64.whl', True),  # version-specific, this Python
        ('n-0.0.0-cp312-cp312-win_amd64.whl', False),  # version-specific, another Python
    ],
)
def test_a_wheel_fits_this_seat_by_python_abi_and_platform(wheel: str, *, fits: bool) -> None:
    assert nativeprebuilt.fits(wheel, platforms=_WIN, python=(3, 13)) is fits


def test_a_manylinux_wheel_fits_a_linux_seat_of_its_arch() -> None:
    wheel = 'n-0.0.0-cp313-abi3-manylinux_2_28_x86_64.whl'
    assert nativeprebuilt.fits(wheel, platforms=frozenset({'linux_x86_64'}), python=(3, 13))
    assert not nativeprebuilt.fits(wheel, platforms=frozenset({'linux_aarch64'}), python=(3, 13))


def test_plan_fetches_verifies_and_caches_the_wheel_of_each_native(tmp_path: Path) -> None:
    root = _native_tree(tmp_path, prebuilt=True)
    content = b'wheel bytes'
    assets = {_asset('a1', content): content, _asset('0ff', b'x'): b'x'}
    fetched: list[str] = []

    def download(name: str) -> bytes:
        fetched.append(name)
        return assets[name]

    found = nativeprebuilt.plan(root, {'example-native': 'a1'}, names=lambda: tuple(assets), download=download,
                                platforms=_WIN, python=(3, 13))  # fmt: skip
    assert found is not None
    wheel = found['example-native']
    assert wheel.name == _WHEEL
    assert wheel.read_bytes() == content
    again = nativeprebuilt.plan(root, {'example-native': 'a1'}, names=lambda: (), download=download,
                                platforms=_WIN, python=(3, 13))  # fmt: skip
    assert again == found
    assert len(fetched) == 1, 'a cached identity is never fetched twice'


def test_plan_refuses_a_download_whose_digest_is_not_its_name(tmp_path: Path) -> None:
    root = _native_tree(tmp_path, prebuilt=True)
    name = _asset('a1', b'good')
    found = nativeprebuilt.plan(root, {'example-native': 'a1'}, names=lambda: (name,), download=lambda _n: b'bad',
                                platforms=_WIN, python=(3, 13))  # fmt: skip
    assert found is None
    assert not list((root / '.venvs' / nativeprebuilt.CACHE).rglob('*.whl'))


def test_plan_is_none_when_off_or_any_native_has_no_wheel(tmp_path: Path) -> None:
    content = b'w'
    names = (_asset('a1', content),)
    (tmp_path / 'off').mkdir()
    off = _native_tree(tmp_path / 'off', prebuilt=None)
    kwargs = {'names': lambda: names, 'download': lambda _n: content, 'platforms': _WIN, 'python': (3, 13)}
    assert nativeprebuilt.plan(off, {'example-native': 'a1'}, **kwargs) is None
    on = _native_tree(tmp_path, prebuilt=True)
    assert nativeprebuilt.plan(on, {'example-native': 'a1', 'second': 'b2'}, **kwargs) is None


def test_a_fetched_native_is_judged_like_a_built_one(tmp_path: Path) -> None:
    """The installed wheel names its source tree, so the identity stamp and the stale refusal still read it."""
    (tmp_path / 'tree').mkdir()
    root = _native_tree(tmp_path / 'tree', prebuilt=True)
    site = tmp_path / 'env' / 'Lib' / 'site-packages'
    info = site / 'example_native-0.0.0.dist-info'
    info.mkdir(parents=True)
    (info / 'METADATA').write_text('Metadata-Version: 2.1\nName: example_native\nVersion: 0.0.0\n', encoding='utf-8')
    (info / 'direct_url.json').write_text(json.dumps({'url': 'file:///wheel.whl', 'archive_info': {}}), 'utf-8')
    nativeprebuilt.mark_source(tmp_path / 'env', {'example-native': root / 'native'})
    tree = buildidentity.declared(root)['example-native']
    buildidentity.stamp(tmp_path / 'env', {'example-native': tree})
    assert buildidentity.installed(tmp_path / 'env') == {'example-native': tree}


def _phases(tmp_path: Path, *, wheels: dict[str, Path] | None, opted_out: bool, monkeypatch) -> list[tuple]:
    calls: list[tuple] = []
    monkeypatch.setattr(nativeprebuilt, 'resolved', lambda _root, _natives: wheels)
    monkeypatch.setattr(nativelane, 'opted_out', lambda _root: opted_out)
    monkeypatch.setattr(nativeprebuilt, 'enabled', lambda _root: True)

    def sync(natives, flags, *, census, wheels=None) -> int:
        del census
        calls.append((dict(natives), tuple(flags), wheels))
        return 0

    root = tmp_path
    (root / 'pyproject.toml').write_text('[project]\nname="example"\nversion="0"\n', encoding='utf-8')
    census = cast('Census', None)
    _dep_bootstrap.in_phases(root, tmp_path / 'live', {'native': 'moved'}, sync, census=census, first=False)
    return calls


def test_in_phases_installs_the_fetched_wheel_beside_a_python_only_sync(tmp_path: Path, monkeypatch) -> None:
    wheel = tmp_path / _WHEEL
    calls = _phases(tmp_path, wheels={'native': wheel}, opted_out=True, monkeypatch=monkeypatch)
    assert calls == [({'native': 'moved'}, ('--no-install-package=native',), {'native': wheel})]


def test_a_no_build_seat_without_a_wheel_names_the_door_and_never_builds(tmp_path, monkeypatch, capsys) -> None:
    calls = _phases(tmp_path, wheels=None, opted_out=True, monkeypatch=monkeypatch)
    assert [flags for _n, flags, _w in calls] == [('--no-install-package=native',)], 'the Python env only'
    out, err = capsys.readouterr()
    assert 'NATIVE-PREBUILT-ABSENT' in out + err
    assert 'tests/rust' in out + err


def test_a_native_capable_seat_without_a_wheel_builds_and_names_the_identity(tmp_path, monkeypatch, capsys) -> None:
    calls = _phases(tmp_path, wheels=None, opted_out=False, monkeypatch=monkeypatch)
    assert calls == [({'native': 'moved'}, ('--reinstall-package=native',), None)]
    assert 'native@moved' in ''.join(capsys.readouterr())


def test_an_identity_counted_by_another_dev_lab_than_the_lock_says_so(tmp_path: Path, monkeypatch) -> None:
    """2027-01-02: an older dev-lab counted another identity, and built for 50 minutes what the forge held."""
    lock = '[[package]]\nname = "dev-lab"\nsource = { git = "https://f/o/dev-lab.git#%s" }\n'
    (tmp_path / 'uv.lock').write_text(lock % ('b' * 40), encoding='utf-8')
    here = lambda commit: lambda: (lockpins.Installed('dev-lab', commit * 40),)  # noqa: E731
    monkeypatch.setattr(lockpins, 'installed_git', here('a'))
    said = nativeprebuilt.unheld(tmp_path, {'native': 'moved'})
    assert 'dev-lab aaaaaaaaaaaa' in said
    assert 'locks bbbbbbbbbbbb' in said
    monkeypatch.setattr(lockpins, 'installed_git', here('b'))
    assert 'locks' not in nativeprebuilt.unheld(tmp_path, {'native': 'moved'}), 'PLANTED CONTROL: the same tool'


def _publishing(root: Path, *, held: tuple[str, ...]) -> tuple[int, list[list[str]], list[Path]]:
    """``publish`` over *root* with a fake build that writes one wheel; the build argvs and attached paths."""
    built: list[list[str]] = []
    attached: list[Path] = []

    class _Done:
        returncode = 0

    def run(argv: list[str], **_kw: object) -> _Done:
        built.append(argv)
        Path(argv[argv.index('--out-dir') + 1], _WHEEL).write_bytes(b'w')
        return _Done()

    code = nativeprebuilt.publish(root, attach=attached.append, run=run, held=held, platforms=_WIN, python=(3, 13))
    return code, built, attached


def test_publish_skips_an_identity_already_held_for_this_platform(tmp_path: Path, monkeypatch) -> None:
    """A tests/rust PASS at every integration tip publishes only when the Rust tree's identity moved."""
    monkeypatch.setattr(nativeprebuilt, '_dirty', lambda _root, _source: False)
    root = _native_tree(tmp_path, prebuilt=True)
    identity = buildidentity.sources(root)['example-native'][1]
    code, built, attached = _publishing(root, held=(_asset(identity, b'w'),))
    assert (code, built, attached) == (0, [], [])
    other = _asset(identity, b'w', 'example_native-0.0.0-cp313-abi3-manylinux_2_28_x86_64.whl')
    code, built, attached = _publishing(root, held=(other, _asset('0ff', b'w')))
    assert code == 0
    assert len(built) == 1
    assert [p.name for p in attached] == [_asset(identity, b'w')]


@pytest.mark.parametrize(
    ('context', 'ref', 'returncode', 'switch', 'due'),
    [
        ('tests/rust', 'integrate/main', 0, True, True),
        ('tests/rust', 'refs/heads/integrate/main', 0, True, True),
        ('tests/rust', 'integrate/main', 1, True, False),
        ('tests/rust', 'pr/x/integration', 0, True, False),
        ('tests/python', 'integrate/main', 0, True, False),
        ('tests/rust', 'integrate/main', 0, None, False),
    ],
)
def test_publication_is_due_after_a_native_pass_at_the_integration_tip(
    tmp_path: Path, monkeypatch, context: str, ref: str, returncode: int, *, switch: bool | None, due: bool
) -> None:
    from dev_lab.dev import checkoutfollow  # noqa: PLC0415

    monkeypatch.setattr(checkoutfollow, 'integration', lambda _root: 'integrate/main')
    root = _native_tree(tmp_path, prebuilt=switch)
    assert nativeprebuilt.due(root, context=context, ref=ref, returncode=returncode) is due


def test_after_pass_publishes_through_the_records_home_and_never_raises(tmp_path: Path, monkeypatch, capsys) -> None:
    root = _native_tree(tmp_path, prebuilt=True)
    monkeypatch.setattr(nativeprebuilt, 'due', lambda *_a, **_k: True)
    seen: dict[str, object] = {}

    def publish(tree: Path, *, attach, held) -> int:
        seen.update(tree=tree, held=tuple(held))
        attach(tree / 'w.whl')
        return 0

    monkeypatch.setattr(nativeprebuilt, 'publish', publish)
    attached: list[Path] = []
    nativeprebuilt.after_pass(root, context='tests/rust', ref='integrate/main', returncode=0,
                              names=lambda: ('a',), attach=attached.append)  # fmt: skip
    assert seen == {'tree': root, 'held': ('a',)}
    assert attached == [root / 'w.whl']

    def broken() -> tuple[str, ...]:
        down = 'forge down'
        raise OSError(down)

    nativeprebuilt.after_pass(root, context='tests/rust', ref='integrate/main', returncode=0,
                              names=broken, attach=attached.append)  # fmt: skip
    out, err = capsys.readouterr()
    assert 'forge down' in out + err, 'a failed publication is said, never a changed verdict'
