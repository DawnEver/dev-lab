"""PROMOTION MOVES ORIGIN'S TRUNK, NEVER A CHECKOUT: fast-forward origin's trunk to an integration commit.

The trunk is one more session branch (:mod:`dev_lab.dev.sessionbranch`): what makes it legitimate is that
it lands by fast-forward on an integration commit whose every part stands PASS (TRUNK-MOVES-BY-FAST-FORWARD),
not which directory it was moved in. So the verb decides against ``origin/<trunk>`` and publishes with a plain,
non-forced ``git push origin <sha>:refs/heads/<trunk>`` through the network door -- a push git itself refuses
unless it fast-forwards, and the pre-push guard judges. No local branch of the trunk is read, moved or required:
one checked out somewhere (a live config checkout, say) is left alone and named stale -- pulling it is its owner's.

WHO MAY PUBLISH THE TRUNK is the forge's protection: on GitHub the ruleset admits the nightly promote job's token
alone (``ci.yml`` ``jobs.promote``, :data:`~dev_lab.dev.nightlycron.NIGHTLY_CRON`; :mod:`dev_lab.dev._protect_github`),
so anywhere else the verb DECIDES and moves nothing -- a local trunk no push can publish is a divergence, not a
promotion -- and says ``promotable`` with when the job runs. On Gitea the host's promoter runs this verb and pushes.

* ``promote <sha>`` -- fast-forward ORIGIN's trunk to *sha*, an integration commit on origin whose
  every derived AND every declared-required ``tests/<part>`` (:func:`dev_lab.dev.platformparts.required_at`)
  stands PASS at scope full -- or at scope incremental on a base that itself stands, each link verified
  (:func:`dev_lab.dev.increment.stands`, user ruling D141) -- under the policy *sha* declares, each naming its env
  -- save a part needing a resource of `[tool.dev_lab.parts] optional_needs` (:mod:`dev_lab.dev.roles`), never a
  condition (:func:`decide`, the standing push admission reads, over the commit's whole status history) -- and
  whose frozen changes that drop, replace or re-rule something all hold the user's consent, each other named with the
  one batch door that collects the receipts; one that only adds a row or a text is told and never waited for (user
  ruling 2026-12-25, :func:`dev_lab.dev._frozen_forum.by_level`) -- and whose every first-parent landing since the trunk
  carries the IR version its landing derives (``IR-VERSION-UNSTAMPED``, :func:`dev_lab.dev.irstamp.replay`, D220,
  naming the landing commit and its door). Never a merge onto the trunk.
* ``promote --newest <tip>`` -- the same decision on each first parent of *tip* down to the trunk (at most
  :data:`DEPTH`), promoting the NEWEST that passes (W5, dev-lab#644: integration moves faster than a full run, so the
  tip alone was refused nightly and a consumer's trunk froze). Every commit passed over is an ALARM naming its
  reason (:func:`newest`), never a quiet refusal.
* ``promote <sha> --breakglass --reason <why>`` -- the USER's EMERGENCY door (user ruling D105): the break-glass
  server fast-forwards the trunk inside the wave the user opened, past the parts, still only to an integration commit
  the trunk fast-forwards to; counted and audited by the wave, no status posted
  (:func:`dev_lab.dev.forgebreakglass.promote_trunk`). It waives no frozen change the user must confirm
  (:func:`unconfirmed`): that is refused here, before the wave is asked.
* ``pending <sha>`` -- print ``pending=true`` while the trunk does not hold *sha*, else ``pending=false`` (a
  ``$GITHUB_OUTPUT`` line): the nightly promotion run (D48-1A) tests and promotes integration's tip only while it is
  pending, so a tip already promoted runs nothing.

The integration branch is moved by the FORGE alone, server side, when it merges a reviewed, safe, clean pull request
-- whose parts need NOT pass: they gate only this promotion
(:mod:`dev_lab.dev.forgemerge`). A client has no verb for that, and this one is not a bypass: a trunk
that cannot fast-forward is refused rather than merged, and the push itself is non-forced.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.log import emit
from lab_commons.outcomes import Conclusion

from dev_lab.dev import metrics, promotiontests
from dev_lab.dev._forgebackends import GITHUB, actions_token, backend_for
from dev_lab.dev._frozen_forum import BATCH_DOOR, by_level
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.forgebreakglass import promote_trunk
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepause import paused, refusal
from dev_lab.dev.forgework import Client
from dev_lab.dev.increment import stands
from dev_lab.dev.irstamp import replay
from dev_lab.dev.lanepolicy import Policy, policy_at
from dev_lab.dev.netverb import run_network_verb
from dev_lab.dev.nightlycron import NIGHTLY_CRON
from dev_lab.dev.trialmerge import contains, rev

__all__ = [
    'DEPTH',
    'EMERGENCY',
    'IntegrateRefused',
    'Promotion',
    'decide',
    'main',
    'newest',
    'pending',
    'promote',
]

_GIT: Final = shutil.which('git') or 'git'

#: How many first parents below the tip ``promote --newest`` decides before it refuses.
DEPTH: Final = 64

#: A promotion refused on its parts names the emergency door (every-wall-teaches).
EMERGENCY: Final = (
    'emergency: open a break-glass wave (python -m dev_lab.dev.forge breakglass open --hours H '
    '--max-merges N; it says READY: only then ask for the code), then python -m dev_lab.dev.integrate '
    'promote <sha> --breakglass --reason "<why>"'
)

#: The refusal's id in the metrics log (:mod:`dev_lab.dev.metrics`).
_RULE: Final = 'integrate-promote'


class IntegrateRefused(RuntimeError):
    """The promotion was refused; the message names why and the remedy."""


@dataclass(frozen=True)
class Promotion:
    """What promote decided: ``promote``, ``promotable``, ``current`` (nothing to do) or ``refused``, with why.

    ``promotable`` passes, but this process may not publish the trunk (:func:`publishes_trunk`): the ref stays.
    *passed_over* is each newer first parent :func:`newest` refused before it, newest first.
    """

    action: str
    sha: str
    reasons: tuple[str, ...] = ()
    passed_over: tuple[Promotion, ...] = ()


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _door.run(
        [_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=False, timeout=300
    )


def _publish(root: Path, trunk: str, new: str) -> None:
    """Fast-forward origin's *trunk* to *new*: a non-forced push, so git refuses anything but a fast-forward."""
    report = run_network_verb([_GIT, 'push', 'origin', f'{new}:refs/heads/{trunk}'], cwd=root)
    if not report.ok:
        msg = f'origin/{trunk} did not take {new[:12]}: {report.remedy}'
        raise IntegrateRefused(msg)


def _stale_local(root: Path, trunk: str, sha: str) -> str | None:
    """The note for a local *trunk* branch that is not at *sha*: promotion never moves it, its owner pulls."""
    local = rev(root, f'refs/heads/{trunk}')
    if local is None or local == sha:
        return None
    return f'local {trunk} stays at {local[:12]} (promotion moves origin only); its owner pulls it'


def _policy(root: Path, at: str) -> Policy:
    try:
        return policy_at(root, at)
    except (ValueError, subprocess.CalledProcessError) as exc:
        msg = f'the declaration at {at} cannot be read: {exc}'
        raise IntegrateRefused(msg) from exc


def _trunk(root: Path, policy: Policy) -> str | None:
    """The trunk's commit on origin: a local branch of it is never the trunk."""
    return rev(root, f'origin/{policy.trunk}')


def pending(root: Path, policy: Policy, sha: str) -> bool:
    """Whether the trunk does not yet hold *sha*: a promotion of it is still to be decided."""
    found, trunk = rev(root, sha), _trunk(root, policy)
    return not (found and trunk and contains(root, trunk, found))


def _held(root: Path, trunk: str | None, found: str) -> tuple[str, ...]:
    """Why the range trunk..*found* may not reach the trunk whatever its parts: unconsented or unstamped; ``()``."""
    if waiting := _unconfirmed(root, trunk, found):  # D656: a forum pass grants provisionally, never past the trunk
        return waiting
    if trunk is not None and (unstamped := replay(root, trunk, found)):  # D220: the landing stamps, promote checks
        return (f'{found[:12]} carries an IR change its landing did not stamp', *unstamped)
    return ()


def decide(root: Path, client: Client, policy: Policy, sha: str, *, ask: bool = False) -> Promotion:
    """Whether origin's trunk may fast-forward to *sha*. Reads origin's integration branch.

    Pure of any write, save that with *ask* the slow tests only a promotion runs are asked for once all else admits
    it (:mod:`dev_lab.dev.promotiontests`).
    """
    found = rev(root, sha)
    trunk = _trunk(root, policy)
    published = rev(root, f'origin/{policy.integration}')
    if found is None or published is None or not contains(root, published, found):
        return Promotion('refused', sha, (f'{sha} is not a commit of origin/{policy.integration}',))
    if trunk == found:
        return Promotion('current', found)
    if trunk is not None and not contains(root, found, trunk):
        why = f'{policy.trunk} ({trunk[:12]}) is not an ancestor of {found[:12]}: it cannot fast-forward'
        return Promotion('refused', found, (why,))
    if held := _held(root, trunk, found):
        return Promotion('refused', found, held)
    verdict = stands(root, client, found)  # full, or incremental on a base that itself stands (D141)
    if verdict.result is not Conclusion.PASS:
        why = f'the parts of {found[:12]} stand {verdict.result.name}'
        return Promotion('refused', found, (why, *verdict.problems, EMERGENCY.replace('<sha>', found)))
    slow = promotiontests.held(root, client, found, ask=ask)
    return Promotion(
        'refused' if slow else 'promote',
        found,
        (slow,)
        if slow
        else (
            *(f'tests/{part}: off the gate, no Actions job produces it' for part in sorted(verdict.off)),
            *_told(by_level(root, trunk, found)[1]),
        ),
    )


def _told(notice: Sequence[str]) -> tuple[str, ...]:
    if not notice:
        return ()
    return (f'{len(notice)} frozen change(s) only add a row or a text; the user may veto one:', *notice)


def newest(root: Path, client: Client, policy: Policy, tip: str) -> Promotion:
    """:func:`decide` on *tip*'s first parents above the trunk, newest first: the first that is not refused.

    Each refused commit above it rides along as *passed_over*; when every one refuses, the tip's refusal carries them.
    """
    trunk = _trunk(root, policy)
    listed = _git(root, 'rev-list', '--first-parent', f'--max-count={DEPTH}', tip, *([f'^{trunk}'] if trunk else ()))
    refused: list[Promotion] = []
    for sha in listed.stdout.split() if listed.returncode == 0 else ():
        found = decide(root, client, policy, sha)
        if found.action != 'refused':
            return dataclasses.replace(found, passed_over=tuple(refused))
        refused.append(found)
    if not refused:
        return decide(root, client, policy, tip)
    return dataclasses.replace(refused[0], passed_over=tuple(refused[1:]))


def publishes_trunk(client: Client, env: Mapping[str, str]) -> bool:
    """Whether this process may push the trunk: on GitHub only the promote job's token (the ruleset admits no other)."""
    return backend_for(client.forge) is not GITHUB or bool(actions_token(client.forge, env))


def promote(
    root: Path, client: Client, sha: str, *, env: Mapping[str, str] = os.environ, walk: bool = False
) -> Promotion:
    """:func:`decide` (*walk*: :func:`newest`), then origin's trunk fast-forwarded on ``promote`` when we publish.

    A process that may not publish the trunk (:func:`publishes_trunk`) gets ``promotable``, the ref untouched.
    While landing is paused (:mod:`dev_lab.dev.forgepause`, D132) it raises :class:`IntegrateRefused` naming the pause.

    The declaration is the one *sha* -- the commit being promoted -- carries, never the working tree's.
    """
    if (stop := paused(client)) is not None:  # D132: the landing pause moves no trunk
        raise IntegrateRefused(refusal(stop))
    policy = _policy(root, sha)
    found = newest(root, client, policy, sha) if walk else decide(root, client, policy, sha, ask=True)
    if found.action == 'promote':
        if not publishes_trunk(client, env):
            return Promotion('promotable', found.sha, found.reasons, found.passed_over)
        _publish(root, policy.trunk, found.sha)
    stale = _stale_local(root, policy.trunk, found.sha) if found.action in {'promote', 'current'} else None
    return dataclasses.replace(found, reasons=(*found.reasons, stale)) if stale else found


def _log(root: Path, kind: str, sha: str) -> None:
    """The metrics line of one promotion (:mod:`dev_lab.dev.metrics`): a hand action, or its refusal."""
    named = {'rule': _RULE, 'reason': 'integrate'} if kind == metrics.REFUSAL else {'lab_action': 'integrate promote'}
    metrics.record(kind, root=root, repo=metrics.repo_of(root), vcs_ref_head_revision=sha, **named)


def _quiet(_line: str) -> None:
    """No one else hears the alarms."""


def unconfirmed(root: Path, sha: str) -> tuple[str, ...]:
    """Why break-glass may not promote *sha*: a frozen change the user must confirm (D213); ``()`` when none waits.

    Judged over origin's trunk..*sha* as fetched; a *sha* this checkout does not hold is refused, never waved through.
    """
    found = rev(root, sha)
    if found is None:
        return (f'{sha} is no commit here: fetch it (python -m dev_lab.dev.netverb -- git fetch origin), then rerun',)
    return _unconfirmed(root, _trunk(root, _policy(root, found)), found)


def _unconfirmed(root: Path, trunk: str | None, found: str) -> tuple[str, ...]:
    if not (confirm := by_level(root, trunk, found)[0]):
        return ()
    return (f'{found[:12]} carries frozen changes the user has not yet confirmed', *confirm, f'Door: {BATCH_DOOR}')


def _breakglass(
    args: argparse.Namespace, root: Path, run: Callable[[Path, str, str], int], fetch: Callable[[Path], None]
) -> int:
    """``promote <sha> --breakglass --reason R``: ONE sha and a reason, else refused; the wave's server moves it.

    It waives the parts, never a frozen change the user must confirm (D213): :func:`unconfirmed` is asked first. The
    slow tests only a promotion runs need an answer, red or green (:mod:`dev_lab.dev.promotiontests`).
    """
    if args.newest or not args.reason.strip():
        emit('[integrate] REFUSED: --breakglass promotes ONE named <sha> and needs --reason "<why>"', err=True)
        return 2
    try:
        fetch(root)
        held = unconfirmed(root, args.sha)
        if not held and (slow := promotiontests.held(root, client_for(root), args.sha, answered=True, ask=True)):
            held = (slow,)
    except IntegrateRefused as refused:
        held = (str(refused),)
    if held:
        emit('[integrate] REFUSED: ' + '\n'.join(held), err=True)
        return 2
    return run(root, args.sha, args.reason.strip())


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    client: Client | None = None,
    fetch: Callable[[Path], None] = fetch_origin,
    said: Callable[[str], None] | None = None,
    breakglass: Callable[[Path, str, str], int] = promote_trunk,
) -> int:
    """``promote <sha>``: exit 0 done, 2 refused, 1 on a failure.

    ``promote --newest <tip>``: likewise, and each commit passed over is an ALARM line, also handed to *said*.

    ``pending <sha>``: exit 0 answered, 2 refused (no declaration at *sha*), 1 on a failure.
    """
    parser = argparse.ArgumentParser(
        prog='python -m dev_lab.dev.integrate', description=(__doc__ or '').splitlines()[0]
    )
    verbs = parser.add_subparsers(dest='verb', required=True)
    promoting = verbs.add_parser('promote')
    promoting.add_argument('--newest', action='store_true', help='promote the newest first parent that passes')
    promoting.add_argument('--breakglass', action='store_true', help='EMERGENCY: past the parts, inside an open wave')
    promoting.add_argument('--reason', default='', help='--breakglass: why the parts cannot be waited for (audited)')
    promoting.add_argument('sha')
    verbs.add_parser('pending', help='print pending=true while the trunk does not hold <sha>').add_argument('sha')
    args = parser.parse_args(argv)
    root = Path.cwd() if cwd is None else cwd
    if args.verb == 'promote' and args.breakglass:
        return _breakglass(args, root, breakglass, fetch)
    try:
        fetch(root)
        if args.verb == 'pending':
            emit(f'pending={str(pending(root, _policy(root, args.sha), args.sha)).lower()}')
            return 0
        found = promote(root, client or client_for(root), args.sha, walk=args.newest)
        trunk = _policy(root, args.sha).trunk
    except IntegrateRefused as refused:
        _log(root, metrics.REFUSAL, args.sha)
        emit(f'[integrate] REFUSED: {refused}', err=True)
        return 2
    except (ForgeCallFailed, OSError) as failed:
        emit(f'[integrate] {failed}', err=True)
        return 1
    for over in found.passed_over:  # never a quiet refusal: each commit passed over is said, with why
        alarm = f'[integrate] ALARM: {over.sha[:12]} passed over: ' + '; '.join(over.reasons)
        emit(alarm, err=True)
        (said or _quiet)(alarm)
    if found.action == 'refused':
        _log(root, metrics.REFUSAL, args.sha)
        emit(f'[integrate] REFUSED: {trunk} stays where it is.', err=True)
        for reason in found.reasons:
            emit(f'[integrate]   {reason}', err=True)
        return 2
    _log(root, metrics.HAND_ACTION, args.sha)
    for reason in found.reasons:
        emit(f'[integrate]   {reason}')
    if found.action == 'promotable':
        emit(
            f'[integrate] {found.sha} may promote, and {trunk} stays where it is: on GitHub the ruleset admits a '
            f'push of {trunk} from the nightly promote job alone (ci.yml jobs.promote, cron "{NIGHTLY_CRON}" UTC), '
            f'which promotes a green {_policy(root, args.sha).integration} tip. When it ran: '
            f'gh run list --workflow ci.yml --event schedule. It cannot wait? ' + EMERGENCY.replace('<sha>', found.sha)
        )
    else:
        moved = 'already at' if found.action == 'current' else 'fast-forwarded to'
        emit(f'[integrate] origin/{trunk} {moved} {found.sha}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
