"""THE PUSH GATE -- the family's ONE answer to "may this push go", read off the FORGE.

THE RULE (user rulings 2026-10-04, 2026-10-08 and 2026-10-09, forge plan section 6):

==================  ================================================  ===============================
destination         admitted                                          refused
==================  ================================================  ===============================
a lane              always -- a lane carries no result of its own      nothing
an integration ref  always -- parts are produced FROM pushed shas      nothing
the trunk           every required part of HEAD is a ``full`` PASS,   anything else, or the forge down
                    or ``incremental`` on a verified base chain
==================  ================================================  ===============================

PARTS ARE PRODUCED FROM PUSHED SHAS. A pushed integration sha lacking its parts IS the request
(:mod:`dev_lab.dev.forgetick`), so an integration push cannot wait for parts that only its push
makes possible. The trunk is where everything must already be green: HEAD's ``tests/<part>``
statuses (:mod:`dev_lab.dev.platformparts`) are read from the forge and composed -- every part a
PASS of scope ``full``, every platform some part hands ids to present, no id runnable nowhere. An
incremental part alone says nothing about the rest, so it is a trunk part only on a base chain that stands
(user ruling D141, :func:`dev_lab.dev.increment.stands`: each base an ancestor standing PASS, down to a full one).

THE FORGE IS THE ONE SOURCE, AND THERE IS NO LOCAL FALLBACK. The run cache is this box's memory of
its verify runs (:mod:`dev_lab.dev.runcache`) and decides no push: a result only this box can see is
a result no other workstation can check. If the forge cannot be read, the trunk WAITS --
the refusal names the remedy; nothing local stands in for it.

A PUSH DOES NO AUDIT WORK. A merge's lost or rewritten tests are checked when that merge is
COMMITTED (:mod:`dev_lab.dev.mergeaudit`, the ``commit-msg`` hook), never here: a push must never
block development (user ruling 2026-10-10).

THE STAMP GRAMMAR'S READER STAYS HERE. Runners still stamp their logs (``[verdict tree= env= tier=
selector=] RESULT`` and :mod:`dev_lab.dev.verify`'s flat line) as the evidence a ledger entry
points at, and :func:`parse_verdict_line` is the one reader of both. It does not decide a push.

WHY HERE AND NOT IN EACH CONSUMER. Three repos each carried a copy of this table and the copies
disagreed. :mod:`dev_lab.dev.famtests.localadmission` refuses a consumer that keeps one.
"""

from __future__ import annotations

import argparse
import dataclasses
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.hpc.retired import refusal
from lab_commons.log import emit
from lab_commons.outcomes import Conclusion

from dev_lab.dev import forgerepo
from dev_lab.dev.forge import _GIT, NoCredential, UnreadableRemote
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeoutbox import unprompted_client
from dev_lab.dev.forgestatus import CommitStatus, status_list
from dev_lab.dev.githooks._gitread import parse_push_lines
from dev_lab.dev.increment import Verdict, stands
from dev_lab.dev.lanepolicy import Policy, load_policy
from dev_lab.dev.logref import MARKER
from dev_lab.dev.platformparts import standing

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

__all__ = [
    'INTEGRATION',
    'LANE',
    'TRUNK',
    'TRUNK_SCOPE',
    'VERDICT_STAMP',
    'CitedVerdict',
    'Decision',
    'decide',
    'destination_of',
    'main',
    'parse_verdict_line',
]

#: The tiered stamp a consumer's gate runner writes: ``[verdict tree= env= tier= selector=] RESULT``.
VERDICT_STAMP: Final = '[verdict '

_TIERED: Final = re.compile(
    re.escape(VERDICT_STAMP)
    + r'tree=(?P<tree>\S+) env=(?P<env>\S+) tier=(?P<tier>\S+) selector=\S+\]\s+(?P<result>[A-Z]+)'
)
#: The untiered stamp :mod:`dev_lab.dev.verify` writes (:func:`dev_lab.dev.logref.stamp_line`).
_FLAT: Final = re.compile(
    '^' + re.escape(MARKER) + r'result=(?P<result>\w+) tree=(?P<tree>\S+) env=(?P<env>\S+) ', re.MULTILINE
)

LANE: Final = 'lane'
INTEGRATION: Final = 'integration'
TRUNK: Final = 'trunk'

#: The one scope whose parts the trunk admits: every id, not a re-run of named ones.
TRUNK_SCOPE: Final = 'full'

_GIT_TIMEOUT_S: Final = 120


@dataclass(frozen=True)
class CitedVerdict:
    """One parsed verdict line; ``tier`` is ``None`` for the untiered :mod:`verify` stamp."""

    tree: str
    env: str
    tier: str | None
    result: str
    line: str


@dataclass(frozen=True)
class Decision:
    """The decision and the text the hook prints."""

    allowed: bool
    message: str


def parse_verdict_line(text: str) -> CitedVerdict | None:
    """The LAST verdict line in *text*, in either grammar -- a verdict is written when a run ENDS."""
    found = [*_TIERED.finditer(text), *_FLAT.finditer(text)]
    if not found:
        return None
    last = max(found, key=lambda m: m.start())
    start = text.rfind('\n', 0, last.start()) + 1
    end = text.find('\n', last.start())
    line = text[start : len(text) if end < 0 else end].strip()
    tier = last.groupdict().get('tier')
    return CitedVerdict(tree=last['tree'], env=last['env'], tier=tier, result=last['result'].upper(), line=line)


def decide(
    destination: str,
    *,
    head: str,
    statuses: Callable[[], Sequence[CommitStatus]],
    chain: Callable[[], Verdict] | None = None,
) -> Decision:
    """Decide a push to *destination* by the table in this module's docstring.

    *statuses* reads HEAD's latest status per context from the forge; it is called only for the trunk,
    and any failure to read is a refusal (the trunk waits), never a pass. *chain* judges HEAD's incremental parts
    on their bases (:func:`dev_lab.dev.increment.stands`); asked only when a part is not a full PASS.
    """
    if destination in {LANE, INTEGRATION}:
        return Decision(
            allowed=True,
            message=(
                f'[pushgate] {destination}: admitted with no part -- parts are produced from pushed shas; '
                'only the trunk needs every part green.'
            ),
        )
    try:
        found = tuple(statuses())
    except (ForgeCallFailed, NoCredential, UnreadableRemote, OSError) as exc:
        return Decision(
            allowed=False,
            message=(
                f'[pushgate] trunk: push REFUSED -- the forge could not be read for HEAD {head} ({exc}).\n'
                '[pushgate] Remedy: the trunk WAITS for the forge; there is no local fallback. Retry once '
                '`python -m dev_lab.dev.forge status list <sha>` answers.'
            ),
        )
    judged = standing(found, head=head, scope=TRUNK_SCOPE)
    cited = judged.cited()
    if judged.result is not Conclusion.PASS and chain is not None and any(part.base for part in judged.parts):
        try:
            linked = chain()
        except (ForgeCallFailed, NoCredential, UnreadableRemote, OSError) as exc:
            linked = Verdict(Conclusion.INCONCLUSIVE, (f'the base chain could not be read ({exc})',))
        if linked.result is Conclusion.PASS:
            return Decision(
                allowed=True,
                message=f'[pushgate] trunk: every part of HEAD {head} stands on a verified base chain ({cited}).',
            )
        judged = dataclasses.replace(judged, problems=(*judged.problems, *linked.problems))
    if judged.result is not Conclusion.PASS:
        problems = judged.problems or tuple(f'{part.platform} is {part.result.name}' for part in judged.parts)
        return Decision(
            allowed=False,
            message='\n'.join(
                [
                    f'[pushgate] trunk: push REFUSED -- the parts of HEAD {head} on the forge ({cited or "none"}):',
                    *(f'[pushgate]   {problem}' for problem in problems),
                ]
            ),
        )
    return Decision(allowed=True, message=f'[pushgate] trunk: every part of HEAD {head} is green ({cited}).')


def destination_of(remote_ref: str, policy: Policy) -> str:
    """:data:`INTEGRATION` for the declared integration branch, else :data:`LANE`; the trunk is the caller's."""
    return INTEGRATION if remote_ref == f'refs/heads/{policy.integration}' else LANE


def _head(root: Path) -> str:
    return _door.run(
        [_GIT, '-C', str(root), 'rev-parse', 'HEAD'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=_GIT_TIMEOUT_S,
    ).stdout.strip()


def main(argv: Sequence[str] | None = None) -> int:
    """``0`` admit, ``1`` refuse -- the CLI a consumer's pre-push hook delegates to."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.pushgate', description=__doc__.splitlines()[0])
    parser.add_argument('--root', type=Path, default=Path.cwd(), help='the checkout being pushed')
    parser.add_argument(
        '--remote-ref',
        help="the full remote ref being updated, judged at HEAD (default: git's pre-push lines on stdin)",
    )
    parser.add_argument('--trunk-ref', required=True, help="the trunk ref (e.g. refs/heads/main), or 'none'")
    argv = sys.argv[1:] if argv is None else list(argv)
    for word in argv:
        if refused := refusal('pushgate', word.split('=', 1)[0]):
            parser.error(refused)
    args = parser.parse_args(argv)
    if args.remote_ref:
        pushes = [(args.remote_ref, _head(args.root), '')]
    else:
        stdin = '' if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
        lines = parse_push_lines(stdin)
        if lines and all(line.deleted for line in lines):
            return 0  # a deletion publishes no commit: nothing to admit
        pushes = [(line.remote_ref, line.local_sha, line.remote_sha) for line in lines if not line.deleted]
    if not pushes:
        parser.error("no ref to judge: pass --remote-ref, or run as a pre-push hook (git's ref lines on stdin)")
    policy = load_policy(args.root)
    allowed = True
    for remote_ref, head, old in pushes:
        trunk = args.trunk_ref != 'none' and remote_ref == args.trunk_ref
        destination = TRUNK if trunk else destination_of(remote_ref, policy)
        decided = decide(
            destination,
            head=head,
            statuses=lambda h=head: status_list(unprompted_client(args.root), h),
            chain=lambda h=head: stands(args.root, unprompted_client(args.root), h),
        )
        door = forgerepo.door_line(created=trunk and not decided.allowed and set(old) == {'0'})
        emit(f'{decided.message}\n{door}' if door else decided.message)
        allowed = allowed and decided.allowed
    return 0 if allowed else 1


if __name__ == '__main__':
    raise SystemExit(main())


# ORIGINAL in the kit: it absorbs consumer-local push-admission bodies, which live in other trees.
__provenance__ = ('original',)
