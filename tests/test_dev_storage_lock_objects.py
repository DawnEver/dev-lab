"""L3: ``storage.lock_objects`` -- the family's store of lock-named objects, proven reached, capped."""

from __future__ import annotations

import hashlib
import sys
import textwrap
from pathlib import Path

import pytest
from lab_commons.compute.store import ArrivalMismatch
from lab_commons.objects import REFERENCE, OutOfScope, OverCapacity
from lab_commons.storage import Storage, StorageError, declared

from dev_lab.dev.storage import StoreUnreached, lock_objects

BIG = b'\x02' * 6000

#: A stand-in rclone over a directory: ``lsd`` is the reach proof, the rest is the object store's traffic.
_FAKE_RCLONE = """
import json, os, shutil, sys
from pathlib import Path
base = Path(os.environ['FAKE_RCLONE_ROOT'])
argv = sys.argv[1:]
at = next(i for i, a in enumerate(argv) if a in {'lsd', 'lsjson', 'copyto', 'deletefile', 'size'})
args = [a for a in argv[at:] if not a.startswith('-')]
def local(spec):
    remote, _, path = spec.partition(':')
    target = (base / remote / path).resolve()
    if not target.is_relative_to(base.resolve()):
        sys.stderr.write(f'fake rclone: {spec} resolves outside the fake remote root'); sys.exit(5)
    return target
verb = args[0]
if verb == 'lsd':
    if not (base / args[1].rstrip(':')).is_dir():
        sys.stderr.write('ERROR : AccessDenied'); sys.exit(1)
    print('          -1 2026-11-23 00:00:00        -1 bucket')
elif verb == 'lsjson':
    root = local(args[1])
    if not root.is_dir():
        sys.stderr.write('directory not found'); sys.exit(3)
    print(json.dumps([{'Path': p.relative_to(root).as_posix(), 'Size': p.stat().st_size}
                      for p in sorted(root.rglob('*')) if p.is_file()]))
elif verb == 'size':
    root = local(args[1])
    print(json.dumps({'bytes': sum(p.stat().st_size for p in root.rglob('*') if p.is_file()) if root.is_dir() else 0}))
elif verb == 'copyto':
    src, dst = args[1], args[2]
    if ':' in src[2:]:
        Path(dst).parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(local(src), dst)
    else:
        target = local(dst); target.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(src, target)
elif verb == 'deletefile':
    local(args[1]).unlink()
else:
    sys.exit(2)
"""


@pytest.fixture
def cloud(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[tuple[str, ...], Path]:
    """A fake rclone over a directory standing in for the remote."""
    root = tmp_path / 'cloud'
    root.mkdir()
    script = tmp_path / 'rclone.py'
    script.write_text(textwrap.dedent(_FAKE_RCLONE), encoding='utf-8')
    monkeypatch.setenv('FAKE_RCLONE_ROOT', str(root))
    return (sys.executable, str(script)), root


def _family(
    tmp_path: Path, *, objects: str | None = 'bucket:vault', cap: str = '20 GiB', placed: bool = True
) -> Storage:
    """A family declaring the remote ``bucket`` (every machine reaching it) and, unless ``None``, its object store."""
    secret = tmp_path / 'secrets' / 'bucket'
    if placed:
        secret.parent.mkdir(parents=True, exist_ok=True)
        secret.write_text('secret_access_key = "s3cr3t"\n', encoding='utf-8')
    remote = {'type': 's3', 'secret_keys': ['secret_access_key'], 'reach': {'credentials_file': str(secret)}}
    keys = {'objects': objects, 'objects_cap': cap} if objects else {}
    return declared({}, {'storage': {'remotes': {'bucket': remote}, **keys}})


def _checkout(tmp_path: Path) -> Path:
    tree = tmp_path / 'repo'
    tree.mkdir()
    return tree


def test_a_declared_reached_store_takes_a_lock_named_object_into_the_one_namespace(
    tmp_path: Path, cloud: tuple[tuple[str, ...], Path]
) -> None:
    """Declared and reached: the door proves the listing, then a lock-named object goes up and comes back re-hashed."""
    rclone, root = cloud
    (root / 'bucket').mkdir()
    conf = tmp_path / 'conf' / 'rclone.conf'
    objects = lock_objects(_checkout(tmp_path), declared=_family(tmp_path), rclone=rclone, to=conf)
    assert objects is not None
    assert (objects.remote, objects.cap) == ('bucket:vault', 20 * 1024**3)
    assert objects.rclone[-1] == f'--config={conf}', 'every call reads the rendered config, never a default'
    big = tmp_path / 'big.bin'
    big.write_bytes(BIG)
    sha = hashlib.sha256(BIG).hexdigest()
    with pytest.raises(OutOfScope, match=r'ORACLE-SCOPE: big\.bin .* is named by no lock'):
        objects.put(big, lock=set(), kind=REFERENCE)
    stored = objects.put(big, lock={sha}, kind=REFERENCE)
    assert stored.key == f'sha256/{sha}'
    assert objects.fetch(sha, tmp_path / 'back.bin', lock={sha}).read_bytes() == BIG
    (root / 'bucket' / 'vault' / stored.key).write_bytes(b'tampered')
    with pytest.raises(ArrivalMismatch):
        objects.fetch(sha, tmp_path / 'again.bin', lock={sha})


def test_the_family_cap_is_the_one_the_door_refuses_at(tmp_path: Path, cloud: tuple[tuple[str, ...], Path]) -> None:
    """ORACLE-CAPACITY from the declared cap, not a number in code. PLANTED CONTROL: the larger cap above admits it."""
    rclone, root = cloud
    (root / 'bucket').mkdir()
    family = _family(tmp_path, cap='5000 B')
    objects = lock_objects(_checkout(tmp_path), declared=family, rclone=rclone, to=tmp_path / 'c.conf')
    assert objects is not None
    big = tmp_path / 'big.bin'
    big.write_bytes(BIG)
    with pytest.raises(OverCapacity, match=r'ORACLE-CAPACITY: big\.bin asks 6000 bytes .* its cap is 5000 bytes'):
        objects.put(big, lock={hashlib.sha256(BIG).hexdigest()}, kind=REFERENCE)
    assert not (root / 'bucket' / 'vault').exists()


@pytest.mark.parametrize('placed', ['yes', ''], ids=['listing-refused', 'no-secret-placed'])
def test_a_declared_unreached_store_is_refused_by_name_with_its_door(
    tmp_path: Path, cloud: tuple[tuple[str, ...], Path], placed: str
) -> None:
    """PLANTED CONTROL: declared but not reached is refused naming the store and its door, never a local fallback."""
    rclone, _root = cloud  # no bucket directory: the listing is refused
    door = r"store 'bucket:vault'.*secretplace enter --remote bucket.*distribute --remote bucket.*storage check bucket"
    with pytest.raises(StoreUnreached, match=door):
        lock_objects(_checkout(tmp_path), declared=_family(tmp_path, placed=bool(placed)), rclone=rclone,
                     to=tmp_path / 'c.conf')  # fmt: skip


def test_an_undeclared_store_is_none_and_nothing_is_probed(tmp_path: Path) -> None:
    """PLANTED CONTROL: no ``[storage] objects`` -- no store, no rclone asked."""
    assert lock_objects(_checkout(tmp_path), declared=_family(tmp_path, objects=None), rclone=('absent',)) is None


def test_a_family_still_declaring_the_run_store_is_refused_by_name() -> None:
    """There is no run store to resolve (user ruling 2026-11-30): the retired key names its door, it is never read."""
    remote = {'type': 's3', 'secret_keys': ['secret_access_key']}
    with pytest.raises(StorageError, match='runs is retired: the run store is retired'):
        declared({}, {'storage': {'remotes': {'bucket': remote}, 'runs': 'bucket:vault'}})
