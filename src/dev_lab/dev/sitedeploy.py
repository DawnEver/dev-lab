"""A SITE DEPLOYS ON THE TRUNK'S ADVANCE, OPT-IN: ``[tool.dev_lab.deploy]`` renders :data:`WORKFLOW`.

A repo that publishes a built static tree declares it once in its ``pyproject.toml``::

    [tool.dev_lab.deploy]
    target = "cloudflare-assets"   # one of TARGETS
    build = ["python scripts/build_site.py --backend backend"]   # run in order, `uv run --no-sync`, repo root
    directory = "output/site"      # the built tree; it holds the target's config (wrangler.jsonc)

    # optional, any number: another repository the build reads, checked out at <path> beside the repo
    [tool.dev_lab.deploy.checkouts.backend]
    repository = "https://<host>/<owner>/<repo>.git"
    rev = "<40-hex commit>"        # the pin: the site is built from this commit, never a moving branch
    token = "<SECRET_NAME>"        # optional: the Actions secret that reads a private repository
    bootstrap = true               # optional: build its environment with the family door (dep --bootstrap)

and :mod:`dev_lab.dev.ciworkflows` renders :data:`WORKFLOW` beside the base workflows; no declaration, no file.

* Trigger: a push to the trunk (``[tool.dev_lab.integrator] trunk``) and ``workflow_dispatch``; the one job runs
  only on the trunk's ref, so neither a PR nor a dispatch on another branch deploys. The promote job pushes the
  trunk with the job token, which starts no workflow, so :func:`dispatched` has it dispatch :data:`WORKFLOW`.
* One deploy at a time: the :data:`CONCURRENCY` group queues a second run behind the first, never cancelling it.
* Toolchain: the base's ``setup`` steps (checkout, uv, the family Python, the repo's sync) -- the one source ci.yml
  uses; a checkout with ``bootstrap`` gets its environment (its native build included) from ``dev_lab.dev.dep``.
* Deploy (``cloudflare-assets``): ``npx wrangler@`` :data:`WRANGLER_MAJOR` ``deploy`` in *directory*, on the
  Node of the repo's own lock (``nodejs-wheel-binaries`` of ``dev-lab[test]``, :mod:`dev_lab.dev.jsrun`),
  with :data:`SECRETS` read
  from the forge's Actions secrets. Nothing of them is written anywhere.

A malformed declaration is refused naming the key.
"""

from __future__ import annotations

import re
import tomllib
from typing import Any, Final, cast

from dev_lab.dev.family import declared_table
from dev_lab.dev.lanepolicy import Policy

__all__ = [
    'CONCURRENCY',
    'SECRETS',
    'TARGETS',
    'WORKFLOW',
    'WRANGLER_MAJOR',
    'deploy_workflow',
    'dispatched',
]

#: The workflow file a declaring repo renders.
WORKFLOW: Final = 'deploy.yml'
#: The deploy targets, each with what it runs in the built directory.
TARGETS: Final = {'cloudflare-assets': 'Cloudflare Workers static assets: `wrangler deploy` in the directory'}
#: The wrangler major every deploy runs; a new major is a deliberate change here.
WRANGLER_MAJOR: Final = 4
#: The Actions secrets the ``cloudflare-assets`` deploy reads.
SECRETS: Final = ('CLOUDFLARE_API_TOKEN', 'CLOUDFLARE_ACCOUNT_ID')
#: The concurrency group: two deploys never overlap.
CONCURRENCY: Final = 'deploy'
_KEYS: Final = frozenset({'target', 'build', 'directory', 'checkouts'})
_CHECKOUT_KEYS: Final = frozenset({'repository', 'rev', 'token', 'bootstrap'})
_COMMIT: Final = re.compile(r'[0-9a-f]{40}')
_URL: Final = re.compile(r'https://[A-Za-z0-9.-]+(:\d+)?/[A-Za-z0-9._/-]+')
_SECRET: Final = re.compile(r'[A-Z][A-Z0-9_]*')
_NAME: Final = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')
_PROMOTES: Final = 'dev_lab.dev.integrate promote'
#: wrangler on the lock's Node: its npm's npx, that Node first on PATH for the package's own ``node`` shebang.
_WRANGLER: Final = f"""\
set -euo pipefail
node="$(uv run --no-sync python -c 'from dev_lab.dev.jsrun import node_path; print(node_path())')"
bin="$(dirname "$node")"
PATH="$bin:$PATH" "$node" "$bin/../lib/node_modules/npm/bin/npx-cli.js" --yes wrangler@{WRANGLER_MAJOR} deploy
"""
_FETCH: Final = """\
set -euo pipefail
url="$REPOSITORY"
if [ -n "${TOKEN:-}" ]; then url="https://x-access-token:${TOKEN}@${REPOSITORY#https://}"; fi
git init -q "$WHERE"
git -C "$WHERE" fetch -q --depth 1 "$url" "$REV"
git -C "$WHERE" checkout -q FETCH_HEAD
"""


def _relative(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and not value.startswith(('/', '\\'))
        and ':' not in value
        and ('..' not in re.split(r'[/\\]', value))
    )


def _checkouts(rows: object, where: str) -> dict[str, dict[str, Any]]:
    """Each ``checkouts.<path>`` row, checked; a malformed one is refused naming its key."""
    if not isinstance(rows, dict):
        msg = f'{where} checkouts must be a table of [checkouts.<path>] rows'
        raise TypeError(msg)
    out = {}
    for path, row in cast('dict[str, object]', rows).items():
        at = f'{where}.checkouts.{path}'
        if not _NAME.fullmatch(path) or not isinstance(row, dict):
            msg = f'{at}: a checkout is a table named by a plain directory name ({_NAME.pattern})'
            raise ValueError(msg)
        row = cast('dict[str, Any]', row)
        refusals = [
            f'unknown key {key!r} (the keys are {sorted(_CHECKOUT_KEYS)})' for key in row if key not in _CHECKOUT_KEYS
        ]
        if not (isinstance(row.get('repository'), str) and _URL.fullmatch(row['repository'])):
            refusals.append(f'repository = {row.get("repository")!r} is not an https:// clone URL')
        if not (isinstance(row.get('rev'), str) and _COMMIT.fullmatch(row['rev'])):
            refusals.append(f'rev = {row.get("rev")!r} is not a full 40-hex commit (the site is built from a pin)')
        if 'token' in row and not (isinstance(row['token'], str) and _SECRET.fullmatch(row['token'])):
            refusals.append(f'token = {row["token"]!r} is not a secret name ({_SECRET.pattern})')
        if not isinstance(row.get('bootstrap', False), bool):
            refusals.append(f'bootstrap = {row["bootstrap"]!r} is not true or false')
        if refusals:
            msg = f'{at}: ' + '; '.join(refusals)
            raise ValueError(msg)
        out[path] = row
    return out


def _declared(text: str, origin: str) -> dict[str, Any] | None:
    """The deploy declaration of pyproject *text*, checked; ``None`` without the table."""
    data = tomllib.loads(text)
    deploy = declared_table(data, 'deploy', {})
    if not deploy:
        return None
    where = f'{origin}: [tool.dev_lab.deploy]'
    refusals = [f'unknown key {key!r} (the keys are {sorted(_KEYS)})' for key in deploy if key not in _KEYS]
    if deploy.get('target') not in TARGETS:
        refusals.append(f'target = {deploy.get("target")!r} is not one of {sorted(TARGETS)}')
    build = deploy.get('build')
    if not (isinstance(build, list) and build and all(isinstance(line, str) and line.strip() for line in build)):
        refusals.append(f'build = {build!r} is not a non-empty list of commands (each run by `uv run --no-sync`)')
    if not _relative(deploy.get('directory')):
        refusals.append(f'directory = {deploy.get("directory")!r} is not a path inside the repo')
    if refusals:
        msg = f'{where} ' + '; '.join(refusals)
        raise ValueError(msg)
    return {
        **deploy,
        'checkouts': _checkouts(deploy.get('checkouts', {}), where),
        'trunk': str(declared_table(data, 'integrator', {}).get('trunk') or Policy.trunk),
    }


def _checkout_steps(path: str, row: dict[str, Any]) -> list[dict[str, Any]]:
    env = {'REPOSITORY': row['repository'], 'REV': row['rev'], 'WHERE': path}
    if 'token' in row:
        env['TOKEN'] = f'${{{{ secrets.{row["token"]} }}}}'
    steps: list[dict[str, Any]] = [
        {'name': f'Check out {path} at its pin', 'shell': 'bash', 'env': env, 'run': _FETCH},
    ]
    if row.get('bootstrap'):
        steps.append(
            {
                'name': f'Build the environment of {path}',
                'run': f'uv run --no-sync python -m dev_lab.dev.dep --bootstrap {path}',
            }
        )
    return steps


def deploy_workflow(text: str, origin: str) -> dict[str, Any] | None:
    """The deploy workflow pyproject *text* declares, or ``None`` without ``[tool.dev_lab.deploy]``. PURE.

    Its setup is ``{use-steps = "setup"}``: the renderer expands it from the base, as every base workflow's.

    Raises:
        TypeError: ``checkouts`` is not a table.
        ValueError: a key is unknown or malformed; *origin* names the text.

    """
    deploy = _declared(text, origin)
    if deploy is None:
        return None
    trunk = deploy['trunk']
    steps: list[dict[str, Any]] = [{'use-steps': 'setup'}]
    for path, row in sorted(deploy['checkouts'].items()):
        steps += _checkout_steps(path, row)
    steps += [{'name': f'Build: {line}', 'run': f'uv run --no-sync {line}'} for line in deploy['build']]
    steps.append(
        {
            'name': f'Deploy {deploy["directory"]} ({deploy["target"]})',
            'working-directory': deploy['directory'],
            'shell': 'bash',
            'run': _WRANGLER,
            'env': {name: f'${{{{ secrets.{name} }}}}' for name in SECRETS},
        }
    )
    return {
        'name': 'Deploy',
        'on': {'push': {'branches': [trunk]}, 'workflow_dispatch': {}},
        'concurrency': {'group': CONCURRENCY, 'cancel-in-progress': False},
        'permissions': {'contents': 'read'},
        'jobs': {
            'deploy': {
                'if': f"${{{{ github.ref == 'refs/heads/{trunk}' }}}}",
                'runs-on': 'ubuntu-latest',
                'env': {'HEAD_SHA': '${{ github.sha }}'},
                'steps': steps,
            },
        },
    }


def dispatched(ci: dict[str, Any], text: str, origin: str) -> dict[str, Any]:
    """*ci* with its promote job dispatching :data:`WORKFLOW` on the trunk once it promoted. PURE.

    The job token's push of the trunk starts no workflow, so the job starts it. Without a deploy declaration, or
    with no promote job (the role is on a host, whose push starts the workflow itself), *ci* is returned as is.
    """
    deploy = _declared(text, origin)
    promote = ci.get('jobs', {}).get('promote')
    if deploy is None or promote is None:
        return ci
    at = next(i for i, step in enumerate(promote['steps']) if _PROMOTES in step.get('run', '')) + 1
    step = {
        'name': f'Deploy the promoted {deploy["trunk"]}',
        'run': f'gh workflow run {WORKFLOW} --repo "$GITHUB_REPOSITORY" --ref {deploy["trunk"]}',
        'env': {'GH_TOKEN': '${{ github.token }}'},
    }
    job = {
        **promote,
        'permissions': {**promote.get('permissions', {}), 'actions': 'write'},
        'steps': [*promote['steps'][:at], step, *promote['steps'][at:]],
    }
    return {**ci, 'jobs': {**ci['jobs'], 'promote': job}}
