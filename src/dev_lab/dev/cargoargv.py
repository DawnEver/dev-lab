"""HOW EACH CARGO COMMAND OF THE CARGO PART IS SPELLED: one place for every host, the box and the cluster alike."""

from __future__ import annotations

from dev_lab.dev._cargo_failures import JSON
from dev_lab.dev._famconfig_cargo_rows import clippy_flags

__all__ = ['argv', 'crate_argv']


def argv(cargo: str, manifest: str, command: str) -> list[str]:
    """The argv of one of the cargo part's commands -- or ``check``, ``forge land``'s compile gate -- for *manifest*.

    A judged command names EVERY failure: cargo stops at the first failing test binary or crate otherwise, and a head
    with new failures behind that point read equal to its base (measured 2026-12-22 on the first full cluster run).
    """
    tail = {
        'check': ['--workspace', '--all-targets', '--locked'],
        'fmt': ['--all', '--', '--check'],
        'clippy': ['--workspace', '--all-targets', '--locked', '--keep-going', JSON, '--', *clippy_flags()],
        # rustdoc's own flags as a --config, so the deny rides the argv on every host, not an env to forget.
        'doc': ['--workspace', '--no-deps', '--locked', '--keep-going', JSON,
                '--config', 'build.rustdocflags=["-D", "warnings"]'],
        'test': ['--workspace', '--locked', '--no-fail-fast'],
    }[command]  # fmt: skip
    return [cargo, command, '--manifest-path', manifest, *tail]


def crate_argv(cargo: str, manifest: str) -> list[str]:
    """``cargo test`` of the one crate *manifest* names; :func:`argv`'s ``test`` runs its whole workspace."""
    return [cargo, 'test', '--manifest-path', manifest, '--locked', '--no-fail-fast']


# ORIGINAL: 2026-12-25, split from cargostep when a crate's own test joined the workspace's commands
__provenance__ = ('original',)
