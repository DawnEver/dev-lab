"""A failed collection said whether or not its ``tests/base`` error post lands (:mod:`dev_lab.dev.jobparts`).

The collection error is printed FIRST, so a refused post can never hide it; a post the forge refuses is the job
TOKEN's missing ``statuses: write``, named as such rather than as a credential to re-store.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev.forgefailure import ForgeCallFailed

if TYPE_CHECKING:
    from collections.abc import Callable

#: Why a refused ``tests/base`` error post is the TOKEN's grant, not the credential: the job must hold it.
POST_REFUSED: Final = (
    'the tests/base error post above was refused: the job token lacks `statuses: write` -- the rendered ci.yml '
    'grants it to the parts job (dev_lab.dev.ci_base.toml); re-render the workflow, never re-store a credential'
)


def say_no_matrix(said: str, post: Callable[[], str]) -> None:
    """Print *said* (the collection error), then *post* it; a refused post prints :data:`POST_REFUSED` and why."""
    emit(f'[jobparts] {said}', err=True)
    try:
        emit(f'[jobparts] {post()}', err=True)
    except ForgeCallFailed as refused:
        emit(f'[jobparts] {POST_REFUSED}: {refused}', err=True)


__provenance__ = ('original',)
