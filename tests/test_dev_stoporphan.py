"""An orphan of this checkout: its place, its session identity, the holders that could own it, one snapshot."""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import time
from pathlib import Path

from lab_commons.census import Process
from lab_commons.liveness import creation_stamp

from dev_lab.dev.harness import Session, session
from dev_lab.dev.procenv import IDENTITY_KEYS, another_session, process_identity, same_session, session_identity
from dev_lab.dev.proctable import snapshot, subtree
from dev_lab.dev.stoporphan import Holder, judge, normalized, regenerable_place

_ME = {'LAB_SESSION': 'lab-session-0001', 'CLAUDE_CODE_SESSION_ID': 'native-session-mine'}
_OTHER = {'LAB_SESSION': 'lab-session-0001', 'CLAUDE_CODE_SESSION_ID': 'native-session-other'}
_MINE = Session(tuple(_ME.items()))
_WINDOWS = os.name == 'nt'


# --- identity: whose a process is, from its own environment ---------------------------------------------------------


def test_the_identity_is_the_session_keys_only_never_another_variable() -> None:
    """Another process's block is parsed by procenv; this process's own ids are read at the harness entry."""
    env = {**_ME, 'GITEA_TOKEN': 'secret-value', 'PATH': '/bin'}
    assert session_identity(env) == _ME
    assert session(IDENTITY_KEYS, env).as_dict() == _ME
    assert session(IDENTITY_KEYS, {'PATH': '/bin'}) == Session()


def test_same_session_needs_a_native_id_and_every_key_equal() -> None:
    """PLANTED: LAB_SESSION alone is a launcher's, shared by several sessions (measured 2026-11-28) -- never enough."""
    assert same_session(_ME, _ME)
    assert not same_session(_OTHER, _ME)
    assert not same_session(None, _ME)
    assert not same_session({'LAB_SESSION': 'lab-session-0001'}, _ME)
    launcher_only = {'LAB_SESSION': 'lab-session-0001'}
    assert not same_session(launcher_only, launcher_only)
    assert another_session(_OTHER, _ME)
    assert not another_session({}, _ME)  # a forge producer names no session: it is not provably another's
    assert not another_session(None, _ME)


def test_a_child_carries_the_identity_its_creator_handed_it() -> None:
    """Read from the child's OWN environment block; a box that cannot read one says None, never a match."""
    handed = {'LAB_SESSION': f'lab-e2e-{os.getpid()}', 'CLAUDE_CODE_SESSION_ID': f'native-e2e-{os.getpid()}'}
    child = subprocess.Popen(
        [sys.executable, '-c', 'import time; time.sleep(60)'], env={**os.environ, **handed},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        seen = None
        for _ in range(50):
            seen = process_identity(child.pid)
            if seen:
                break
            time.sleep(0.1)
        if sys.platform in {'win32', 'linux'}:
            assert seen is not None
            assert {key: seen.get(key) for key in handed} == handed
        else:
            assert seen is None
    finally:
        child.kill()
        child.wait(timeout=30)


# --- one snapshot, and a subtree that never crosses a stale ppid ------------------------------------------------------


def test_a_snapshot_names_the_pids_whose_row_moved_between_its_two_reads() -> None:
    reads = iter(
        [
            (Process(10, 1, 'a.exe', 'a', 1.0, 'C:/w'), Process(11, 10, 'b.exe', 'b', 1.0, 'C:/w')),
            (Process(10, 1, 'a.exe', 'a', 1.0, 'C:/w'), Process(11, 99, 'x.exe', 'x', 0.1, 'C:/x')),
        ]
    )
    snap = snapshot({10: 5, 11: 6}.get, census=lambda: next(reads))
    assert snap.moved == frozenset({11})
    assert snap.table[11] == (10, 'b')
    assert snap.stamps == {10: 5, 11: 6}
    assert snap.cwds[10] == 'C:/w'
    assert snap.executables[11] == 'b.exe'


def test_a_subtree_never_descends_into_a_child_older_than_its_parent() -> None:
    """Windows ppids go stale: 30 names 20 as its parent but was created before 20 -- the number was reused."""
    table = {10: (1, 'root'), 20: (10, 'child'), 30: (20, 'older stranger'), 40: (20, 'grandchild')}
    born = {10: 100, 20: 110, 30: 50, 40: 120}.get
    assert subtree(table, 10, born) == [40, 20, 10]
    assert set(subtree(table, 10)) == {10, 20, 30, 40}  # without a clock nothing is proven older
    unreadable = {10: 100, 20: 110, 40: 120}.get  # an unreadable stamp proves nothing: the child stays
    assert 30 in subtree(table, 10, unreadable)


# --- place: both sides normalized alike, every form a census path can take ------------------------------------------


def test_the_cwd_places_it_in_output_or_scratch_and_the_executable_only_in_scratch(tmp_path: Path) -> None:
    """An executable under output/ is a shared built artifact (a native dll every session loads), never a place."""
    assert regenerable_place(tmp_path, str(tmp_path / 'output' / 'logs'), None).found is not None
    assert regenerable_place(tmp_path, str(tmp_path / 'scratch'), None).found is not None
    assert regenerable_place(tmp_path, None, str(tmp_path / 'scratch' / 'probe.exe')).found is not None
    built = regenerable_place(tmp_path, None, str(tmp_path / 'output' / 'native.dll'))
    assert built.found is None
    assert any("under 'output', not in scratch/" in miss for miss in built.misses)


def test_a_sibling_named_like_a_regenerable_tree_is_not_one(tmp_path: Path) -> None:
    place = regenerable_place(tmp_path, str(tmp_path / 'output2' / 'run'), None)
    assert place.found is None
    assert any("under 'output2'" in miss for miss in place.misses)


def test_case_and_the_drive_letter_compare_as_the_filesystem_does(tmp_path: Path) -> None:
    """Windows folds case (OUTPUT/ is output/, d: is D:); POSIX does not, so OUTPUT/ is no regenerable tree there."""
    shouted = regenerable_place(tmp_path, str(tmp_path / 'OUTPUT' / 'run'), None)
    assert (shouted.found is not None) == _WINDOWS
    text = str(tmp_path)
    flipped = text[0].swapcase() + text[1:] if _WINDOWS else text
    assert regenerable_place(Path(flipped), str(tmp_path / 'output'), None).found is not None


def test_a_verbatim_or_unc_census_path_compares_to_the_plain_checkout(tmp_path: Path) -> None:
    r"""A Windows census may report ``\\?\D:\...`` or ``\\?\UNC\host\share\...``; both name the plain path."""
    verbatim = regenerable_place(tmp_path, '\\\\?\\' + str(tmp_path / 'output' / 'run'), None)
    assert (verbatim.found is not None) == _WINDOWS
    share = '\\\\no-such-host-stoprun\\share\\repo'
    unc = regenerable_place(Path(share), '\\\\?\\UNC\\no-such-host-stoprun\\share\\repo\\output\\run', None)
    assert (unc.found is not None) == _WINDOWS


def _link(link: Path, target: Path) -> None:
    """A directory link: a junction on Windows (no privilege needed), a symlink elsewhere."""
    if _WINDOWS:
        import _winapi  # noqa: PLC0415 -- Windows-only, and the one junction call the stdlib has

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_a_linked_checkout_compares_through_the_link_both_ways(tmp_path: Path) -> None:
    real = tmp_path / 'real'
    (real / 'output' / 'run').mkdir(parents=True)
    linked = tmp_path / 'linked'
    _link(linked, real)
    assert regenerable_place(linked, str(real / 'output' / 'run'), None).found is not None
    assert regenerable_place(real, str(linked / 'output' / 'run'), None).found is not None
    assert normalized(linked) == normalized(real)


def test_a_miss_prints_what_was_compared(tmp_path: Path) -> None:
    elsewhere = tmp_path.parent / 'elsewhere'
    miss = regenerable_place(tmp_path / 'repo', str(elsewhere), None).misses[0]
    assert repr(normalized(elsewhere)) in miss
    assert repr(normalized(tmp_path / 'repo')) in miss


def test_a_cwd_in_another_checkout_s_output_names_its_repo_door(tmp_path: Path) -> None:
    mine, theirs = tmp_path / 'mine', tmp_path / 'theirs'
    for root in (mine, theirs):
        (root / '.git').mkdir(parents=True)
    miss = regenerable_place(mine, str(theirs / 'output' / 'run'), None).misses[0]
    assert f'run with --repo {theirs}' in miss


# --- the judgment: every condition named ------------------------------------------------------------------------------


def _judge(tmp_path: Path, **change: object) -> tuple[str | None, str]:
    table = {50: (40, 'sh loop.sh'), 51: (50, 'cargo test')}
    facts: dict = {
        'environments': {50: _ME},
        'holders': [],
        'claimed': set(),
        'cwd': str(tmp_path / 'output' / 'run'),
        'table': table,
    }
    facts |= change
    environments = facts['environments']

    def holders() -> list[Holder]:
        if isinstance(facts['holders'], Exception):
            raise facts['holders']
        return facts['holders']

    verdict = judge(
        50, facts['table'], orphans=(), born={40: 10, 50: 20, 51: 30}.get, claimed=lambda: facts['claimed'],
        place=regenerable_place(tmp_path, facts['cwd'], None), mine=_MINE,
        identity_of=environments.get, holders=holders,
    )  # fmt: skip
    return verdict.admitted, '\n'.join(verdict.failed)


def test_an_orphan_in_output_of_this_session_with_no_holder_is_admitted(tmp_path: Path) -> None:
    admitted, failed = _judge(tmp_path)
    assert admitted is not None, failed
    assert 'names this session' in admitted


def test_place_is_not_ownership_another_session_s_orphan_in_output_is_refused(tmp_path: Path) -> None:
    """PLANTED (#1128 review, blocking 1): every worktree's output resolves to MAIN's output/; place proves nothing."""
    for theirs, said in ((_OTHER, 'not this session'), ({}, 'no session'), (None, 'cannot be read')):
        admitted, failed = _judge(tmp_path, environments={50: theirs})
        assert admitted is None
        assert said in failed


def test_a_caller_naming_only_its_launcher_cannot_prove_ownership(tmp_path: Path) -> None:
    """LAB_SESSION is the launcher's, shared by several sessions (measured 2026-11-28): it alone proves nothing."""
    launcher = {'LAB_SESSION': 'lab-session-0001'}
    verdict = judge(
        50, {50: (40, 'sh loop.sh')}, orphans=(), born={40: 10, 50: 20}.get, claimed=set,
        mine=Session(tuple(launcher.items())),
        place=regenerable_place(tmp_path, str(tmp_path / 'output'), None), identity_of={50: launcher}.get,
        holders=list,
    )  # fmt: skip
    assert verdict.admitted is None
    assert any('names no native session id' in why for why in verdict.failed)


def test_a_live_holder_that_could_own_it_refuses_the_main_output_root(tmp_path: Path) -> None:
    """PLANTED (#1128 review, blocking 1): a dead-parent root in main/output/logs, an unrelated controller holding.

    A holder that names no session (a forge producer), this session, or an unreadable one could have started it; a
    holder provably of ANOTHER session could not -- the orphan carries this session's environment, not theirs.
    """
    root_cwd = str(tmp_path / 'output' / 'logs' / '26' / '11' / '28' / 'review')
    holder = [Holder(777, 'verify:D:/repo/.claude/worktrees/lane')]
    for theirs in ({}, _ME, None):
        admitted, failed = _judge(tmp_path, cwd=root_cwd, holders=holder, environments={50: _ME, 777: theirs})
        assert admitted is None
        assert 'a live holder could own it: 777' in failed
    admitted, failed = _judge(tmp_path, cwd=root_cwd, holders=holder, environments={50: _ME, 777: _OTHER})
    assert admitted is not None, failed
    admitted, failed = _judge(tmp_path, holders=OSError('journal locked'))
    assert admitted is None
    assert 'could not be read: journal locked' in failed


def test_every_failed_condition_is_named_at_once(tmp_path: Path) -> None:
    """Place, identity, parent and claim are all judged; the refusal names each that failed (#1128 review, item 10)."""
    alive = {50: (40, 'sh loop.sh'), 51: (50, 'cargo test'), 40: (1, 'bash -c agent')}
    admitted, failed = _judge(tmp_path, table=alive, cwd=str(tmp_path / 'src'), environments={50: _OTHER}, claimed={51})
    assert admitted is None
    for said in ("under 'src'", 'not this session', 'parent 40 is alive', '[51] holds a box claim'):
        assert said in failed


def test_the_real_reader_never_admits_a_process_of_another_environment(tmp_path: Path) -> None:
    """End to end on the reader: a sleeper handed ANOTHER session's ids is refused by the identity it carries."""
    (tmp_path / 'output').mkdir()
    child = subprocess.Popen(
        [sys.executable, '-c', 'import time; time.sleep(60)'], env={**os.environ, **_OTHER}, cwd=tmp_path / 'output',
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    stamp = creation_stamp(child.pid)
    try:
        table = {child.pid: (0, 'sleeper')}
        verdict = judge(
            child.pid, table, orphans=(), born=creation_stamp, claimed=set, mine=_MINE,
            place=regenerable_place(tmp_path, str(tmp_path / 'output'), None), identity_of=process_identity,
            holders=list,
        )  # fmt: skip
        assert verdict.admitted is None
    finally:
        with contextlib.suppress(OSError):
            if creation_stamp(child.pid) == stamp:
                child.kill()
        child.wait(timeout=30)
