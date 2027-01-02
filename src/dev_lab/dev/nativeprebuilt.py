"""THE NATIVE FOLLOWS THE TREE (PROPOSED, default OFF): a seat FETCHES the prebuilt native its tree's identity names.

Consumer v1, 2026-12-08: after every Rust land a shared venv's native was stale -- verify refused it, a production
verb crashed on a symbol the old binary lacked, and a seat that never builds native (D73) had no door. A native's
build identity (:func:`dev_lab.dev.buildidentity.identity`: its inputs' tracked contents) already names WHICH binary
a tree needs; this module lets a seat fetch that binary instead of building it.

* SWITCH. ``[tool.dev_lab.native] prebuilt = true`` in the repo's ``pyproject.toml``; absent or ``false`` leaves
  every path as it was (:func:`enabled`).
* STORE. A wheel lives on the forge's records home (:mod:`dev_lab.dev.forgerecords`) as :func:`asset_name`:
  ``native-<identity>-<sha256[:16]>-<wheel file name>.zip`` (Gitea refuses ``.whl``) -- the identity is the key,
  the digest is checked on fetch.
* FETCH. ``dep`` (:func:`dev_lab.dev._dep_bootstrap.in_phases`) asks :func:`resolved` for a fitting wheel of each
  declared native (:func:`fits`: this Python, ABI and platform); with all of them it syncs the Python env without the
  natives and installs the wheels in the same seat (:func:`installing`), each marked with its source tree
  (:data:`dev_lab.dev.buildidentity.SOURCE`) so the stamp, the env key and verify's stale refusal judge it as that
  tree's build. A fetched wheel is cached under ``.venvs/prebuilt/<identity>/``: one identity, one download.
* NO WHEEL. A native-capable seat builds as before; a source-only lane (:mod:`dev_lab.dev.nativelane`) publishes
  the Python env and names the door (:func:`absent`, NATIVE-PREBUILT-ABSENT) -- it never builds.
* PUBLISH. ``python -m dev_lab.dev.nativeprebuilt publish [ROOT]`` builds each declared native's wheel from a
  clean tree (cargo ``--locked``) and attaches it; the forge runs it after the native part passes at an
  integration tip (:func:`after_pass`, from :func:`dev_lab.dev.forgeproduce.produce`), only an identity not yet
  held. Design: docs-src/dev/forge.md#the-native-follows-the-tree-proposed.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
import sysconfig
import tempfile
import tomllib
from collections.abc import Callable, Iterable
from importlib import metadata
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.compute.durable import durable_write
from lab_commons.log import emit
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev import buildidentity, lockpins, nativelock
from dev_lab.dev._dep_network import CHILD_WALL_S, run_change
from dev_lab.dev.harness import child_env
from dev_lab.dev.venvpath import current_os_name, remedy_interpreter
from dev_lab.dev.venvpointer import HOME

__all__ = [
    'ABSENT', 'CACHE', 'NATIVE_PART', 'absent', 'after_pass', 'asset_name', 'due', 'enabled', 'fetched', 'fits',
    'installing', 'main', 'mark_source',
    'parsed',
    'plan', 'resolved',
]  # fmt: skip

#: The rule a seat without a wheel for its tree's identity is told about.
ABSENT: Final = 'NATIVE-PREBUILT-ABSENT'
#: Where fetched wheels are kept, under the checkout's ``.venvs``: ``<CACHE>/<identity>/<wheel>``.
CACHE: Final = 'prebuilt'
#: The part whose PASS at an integration tip publishes that tree's native wheels (:func:`after_pass`).
NATIVE_PART: Final = 'tests/rust'
_PREFIX: Final = 'native'
_DIGEST: Final = 16
_ASSET: Final = re.compile(
    rf'{_PREFIX}-(?P<identity>[0-9a-f]+)-(?P<digest>[0-9a-f]{{{_DIGEST}}})-(?P<wheel>.+\.whl)\.zip'
)
#: The stored suffix: Gitea refuses a ``.whl`` attachment (422, forbidden extension) and a wheel IS a zip.
_STORED: Final = '.zip'
_CPYTHON: Final = re.compile(r'cp(\d)(\d+)')
_LINUX_FAMILIES: Final = ('manylinux', 'musllinux')


def enabled(root: Path) -> bool:
    """Whether *root* declares ``[tool.dev_lab.native] prebuilt = true``; the default is ``False``."""
    try:
        doc = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    except OSError, tomllib.TOMLDecodeError:
        return False
    return doc.get('tool', {}).get('dev_lab', {}).get('native', {}).get('prebuilt') is True


def asset_name(identity: str, sha256: str, wheel: str) -> str:
    """The forge asset name of *wheel*, built from inputs of *identity*, whose content hashes to *sha256*."""
    return f'{_PREFIX}-{identity}-{sha256[:_DIGEST]}-{wheel}{_STORED}'


def parsed(name: str) -> tuple[str, str, str] | None:
    """``(identity, digest, wheel)`` of an asset :func:`asset_name` named; ``None`` for any other asset."""
    found = _ASSET.fullmatch(name)
    return (found['identity'], found['digest'], found['wheel']) if found else None


def _seat_platforms() -> frozenset[str]:
    return frozenset({re.sub(r'[-.]', '_', sysconfig.get_platform())})


def _platform_fits(tag: str, platforms: frozenset[str]) -> bool:
    if tag in platforms or tag == 'any':
        return True
    return tag.startswith(_LINUX_FAMILIES) and any(
        seat.startswith('linux_') and tag.endswith('_' + seat.removeprefix('linux_')) for seat in platforms
    )


def _python_fits(python_tag: str, abi: str, python: tuple[int, int]) -> bool:
    for one in python_tag.split('.'):
        if one in {'py3', f'py{python[0]}{python[1]}'} and abi == 'none':
            return True
        if (found := _CPYTHON.fullmatch(one)) is None:
            continue
        built = (int(found[1]), int(found[2]))
        if 'abi3' in abi.split('.') and built <= python:
            return True
        if built == python and f'cp{python[0]}{python[1]}' in abi.split('.'):
            return True
    return False


def fits(wheel: str, *, platforms: frozenset[str] | None = None, python: tuple[int, int] | None = None) -> bool:
    """Whether *wheel* (a file name) installs on this seat: its Python and ABI tags, and its platform tag."""
    parts = wheel.removesuffix('.whl').split('-')
    if len(parts) < 5:  # noqa: PLR2004 -- name, version, python, abi, platform
        return False
    python_tag, abi, platform = parts[-3:]
    seat = platforms if platforms is not None else _seat_platforms()
    return _python_fits(python_tag, abi, python or (sys.version_info[0], sys.version_info[1])) and any(
        _platform_fits(tag, seat) for tag in platform.split('.')
    )


def _cached(folder: Path, platforms: frozenset[str] | None, python: tuple[int, int] | None) -> Path | None:
    held = sorted(folder.glob('*.whl')) if folder.is_dir() else []
    return next((one for one in held if fits(one.name, platforms=platforms, python=python)), None)


def _fetch(  # noqa: PLR0917 -- one lookup's six inputs, private
    identity: str,
    folder: Path,
    names: Iterable[str],
    download: Callable[[str], bytes],
    platforms: frozenset[str] | None,
    python: tuple[int, int] | None,
) -> Path | None:
    offered = [
        (name, digest, wheel)
        for name in names
        if (row := parsed(name)) and row[0] == identity and fits(wheel := row[2], platforms=platforms, python=python)
        for digest in (row[1],)
    ]
    if not offered:
        return None
    name, digest, wheel = offered[-1]  # the newest upload
    content = download(name)
    if not hashlib.sha256(content).hexdigest().startswith(digest):
        emit(f'[dep] prebuilt native {name}: its content does not hash to the digest its name carries; not used.')
        return None
    folder.mkdir(parents=True, exist_ok=True)
    return durable_write(folder / wheel, content)


def plan(
    root: Path,
    natives: dict[str, str],
    *,
    names: Callable[[], Iterable[str]],
    download: Callable[[str], bytes],
    platforms: frozenset[str] | None = None,
    python: tuple[int, int] | None = None,
) -> dict[str, Path] | None:
    """``{native: wheel path}`` fitting this seat for EVERY one of *natives* (``{name: identity}``), else ``None``.

    Off (:func:`enabled`), or any native without a fitting wheel, is ``None``: half a fetch never publishes. A cached
    identity is read from ``.venvs/prebuilt``; *names* (the store's asset names) and *download* are asked only for
    an identity not cached yet.
    """
    if not natives or not enabled(root):
        return None
    listed: list[str] | None = None
    found: dict[str, Path] = {}
    for name, identity in natives.items():
        folder = root / HOME / CACHE / identity
        if (wheel := _cached(folder, platforms, python)) is None:
            listed = list(names()) if listed is None else listed
            wheel = _fetch(identity, folder, listed, download, platforms, python)
        if wheel is None:
            return None
        found[name] = wheel
    return found


def resolved(root: Path, natives: dict[str, str]) -> dict[str, Path] | None:
    """:func:`plan` against *root*'s forge records home; a forge that cannot answer is no wheel, said once."""
    if not natives or not enabled(root):
        return None
    from dev_lab.dev import forgerecords  # noqa: PLC0415 -- the forge client is loaded only when the switch is on
    from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415

    try:
        client = client_for(root)
        listing = {item.name: item.url for item in forgerecords.listing(client)}
        return plan(root, natives, names=lambda: listing, download=lambda name: client.download(listing[name]))
    except (OSError, ValueError, RuntimeError) as cannot:
        emit(f'[dep] prebuilt native: the forge could not be read ({cannot}); no wheel is fetched.')
        return None


def _site(prefix: Path) -> list[str]:
    return [str(p) for p in (prefix / 'Lib' / 'site-packages', *prefix.glob('lib/python*/site-packages'))]


def fetched(prefix: Path) -> bool:
    """Whether the environment at *prefix* carries a fetched native: a plain sync would rebuild it editable."""
    return any(dist.read_text(buildidentity.SOURCE) for dist in metadata.distributions(path=_site(prefix)))


def mark_source(prefix: Path, sources: dict[str, Path]) -> None:
    """Write each native's source tree into its ``.dist-info`` in *prefix* (:data:`buildidentity.SOURCE`)."""
    for dist in metadata.distributions(path=_site(prefix)):
        name = re.sub(r'[-_.]+', '-', dist.metadata['Name'] or '').lower()
        if (source := sources.get(name)) is not None:
            (Path(str(dist.locate_file(''))) / _info_name(dist) / buildidentity.SOURCE).write_text(
                str(source.resolve()), encoding='utf-8'
            )


def _info_name(dist: metadata.Distribution) -> str:
    return re.sub(r'[-_.]+', '_', dist.metadata['Name']) + f'-{dist.version}.dist-info'


def installing(
    then: Callable[[], int],
    *,
    root: Path,
    wheels: dict[str, Path],
    uv: str,
    python: str,
    prefix: Path,
    run: Callable[..., Any],
    env: dict[str, str],
) -> Callable[[], int]:
    """*then*, preceded by installing *wheels* into *prefix* and marking each with its source tree."""

    def step() -> int:
        argv = [uv, 'pip', 'install', '--python', python, '--no-deps', '--reinstall', *map(str, wheels.values())]
        if code := run_change(argv, run=run, timeout=CHILD_WALL_S, cwd=root, environment=env):
            emit(f'REFUSED: dep: installing the prebuilt native wheel(s) failed (exit {code}); see the log above.')
            return code
        every = buildidentity.sources(root)
        mark_source(prefix, {name: every[name][0] for name in wheels if name in every})
        emit(f'[dep] prebuilt native fetched, not built: {", ".join(p.name for p in wheels.values())}')
        return then()

    return step


def absent(root: Path, natives: dict[str, str]) -> str:
    """The line a seat that never builds hears when no wheel exists for its tree's identity yet."""
    keys = ', '.join(f'{name}@{identity}' for name, identity in sorted(natives.items()))
    return (
        f'[dep] {ABSENT}: no prebuilt native exists yet for {keys} of {root}, and this seat never builds one; the '
        'Python env is published without it. Door: push, and read the native evidence from the forge part '
        'tests/rust (the forge publishes the wheel once that part passes at an integration tip), or ask the CC '
        '(D632) to publish it; then rerun dep --sync.'
    )


def unheld(root: Path, natives: dict[str, str]) -> str:
    """The line before a build from source with the switch on: the identity no wheel bears, and who counted it.

    Another dev-lab may count one tree's identity otherwise. Measured 2027-01-02: a lane bootstrapped by the main
    checkout's older one built for fifty minutes, three times, a native the forge held under the lane's own count.
    """
    keys = ', '.join(f'{name}@{identity}' for name, identity in sorted(natives.items()))
    said = f'[dep] {ABSENT}: the forge holds no wheel of {keys}; it is built from source here.'
    other = [(one, pin) for one, pin in lockpins.mismatches(
        lockpins.installed_git(), lockpins.locked_git(root / 'uv.lock')) if one.name == 'dev-lab']  # fmt: skip
    for one, pin in other:
        own = remedy_interpreter(root, os_name=current_os_name())
        said += (
            f' This dep is dev-lab {one.commit[:12]} and {root.as_posix()} locks {pin[:12]}, which may count another '
            f'identity: to look for its wheel, stop this and run {own} -m dev_lab.dev.dep --bootstrap {root.as_posix()}'
        )
    return said


def _dirty(root: Path, source: Path) -> bool:
    done = _door.run(
        [shutil.which('git') or 'git', '-C', str(root), 'status', '--porcelain', '--', str(source)],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=60,
    )  # fmt: skip
    return bool(done.returncode or done.stdout.strip())


def _held(names: Iterable[str], platforms: frozenset[str] | None, python: tuple[int, int] | None) -> set[str]:
    """The identities *names* already hold a wheel of for this seat's platform."""
    return {one[0] for name in names if (one := parsed(name)) and fits(one[2], platforms=platforms, python=python)}


def publish(
    root: Path,
    *,
    attach: Callable[[Path], object],
    run: Callable[..., Any] = _door.run,
    held: Iterable[str] = (),
    platforms: frozenset[str] | None = None,
    python: tuple[int, int] | None = None,
) -> int:
    """Build each declared native's wheel from *root*'s clean inputs and *attach* it under :func:`asset_name`.

    A native whose identity *held* (asset names already on the records home) has a wheel of for this seat is
    skipped: the tree's Rust inputs did not move, so its binary is already published.
    """
    have = _held(held, platforms, python)
    for name, (source, identity) in sorted(buildidentity.sources(root).items()):
        if identity in have:
            emit(f'[nativeprebuilt] {name}@{identity} is already published; not rebuilt.')
            continue
        inputs, _native = buildidentity.inputs_root(source)
        if _dirty(root, inputs):
            emit(f'REFUSED: nativeprebuilt: {inputs} has uncommitted edits; a published wheel is a clean tree`s.')
            return 1
        with tempfile.TemporaryDirectory(prefix=f'{TEMP_PREFIX}prebuilt-') as out:
            argv = [shutil.which('uv') or 'uv', 'build', '--wheel', '--out-dir', out, str(source)]
            if code := run(argv, cwd=root, env=child_env(dict(nativelock.LOCKED_ENV)), check=False).returncode:
                emit(f'REFUSED: nativeprebuilt: the wheel build of {name} failed (exit {code}).')
                return code
            for wheel in Path(out).glob('*.whl'):
                digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
                named = wheel.with_name(asset_name(identity, digest, wheel.name))
                attach(wheel.replace(named))
                emit(f'[nativeprebuilt] published {named.name}')
    return 0


def due(tree: Path, *, context: str, ref: str, returncode: int) -> bool:
    """Whether a part's result publishes *tree*'s natives: a :data:`NATIVE_PART` PASS at the integration tip."""
    if returncode != 0 or context != NATIVE_PART or not enabled(tree):
        return False
    from dev_lab.dev.checkoutfollow import integration  # noqa: PLC0415 -- read only once a native part passed

    return ref.removeprefix('refs/heads/') == integration(tree)


def after_pass(
    tree: Path,
    *,
    context: str,
    ref: str,
    returncode: int,
    names: Callable[[], Iterable[str]],
    attach: Callable[[Path], object],
) -> None:
    """Publish *tree*'s missing native wheels when :func:`due`; a failure is said, never raised into the verdict."""
    if not due(tree, context=context, ref=ref, returncode=returncode):
        return
    try:
        publish(tree, attach=attach, held=tuple(names()))
    except (OSError, ValueError, RuntimeError) as failed:
        emit(f'[nativeprebuilt] the wheels of {tree} were not published: {failed}')


def main(argv: list[str] | None = None) -> int:
    """``publish [ROOT]``: build and attach each declared native's wheel keyed by its tree identity."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.nativeprebuilt', description=__doc__)
    parser.add_argument('verb', choices=('publish',))
    parser.add_argument('root', nargs='?', type=Path, default=Path())
    root = parser.parse_args(argv).root.resolve()
    from dev_lab.dev import forgerecords  # noqa: PLC0415
    from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415

    client = client_for(root)
    return publish(
        root,
        attach=lambda path: forgerecords.attach(client, path, root=root),
        held=[item.name for item in forgerecords.listing(client)],
    )


if __name__ == '__main__':
    raise SystemExit(main())


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)
