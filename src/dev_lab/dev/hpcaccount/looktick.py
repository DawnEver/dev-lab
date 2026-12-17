"""The ``look`` reads of the account's tick side: its log (``log [<pattern>]``) and the kit it runs (``kit``).

Both are fixed shell lines (:mod:`~dev_lab.dev.hpcaccount.look`). ``log``'s one input, a pattern, is judged here by
:func:`~.lookwords.log_pattern` and crosses as ONE ``shlex``-quoted ``grep -E`` word: data, never shell text.
``kit`` never fetches (a fetch writes refs): how far behind the kit is, it reads from the LAST fetch's refs.
"""

from __future__ import annotations

import shlex
from typing import Final

from dev_lab.dev.hpcaccount.lookslurm import LOG_LINES
from dev_lab.dev.hpcaccount.lookwords import log_pattern
from dev_lab.dev.hpcaccount.spec import KIT, TICK_LOG, paths_of_root
from dev_lab.dev.venvpointer import shell_interpreter

__all__ = ['KIT_LINE', 'KIT_PROBE', 'kit_command', 'log_command']

#: The tick log lines of the kit's refresh: only a failure is logged, stamped with its UTC time
#: (:func:`dev_lab.dev.hpcaccount.tick.refresh_kit`).
KIT_LINE: Final = f'[tick] kit {KIT} '
#: What the kit's own venv answers, from the account's own declaration as the tick reads it: the declared ref, and
#: the env key the tick computes (:func:`~dev_lab.dev.hpcaccount.steps.env_key`) and whether the live venv is built
#: for it (:func:`~dev_lab.dev.hpcaccount.prep.prepared`). Reads only: git ``rev-parse``, files, no bytecode.
KIT_PROBE: Final = (
    'from lab_commons.config import config_path; from dev_lab.dev.hpcaccount import prep; '
    'from dev_lab.dev.hpcaccount.spec import KIT, checkout_of, load; '
    'from dev_lab.dev.hpcaccount.steps import Step, Tools, env_key; '
    'spec = load(config_path()); repo = next(one for one in spec.repos if one.name == KIT); print("ref", repo.ref); '
    'key = env_key(Step(Tools(), dry=False), spec, repo); '
    'print("env key", key, "built" if prep.prepared(checkout_of(spec, repo), key) '
    'else "NOT built: the next tick asks its prep job")'
)


def log_command(root: str, pattern: str = '') -> str:
    """The tail of ``<root>/serve/tick.log``; with *pattern*, the tail of its lines ``grep -E`` matches."""
    log = shlex.quote(f'{root}/serve/{TICK_LOG}')
    if not pattern:
        return f'tail -n {LOG_LINES} {log}'
    return f'grep -E -- {shlex.quote(log_pattern(pattern))} {log} | tail -n {LOG_LINES}'


def kit_command(root: str) -> str:
    """Where the kit checkout under *root* stands: branch, HEAD, behind its ref, fetch age, env key, venv, last line."""
    kit = shlex.quote(paths_of_root(root).repo(KIT))
    git = f'git --no-optional-locks -C {kit}'
    tick_log = shlex.quote(f'{root}/serve/{TICK_LOG}')
    return (
        f'echo "== kit {kit}"; '
        f'echo "branch: $({git} symbolic-ref -q --short HEAD || echo "(detached)")"; '
        f'echo "HEAD: $({git} log -1 --format="%h %s" 2>&1)"; '
        f'a=$(cd {kit} && {shell_interpreter(".")} -B -c {shlex.quote(KIT_PROBE)} 2>&1 | tail -n 5); '
        'printf "%s\\n" "$a"; ref=$(printf "%s\\n" "$a" | sed -n "s/^ref //p"); '
        'if [ -n "$ref" ]; then echo "behind origin/$ref: '
        f'$({git} rev-list --count "HEAD..refs/remotes/origin/$ref" 2>&1) (as the last fetch saw it; nothing fetched '
        'now)"; else echo "behind: unread -- the kit\'s venv named no declared ref (above)"; fi; '
        f'f=$({git} rev-parse --git-path FETCH_HEAD); case "$f" in /*) ;; *) f={kit}/"$f";; esac; '
        'if [ -e "$f" ]; then t=$(stat -c %Y "$f"); echo "last fetch: $(( $(date +%s) - t )) s ago '
        '($(date -u -d "@$t" +%Y-%m-%dT%H:%M:%SZ))"; else echo "last fetch: none (no FETCH_HEAD)"; fi; '
        f'echo "venv: $(readlink -f {kit}/.venv 2>&1)"; '
        f'l=$(grep -F -- {shlex.quote(KIT_LINE)} {tick_log} 2>/dev/null | tail -n 1); '
        f'echo "last {KIT_LINE.strip()} line: ${{l:-none -- every kit refresh in the log succeeded '
        '(only a failure is logged)}"'
    )


# a new capability, superseding nothing (D656)
__provenance__ = ('original',)
