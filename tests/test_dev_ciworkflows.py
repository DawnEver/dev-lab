"""Workflows are TOML rendered to bytes: this repo's files ARE the render, and a hand edit is refused.

Nothing here parses YAML -- the comparison is between rendered bytes and file bytes.
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any, Final

import pytest
from _roles_fixtures import CI_REPO, EVERY_CI, carry

from dev_lab.dev import ciworkflowrefusals, ciworkflows, ciworkflowshape
from dev_lab.dev._forge_records import READY_ONLY
from dev_lab.dev.ciworkflows import (
    RENDER_COMMAND,
    RUNNERS,
    SHARED,
    STAMP,
    drift,
    main,
    render,
    repo_forge,
    workflows,
    write,
)
from dev_lab.dev.ciworkflowshape import BASE_PATH, PR_EVENTS, USE_STEPS, _bare, base_names, expand, merge, ready_only
from dev_lab.dev.gitenv import unlocated
from dev_lab.dev.jobparts import systems_for
from dev_lab.dev.nightlycron import NIGHTLY_CRON
from dev_lab.dev.ostiers import SHARD_JOB
from dev_lab.dev.pythontoolchain import (
    FAMILY_VENV,
    MACOS_PROVISION,
    PATCH_ENV,
    PATCH_GUARD,
    PATCH_MACOS_PROVISION,
    PATCH_SYNC_FLAGS,
    SYNC_FLAGS,
    ambient_venvs,
    family_venv,
)
from dev_lab.dev.rusttoolchain import CHANNEL
from dev_lab.dev.taskkeys import REVIEW_TASK, secret_name

#: A repo declares no placement: the roles are the kinds the test carries (_roles_fixtures; EVERY_CI by default).
ACTIONS_REPO = ''


_ROOT = Path(__file__).resolve().parents[1]
#: A PR's run: the pull_request event, or ci.yml dispatched with the PR's number (continue.yml).
_PR_RUN = "(github.event_name == 'pull_request' || inputs.pr != '')"
_NO_MEASURE = "inputs.measurement_paths == '' && inputs.measurement_sha == ''"
#: A judge repo's identity; its review is bound to a host by the kinds the test carries (CI_REPO).
_JUDGE_REVIEW = '[tool.dev_lab.review]\njudge_login = "judge"\n'

_GITHUB_BASE = {'ci.yml', 'continue.yml', 'merge-tick.yml', 'review-again.yml'}
_GITEA_BASE = {'review.yml', 'merge.yml', 'gates.yml'}


def _hosted(root: Path, url: str = 'https://github.com/o/r.git') -> Path:
    """*root* as a git repo whose ``origin`` is *url*: the one fact a repo's forge is read from."""
    git = shutil.which('git')
    assert git is not None
    subprocess.run([git, 'init', '-q', str(root)], check=True)
    subprocess.run([git, '-C', str(root), 'remote', 'add', 'origin', url], check=True)
    if not (root / 'pyproject.toml').exists():
        (root / 'pyproject.toml').write_text(ACTIONS_REPO, encoding='utf-8')
    return root


def test_this_repo_s_workflows_are_exactly_their_render(monkeypatch: pytest.MonkeyPatch) -> None:
    # dev-lab is a judge repo (user ruling 2026-11-10): the base set less the review-again workflow, whose one job
    # reviews on the runner (its role, review, is bound to a host); the judge prepares its own bundle (D77).
    carry(monkeypatch, CI_REPO)
    # Its [tool.dev_lab.native.vendor] rows add the vendored-wheels workflow (FAM-16).
    expected = (_GITHUB_BASE - {'review-again.yml'}) | {'vendor-wheels.yml'}
    assert set(workflows(_ROOT)) == expected, 'a floor: an empty table drifts from nothing'
    assert drift(_ROOT) == []


def test_a_repo_opts_in_and_its_layer_merges_over_the_base(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(
        ACTIONS_REPO + '[tool.dev_lab.ci."ci.yml".jobs.review.permissions]\nissues = "read"\n', encoding='utf-8'
    )
    ci = workflows(tmp_path)['ci.yml']
    assert ci['jobs']['review']['permissions'] == {
        'contents': 'read',
        'statuses': 'write',
        'pull-requests': 'write',
        'issues': 'read',
    }


def _base_ci(tmp_path: Path) -> dict[str, Any]:
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + '[tool.dev_lab.ci."ci.yml"]\n', encoding='utf-8')
    return workflows(tmp_path)['ci.yml']


def test_the_lifecycle_runs_on_pull_request_and_never_on_pull_request_target(tmp_path: Path) -> None:
    ci = _base_ci(tmp_path)
    assert set(ci['on']) == {'push', 'pull_request', 'workflow_dispatch', 'schedule'}
    assert 'pull_request_target' not in render(ci), "a fork's code would run with this repository's secrets"
    assert ci['jobs']['review']['if'] == _ci_guarded(
        f"${{{{ always() && {_PR_RUN} && needs.merge-ready.outputs.due == 'true' }}}}"
    ), 'review is the last gate: it runs only once merge-ready called the head due'


def test_every_job_holds_least_permissions_and_the_workflow_only_reads(tmp_path: Path) -> None:
    ci = _base_ci(tmp_path)
    assert ci['permissions'] == {'contents': 'read'}
    granted = {name: job.get('permissions', {}) for name, job in ci['jobs'].items()}
    assert granted == {
        'measurement': {'contents': 'read'},
        # statuses: write -- the parts job posts its own collection error as the head's status
        'parts': {'contents': 'read', 'statuses': 'write'},
        'part': {'contents': 'write', 'statuses': 'write'},
        # actions: read -- jobparts.run_jobs lists the run's concluded jobs so a failed part reads error, not absent
        # contents: write -- partshards gather attaches a composed part's record to the records prerelease
        'absent-parts': {'contents': 'write', 'statuses': 'write', 'actions': 'read'},
        'nightly-red': {'contents': 'read', 'statuses': 'read', 'issues': 'write'},
        'security': {'contents': 'read', 'statuses': 'write', 'pull-requests': 'read'},
        'head-gates': {'contents': 'read', 'statuses': 'write', 'pull-requests': 'read'},
        'review': {'contents': 'read', 'statuses': 'write', 'pull-requests': 'write', 'issues': 'write'},
        'merge-ready': {
            'contents': 'write',
            'statuses': 'write',
            'pull-requests': 'write',
            'issues': 'read',
            'actions': 'write',
        },
        'merge-rejudge': {
            'contents': 'write',
            'statuses': 'write',
            'pull-requests': 'write',
            'issues': 'read',
            'actions': 'write',
        },
        'promote': {'contents': 'write', 'statuses': 'write', 'pull-requests': 'write', 'issues': 'read'},
        'merge-tick': {'contents': 'read', 'actions': 'write'},  # dispatches the tick (user ruling 2026-12-14)
    }


def test_the_matrix_is_the_command_s_output_and_merge_ready_decides_before_the_review(tmp_path: Path) -> None:
    ci = _base_ci(tmp_path)
    jobs = ci['jobs']
    assert jobs['part']['strategy']['matrix'] == '${{ fromJSON(needs.parts.outputs.matrix) }}'
    assert jobs['parts']['outputs'] == {
        'matrix': '${{ steps.matrix.outputs.matrix }}',
        'event': '${{ env.PARTS_EVENT }}',
        'pending': '${{ steps.pending.outputs.pending }}',
        'python': '${{ steps.python.outputs.python }}',
    }
    (computed,) = [step for step in jobs['parts']['steps'] if step.get('id') == 'matrix']
    event = '--event "$PARTS_EVENT" --changed-from "$CHANGE_BASE"'
    assert f'dev_lab.dev.jobparts matrix --runners hosted {event}' in computed['run'], 'the rows follow the event'
    assert 'dev_lab.dev.jobparts produce ${{ matrix.part }}' in _produce_step(jobs['part'])['run']
    absent = 'dev_lab.dev.jobparts absent "$HEAD_SHA" --matrix "$MATRIX"'
    assert absent in jobs['absent-parts']['steps'][-1]['run'], "the run's own matrix: the rows it fanned out"
    assert jobs['absent-parts']['if'].startswith(_ci_prefix() + 'always()')
    assert set(jobs['merge-ready']['needs']) == {'security', 'head-gates', 'part', 'absent-parts'}, (
        'a merge waits on its parts; the review runs after the decision'
    )
    assert jobs['review']['needs'] == ['merge-ready']
    assert jobs['merge-ready']['if'].startswith(_ci_prefix() + 'always()')
    ready, dispatch = jobs['merge-ready']['steps'][-2:]
    assert 'forge merge ready --pr' in ready['run']
    assert '"; merged"*) echo "merged=true" >> "$GITHUB_OUTPUT"' in ready['run']
    assert dispatch['if'] == "${{ steps.ready.outputs.merged == 'true' }}", 'only a merge it made is dispatched'
    assert 'gh workflow run ci.yml' in dispatch['run'], 'a job-token merge starts no workflow (dev-lab#15)'
    assert 'forge review run --pr' in jobs['review']['steps'][-1]['run']
    assert 'workflow_run' not in ci['on'], 'no cross-workflow trigger'


def test_the_review_job_runs_the_method_from_an_environment_that_carries_it(tmp_path: Path) -> None:
    """lab-commons #11, dev-lab #3: the repo's own .venv has no ai_lab, so the review never ran on GitHub."""
    steps = {step.get('name'): step for step in _base_ci(tmp_path)['jobs']['review']['steps']}
    install, review = steps['Install the review method']['run'], steps['tests/review']['run']
    assert '-r "$RUNNER_TEMP/ai-lab.txt"' in install
    assert '--runtime "ai_lab.python=$RUNNER_TEMP/ai-lab/bin/python"' in review
    assert '$GITHUB_WORKSPACE/.venv' not in review, "the repo's own environment does not carry the method"
    assert 'uv run' not in review


#: Model providers ai-lab routes a task to: a rendered workflow names none of them (ai-lab's routes.toml does).
_PROVIDERS = re.compile(r'anthropic|deepseek|openai|gemini|claude_api', re.IGNORECASE)


def test_the_review_bundle_reaches_the_door_by_name_and_no_workflow_names_a_provider(tmp_path: Path) -> None:
    """The review task's ONE key bundle reaches the door by its derived name; the door loads it on stdin.

    ai-lab reads keys from the git credential store ONLY (dev-lab #5), so the job keeps an in-memory store, and the
    door (`--keys-env`) pipes the bundle to ai-lab's loader (dev_lab.dev.taskkeys). Which providers it holds is
    ai-lab's: no rendered workflow names one.
    PLANTED CONTROL: the provider scan finds the retired per-provider secret.
    """
    name = secret_name(REVIEW_TASK)
    steps = {step.get('name'): step for step in _base_ci(tmp_path)['jobs']['review']['steps']}
    store, review = steps['Keep the review keys in memory'], steps['tests/review']
    assert 'env' not in store, 'the store holds no key: the door loads it'
    helper = 'credential.helper "cache --timeout=1800 --socket=$RUNNER_TEMP/git-credential-cache/socket"'
    assert helper in store['run'], 'in memory, one review long, the job its own'
    assert set(review['env']) == {name}
    assert review['env'][name].endswith(f"&& secrets.{name} || '' }}}}"), (
        'a fork PR is withheld it (test_a_fork_pr_s_review_job_holds_secret_free)'
    )
    assert f'--keys-env {name}' in review['run']
    names = list(steps)
    assert names.index('Keep the review keys in memory') < names.index('tests/review')
    (tmp_path / 'hub').mkdir()
    own = (_ROOT / 'pyproject.toml').read_text(encoding='utf-8')
    mine = {name: flow for name, (_, flow) in ciworkflows.placed(own, 'dev-lab', 'github', CI_REPO).items()}
    rendered = {**mine, **workflows(tmp_path), 'review.yml': _gitea_review(tmp_path / 'hub')}
    assert {key: _PROVIDERS.findall(render(body)) for key, body in rendered.items()} == {key: [] for key in rendered}
    again = rendered['review-again.yml']['jobs']['again']['steps'][-1]
    assert 'forge review run --pr ${{ github.event.issue.number }}' in again['run']
    assert f'--keys-env {name}' in again['run']
    assert set(again['env']) == {name}
    assert _PROVIDERS.findall('env: { ANTHROPIC_' + 'API_KEY: x }'), 'PLANTED CONTROL'


def _parts_event(ci: dict[str, Any], event: str, *, smoke: bool | None = None, pr: str | None = None) -> str:
    """The RENDERED PARTS_EVENT expression, evaluated for one trigger (``inputs.*`` are null off a dispatch)."""
    return str(_evaluated(ci['env']['PARTS_EVENT'], event, smoke=smoke, pr=pr))


def _evaluated(rendered: str, event: str, *, smoke: bool | None = None, pr: str | None = None) -> str | bool | None:
    """A RENDERED ``${{ }}`` expression, evaluated for one trigger (``inputs.*`` are null off a dispatch).

    Actions' ``&&``/``||`` return an operand, as Python's ``and``/``or`` do, so the expression is parsed as one and
    walked: only names, literals, ``==``/``!=`` and ``and``/``or`` are understood, anything else refuses. ``==``
    is Actions' loose one: null and ``''`` both coerce to 0, so they are equal.
    """
    expression = rendered.removeprefix('${{').removesuffix('}}')
    python = expression.replace('&&', ' and ').replace('||', ' or ')
    python = python.replace('inputs.measurement_paths', "''").replace('inputs.measurement_sha', "''")
    for name, short in (('github.event_name', 'event_name'), ('inputs.smoke', 'smoke'), ('inputs.pr', 'pr')):
        python = python.replace(name, short)
    names: dict[str, str | bool | None] = {'event_name': event, 'smoke': smoke, 'pr': pr}

    def walk(node: ast.expr) -> str | bool | None:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return names[node.id]
        if isinstance(node, ast.BoolOp):
            value = walk(node.values[0])
            for operand in node.values[1:]:
                if isinstance(node.op, ast.And) != bool(value):
                    return value
                value = walk(operand)
            return value
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq | ast.NotEq):
            left, right = (walk(side) for side in (node.left, node.comparators[0]))
            equal = left == right or {left, right} == {None, ''}
            return equal if isinstance(node.ops[0], ast.Eq) else not equal
        raise ValueError(ast.dump(node))  # a PARTS_EVENT node this reader does not understand

    return walk(ast.parse(python.strip(), mode='eval').body)


def test_a_merge_runs_only_the_pr_part_set_as_its_smoke_and_never_promotes(tmp_path: Path) -> None:
    """D48-1A: a push to integrate/main (a merge) re-runs the PR's set, no macos (D84), and promotes nothing.

    merge-ready's dispatch after a job-token merge is a merge too: it asks for the smoke run.
    """
    ci = _base_ci(tmp_path)
    assert ci['on']['push'] == {'branches': ['integrate/main']}, 'main moves only by promote, never by a push run'
    assert _parts_event(ci, 'push') == 'pull_request'
    assert _parts_event(ci, 'workflow_dispatch', smoke=True) == 'pull_request'
    steps = {step.get('id'): step for step in ci['jobs']['parts']['steps']}
    assert '--event "$PARTS_EVENT"' in steps['matrix']['run']
    assert '--matrix "$MATRIX"' in ci['jobs']['absent-parts']['steps'][-1]['run'], 'absent reads the SAME matrix'
    assert steps['pending']['if'] == (
        "${{ env.PARTS_EVENT != 'pull_request' && github.ref == 'refs/heads/integrate/main' }}"
    ), 'a smoke run never asks pending, so its pending output is empty'
    assert ci['jobs']['promote']['if'] == _ci_guarded("${{ needs.parts.outputs.pending == 'true' }}"), (
        'empty is never true'
    )
    dispatch = ci['jobs']['merge-ready']['steps'][-1]['run']
    assert dispatch.endswith('--ref integrate/main -f smoke=true')


def test_a_new_push_cancels_only_its_own_prs_superseded_run(tmp_path: Path) -> None:
    """D: a PR's runs share ``ci-pr-<number>`` and cancel in progress; any other run is its own group, never cancelled.

    A push to integrate/main, the nightly schedule and a merge's smoke dispatch each carry ``github.run_id``, so no
    run -- not even a PENDING one, which Actions cancels in a shared group whatever ``cancel-in-progress`` says --
    is ever superseded.
    """
    ci = _base_ci(tmp_path)
    group, cancel = ci['concurrency']['group'], ci['concurrency']['cancel-in-progress']
    assert group == (
        f"ci-${{{{ {_NO_MEASURE} && {_PR_RUN} && format('pr-{{0}}', github.event.pull_request.number || inputs.pr)"
        ' || github.run_id }}'
    ), "a PR's dispatched run (continue.yml) shares its PR's group"
    assert cancel == f'${{{{ {_NO_MEASURE} && {_PR_RUN} }}}}'
    cancels = {event: _evaluated(cancel, event) for event in set(ci['on'])}
    assert cancels == {'pull_request': True, 'push': False, 'schedule': False, 'workflow_dispatch': False}, (
        'PLANTED CONTROL: an integrate/main push, the nightly run and a merge smoke are never cancelled'
    )
    assert _evaluated(cancel, 'workflow_dispatch', smoke=True, pr='') is False
    assert _evaluated(cancel, 'workflow_dispatch', pr='321') is True, "a PR's dispatched run is that PR's run"


def test_a_dispatch_naming_a_pr_is_that_pr_s_run(tmp_path: Path) -> None:
    """A PR the job token opens (continue.yml) starts no workflow, so its opener dispatches ci.yml with ``pr``.

    That run is the PR's run: the PR's part set, security, head gates, merge-ready and review, each told the PR's
    number -- the review then reads the PR's own scope (a continuation's, from its landed head).
    PLANTED CONTROL: a dispatch naming no PR (the nightly one on demand, a merge's smoke) is no PR's run.
    """
    ci = _base_ci(tmp_path)
    assert ci['on']['workflow_dispatch']['inputs']['pr']['default'] == ''
    assert _parts_event(ci, 'workflow_dispatch', smoke=False, pr='321') == 'pull_request'
    assert _parts_event(ci, 'workflow_dispatch', smoke=False, pr='') == 'workflow_dispatch', 'PLANTED CONTROL'
    assert ci['env']['PR_NUMBER'] == '${{ github.event.pull_request.number || inputs.pr }}'
    jobs = ci['jobs']
    for name in ('security', 'head-gates', 'merge-ready', 'review'):
        guard = jobs[name]['if']
        assert guard.startswith(_ci_prefix()), name
        own = guard.removeprefix(_ci_prefix()).removesuffix(')) }}')
        own = own.replace('always() && ', '').replace(" && needs.merge-ready.outputs.due == 'true'", '')
        assert own == _PR_RUN, name
        assert _evaluated(own, 'pull_request') is True, name
        assert _evaluated(own, 'workflow_dispatch', pr='321') is True, name
        assert _evaluated(own, 'workflow_dispatch', smoke=True, pr='') is False, f'PLANTED CONTROL: {name}'
        assert _evaluated(own, 'push') is False, f'PLANTED CONTROL: {name}'
    told = {
        name: [step['run'] for step in jobs[name]['steps'] if '--pr ' in step.get('run', '')]
        for name in ('security', 'head-gates', 'merge-ready')
    }
    assert {name: ['--pr "$PR_NUMBER"' in run for run in runs] for name, runs in told.items()} == {
        'security': [True],
        'head-gates': [True],
        'merge-ready': [True],
    }
    steps = jobs['review']['steps']
    assert '--pr ${{ github.event.pull_request.number || inputs.pr }}' in steps[-1]['run']
    names = [step.get('name') for step in steps]
    tip = steps[names.index('Name the integration tip')]
    assert tip['if'] == '${{ !github.event.pull_request }}', 'a pull_request run keeps its base as the door'
    assert 'INTEGRATION_SHA=' in tip['run']
    assert names.index('Name the integration tip') < names.index('Install the review door'), 'the door reads it'


def test_a_shard_job_is_named_for_its_row_keeps_its_record_and_absent_parts_composes_before_absent(
    tmp_path: Path,
) -> None:
    """D179: a shard posts nothing; absent-parts fetches every shard's record and posts each row's union first."""
    jobs = _base_ci(tmp_path)['jobs']
    name = jobs['part']['name']
    assert name == "tests/${{ matrix.part }}${{ matrix.shard && format('" + SHARD_JOB + "{0}', matrix.shard) || '' }}"
    produce = _produce_step(jobs['part'])
    assert '--shard "${{ matrix.shard }}" --records "${{ runner.temp }}/shard-records"' in produce['run']
    assert produce['shell'] == 'bash', 'an empty --shard "" must reach python on a Windows runner too'
    (kept,) = [step for step in jobs['part']['steps'] if step.get('name') == "Keep the shard's record"]
    assert kept['if'] == '${{ always() && matrix.shard }}'
    runs = [step.get('run', '') + step.get('uses', '') for step in jobs['absent-parts']['steps']]
    fetch = next(i for i, run in enumerate(runs) if 'download-artifact' in run)
    assert 'merge-multiple' not in jobs['absent-parts']['steps'][fetch]['with'], (
        'each shard keeps its directory: two that end in one second write one file name'
    )
    gather = next(i for i, run in enumerate(runs) if 'dev_lab.dev.partshards gather' in run)
    absent = next(i for i, run in enumerate(runs) if 'dev_lab.dev.jobparts absent' in run)
    assert fetch < gather < absent, 'a sharded row is composed before anything is called absent'


def test_a_full_run_raises_every_red_row_as_a_fix_and_a_pull_request_run_raises_none(tmp_path: Path) -> None:
    """D178: the Windows/macOS legs a PR skips run nightly; their red opens a FIX instead of failing silently."""
    jobs = _base_ci(tmp_path)['jobs']
    red = jobs['nightly-red']
    assert red['needs'] == ['parts', 'absent-parts']
    guard = red['if'].removeprefix(_ci_prefix()).removesuffix(')) }}')
    assert "needs.parts.outputs.event != 'pull_request'" in guard, 'a PR (or its smoke) has a merge gate instead'
    assert 'always()' in guard, 'a red part job must not skip the job that raises it'
    assert 'python -m dev_lab.dev.nightlyred "$HEAD_SHA" --matrix "$MATRIX"' in red['steps'][-1]['run']


def test_the_nightly_schedule_runs_the_full_matrix_then_promotes_by_the_one_decision(tmp_path: Path) -> None:
    """D48-1A: once nightly, and on demand, integrate/main's tip runs every part on every OS, then promotes.

    `integrate promote` alone asks the parts at scope full (D83); the schedule's run is never a merge's smoke.
    """
    ci = _base_ci(tmp_path)
    assert ci['on']['schedule'] == [{'cron': NIGHTLY_CRON}]
    assert ci['on']['workflow_dispatch']['inputs']['smoke']['default'] is False, 'on demand is the full run'
    assert _parts_event(ci, 'schedule') == 'schedule'
    assert _parts_event(ci, 'workflow_dispatch', smoke=False) == 'workflow_dispatch'
    assert systems_for('schedule') == ('linux', 'macos', 'windows')
    assert systems_for(_parts_event(ci, 'push'), platform=False) == ('linux',), (
        "PLANTED CONTROL: a merge's smoke takes its PR's tier -- linux unless a platform path moved (D178)"
    )
    promote = ci['jobs']['promote']
    assert promote['needs'] == ['parts', 'absent-parts']
    (step,) = [one for one in promote['steps'] if 'integrate promote' in one.get('run', '')]
    assert 'python -m dev_lab.dev.integrate promote --newest "$HEAD_SHA"' in step['run'], (
        'a busy tip is never green: the nightly promotes the newest first parent that passes'
    )
    assert 'git push' not in step['run'], 'promote fast-forwards origin itself; there is no local main to push'


def test_a_stale_render_promoting_only_the_tip_is_refused_by_check(tmp_path: Path, capsys) -> None:
    """PLANTED CONTROL: a ci.yml whose promote step lacks --newest is a stale render, named by `check`."""
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + '[tool.dev_lab.ci."ci.yml"]\n', encoding='utf-8')
    write(tmp_path)
    assert main(['check', '--root', str(tmp_path)]) == 0
    path = tmp_path / '.github' / 'workflows' / 'ci.yml'
    text = path.read_text(encoding='utf-8')
    assert 'integrate promote --newest' in text
    path.write_text(text.replace('integrate promote --newest', 'integrate promote'), encoding='utf-8')
    assert main(['check', '--root', str(tmp_path)]) == 1
    assert 'ci.yml: differs' in capsys.readouterr().out


def test_a_tip_main_already_holds_runs_no_part_no_absent_and_no_promote(tmp_path: Path) -> None:
    """D48-1A: `integrate pending` says false -> no matrix -> every later job is skipped by its `if`.

    PLANTED CONTROL: each job's condition names the empty matrix (or pending), so a dropped guard reds here.
    """
    ci = _base_ci(tmp_path)
    steps = {step.get('id'): step for step in ci['jobs']['parts']['steps']}
    assert 'dev_lab.dev.integrate pending "$HEAD_SHA" >> "$GITHUB_OUTPUT"' in steps['pending']['run']
    assert steps['matrix']['if'] == "${{ steps.pending.outputs.pending != 'false' }}"
    assert ci['jobs']['parts']['outputs']['pending'] == '${{ steps.pending.outputs.pending }}'
    assert ci['jobs']['part']['if'] == _ci_guarded("${{ needs.parts.outputs.matrix != '' }}")
    assert "needs.parts.outputs.matrix != ''" in ci['jobs']['absent-parts']['if']
    assert 'pending' in ci['jobs']['promote']['if']


def test_after_promote_the_nightly_job_sweeps_every_branch_integration_now_contains(tmp_path: Path) -> None:
    """LANDED-BRANCHES-SWEPT (ruling 2026-10-29): the sweep runs after promote, even when promote failed."""
    steps = _base_ci(tmp_path)['jobs']['promote']['steps']
    runs = [one.get('run', '') for one in steps]
    swept = next(i for i, run in enumerate(runs) if 'dev_lab.dev.branchprune sweep' in run)
    assert swept > next(i for i, run in enumerate(runs) if 'integrate promote' in run)
    assert steps[swept]['if'] == '${{ !cancelled() }}'


def test_a_shared_step_list_is_declared_once_and_expanded_in_every_job(tmp_path: Path) -> None:
    ci = _base_ci(tmp_path)
    setups = [job['steps'][:3] for name, job in ci['jobs'].items() if name not in ('review', 'measurement', 'part')]
    assert ci['jobs']['review']['steps'][0] == setups[0][0], 'the review checks the head out as DATA, no setup'
    assert all(steps == setups[0] for steps in setups)
    part = ci['jobs']['part']['steps']
    assert part[0]['run'] == PATCH_GUARD, 'a part row checks its resolved patch first (ciworkflowrefusals.pinned)'
    assert part[1:3] == setups[0][:2], 'then the same setup, its interpreter that exact patch'
    assert setups[0][0]['with'] == {'ref': '${{ env.HEAD_SHA }}', 'fetch-depth': 0}
    measured = ci['jobs']['measurement']['steps'][:3]
    assert measured[1:] == setups[0][1:]
    assert measured[0] == {**setups[0][0], 'with': {**setups[0][0]['with'], 'persist-credentials': False}}
    assert '_steps' not in workflows(tmp_path)
    shared = {'a': [{'run': 'x'}]}
    assert expand({'jobs': {'j': {'steps': [{USE_STEPS: 'a'}, {'run': 'z'}]}}}, shared) == {
        'jobs': {'j': {'steps': [{'run': 'x'}, {'run': 'z'}]}}
    }


def test_the_base_of_each_forge_is_every_base_table_placed_on_it() -> None:
    assert base_names('github') == _GITHUB_BASE
    assert base_names('gitea') == _GITEA_BASE


@pytest.mark.parametrize(('forge', 'expected'), [('github', _GITHUB_BASE), ('gitea', _GITEA_BASE)])
def test_a_repo_that_declares_nothing_renders_its_forge_s_whole_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, forge: str, expected: set[str]
) -> None:
    """The base is never an opt-in a repo can forget: merge-tick and the review-again workflow went undeployed so."""
    monkeypatch.setattr(ciworkflows, 'repo_forge', lambda _root: forge)
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + '', encoding='utf-8')
    assert set(workflows(tmp_path)) == expected
    assert {path.name for path in write(tmp_path)} == expected


def test_an_undeclared_github_ci_still_runs_the_nightly_schedule(tmp_path: Path) -> None:
    _hosted(tmp_path)
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + '', encoding='utf-8')
    assert workflows(tmp_path)['ci.yml']['on']['schedule'] == [{'cron': NIGHTLY_CRON}]


def test_a_repo_sets_its_own_nightly_cron_and_a_malformed_one_is_refused_by_name(tmp_path: Path) -> None:
    """D63: the nightly time is per-repo; unset renders the default (planted control above), set renders it."""
    _hosted(tmp_path)
    pyproject = tmp_path / 'pyproject.toml'
    pyproject.write_text(ACTIONS_REPO + '[tool.dev_lab.ci."ci.yml"]\nnightly = "30 4 * * 1-5"\n', encoding='utf-8')
    assert workflows(tmp_path)['ci.yml']['on']['schedule'] == [{'cron': '30 4 * * 1-5'}]
    for bad in ('"0 2 * *"', '"at two"', '3'):
        pyproject.write_text(ACTIONS_REPO + f'[tool.dev_lab.ci."ci.yml"]\nnightly = {bad}\n', encoding='utf-8')
        with pytest.raises(ValueError, match=r'\[tool\.dev_lab\.ci\."ci\.yml"\] nightly = .*not a 5-field cron'):
            workflows(tmp_path)


def test_a_repo_missing_a_base_workflow_is_refused_naming_it(tmp_path: Path) -> None:
    """PLANTED CONTROL: a full render drifts from nothing; deleting one base file is named."""
    _hosted(tmp_path)
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + '', encoding='utf-8')
    write(tmp_path)
    assert drift(tmp_path) == []
    (tmp_path / '.github' / 'workflows' / 'merge-tick.yml').unlink()
    assert [line for line in drift(tmp_path) if 'merge-tick.yml' in line and 'base workflow' in line]


@pytest.mark.parametrize(
    ('tables', 'forge'),
    [('[tool.dev_lab.ci."ci.yml"]\n', 'github'), ('[tool.dev_lab.ci."merge.yml"]\n', 'gitea')],
)
def test_with_no_origin_the_forge_is_the_one_the_declared_tables_are_placed_on(
    tmp_path: Path, tables: str, forge: str
) -> None:
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + tables, encoding='utf-8')
    assert repo_forge(tmp_path) == forge


@pytest.mark.parametrize('tables', ['', '[tool.dev_lab.ci."ci.yml"]\n[tool.dev_lab.ci."merge.yml"]\n'])
def test_with_no_origin_and_no_single_declared_forge_the_render_is_refused_naming_the_remedy(
    tmp_path: Path, tables: str
) -> None:
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + tables, encoding='utf-8')
    with pytest.raises(ValueError, match='add the `origin` remote'):
        workflows(tmp_path)


@pytest.mark.parametrize(
    ('url', 'forge'),
    [('https://github.com/o/r.git', 'github'), ('https://gitea.example.org/o/r.git', 'gitea')],
)
def test_a_repo_s_forge_is_read_from_its_origin(tmp_path: Path, url: str, forge: str) -> None:
    assert repo_forge(_hosted(tmp_path, url)) == forge


def test_a_hand_edit_and_a_hand_written_workflow_are_refused_naming_the_render(tmp_path: Path, capsys) -> None:
    """PLANTED CONTROL: render, then edit one byte and add an undeclared file -- both must be named."""
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + '[tool.dev_lab.ci."ci.yml"]\n', encoding='utf-8')
    write(tmp_path)
    assert main(['check', '--root', str(tmp_path)]) == 0
    path = tmp_path / '.github' / 'workflows' / 'ci.yml'
    path.write_text(path.read_text(encoding='utf-8').replace('"CI"', '"Ci"'), encoding='utf-8')
    (path.parent / 'extra.yml').write_text('name: x\n', encoding='utf-8')
    assert main(['check', '--root', str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert 'ci.yml: differs' in out
    assert 'extra.yml: a workflow no' in out
    assert RENDER_COMMAND in out


def test_the_render_is_a_stamp_then_json() -> None:
    text = render({'name': 'x', 'on': {'push': {}}})
    assert text.startswith(f'{STAMP}\n{{\n')
    assert text.endswith('}\n')


def test_merge_replaces_a_non_table_and_merges_a_table() -> None:
    assert merge({'a': {'b': 1, 'c': [1]}}, {'a': {'c': [2]}}) == {'a': {'b': 1, 'c': [2]}}


_HOSTED = """
[tool.lab_commons.tests]
resources = ["live"]

[tool.dev_lab.parts]
hosted = { live = { tasks = ["live"] } }

[tool.dev_lab.ci."ci.yml"]
"""


def test_a_hosted_part_renders_its_own_full_run_only_job_and_only_its_setup_step_sees_the_secret(
    tmp_path: Path, monkeypatch
) -> None:
    planted = 'sk-planted-value-never-rendered'
    monkeypatch.setenv('AI_LAB_KEYS_LIVE', planted)
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + _HOSTED, encoding='utf-8')
    ci = workflows(tmp_path)['ci.yml']
    job = ci['jobs']['part-live']
    assert job['runs-on'] == 'ubuntu-latest'
    assert job['if'] == _ci_guarded(
        "${{ needs.parts.outputs.matrix != '' && needs.parts.outputs.event != 'pull_request' }}"
    )
    assert job['name'] == 'tests/live'
    carrying = [step for step in job['steps'] if 'env' in step]
    assert len(carrying) == 1
    setup = carrying[0]
    assert setup['env'] == {'AI_LAB_KEYS_LIVE': '${{ secrets.AI_LAB_KEYS_LIVE }}'}
    assert setup['run'] == (
        'git config --global credential.helper '
        '"cache --timeout=1800 --socket=$RUNNER_TEMP/git-credential-cache/socket" && '
        'printf \'%s\' "$AI_LAB_KEYS_LIVE" | '
        'uv run --no-sync python -I -m ai_lab.auth login --task live --bundle -'
    ), 'the bundle travels on stdin to the loader, never argv'
    produce, forget = _produce_step(job), job['steps'][-1]
    assert produce['run'].endswith('jobparts produce live')
    assert _forgets_keys(job), 'the part ends its key cache on success AND failure (F-dc28c7ef66b4)'
    assert forget['run'].startswith('git credential-cache --socket=$RUNNER_TEMP/git-credential-cache/socket exit')
    assert not _forgets_keys({**job, 'steps': job['steps'][:-1]}), 'PLANTED CONTROL: no teardown is caught'
    assert not _forgets_keys({**job, 'steps': [*job['steps'][:-1], {**forget, 'if': 'success()'}]}), (
        'PLANTED CONTROL: a teardown the failure path skips is caught'
    )
    assert 'part-live' in ci['jobs']['absent-parts']['needs'], 'absent waits for it'
    others = {name: render({'j': body}) for name, body in ci['jobs'].items() if name not in {'part-live', 'review'}}
    assert all('AI_LAB_KEYS_LIVE' not in text for text in others.values()), 'no other job carries the secret'
    assert planted not in render(ci), 'the render never prints a secret value'
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + '[tool.dev_lab.ci."ci.yml"]\n', encoding='utf-8')
    assert not [name for name in workflows(tmp_path)['ci.yml']['jobs'] if name.startswith('part-')], (
        'PLANTED CONTROL: nothing declared, no hosted job'
    )


_SETUP_HOSTED = """
[tool.lab_commons.tests]
resources = ["linux", "live"]

[tool.dev_lab.parts]
hosted = { linux = { setup = "sudo apt-get install -y xvfb" }, live = { tasks = ["live"], setup = "make x" } }

[tool.dev_lab.ci."ci.yml"]
"""


def test_a_hosted_setup_runs_before_the_tests_and_only_a_secret_withholds_the_pull_request(tmp_path: Path) -> None:
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + _SETUP_HOSTED, encoding='utf-8')
    jobs = workflows(tmp_path)['ci.yml']['jobs']
    linux, live = jobs['part-linux'], jobs['part-live']
    assert linux['if'] == _ci_guarded("${{ needs.parts.outputs.matrix != '' }}"), 'no secret: it runs on a PR too'
    assert live['if'] == _ci_guarded(
        "${{ needs.parts.outputs.matrix != '' && needs.parts.outputs.event != 'pull_request' }}"
    ), 'PLANTED CONTROL: a secret keeps it full-run only'
    produce = _produce_step(linux)
    setup = linux['steps'][linux['steps'].index(produce) - 1]
    assert setup == {'name': 'Set up tests/linux', 'run': 'uv run --no-sync python -m dev_lab.dev.hostedsetup linux'}, (
        'the declared setup runs through its door, which posts a failure under its own class (dev-lab#998)'
    )
    assert produce['run'].endswith('jobparts produce linux')
    assert not any('env' in step or 'credential' in step.get('run', '') for step in linux['steps']), 'no key store'
    runs = [step.get('run', '') for step in live['steps']]
    assert runs.index('uv run --no-sync python -m dev_lab.dev.hostedsetup live') < next(
        i for i, run in enumerate(runs) if run.endswith('jobparts produce live')
    )
    assert _forgets_keys(live)
    assert {'part-linux', 'part-live'} <= set(jobs['absent-parts']['needs'])


_CACHED_HOSTED = """
[tool.lab_commons.tests]
resources = ["corpus", "linux"]

[tool.dev_lab.parts.hosted]
linux = { setup = "x" }
corpus = { setup = "fetch", cache = { path = "output/cache/corpus", key = "corpus.lock" } }

[tool.dev_lab.ci."ci.yml"]
"""


def test_a_declared_cache_renders_one_cache_step_keyed_on_its_file_just_before_the_setup(tmp_path: Path) -> None:
    """dev-lab#998: a hosted part's pinned downloads are cached across runs, keyed on the file pinning them.

    PLANTED CONTROL: ``linux`` declares no cache and its job has no cache step.
    """
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + _CACHED_HOSTED, encoding='utf-8')
    jobs = workflows(tmp_path)['ci.yml']['jobs']
    steps = jobs['part-corpus']['steps']
    setup = next(i for i, step in enumerate(steps) if step.get('name') == 'Set up tests/corpus')
    assert steps[setup - 1] == {
        'name': 'Restore the tests/corpus download cache',
        'uses': 'actions/cache@v4',
        'with': {'path': 'output/cache/corpus', 'key': "corpus-${{ runner.os }}-${{ hashFiles('corpus.lock') }}"},
    }
    caches = [step for step in steps if 'actions/cache' in step.get('uses', '') and 'if' not in step]
    assert caches == [steps[setup - 1]], 'one step (the toolchain cache is conditional)'
    assert not any(
        'actions/cache' in step.get('uses', '') and 'if' not in step for step in jobs['part-linux']['steps']
    ), 'PLANTED CONTROL: no cache declared, no cache step'


def _forgets_keys(job: dict[str, Any]) -> bool:
    """Whether *job* stops its key cache AFTER the step that sets it, on every outcome (``always()``)."""
    names = [step.get('run', '') for step in job['steps']]
    sets = max((i for i, run in enumerate(names) if 'credential.helper' in run), default=-1)
    return any(
        step.get('if') == 'always()' and 'git credential-cache' in step.get('run', '') and ' exit' in step['run']
        for step in job['steps'][sets + 1 :]
    )


def _unguarded(step: dict[str, Any]) -> dict[str, Any]:
    """*step* without the guard Gitea's review job adds (the settle step's skip): the shared step itself."""
    return {key: value for key, value in step.items() if key != 'if'}


def _method_steps(tmp_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    (tmp_path / 'hub').mkdir()
    jobs = (_base_ci(tmp_path / 'hub')['jobs']['review'], _gitea_review(tmp_path)['jobs']['review'])
    hub, tea = (next(s for s in job['steps'] if s.get('name') == 'Install the review method') for job in jobs)
    return hub, _unguarded(tea)


def test_the_review_method_is_the_ai_lab_the_door_s_dev_lab_lock_pins(tmp_path: Path) -> None:
    """dev-lab is the code that calls the review method, so ITS lock names the ai-lab that runs -- no second pin.

    The door cloned that dev-lab at the trusted DOOR_SHA's locked revision; the method reads ai-lab from there.
    """
    hub, tea = _method_steps(tmp_path)
    assert hub == tea, 'one source for both forges'
    assert 'env' not in hub or not any(re.fullmatch(r'[0-9a-f]{40}', v) for v in hub['env'].values())
    assert '< "$RUNNER_TEMP/dev-lab/uv.lock"' in hub['run']
    assert 'checkout -q --detach "$AI_LAB_REV"' in hub['run']
    assert not re.search(r'[0-9a-f]{40}', hub['run']), 'the step names no sha itself'


def _floating_installs(run: str) -> list[str]:
    """Every install line of *run* that lets a resolver pick a version: one without --no-deps.

    The only allowed source of a version is ai-lab's lock: the requirements come from a --frozen export of it.
    """
    lines = [line for line in run.splitlines() if ' pip install ' in line and '-q uv' not in line]
    return [line for line in lines if '--no-deps' not in line]


def test_the_method_environment_is_ai_lab_s_whole_lock(tmp_path: Path) -> None:
    """2026-11-05: ai-lab was pinned but its lab-commons floated to integrate/main and broke every review.

    The step exports ai-lab's OWN uv.lock at the pinned commit (--frozen) and installs only that, --no-deps.
    """
    run = _method_steps(tmp_path)[0]['run']
    assert 'export --no-config --project "$RUNNER_TEMP/ai-lab-src" --frozen' in run
    assert '-r "$RUNNER_TEMP/ai-lab.txt"' in run
    assert _floating_installs(run) == []
    retired = (
        '"$RUNNER_TEMP/ai-lab/bin/uv" pip install --no-config --python "$RUNNER_TEMP/ai-lab/bin/python" '
        '"ai_lab @ git+${FAMILY_SOURCE}ai-lab.git@$AI_LAB_REV"'
    )
    assert _floating_installs(retired) == [retired], 'PLANTED CONTROL: the floating install is caught'


def test_the_method_reads_the_locked_git_ai_lab_and_refuses_any_other_source(tmp_path: Path) -> None:
    """The snippet resolves a git-sourced ai-lab; a missing or non-git ai-lab refuses, printing nothing."""
    run = _method_steps(tmp_path)[0]['run']
    lock = '[[package]]\nname = "{name}"\nsource = {source}\n'
    git = lock.format(name='ai-lab', source='{ git = "https://github.com/DawnEver/ai-lab.git#' + 'c' * 40 + '" }')
    assert _locked_ref(run, git).stdout.strip() == 'c' * 40
    for refused in (
        lock.format(name='ai-lab', source='{ registry = "https://pypi.org/simple" }'),
        lock.format(name='ai-lab', source='{ editable = "." }'),
        lock.format(name='dev-lab', source='{ git = "https://github.com/DawnEver/dev-lab.git#' + 'c' * 40 + '" }'),
    ):
        done = _locked_ref(run, refused)
        assert done.returncode != 0, refused
        assert not done.stdout.strip(), refused


def test_every_job_installing_the_method_installs_the_door_first(tmp_path: Path) -> None:
    """The method reads the door's dev-lab lock, so a job without the door before it has no ai-lab to install."""
    names = [n for n in tomllib.loads(BASE_PATH.read_text(encoding='utf-8')) if n not in {SHARED, RUNNERS}]
    tables = ''.join(f'[tool.dev_lab.ci."{n}"]\n' for n in names)
    _hosted(tmp_path)
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + tables, encoding='utf-8')  # a serve repo: its jobs review
    all_jobs = [(f'{w}:{j}', job) for w, flow in workflows(tmp_path).items() for j, job in flow['jobs'].items()]
    users = 0
    for name, job in all_jobs:
        steps = [s.get('name') for s in job['steps']]
        if 'Install the review method' in steps:
            users += 1
            assert 'Install the review door' in steps, name
            assert steps.index('Install the review door') < steps.index('Install the review method'), name
    assert users >= 2, 'PLANTED CONTROL: the review and the review-again jobs install the method'


def test_ai_lab_ref_is_gone_everywhere() -> None:
    """The retired second pin survives nowhere tracked: the lock is the one source."""
    root = Path(__file__).resolve().parents[1]
    hits = subprocess.run(
        [shutil.which('git') or 'git', 'grep', '-l', 'AI_LAB' + '_REF'],
        cwd=root,
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    ).stdout.split()
    assert hits == []


def test_the_review_group_stays_out_of_the_door_and_every_consumer() -> None:
    """ai-lab is a NON-DEFAULT group: dev-lab's lock pins it, yet the door's export and a consumer install skip it."""
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    assert any(d.startswith('ai-lab') for d in project['dependency-groups']['review'])
    assert 'review' not in project.get('tool', {}).get('uv', {}).get('default-groups', ['dev'])
    assert not any('ai-lab' in d for d in project['project']['dependencies']), 'a group never reaches a consumer'
    exported = subprocess.run(
        [
            shutil.which('uv') or 'uv',
            'export',
            '--no-config',
            '--project',
            str(root),
            '--frozen',
            '--no-hashes',
            '--no-header',
            '--no-annotate',
            '--no-emit-project',
        ],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=True,
    ).stdout
    assert 'ai-lab' not in exported, "the door's export excludes the group"
    assert 'ai_lab' not in exported


def test_the_review_job_runs_no_code_the_pr_supplies(tmp_path: Path) -> None:
    """F-76c85dbc4b77: the job holds the review key and a write token, so the PR head is DATA only.

    No install resolves from the checkout (its uv.lock / project), nothing is synced from it, and the door runs
    isolated so a PR-planted ``dev_lab/`` in the cwd cannot shadow it. PLANTED CONTROL: the old install step reds.
    """
    (tmp_path / 'hub').mkdir()
    for workflow in (_base_ci(tmp_path / 'hub'), _gitea_review(tmp_path)):
        assert not _from_the_checkout(workflow['jobs']['review']['steps']), render(workflow)
        review = next(s for s in workflow['jobs']['review']['steps'] if s.get('name') == 'tests/review')
        assert '"$REVIEW_PYTHON" -I -m dev_lab' in review['run']
    old = {
        'name': 'Install the review door',
        'run': (
            'uv export --frozen --no-hashes --no-header --no-annotate --no-emit-project --all-extras | grep -E '
            '\'^(dev-lab|lab-commons) @ \' > "$RUNNER_TEMP/review.txt"'
        ),
    }
    assert _from_the_checkout([old]) == ['Install the review door'], 'PLANTED CONTROL: the PR-lock install'
    assert _from_the_checkout([{'run': 'uv sync --frozen --all-extras'}]) == [None]
    quoted = {'run': '"$RUNNER_TEMP/review/bin/uv" export --frozen > "$RUNNER_TEMP/review.txt"'}
    assert _from_the_checkout([quoted]) == [None], 'PLANTED CONTROL: the quoted-binary form (F-040fa46aa691)'


def test_no_uv_call_in_the_review_job_reads_the_checkouts_config(tmp_path: Path) -> None:
    """F-963500c5db57: a PR's uv.toml / [tool.uv.pip] must not name the index the review's packages come from.

    PLANTED CONTROL: a uv pip install without --no-config is what the scan refuses.
    """
    (tmp_path / 'hub').mkdir()
    for workflow in (_base_ci(tmp_path / 'hub'), _gitea_review(tmp_path)):
        assert not _reads_uv_config(workflow['jobs']['review']['steps']), render(workflow)
    planted = {'name': 'p', 'run': '"$RUNNER_TEMP/review/bin/uv" pip install --python x -r y'}
    assert _reads_uv_config([planted]) == ['p'], 'PLANTED CONTROL'
    for bypass in (
        'uv pip install x && uv pip install y --no-config',  # the flag on a sibling command
        'uv --quiet pip install x',  # a global flag before the verb
        'uv venv x',  # a verb outside a fixed list
    ):
        assert _reads_uv_config([{'name': 'b', 'run': bypass}]) == ['b'], f'PLANTED CONTROL: {bypass}'
    assert not _reads_uv_config([{'name': 'ok', 'run': 'uv pip install \\\n  --no-config x'}]), 'a continuation'


def _reads_uv_config(steps: list[dict[str, Any]]) -> list[str | None]:
    """Each step with a uv command -- any verb, any global flag, any spelling of the binary -- lacking --no-config."""
    return [
        step.get('name')
        for step in steps
        if any(_UV.search(cmd) and '--no-config' not in cmd for cmd in _commands(step.get('run', '')))
    ]


def _from_the_checkout(steps: list[dict[str, Any]]) -> list[str | None]:
    """Each step resolving or running code from the PR checkout: a uv verb without ``--project`` elsewhere."""
    verbs = re.compile(r'\buv"?\s+(sync|run|export|lock)\b(?![^\n]*--project "\$RUNNER_TEMP)')
    return [step.get('name') for step in steps if verbs.search(step.get('run', ''))]


def test_no_credential_outlives_the_step_that_uses_it(tmp_path: Path) -> None:
    """F-00bc79a46330: no forge token in any git config file; the key's cache is stopped by the step reading it.

    PLANTED CONTROL: the old global extraHeader line is what the scan refuses.
    """
    (tmp_path / 'hub').mkdir()
    for workflow in (_base_ci(tmp_path / 'hub'), _gitea_review(tmp_path)):
        text = render(workflow)
        assert not _config_held_token(text), text
        steps = workflow['jobs']['review']['steps']
        for step in steps:
            if 'FAMILY_READ_TOKEN' in step.get('run', '') and step.get('name') != _HAND_OVER:
                assert 'GIT_CONFIG_VALUE_0=' in step['run'], f'{step.get("name")}: process-scoped, never config'
                # GitHub's git server takes only Basic (x-access-token:<token>); a `token` scheme prompts and dies
                # (dev-lab #17's own review, 2026-11-01: "could not read Username").
                assert 'Authorization: basic $(' in step['run'], step.get('name')
        review = next(s for s in steps if s.get('name') == 'tests/review')
        # F-5fd2611e79ea: the token files die with the step, whatever the door did (a self-hosted runner reuses temp).
        assert review['run'].startswith(
            "trap 'git credential-cache --socket=$RUNNER_TEMP/git-credential-cache/socket exit; "
            """rm -rf "$RUNNER_TEMP/forge-secrets"' EXIT"""
        )
        # F-ca1dda52c2ef: the door carries the lazy-blob header itself, read from the hand-over file.
        assert 'GIT_CONFIG' not in review['run'], 'the review step derives no header in shell'
        assert '--git-token-file "$RUNNER_TEMP/forge-secrets/read"' in review['run']
        assert '--api-token-file "$RUNNER_TEMP/forge-secrets/api"' in review['run']
    planted = 'git config --global http."$FORGE_URL/".extraHeader "Authorization: token ${FAMILY_READ_TOKEN}"'
    assert _config_held_token(planted), 'PLANTED CONTROL'


_HAND_OVER = 'Hand the forge tokens to the door'
_FORGE_TOKENS = {'GITHUB_TOKEN', 'FAMILY_READ_TOKEN'}


def _token_envs(workflow: dict[str, Any]) -> list[str]:
    """Where a forge token is env of the review job outside the hand-over step: workflow, job or step level."""
    job = workflow['jobs']['review']
    found = [f'workflow {k}' for k in workflow.get('env', {}) if k in _FORGE_TOKENS]
    found += [f'job {k}' for k in job.get('env', {}) if k in _FORGE_TOKENS]
    steps, names = job['steps'], [step.get('name') for step in job['steps']]
    after = steps[names.index(_HAND_OVER) + 1 :] if _HAND_OVER in names else steps
    return found + [f'{step.get("name")} {k}' for step in after for k in step.get('env', {}) if k in _FORGE_TOKENS]


def test_no_forge_token_is_env_of_the_review_or_anything_after_the_hand_over(tmp_path: Path) -> None:
    """F-d61706393b50: /proc/<pid>/environ keeps an unset variable, so the review's tokens reach it by file only.

    Steps BEFORE the hand-over (the installs) keep their own process-scoped token. PLANTED CONTROL: the job token
    at workflow level, as ci.yml had it, is what the scan refuses.
    """
    (tmp_path / 'hub').mkdir()
    for workflow in (_base_ci(tmp_path / 'hub'), _gitea_review(tmp_path)):
        assert not _token_envs(workflow), _token_envs(workflow)
        names = [s.get('name') for s in workflow['jobs']['review']['steps']]
        assert names.index(_HAND_OVER) == names.index('tests/review') - 1
        review = workflow['jobs']['review']['steps'][names.index('tests/review')]
        for word in (*_FORGE_TOKENS, 'GIT_CONFIG'):
            assert word not in review['run'], word
            assert word not in str(review.get('env', {})), word
        hand = workflow['jobs']['review']['steps'][names.index(_HAND_OVER)]
        assert hand['run'].startswith('umask 077'), 'the token files are private'
    planted = {**_base_ci(tmp_path / 'hub'), 'env': {'GITHUB_TOKEN': '${{ github.token }}'}}
    assert _token_envs(planted) == ['workflow GITHUB_TOKEN'], 'PLANTED CONTROL'


def _config_held_token(text: str) -> bool:
    return re.search(r'git config [^\n]*extraHeader', text, flags=re.IGNORECASE) is not None


def _door_steps(tmp_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    (tmp_path / 'hub').mkdir()
    jobs = (_base_ci(tmp_path / 'hub')['jobs']['review'], _gitea_review(tmp_path)['jobs']['review'])
    hub, tea = (next(s for s in job['steps'] if s.get('name') == 'Install the review door') for job in jobs)
    return hub, _unguarded(tea)


def test_the_door_is_the_dev_lab_the_base_s_lock_pins(tmp_path: Path) -> None:
    """dev-lab #18: the door has ONE source, the consumer's uv.lock, read at the BASE sha -- never the PR head's.

    The job runs the base's workflow, so a lock read at the head would let a PR choose the door that judges it.
    """
    hub, tea = _door_steps(tmp_path)
    assert hub == tea, 'one source for both forges'
    assert hub['env']['DOOR_SHA'] == '${{ github.event.pull_request.base.sha || env.INTEGRATION_SHA }}'
    assert 'DEV_LAB_REF' not in hub['env'], 'no second, hand-bumped pin beside the lock'
    assert 'show "$DOOR_SHA:uv.lock"' in hub['run']
    assert 'HEAD_SHA' not in hub['run'], 'PLANTED CONTROL: the head lock is never read'


def _locked_ref(run: str, lock: str) -> subprocess.CompletedProcess[str]:
    (code,) = re.findall(r"python3 -I -c '([^']*)'", run)
    return subprocess.run(
        [sys.executable, '-I', '-c', code, 'b' * 40],
        input=lock,
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )


def test_the_door_reads_the_locked_git_revision_and_refuses_any_other_source(tmp_path: Path) -> None:
    """A consumer's lock names a git revision; dev-lab's own (editable) is its base; no dev-lab, the family line."""
    run = _door_steps(tmp_path)[0]['run']
    lock = '[[package]]\nname = "{name}"\nsource = {source}\n'
    git = lock.format(name='dev-lab', source='{ git = "https://github.com/DawnEver/dev-lab.git#' + 'a' * 40 + '" }')
    assert _locked_ref(run, git).stdout.strip() == 'a' * 40
    own = lock.format(name='dev-lab', source='{ editable = "." }')
    assert _locked_ref(run, own).stdout.strip() == 'b' * 40, 'dev-lab reviews itself with its base'
    none = lock.format(name='other', source='{ editable = "." }')
    assert _locked_ref(run, none).stdout.strip() == 'integrate/main', 'a lock pinning no dev-lab: the family line'
    refused = lock.format(name='dev-lab', source='{ registry = "https://pypi.org/simple" }')
    done = _locked_ref(run, refused)
    assert done.returncode != 0, refused
    assert not done.stdout.strip(), refused


def test_every_workflow_names_the_branches_the_repo_declares(tmp_path: Path) -> None:
    """User ruling 2026-11-12: a one-branch repo (integration ``main``) runs the Gitea merge job against ``main``.

    The integration and trunk names are read from ``[tool.dev_lab.integrator]``, never the family's spelled in the
    base. PLANTED CONTROL: a repo declaring ``integrate/main`` renders it; the family's dev-lab door line
    (``DEV_LAB_REF=integrate/main``) is dev-lab's own branch and stays in both.
    """
    one = '[tool.dev_lab.integrator]\ntrunk = "main"\nintegration = "main"\n[tool.dev_lab.ci."merge.yml"]\n'
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + one, encoding='utf-8')
    merge = json.dumps(workflows(tmp_path)['merge.yml'])
    assert 'origin/main' in merge
    assert 'origin/integrate/main' not in merge
    assert 'DEV_LAB_REF=integrate/main' in merge
    assert '@integration@' not in merge
    family = one.replace('integration = "main"', 'integration = "integrate/main"')
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + family, encoding='utf-8')
    assert 'origin/integrate/main' in json.dumps(workflows(tmp_path)['merge.yml']), 'PLANTED CONTROL'


def _gitea_review(tmp_path: Path) -> dict[str, Any]:
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + '[tool.dev_lab.ci."review.yml"]\n', encoding='utf-8')
    return workflows(tmp_path)['review.yml']


def test_a_gitea_workflow_renders_under_dot_gitea_and_its_forge_key_is_not_rendered(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gitea runs ``.gitea/workflows`` (and ignores ``.github/workflows`` once it exists): the forge key places it.

    PLANTED CONTROL: a hand edit of the Gitea render, and a hand-written Gitea workflow, are refused like GitHub's.
    """
    monkeypatch.setattr(ciworkflows, 'repo_forge', lambda _root: 'gitea')
    review = _gitea_review(tmp_path)
    assert 'forge' not in review, 'a placement key, never a workflow key'
    written = {path.name: path for path in write(tmp_path)}
    assert set(written) == _GITEA_BASE
    path = written['review.yml']
    assert path == tmp_path / '.gitea' / 'workflows' / 'review.yml'
    assert not (tmp_path / '.github').exists()
    assert drift(tmp_path) == []
    path.write_text(path.read_text(encoding='utf-8').replace('"review"', '"ubuntu-latest"'), encoding='utf-8')
    (path.parent / 'extra.yml').write_text('name: x\n', encoding='utf-8')
    assert main(['check', '--root', str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert 'review.yml: differs' in out
    assert 'extra.yml: a workflow no' in out


def test_the_gitea_review_job_is_lean_on_the_review_runner_and_runs_github_s_review_step(tmp_path: Path) -> None:
    """ONE review step: the Gitea job runs the very step GitHub's ci.yml review job runs, on the ``review`` runner.

    Lean: no ``uses`` action (a host-mode runner behind an ACL fetches none), no ``uv sync`` of the repo's deps.
    TRIGGERED BY ``pull_request_target`` ALONE (dev-lab #30, user ruling 2026-11-01, option (b)): Gitea runs a
    ``pull_request`` workflow from the PR head, which could rewrite it to post success or print the key; the
    ``pull_request_target`` workflow is the BASE's. Safe only because the job acts on nothing the head declares:
    the diff is data, the review declaration is the base's (``forgereview_declared.review_at``, F-46e412ee799d) and the
    tools
    are pinned by SHA (:func:`test_the_review_job_runs_no_code_the_pr_supplies`).
    PLANTED CONTROL: GitHub's ci.yml never takes it.
    """
    review = _gitea_review(tmp_path)
    assert set(review['on']) == {'pull_request_target'}
    assert review['on']['pull_request_target']['types'] == ['labeled'], 'a push starts no review: the decision asks'
    assert review['jobs']['review']['if'] == _guarded("${{ github.event.label.name == 'review-due' }}")
    (tmp_path / 'gh').mkdir()
    github = _base_ci(tmp_path / 'gh')
    assert 'ready_for_review' in github['on']['pull_request']['types'], 'D52/D53: marking ready judges a draft'
    (tmp_path / 'ci').mkdir()
    assert 'pull_request_target' not in render(_base_ci(tmp_path / 'ci'))
    job = review['jobs']['review']
    assert job['runs-on'] == 'review'
    assert not [step for step in job['steps'] if 'uses' in step]
    assert 'uv sync' not in render(review)
    (tmp_path / 'hub').mkdir()
    hub = _base_ci(tmp_path / 'hub')['jobs']['review']
    assert _unguarded(job['steps'][-1]) == hub['steps'][-1], 'the review step is one source'
    install = _unguarded(next(s for s in job['steps'] if s.get('name') == 'Install the review method'))
    assert install == next(s for s in hub['steps'] if s.get('name') == 'Install the review method')
    assert '"GITHUB_TOKEN": "${{ github.token }}"' in render(review), 'the job token posts: the forge is its creator'


def test_the_gitea_review_reaches_its_forge_on_the_runner_s_loopback_instance(tmp_path: Path) -> None:
    """``github.server_url`` is Gitea's ROOT_URL (refused from the host); the runner's instance is the address.

    act_runner sets ``ACTIONS_RUNTIME_URL`` to its registered instance + ``/api/actions_pipeline/``.
    """
    text = render(_gitea_review(tmp_path))
    assert '${ACTIONS_RUNTIME_URL%/api/actions_pipeline/}' in text
    assert 'GIT_CONFIG_GLOBAL' in text, "the job token never lands in the host user's global git config"


def test_no_python_in_the_review_job_imports_from_the_checkout(tmp_path: Path) -> None:
    """F-7b2f4bd210de: `python -m` puts the cwd -- the PR's checkout -- first on sys.path, so a planted module runs.

    Every interpreter the review job starts is isolated (`-I`) or runs in a step that left the checkout first.
    PLANTED CONTROL: the key store as it was, `-m ai_lab.auth` from the checkout.
    """
    (tmp_path / 'hub').mkdir()
    for workflow in (_base_ci(tmp_path / 'hub'), _gitea_review(tmp_path)):
        assert not _imports_from_the_checkout(workflow['jobs']['review']['steps']), render(workflow)
    planted = {
        'name': 'k',
        'run': 'printf x | "$RUNNER_TEMP/ai-lab/bin/python" -m ai_lab.auth login --task t --bundle -',
    }
    assert _imports_from_the_checkout([planted]) == ['k'], 'PLANTED CONTROL'
    for bypass in (
        'cd "$RUNNER_TEMP"\ncd "$GITHUB_WORKSPACE" && python -m x',  # a cd prefix excuses nothing
        'python -u -m x',  # a flag between the binary and -m
        'python -c "import x"',  # -c puts the cwd on sys.path too
    ):
        assert _imports_from_the_checkout([{'name': 'b', 'run': bypass}]) == ['b'], f'PLANTED CONTROL: {bypass}'


def _imports_from_the_checkout(steps: list[dict[str, Any]]) -> list[str | None]:
    """Each step starting a python that is not isolated: no step is excused, every command is judged on its own."""
    return [
        step.get('name')
        for step in steps
        if any(_PYTHON.search(cmd) and not _ISOLATED.search(cmd) for cmd in _commands(step.get('run', '')))
    ]


_UV = re.compile(r'^"?[^\s"]*\buv"?(?=\s)')  # the program a command runs, by its first word
_PYTHON = re.compile(r'^"?[^\s"]*\bpython[0-9.]*"?(?=\s)')
_ISOLATED = re.compile(r'python[0-9.]*"?(?:\s+-(?!m\b|c\b)\S+)*\s+-I\b')


def _commands(run: str) -> list[str]:
    """A step's shell text as single commands: continuations joined, split on newlines and operators."""
    return [part.strip() for part in re.split(r'\n|&&|\|\||;|\|', run.replace('\\\n', ' ')) if part.strip()]


def test_the_gitea_review_job_token_can_post_its_commit_status(tmp_path: Path) -> None:
    """Gitea has no ``statuses`` scope: ``POST /statuses/{sha}`` is ``reqRepoWriter(unit.TypeCode)`` (1.27).

    Measured 2026-11-01 on consumer #5397: with ``contents: read`` the job's ``tests/review`` POST was refused
    while ``GET /user`` answered. ``contents: write`` is the Code-write the route asks for. Not a ceiling: Gitea
    takes a pull_request workflow from the PR head, whose author already holds Code write (see ci_base.toml).
    """
    permissions = _gitea_review(tmp_path)['jobs']['review']['permissions']
    assert permissions['contents'] == 'write'
    assert 'statuses' not in permissions, 'a GitHub scope Gitea ignores reads as a grant it never makes'


def test_the_gitea_review_job_token_can_read_its_own_run(tmp_path: Path) -> None:
    """The job reads its own run for reviewgate: ``GET .../actions/runs/{id}``, Actions read on Gitea 1.27.

    Measured 2026-11-01 on consumer #5397 and consumer-b #427 (runs 5, 6): with no ``actions`` scope the GET was
    refused right after the status POST that ``contents: write`` had unblocked.
    """
    assert _gitea_review(tmp_path)['jobs']['review']['permissions']['actions'] == 'read'


def test_every_workflow_that_installs_from_the_family_source_declares_it_once(tmp_path: Path) -> None:
    """ONE family source per workflow, declared in the env of every workflow whose steps read it.

    F-1f2d0da331a7, F-8d90b59c0336: no step falls back to a second source. An undeclared one renders
    ``git+ai-lab.git@...`` and the install fails; enumerating the renders, not naming the workflows, keeps a
    fourth from slipping past.
    """
    _hosted(tmp_path)
    (tmp_path / 'pyproject.toml').write_text(
        ACTIONS_REPO
        + '[tool.dev_lab.ci."ci.yml"]\n[tool.dev_lab.ci."review.yml"]\n[tool.dev_lab.ci."review-again.yml"]\n',
        encoding='utf-8',
    )
    rendered = workflows(tmp_path)
    readers = {name for name, workflow in rendered.items() if '${FAMILY_SOURCE}' in render(workflow)}
    assert readers == {'ci.yml', 'continue.yml', 'merge-tick.yml', 'review.yml', 'review-again.yml'}
    for name in readers:
        assert rendered[name]['env'].get('FAMILY_SOURCE'), f'{name} reads FAMILY_SOURCE but declares none'
        assert 'FAMILY_SOURCE:-' not in render(rendered[name]), f'{name}: a second source'
    assert rendered['review.yml']['env']['FAMILY_SOURCE'] == 'https://github.com/DawnEver/'


def test_the_gitea_review_declares_one_permissions_block(tmp_path: Path) -> None:
    """F-a9d56327e726: a workflow-level ``contents: read`` above the job's ``contents: write`` is two grants."""
    assert 'permissions' not in _gitea_review(tmp_path)


def test_the_gitea_review_checks_out_only_the_root_files(tmp_path: Path) -> None:
    """The review reads the head through git and only ``pyproject.toml`` from the tree.

    (``forgereview_declared.load_review``).

    Measured 2026-11-01, consumer #5397: in the blobless clone a full ``git checkout`` lazily fetched every blob of
    the head tree -- a ``pack-objects`` on the 1.6 GB forge host running 10+ minutes at 314 MiB. A cone sparse
    checkout with no directories materializes the root files alone.
    """
    steps = _gitea_review(tmp_path)['jobs']['review']['steps']
    run = next(s for s in steps if s.get('name') == 'Fetch the head')['run']
    assert run.index('git sparse-checkout set') < run.index('git checkout')


def _full_adoption(tmp_path: Path) -> dict[str, Any]:
    _hosted(tmp_path)
    (tmp_path / 'pyproject.toml').write_text(
        ACTIONS_REPO
        + '[tool.dev_lab.ci."ci.yml"]\n[tool.dev_lab.ci."review.yml"]\n[tool.dev_lab.ci."review-again.yml"]\n',
        encoding='utf-8',
    )
    return workflows(tmp_path)


def test_the_review_key_cache_is_the_job_s_own(tmp_path: Path) -> None:
    """Every helper set and every daemon stopped names a socket under RUNNER_TEMP, removed with the job.

    F-83bc8b74b803 (consumer #5397 round 2): the default credential-cache socket is per HOME, shared by every job
    on a persistent runner, and a SIGKILLed job never runs its EXIT trap -- the key then waits for the next job.
    """
    socket = '--socket=$RUNNER_TEMP/git-credential-cache/socket'
    for name, workflow in _full_adoption(tmp_path).items():
        text = render(workflow)
        assert text.count('credential.helper') == text.count(f'cache --timeout=1800 {socket}'), f'{name}: shared'
        assert text.count('git credential-cache') == text.count(f'git credential-cache {socket} exit'), name


def test_the_gitea_job_refuses_to_run_without_its_forge(tmp_path: Path) -> None:
    """F-ccbbe815af51: with ACTIONS_RUNTIME_URL unset FORGE_URL was empty and the clone read ``/<repo>.git``.

    The lean steps are Gitea-only and use FORGE_URL alone; the first one fails loudly when it cannot derive it.
    """
    lean = _gitea_review(tmp_path)['jobs']['review']['steps']
    reach = next(s for s in lean if s.get('name') == "Reach the forge on the runner's instance")['run']
    assert 'ACTIONS_RUNTIME_URL' in reach
    assert 'exit 1' in reach
    fetch = next(s for s in lean if s.get('name') == 'Fetch the head')['run']
    assert 'FORGE_URL:-' not in fetch


def _expression(text: str, event: dict[str, Any]) -> bool:
    """A ``(term || term ...)`` workflow guard over *event*, each term ``!name`` or ``name == name``."""
    names = {'github': {'repository': 'o/r', 'event': event}}

    def value(dotted: str) -> object:
        found: object = names
        for part in dotted.strip().split('.'):
            found = found.get(part) if isinstance(found, dict) else None
        return found

    def term(one: str) -> bool:
        if one.startswith('!'):
            return not value(one[1:])
        left, equals, right = one.partition(' == ')
        assert equals, f'{one!r}: outside the guard grammar this test reads'
        return value(left) == value(right)

    return any(term(one.strip()) for one in text.strip().removeprefix('(').removesuffix(')').split(' || '))


def test_a_fork_pr_s_review_job_holds_secret_free(tmp_path: Path) -> None:
    """F-dd353e505b47 (dev-lab #38): under Gitea's pull_request_target a fork PR's run is handed the secrets.

    Every secret the rendered review.yml reads is guarded by the PR's head repo being this one: a fork stores no
    review key (the job then holds the head, NEEDS_MAINTAINER) and hands out no FAMILY_READ_TOKEN.
    PLANTED CONTROL: a same-repo PR, and an event with no PR (review-again's issue_comment), get them.
    """
    text = render(_gitea_review(tmp_path))
    secrets = [one for one in re.findall(r'\$\{\{ (.*?) \}\}', text) if 'secrets.' in one]
    named = {found.group(1) for one in secrets if (found := re.search(r'secrets\.(\w+)', one))}
    assert named >= {'AI_LAB_KEYS_PR_REVIEW', 'FAMILY_READ_TOKEN'}
    fork = {'pull_request': {'head': {'repo': {'full_name': 'fork/r'}}}}
    same = {'pull_request': {'head': {'repo': {'full_name': 'o/r'}}}}
    for one in secrets:
        guard, _, rest = one.rpartition(' && ')
        assert rest.endswith(" || ''"), f'{one}: a withheld secret is the empty string'
        assert not _expression(guard, fork), f'{one}: a fork PR is handed it'
        assert _expression(guard, same), f'{one}: a same-repo PR is not'
        assert _expression(guard, {}), f'{one}: an event with no PR is not'


def _fetch_the_head(tmp_path: Path) -> dict[str, Any]:
    steps = _gitea_review(tmp_path)['jobs']['review']['steps']
    return next(s for s in steps if s.get('name') == 'Fetch the head')


def test_the_review_job_fetches_from_a_per_repository_mirror(tmp_path: Path) -> None:
    """D53(b): a whole-history clone per job was most of the runner's 557 MiB peak (consumer, 1.6 GB host).

    The job updates a persistent bare mirror under the runner's HOME, one per repository, under a kernel lock
    (released when a killed job dies), and its checkout borrows the mirror's objects; no whole clone from the forge.
    """
    run = _fetch_the_head(tmp_path)['run']
    assert 'MIRROR="$HOME/mirrors/${{ github.repository }}.git"' in run
    assert 'flock' in run
    assert '--shared' in run
    assert 'clone -q --no-tags --filter=blob:none --no-checkout "$FORGE_URL/' not in run.replace('--bare ', '')
    assert run.index('flock') < run.index('--shared') < run.index('git checkout')


def test_a_job_never_repacks_the_whole_mirror(tmp_path: Path) -> None:
    """A mirror fetch never triggers git's auto-gc, and only a geometric repack runs under the lock.

    2026-11-06, forge-a1: the auto-gc's ``pack-objects --all`` (360 MB) plus the merge job held the 1 GB light runner
    over memory.high 3928 times. PLANTED CONTROL: no ``gc`` and no ``repack -a``/``-A`` appears in the step.
    """
    run = _fetch_the_head(tmp_path)['run']
    assert 'git -C "$MIRROR" -c gc.auto=0 fetch' in run
    assert 'repack -q -d --geometric=2 || echo "::warning::' in run, (
        'a failed repack warns; it never fails the merge job'
    )
    assert run.index('-c gc.auto=0 fetch') < run.index('--geometric=2') < run.index(') 9>"$MIRROR.lock"')
    assert not any(bad in run for bad in (' gc ', ' gc\n', 'repack -a', 'repack -A', 'repack -q -a'))


def test_no_credential_or_pr_influence_persists_in_the_mirror(tmp_path: Path) -> None:
    """The header lives only in the step's GIT_CONFIG_* env; nothing written to a config carries it.

    No hook runs (an empty template and ``core.hooksPath=/dev/null``), and the mirror stores only the forge's
    branches -- the PR head is fetched into the disposable checkout, never into the shared mirror.
    PLANTED CONTROL: a ``git config`` write of the header is caught by the same scan.
    """
    run = _fetch_the_head(tmp_path)['run']

    def writes_header(text: str) -> list[str]:
        return [
            line
            for line in text.splitlines()
            if 'git' in line and 'config' in line.split('#')[0] and 'extraHeader' in line and 'GIT_CONFIG_' not in line
        ]

    assert writes_header(run) == []
    assert writes_header(run + '\ngit -C "$MIRROR" config http.extraHeader "$H"') != []
    assert 'core.hooksPath /dev/null' in run
    assert '--template=' in run
    mirror_fetches = [line for line in run.splitlines() if '-C "$MIRROR"' in line and ' fetch ' in line]
    assert mirror_fetches
    assert all('refs/pull' not in line for line in mirror_fetches)


def test_gitea_renders_no_promoter_because_the_host_s_ops_promote_role_owns_gitea_promotion(tmp_path: Path) -> None:
    """ONE PROMOTER PER REPO: on Gitea, `dev_lab.ops` `[ops.promote]` (a timer on the forge host) promotes the trunk.

    A rendered nightly workflow would be a SECOND promoter racing its pushes to main, and would push main on a repo
    whose host deliberately does not promote it. GitHub keeps its promote job inside ci.yml.
    PLANTED CONTROL: the GitHub base still promotes.
    """
    assert base_names('gitea') == {'review.yml', 'merge.yml', 'gates.yml'}
    gitea = _hosted(tmp_path / 'gitea', 'https://gitea.example/o/r.git')
    for name, workflow in workflows(gitea).items():
        assert 'integrate promote' not in render(workflow), name
    assert 'promote' in _base_ci(tmp_path)['jobs'], 'PLANTED CONTROL: GitHub promotes inside ci.yml'


@pytest.mark.parametrize('forge', ['github', 'gitea'])
def test_a_judge_repo_renders_no_job_that_reviews_on_the_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, forge: str
) -> None:
    """``where = "judge"``: the judge host posts the verdict, so no rendered job runs ``forge review run``.

    Such a job could only print "not reviewed here" and exit 1 -- a red check on every judge-reviewed PR (dev-lab
    #413, 2026-11-11). A review job renders only where review is bound to ci (:data:`~ciworkflowshape.ROLE_KEY`), and
    a workflow left with no job is not rendered; the role mark itself never is.
    PLANTED CONTROL: the same tables in a serve repo render every review job.
    """
    carry(monkeypatch, CI_REPO)  # the review is bound to a host (a judge)
    monkeypatch.setattr(ciworkflows, 'repo_forge', lambda _root: forge)
    names = [n for n in tomllib.loads(BASE_PATH.read_text(encoding='utf-8')) if n not in {SHARED, RUNNERS}]
    tables = ''.join(f'[tool.dev_lab.ci."{n}"]\n' for n in names)
    for roles, review, reviews in ((CI_REPO, _JUDGE_REVIEW, False), (EVERY_CI, '', True)):
        carry(monkeypatch, roles)
        (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + review + tables, encoding='utf-8')
        rendered = {name: render(flow) for name, flow in workflows(tmp_path).items()}
        assert all(f'"{ciworkflowshape.ROLE_KEY}":' not in text for text in rendered.values())
        running = sorted(name for name, text in rendered.items() if 'forge review run' in text)
        assert bool(running) is reviews, running
        for flow in workflows(tmp_path).values():
            jobs = flow.get('jobs', {})
            assert jobs, 'a workflow with no job is not rendered'
            assert all(ciworkflowshape.needs(job) <= set(jobs) for job in jobs.values())


def test_the_settle_step_s_own_reads_retry_a_transient_and_report_a_refused_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The inline fetch runs before reviewcode exists on the runner, so it retries as reviewcode does.

    PLANTED CONTROL: a 404 lock read is final after one attempt (the family line); a 401 is reported by host.
    """
    steps = _gitea_review(tmp_path)['jobs']['review']['steps']
    (run,) = [step['run'] for step in steps if step.get('name') == 'Settle a PR with no code to review']
    script = tmp_path / 'settle.py'
    script.write_text(run.split("python3 -I -c '", 1)[1].rsplit("' ||", 1)[0], encoding='utf-8')
    env = {'FORGE_URL': 'https://forge.example', 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_TOKEN': 't', 'BASE_SHA': 'b',
           'FAMILY_SOURCE': 'https://source.example/'}  # fmt: skip
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr('time.sleep', lambda _s: None)

    def run_with(*answers: object) -> list[str]:
        queue, opened = list(answers), []

        def urlopen(request: urllib.request.Request, **_: object) -> io.BytesIO:
            opened.append(request.full_url)
            step = queue.pop(0)
            if isinstance(step, int):
                raise urllib.error.HTTPError(request.full_url, step, 'no', Message(), io.BytesIO(b''))
            return io.BytesIO(bytes(step))  # a scripted answer

        monkeypatch.setattr(urllib.request, 'urlopen', urlopen)
        with contextlib.suppress(urllib.error.HTTPError, SystemExit):
            runpy.run_path(str(script), run_name='__main__')
        return opened

    lock = b'[[package]]\nname = "dev-lab"\nsource = { editable = "." }\n'
    opened = run_with(503, lock, b'reached = True\n')
    assert len(opened) == 3, opened
    assert opened[1] == opened[0], 'the transient lock read is retried'
    assert len(run_with(404, b'reached = True\n')) == 2, 'an absent lock is final: the family line is fetched'
    assert len(run_with(401)) == 1
    said = capsys.readouterr().out
    assert '::error' in said
    assert 'forge.example refused' in said


def test_a_pr_with_no_code_is_settled_before_any_clone_or_install(tmp_path: Path) -> None:
    """Consumer #5514 (2026-11-03): six memory-only pushes paid six mirror clones and venv installs, 100-150 s each.

    The step after reaching the forge runs :mod:`dev_lab.dev.reviewcode` (fetched alone, at the door's locked
    dev-lab commit) on a bare interpreter; when it settles the head, every later step is skipped.
    PLANTED CONTROL: a later step without the guard would still clone.
    """
    steps = _gitea_review(tmp_path)['jobs']['review']['steps']
    names = [step.get('name') for step in steps]
    first = names.index('Settle a PR with no code to review')
    assert names[:first] == ["Reach the forge on the runner's instance"]
    settle = steps[first]
    assert 'src/dev_lab/dev/reviewcode.py' in settle['run']
    assert 'python3 -I' in settle['run']
    for text in ('git clone', 'pip install', 'git fetch'):
        assert text not in settle['run'], text
    skip = f"${{{{ steps.{settle['id']}.outputs.settled != 'true' }}}}"
    assert [step.get('if') for step in steps[first + 1 :]] == [skip] * len(steps[first + 1 :])
    assert settle['env']['PR_NUMBER'] == '${{ github.event.pull_request.number }}'


def test_a_use_steps_guard_reaches_every_step_it_expands_to() -> None:
    shared = {'two': [{'run': 'a'}, {'run': 'b', 'if': '${{ always() }}'}]}
    job = {'jobs': {'j': {'steps': [{'use-steps': 'two', 'if': '${{ x }}'}]}}}
    assert expand(job, shared)['jobs']['j']['steps'] == [
        {'run': 'a', 'if': '${{ x }}'},
        {'run': 'b', 'if': '${{ (x) && (always()) }}'},
    ]


def test_the_mirror_follows_the_forge_when_it_moves_hosts(tmp_path: Path) -> None:
    """2026-11-03: after the forge moved hosts every job failed reading the mirror's first-clone origin URL."""
    run = _fetch_the_head(tmp_path)['run']
    set_url = run.index('git -C "$MIRROR" remote set-url origin "$REPO"')
    assert set_url < run.index('git -C "$MIRROR" -c gc.auto=0 fetch')


def test_the_dispatched_tick_prunes_the_records_home_nothing_else_does_on_github(tmp_path: Path) -> None:
    """GitHub has no ``forge serve``, whose tick is the only other records prune.

    LIVE 2026-11-13 (dev-lab 6cc2d023..cdb5439b): the records release reached its 1000-asset cap and every part's
    post was refused.

    The tick prunes on every dispatch -- the nightly ci.yml run asks it (user ruling 2026-12-14: no cron of its own)
    -- even when merge-ready failed; a ``status`` event, one per posted part, never prunes. PLANTED CONTROL:
    merge-ready itself carries no such guard.
    """
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + '[tool.dev_lab.ci."merge-tick.yml"]\n', encoding='utf-8')
    job = workflows(tmp_path)['merge-tick.yml']['jobs']['merge-tick']
    pruned = [step for step in job['steps'] if 'dev_lab.dev.forge records prune' in step.get('run', '')]
    assert len(pruned) == 1, 'the one prune a GitHub repo runs'
    assert pruned[0]['if'] == "${{ !cancelled() && github.event_name != 'status' }}"
    assert job['permissions']['contents'] == 'write', 'deleting a release asset needs contents: write'
    ready = next(step for step in job['steps'] if step.get('id') == 'ready')
    assert 'if' not in ready, 'control: merge-ready runs on every event the job runs on'


def test_a_part_posted_after_merge_ready_ran_re_judges_every_open_pr(tmp_path: Path) -> None:
    """A part settling after ci.yml's merge-ready ran (a workstation or HPC part) re-judges the PR, no human.

    GitHub runs ``status`` and ``workflow_dispatch`` from the DEFAULT branch's file, never a PR head's; no cron
    (user ruling 2026-12-14). PLANTED CONTROL: merge-ready's own decision, and a pending part, start nothing.
    """
    (tmp_path / 'pyproject.toml').write_text(
        ACTIONS_REPO + '[tool.dev_lab.ci."ci.yml"]\n[tool.dev_lab.ci."merge-tick.yml"]\n', encoding='utf-8'
    )
    tick = workflows(tmp_path)['merge-tick.yml']
    assert set(tick['on']) == {'status', 'workflow_dispatch'}, 'event-driven: no cron'
    assert not {'pull_request', 'pull_request_target'} & set(tick['on']), 'a merging token never runs a PR head'
    job = tick['jobs']['merge-tick']
    gate = job['if']
    assert "startsWith(github.event.context, 'tests/')" in gate
    assert "github.event.context != 'tests/merge-ready'" in gate
    assert "github.event.state != 'pending'" in gate
    named = {step.get('name'): step for step in job['steps']}
    ready, dispatch = named['tests/merge-ready'], named['Run CI on the merged integration']
    assert 'forge merge ready)' in ready['run'], 'no --pr: every open PR into integration'
    assert '*"; merged"*) echo "merged=true" >> "$GITHUB_OUTPUT"' in ready['run']
    assert dispatch['if'] == "${{ steps.ready.outputs.merged == 'true' }}"
    assert 'gh workflow run ci.yml' in dispatch['run']
    assert '-f smoke=true' in dispatch['run']
    assert job['permissions'] == {
        'contents': 'write',
        'statuses': 'write',
        'pull-requests': 'write',
        'actions': 'write',
        'issues': 'read',
    }


def _guard_holds(text: str, event: dict[str, Any]) -> bool:
    """The draft guard's grammar -- ``!``, ``&&``, ``||``, ``!=``, ``startsWith`` (case-blind), dotted names -- read."""

    def value(dotted: str) -> object:
        found: object = {'github': {'event': event}}
        for part in dotted.split('.'):
            found = found.get(part) if isinstance(found, dict) else None
        return found

    def starts(text: object, prefix: str) -> bool:
        return isinstance(text, str) and text.upper().startswith(prefix.upper())

    python = re.sub(r'github(\.[\w-]+)+', lambda m: f'value({m.group(0)!r})', text)
    python = python.replace('!=', ' NE ').replace('!', ' not ').replace(' NE ', ' != ')
    python = python.replace('||', ' or ').replace('&&', ' and ').replace('startsWith', 'starts')
    calls = {'value': value, 'starts': starts}

    def read(node: ast.expr) -> object:
        if isinstance(node, ast.BoolOp):
            values = [bool(read(one)) for one in node.values]
            return all(values) if isinstance(node.op, ast.And) else any(values)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not read(node.operand)
        if isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.NotEq):
            return read(node.left) != read(node.comparators[0])
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            return calls[node.func.id](*(read(arg) for arg in node.args))
        assert isinstance(node, ast.Constant), ast.dump(node)
        return node.value

    return bool(read(ast.parse(python.strip(), mode='eval').body))


def _guarded(expression: str) -> str:
    """A PR-started job's *expression* as :func:`ready_only` renders it: AND-ed after the draft guard."""
    return ready_only({'on': {'pull_request': {}}, 'jobs': {'job': {'if': expression}}})['jobs']['job']['if']


def _ci_guarded(expression: str) -> str:
    """The original CI predicate, AND-ed with measurement isolation and the unchanged draft policy."""
    return _guarded(f'${{{{ ({_NO_MEASURE}) && ({_bare(expression)}) }}}}')


def _ci_prefix() -> str:
    return _ci_guarded('${{ x }}').removesuffix('x)) }}')


#: The PR actions that bring work to run: a new head, or a PR becoming ready. Any other action joining a
#: cancel-in-progress group cancels the live run for nothing (F-6adfea8621bf).
_BRINGS_WORK = frozenset({'opened', 'synchronize', 'reopened', 'ready_for_review'})

#: A ``labeled`` run brings work only for its own label; a group keyed on the label's name keeps any other label's
#: run out of the live review's group, so it cancels nothing (review is the last gate, ``review-due``).
_LABEL_KEYED = '${{ github.event.label.name }}'


def _cancels_for_nothing(workflow: dict[str, Any]) -> set[str]:
    """The PR action types that would cancel *workflow*'s live run while bringing no work of their own."""
    if not workflow.get('concurrency', {}).get('cancel-in-progress'):
        return set()
    on = workflow.get('on', {})
    brings = _BRINGS_WORK | ({'labeled'} if _LABEL_KEYED in workflow['concurrency'].get('group', '') else set())
    return {t for event in PR_EVENTS & set(on) for t in (on[event] or {}).get('types', [])} - brings


@pytest.mark.parametrize('forge', ['github', 'gitea'])
def test_no_pr_event_that_brings_no_work_can_cancel_a_live_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, forge: str
) -> None:
    """A body edit or a ready title rename must never cancel a live review (F-6adfea8621bf, F-8515b2f7627e).

    Every rendered PR workflow with ``cancel-in-progress`` subscribes only actions that bring a head or a ready PR.
    ``labeled`` is admitted only under a concurrency group keyed on the label's name.
    PLANTED CONTROL: the Gitea review workflow with ``edited`` added back is caught, and a ``labeled`` workflow whose
    group is not keyed on the label is caught.
    """
    carry(monkeypatch, EVERY_CI)  # every role on the forge's CI: each PR workflow renders
    monkeypatch.setattr(ciworkflows, 'repo_forge', lambda _root: forge)
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO, encoding='utf-8')
    rendered = workflows(tmp_path)
    assert {name: _cancels_for_nothing(w) for name, w in rendered.items() if _cancels_for_nothing(w)} == {}
    review = rendered.get('review.yml') or rendered['ci.yml']
    (trigger,) = PR_EVENTS & set(review['on'])
    types = [*review['on'][trigger]['types'], 'edited']
    planted = {**review, 'on': {trigger: {'types': types}}}
    assert _cancels_for_nothing(planted) == {'edited'}
    unkeyed = {
        'on': {trigger: {'types': ['labeled']}},
        'concurrency': {'group': 'review-1', 'cancel-in-progress': True},
    }
    assert _cancels_for_nothing(unkeyed) == {'labeled'}


@pytest.mark.parametrize('forge', ['github', 'gitea'])
def test_a_draft_pr_runs_no_job_on_either_forge_and_a_ready_one_runs_every_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, forge: str
) -> None:
    """A DRAFT RUNS NOTHING (user ruling 2026-11-05): every job of every PR-triggered workflow is guarded.

    The draft is the one :func:`~dev_lab.dev._forge_records.pull_of` reads (GitHub's ``draft``, Gitea's
    ``WIP:``/``[WIP]`` title).
    PLANTED CONTROL: a ready PR, ``ready_for_review``, leaving a draft and an event with no PR all run; a job's own
    condition survives the AND; a workflow no PR starts carries no guard.
    """
    carry(monkeypatch, EVERY_CI)  # every role on the forge's CI: each PR workflow renders
    monkeypatch.setattr(ciworkflows, 'repo_forge', lambda _root: forge)
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO, encoding='utf-8')
    rendered = workflows(tmp_path)
    events = {'pull_request', 'pull_request_target'}
    triggered = {name: w for name, w in rendered.items() if events & set(w['on'])}
    assert triggered, 'a floor: some workflow a PR starts is rendered'
    for name, workflow in triggered.items():
        (trigger,) = events & set(workflow['on'])
        # Review is the last gate: a `labeled` workflow starts on the decision's label, which a draft never earns.
        starts = set(workflow['on'][trigger]['types'])
        assert starts & {'ready_for_review', 'labeled'}, f'{name}: marking ready starts everything'
        for job_name, job in workflow['jobs'].items():
            assert _bare(job['if']).startswith(f'({READY_ONLY})'), f'{name} {job_name}: a draft runs it'
    if forge == 'github':
        assert rendered['ci.yml']['jobs']['merge-ready']['if'] == _ci_guarded(f'${{{{ always() && {_PR_RUN} }}}}')
    assert all(READY_ONLY not in render(w) for name, w in rendered.items() if name not in triggered)
    assert _guard_holds(READY_ONLY, {'action': 'opened', 'pull_request': {'draft': False, 'title': 'feat: x'}})
    assert _guard_holds(READY_ONLY, {'action': 'ready_for_review', 'pull_request': {'draft': False, 'title': 'x'}})
    assert _guard_holds(READY_ONLY, {})
    assert not _guard_holds(READY_ONLY, {'action': 'synchronize', 'pull_request': {'draft': True, 'title': 'x'}})
    for title in ('WIP: x', 'wip: x', '[WIP] x'):
        assert not _guard_holds(READY_ONLY, {'action': 'opened', 'pull_request': {'title': title}}), title


def test_the_review_job_s_posted_status_is_judged_again_in_the_same_run(tmp_path: Path) -> None:
    """After ``review`` posts tests/review (a verdict OR a named skip), ``merge-rejudge`` runs merge-ready's ONE step.

    A status the job token posts starts no workflow on GitHub and a hosted runner has no tick, so without it a PR
    whose review was its last gate sits at merge-ready=failure until a human re-runs the job (numerics-lab #19).
    PLANTED CONTROL: the review job gains no write on contents, and the merge tick's decision is unchanged.
    """
    jobs = _base_ci(tmp_path)['jobs']
    again = jobs['merge-rejudge']
    assert again['needs'] == ['review']
    assert "needs.review.result != 'skipped'" in again['if'], 'only after the review job ran'
    assert again['if'].startswith(_ci_prefix() + 'always()'), 'a failed review is judged too'
    assert again['steps'] == jobs['merge-ready']['steps'], 'one source for the decision step'
    assert again['permissions'] == jobs['merge-ready']['permissions']
    assert again['env'] == jobs['merge-ready']['env']
    assert jobs['review']['permissions']['contents'] == 'read', 'the job holding the key never merges'
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + '[tool.dev_lab.ci."merge-tick.yml"]\n', encoding='utf-8')
    tick = workflows(tmp_path)['merge-tick.yml']['jobs']
    assert set(tick) == {'merge-tick', 'review'}
    ready = next(step for step in tick['merge-tick']['steps'] if step.get('id') == 'ready')
    assert 'forge merge ready)' in ready['run']


def test_both_merge_jobs_sync_through_the_repo_s_setup(tmp_path: Path) -> None:
    """merge-ready and merge-rejudge sync through ``setup``, so a repo that narrows it narrows both.

    document-lab 2026-11-10: dev-lab #365 inlined a copy of ``setup`` into the merge steps, so document-lab's narrowed
    ``setup`` (no ``--all-extras``: its ``gpu`` extra has no wheel on a hosted runner) no longer reached the merge jobs
    and its rendered-workflow test went red on every PR. PLANTED CONTROL: the base, un-narrowed, syncs the repo's
    declared extras (none here) in both jobs.
    """
    base = _base_ci(tmp_path)['jobs']
    for job in ('merge-ready', 'merge-rejudge'):
        assert any(step.get('run') == f'uv sync --frozen {SYNC_FLAGS}' for step in base[job]['steps']), job
    (tmp_path / 'pyproject.toml').write_text(
        ACTIONS_REPO + '[tool.dev_lab.ci."ci.yml"]\n[tool.dev_lab.ci._steps]\n'
        'setup = [{ name = "Brew", run = "@macos-python@" },'
        ' { name = "Sync the environment", run = "uv sync --frozen @python@ --extra dev" }]\n',
        encoding='utf-8',
    )
    narrowed = workflows(tmp_path)['ci.yml']['jobs']
    for job in ('merge-ready', 'merge-rejudge'):
        runs = [str(step.get('run', '')) for step in narrowed[job]['steps']]
        assert f'uv sync --frozen {SYNC_FLAGS} --extra dev' in runs, job
        assert not any('--all-extras' in run for run in runs), job


def _door_ref(run: str, workspace: Path, temp: Path) -> subprocess.CompletedProcess[str]:
    """Run the door step up to its clone and print the ref it chose -- no network."""
    head = run.split('git clone', 1)[0] + 'echo "$DEV_LAB_REF"\n'
    head = head.replace('python3 -I', f'"{Path(sys.executable).as_posix()}" -I')  # the runner's python3, here
    env = {**unlocated(), 'RUNNER_TEMP': str(temp), 'GITHUB_WORKSPACE': str(workspace), 'DOOR_SHA': 'HEAD'}
    return subprocess.run(
        [shutil.which('bash') or 'bash', '-c', head],
        capture_output=True, text=True, encoding='utf-8', check=False, env=env,
    )  # fmt: skip


def test_a_repo_that_locks_no_python_runs_the_family_line_s_door(tmp_path: Path) -> None:
    """A data repo has no uv.lock, so it pins no door: the door is dev-lab's integration line (data repos, 11-10).

    PLANTED CONTROL: the same workspace WITH a lock reads the lock's revision, never the line.
    """
    run = _door_steps(tmp_path)[0]['run']
    workspace = tmp_path / 'ws'
    workspace.mkdir()
    env = unlocated()
    git = ['git', '-C', str(workspace), '-c', 'user.name=t', '-c', 'user.email=t@t']
    subprocess.run([*git, 'init', '-q'], check=True, env=env)
    (workspace / 'a.toml').write_text('a = 1\n', encoding='utf-8')
    subprocess.run([*git, 'add', '.'], check=True, env=env)
    subprocess.run([*git, 'commit', '-q', '-m', 'data'], check=True, env=env)
    done = _door_ref(run, workspace, tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == 'integrate/main'
    pin = 'c' * 40
    (workspace / 'uv.lock').write_text(
        f'[[package]]\nname = "dev-lab"\nsource = {{ git = "https://example.org/dev-lab.git#{pin}" }}\n',
        encoding='utf-8',
    )
    subprocess.run([*git, 'add', '.'], check=True, env=env)
    subprocess.run([*git, 'commit', '-q', '-m', 'lock'], check=True, env=env)
    locked = _door_ref(run, workspace, tmp_path)
    assert locked.stdout.strip() == pin, locked.stderr


def test_a_manifest_repo_whose_lock_pins_no_dev_lab_runs_the_family_line_s_door(tmp_path: Path) -> None:
    """hosts-config 2026-12-11: a pyproject with no dependencies locks no dev-lab; every PR's gates failed on it.

    Its lock is the data repo's absent one in effect -- it names no door -- so the door is the family line too.
    """
    run = _door_steps(tmp_path)[0]['run']
    workspace = tmp_path / 'ws'
    workspace.mkdir()
    env = unlocated()
    git = ['git', '-C', str(workspace), '-c', 'user.name=t', '-c', 'user.email=t@t']
    subprocess.run([*git, 'init', '-q'], check=True, env=env)
    (workspace / 'uv.lock').write_text(
        'version = 1\n[[package]]\nname = "hosts-config"\nsource = { virtual = "." }\n', encoding='utf-8'
    )
    subprocess.run([*git, 'add', '.'], check=True, env=env)
    subprocess.run([*git, 'commit', '-q', '-m', 'manifest'], check=True, env=env)
    done = _door_ref(run, workspace, tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == 'integrate/main'


def test_a_part_job_keeps_its_verify_log_whatever_ends_it(tmp_path: Path) -> None:
    """A part that failed or hung uploaded no verify log, so its red was unreadable (document-lab tests/windows, 11-18).

    The last step of the part job attaches the run's verify log under ``always()``: a failure, a cancellation and the
    job's own timeout all still keep it. Planted control: the produce step itself uploads nothing.

    With it travel the run's per-test CELLS (dev_lab.dev.test_outcomes): a session the wall cut printed no summary,
    so the log alone names no red (tests/base@windows, run 44962572687: 138 failures, none readable).
    """
    steps = _base_ci(tmp_path)['jobs']['part']['steps']
    keep = steps[-1]
    assert keep.get('uses', '').startswith('actions/upload-artifact@'), steps
    assert keep['if'].startswith('${{ always()'), keep
    assert 'verify/verify-*.log' in keep['with']['path'], keep
    assert 'verify/verify-*.outcomes/' in keep['with']['path'], keep
    assert '${{ matrix.part }}' in keep['with']['name'], 'one artifact per part, never overwritten by a sibling'
    produce = next(step for step in steps if step.get('name') == 'Produce and post the part')
    assert 'uses' not in produce, 'PLANTED CONTROL: the produce step is not the keeper'


def _produce_step(job: dict) -> dict:
    """The part job's produce step, by name: the log keeper follows it (it is no longer the last step)."""
    return next(step for step in job['steps'] if step.get('name') == 'Produce and post the part')


def test_a_hosted_part_carries_a_job_timeout_derived_from_the_repo_s_selection_wall(tmp_path: Path) -> None:
    """The part job's ``timeout-minutes`` is the declared selection wall plus the setup-and-post margin.

    A part with no job timeout hung for hours at GitHub's 360-minute default (dev-lab run 44731106374, windows,
    2026-11-20).
    """
    _hosted(tmp_path)
    pyproject = tmp_path / 'pyproject.toml'
    pyproject.write_text(ACTIONS_REPO, encoding='utf-8')
    default = workflows(tmp_path)['ci.yml']['jobs']['part']['timeout-minutes']
    assert default == ciworkflows.part_timeout_minutes(3600) == 60 + ciworkflows.PART_MARGIN_MIN
    # PLANTED CONTROL: a repo declaring a longer wall renders a longer timeout, so the value is read, not constant.
    pyproject.write_text(ACTIONS_REPO + '[tool.dev_lab.verify]\nwall = "7230 s"\n', encoding='utf-8')
    assert workflows(tmp_path)['ci.yml']['jobs']['part']['timeout-minutes'] == 121 + ciworkflows.PART_MARGIN_MIN
    assert isinstance(default, int), 'GitHub reads timeout-minutes as a number'


_EXTRAS = '[project.optional-dependencies]\ndev = ["pytest"]\nlearn = ["torch"]\n[tool.dev_lab.dep]\nextras = ["dev"]\n'


def _sync_runs(flow: dict) -> list[str]:
    return [
        step['run']
        for job in flow['jobs'].values()
        for step in job.get('steps', [])
        if 'uv sync' in step.get('run', '')
    ]


def test_every_job_syncs_only_the_declared_extras_and_a_part_adds_its_own_needs(tmp_path: Path) -> None:
    """User, 2026-11-20: most parts need no torch -- no job syncs every extra; a part syncs its need-set's."""
    _hosted(tmp_path)
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + _EXTRAS, encoding='utf-8')
    flow = workflows(tmp_path)['ci.yml']
    runs = _sync_runs(flow)
    assert f'uv sync --frozen {SYNC_FLAGS} --extra dev' in runs
    assert not any('--all-extras' in run for run in runs)
    part = [step['run'] for step in flow['jobs']['part']['steps'] if step.get('name') == "Sync the part's extras"]
    assert part == [
        (
            f'uv run --no-sync python -m dev_lab.dev.buildidentity -- uv sync --frozen {PATCH_SYNC_FLAGS} '
            '$(uv run --no-sync python -m dev_lab.dev.depneeds flags --part "${{ matrix.part }}")'
        )
    ]


def test_every_job_that_verifies_syncs_its_natives_rebuilt_and_stamped(tmp_path: Path) -> None:
    """v1 #1274: a hosted part's bare ``uv sync`` left numerics-lab's root native unstamped; verify refused it.

    Every job running verify (a part, the measurement) syncs last through ``buildidentity`` -- dep --sync's reinstall
    and stamp -- so the environment verify judges is the tree's build.
    """
    _hosted(tmp_path)
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + _EXTRAS, encoding='utf-8')
    jobs = workflows(tmp_path)['ci.yml']['jobs']
    door = 'uv run --no-sync python -m dev_lab.dev.buildidentity -- uv sync --frozen'
    for name in ('part', 'measurement'):
        runs = [step.get('run', '') for step in jobs[name]['steps']]
        syncs = [at for at, run in enumerate(runs) if 'uv sync' in run]
        assert runs[syncs[-1]].startswith(door), f'{name}: its last sync stamps the natives'
        assert all(door not in run for run in runs[syncs[-1] + 1 :] if 'uv sync' in run)


def test_a_repo_with_optional_dependencies_and_no_declared_extras_is_refused_at_render(tmp_path: Path) -> None:
    _hosted(tmp_path)
    (tmp_path / 'pyproject.toml').write_text(ACTIONS_REPO + _EXTRAS.replace('extras = ["dev"]\n', ''), encoding='utf-8')
    with pytest.raises(ValueError, match=r'no \[tool.dev_lab.dep\] extras'):
        workflows(tmp_path)


def test_a_layer_syncing_every_extra_is_refused_by_name() -> None:
    """ALL-EXTRAS-REFUSED, with its planted control: a narrowed sync passes the same walk."""
    with pytest.raises(ValueError, match='ALL-EXTRAS-REFUSED'):
        ciworkflowrefusals.refuse_everything({'steps': [{'run': 'uv sync --frozen --all-extras'}]}, 'x')
    with pytest.raises(ValueError, match='ALL-EXTRAS-REFUSED'):
        ciworkflowrefusals.refuse_everything(['uv sync --extra all'], 'x')
    ciworkflowrefusals.refuse_everything({'steps': [{'run': 'uv sync --frozen --extra dev'}]}, 'x')


def test_every_syncing_job_provisions_the_macos_interpreter_before_it_syncs(tmp_path: Path) -> None:
    """dev-lab #1105: a job on macOS runs on the interpreter installed in the same job, before any sync.

    A job naming :data:`PATCH_ENV` installs and syncs onto that exact patch; every other job onto the family minor.
    """
    _hosted(tmp_path)
    for name, flow in workflows(tmp_path).items():
        for job_name, job in flow.get('jobs', {}).items():
            runs = [step.get('run', '') for step in job.get('steps', [])]
            syncs = [at for at, run in enumerate(runs) if 'uv sync' in run]
            pinned = PATCH_ENV in job.get('env', {})
            flags, provision = (PATCH_SYNC_FLAGS, PATCH_MACOS_PROVISION) if pinned else (SYNC_FLAGS, MACOS_PROVISION)
            if syncs:
                assert provision in runs[: syncs[0]], (name, job_name)
                assert all(flags in runs[at] for at in syncs), (name, job_name)


def test_every_shard_of_a_part_installs_the_one_exact_interpreter_its_parts_job_resolved(tmp_path: Path) -> None:
    """dev-lab tests/base@macos 2026-12-17: ``shards unsettled: 1,2,3/4 cpython-3.14.10-darwin; 4/4 ...3.14.11``.

    The shards of one run took the runner image's Python, which moved a patch mid-rollout. Now ``parts`` resolves the
    exact patch ONCE -- the interpreter its own sync installed -- and every row of the matrix names it
    (:data:`PATCH_ENV`): an empty one fails the row first, by name; it never falls back to the minor. The row installs
    it uv-managed on macOS, Windows and Linux alike, and on macOS proves its Tk (#1105).
    """
    _hosted(tmp_path)
    jobs = workflows(tmp_path)['ci.yml']['jobs']
    parts = jobs['parts']
    runs = [str(step.get('run', '')) for step in parts['steps']]
    resolve = next(at for at, step in enumerate(parts['steps']) if step.get('id') == 'python')
    assert any(SYNC_FLAGS in run for run in runs[:resolve]), 'it reads the interpreter its own sync installed'
    assert 'platform.python_version()' in runs[resolve]
    assert 'if' not in parts['steps'][resolve], 'every run resolves it, whatever its matrix'
    assert parts['outputs']['python'] == '${{ steps.python.outputs.python }}'
    part = jobs['part']
    assert part['env'][PATCH_ENV] == '${{ needs.parts.outputs.python }}', 'every shard: the one resolved patch'
    steps = part['steps']
    assert steps[0]['run'] == PATCH_GUARD, 'an empty patch fails the row before any step reads it'
    assert steps[0]['shell'] == 'bash'
    assert f'env.{PATCH_ENV} ||' not in json.dumps(steps), 'no fallback: an empty patch is refused, never guessed'
    assert SYNC_FLAGS not in json.dumps(steps), 'a row never syncs onto the bare minor'
    syncs = [at for at, step in enumerate(steps) if 'uv sync' in str(step.get('run', ''))]
    assert syncs
    assert all(PATCH_SYNC_FLAGS in str(steps[at]['run']) for at in syncs)
    install = next(at for at, step in enumerate(steps) if step.get('run') == PATCH_MACOS_PROVISION)
    assert install < syncs[0]
    assert steps[install]['if'] == "${{ runner.os == 'macOS' }}"
    assert 'lacks Tk (#1105)' in steps[install]['run']
    for name, flow in workflows(tmp_path).items():
        assert 'brew install python' not in json.dumps(flow), name


def _fake_uv_printing(root: Path, said: str) -> Path:
    """A ``uv`` whose every call prints *said* (and exits 0): the parts job's view of its own interpreter."""
    root.mkdir(parents=True, exist_ok=True)
    uv = root / 'uv'
    uv.write_text(f'#!/usr/bin/env bash\nprintf "{said}"\n', encoding='utf-8', newline='\n')
    uv.chmod(0o755)
    return root


@pytest.mark.parametrize(('said', 'published'), [('3.14.11', 'python=3.14.11\n'), ('', None)])
def test_the_parts_job_publishes_its_interpreter_or_fails_by_name(
    tmp_path: Path, said: str, published: str | None
) -> None:
    """The one source every row reads: a version it cannot read fails ``parts``, never an empty output."""
    _hosted(tmp_path / 'repo')
    parts = workflows(tmp_path / 'repo')['ci.yml']['jobs']['parts']
    run = next(step['run'] for step in parts['steps'] if step.get('id') == 'python')
    output = tmp_path / 'output'
    output.write_text('', encoding='utf-8')
    path = _fake_uv_printing(tmp_path / 'bin', said)
    env = {**unlocated(), 'GITHUB_OUTPUT': str(output), 'PATH': f'{path}{os.pathsep}{os.environ["PATH"]}'}
    bash = shutil.which('bash') or 'bash'
    done = subprocess.run(
        [bash, '-e', '-c', run], env=env, capture_output=True, text=True, encoding='utf-8', check=False
    )
    if published is None:
        assert done.returncode != 0
        assert 'could not read its own interpreter' in done.stdout + done.stderr
        assert output.read_text(encoding='utf-8') == ''
    else:
        assert done.returncode == 0, done.stderr
        assert output.read_text(encoding='utf-8') == published


def test_the_self_hosted_runners_keep_their_host_python(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """CONTROL for the arms above: a runner behind the ACL downloads no interpreter; no job names a resolved patch."""
    monkeypatch.setattr(ciworkflows, 'repo_forge', lambda _root: 'gitea')
    flows = workflows(tmp_path)
    assert set(flows) == _GITEA_BASE
    for name, flow in flows.items():
        assert flow['env']['UV_PYTHON'] == 'python3', name
        assert flow['env']['UV_PYTHON_DOWNLOADS'] == 'never', name
        text = json.dumps(flow)
        assert PATCH_ENV not in text, name
        assert PATCH_GUARD not in text, name


@pytest.mark.parametrize(
    ('setup', 'said'),
    [
        ('[{ name = "Sync", run = "uv sync --frozen @python@" }]', 'before it syncs'),
        (
            '[{ name = "Brew", run = "@macos-python@" }, { name = "Sync", run = "uv sync --frozen --python 3.14" }]',
            'syncs without',
        ),
    ],
)
def test_a_job_whose_macos_interpreter_is_not_the_provisioned_one_is_refused_at_render(
    tmp_path: Path, setup: str, said: str
) -> None:
    """PLANTED CONTROL for the arm above (dev-lab #1105): no provisioning, or a typed interpreter, renders nothing."""
    (tmp_path / 'pyproject.toml').write_text(
        ACTIONS_REPO + f'[tool.dev_lab.ci."ci.yml"]\n[tool.dev_lab.ci._steps]\nsetup = {setup}\n', encoding='utf-8'
    )
    with pytest.raises(ValueError, match=f'MACOS-INTERPRETER.*{said}') as refused:
        workflows(tmp_path)
    # claude-code-config 2026-12-11: its node-adding `setup` replaced the base's whole; the door names that layer
    assert '[tool.dev_lab.ci._steps]' in str(refused.value)


#: A data repo's check job as it was declared (2026-11-29): a venv on the light runner's own python3.
_AMBIENT_CHECK: Final = (
    '[tool.dev_lab.ci."check.yml"]\nforge = "gitea"\nname = "check"\n'
    '[tool.dev_lab.ci."check.yml".jobs.check]\nrole = "tests"\nruns-on = "light"\n'
    'steps = [{{ name = "Install the check door", run = \'{venv} "$RUNNER_TEMP/door"\' }}]\n'
)


def test_every_rendered_venv_runs_the_family_python(tmp_path: Path) -> None:
    """AMBIENT-PYTHON: every base workflow, on either forge, makes its venvs on the family interpreter."""
    for forge, url in (('github', 'https://github.com/o/r.git'), ('gitea', 'https://gitea.example/o/r.git')):
        root = _hosted(tmp_path / forge, url)
        for name, flow in workflows(root).items():
            assert ambient_venvs(flow) == [], (forge, name)
    (tmp_path / 'review').mkdir()
    runs = [step.get('run', '') for step in _gitea_review(tmp_path / 'review')['jobs']['review']['steps']]
    assert sum(FAMILY_VENV in run for run in runs) == 2, 'the door and the method'


def test_a_venv_on_the_runner_s_python3_is_refused_at_render_and_the_placeholder_renders_the_family_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PLANTED CONTROL for the arm above, in the data repo's own shape; then a moved version moves the render."""
    _hosted(tmp_path, 'https://gitea.example/o/r.git')
    manifest = tmp_path / 'pyproject.toml'
    manifest.write_text(_AMBIENT_CHECK.format(venv='python3 -I -m venv'), encoding='utf-8')
    with pytest.raises(ValueError, match=r'AMBIENT-PYTHON.*@family-venv@'):
        workflows(tmp_path)
    manifest.write_text(_AMBIENT_CHECK.format(venv=ciworkflowrefusals.VENV_PLACEHOLDER), encoding='utf-8')
    (step,) = workflows(tmp_path)['check.yml']['jobs']['check']['steps']
    assert step['run'] == FAMILY_VENV + ' "$RUNNER_TEMP/door"'
    monkeypatch.setattr(ciworkflowrefusals, 'FAMILY_VENV', family_venv('3.99'))
    (moved,) = workflows(tmp_path)['check.yml']['jobs']['check']['steps']
    assert '--python 3.99' in moved['run']


def test_a_pr_workflow_that_skips_drafts_reruns_when_the_draft_is_readied() -> None:
    """A draft-guarded PR workflow starts on ``ready_for_review``, or a PR opened as a draft keeps a skipped check.

    pull_request's DEFAULT types are opened/synchronize/reopened (hosts-config #201: opened as a draft, skipped,
    readied -- never re-run). PLANTED CONTROL: a declared ``labeled`` trigger is kept as declared (a draft never earns
    the label), and a workflow no PR starts is untouched.
    """
    for event in sorted(PR_EVENTS):
        bare = ready_only({'on': {event: {'branches': ['main']}}, 'jobs': {'check': {}}})['on'][event]
        assert bare == {'types': ['opened', 'synchronize', 'reopened', 'ready_for_review'], 'branches': ['main']}
        declared = ready_only({'on': {event: {'types': ['opened']}}, 'jobs': {'check': {}}})['on'][event]
        assert declared['types'] == ['opened', 'ready_for_review']
        labeled = ready_only({'on': {event: {'types': ['labeled']}}, 'jobs': {'check': {}}})['on'][event]
        assert labeled['types'] == ['labeled']
    push = {'on': {'push': {'branches': ['main']}}, 'jobs': {'check': {}}}
    assert ready_only(push) == push


def _ready_steps() -> list[str]:
    """Every ``id = "ready"`` step's run, wherever ci_base.toml declares it (a job, or a shared ``_steps`` list)."""
    found: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            if node.get('id') == 'ready' and 'run' in node:
                found.append(node['run'])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(tomllib.loads(BASE_PATH.read_text(encoding='utf-8')))
    return found


def _outputs_of(run: str) -> str:
    """The step's ``case`` clauses alone (no merge is called), each output echoed to stdout."""
    return run[run.index('case "$said"') :].replace(' >> "$GITHUB_OUTPUT"', '')


@pytest.mark.parametrize(
    'said',
    [
        'admitted; merged; head branch pr/t/integration deleted; folds closed none',  # forgemergeready's own shape
        'admitted; merged (by the forge before this call); folds closed none',
        'admitted; merged, but after it: refused; folds closed none',
    ],
)
def test_every_merge_step_dispatches_ci_on_a_merge_line(said: str) -> None:
    """A merge said with its cleanup after it still says merged=true: else the trunk candidate never gets CI.

    Measured 2026-12-14: #1971 merged as af0865dfb7e0, the pattern anchored at '; merged"' missed the trailing
    cleanup, no CI was dispatched (a GITHUB_TOKEN push triggers no push run) and its tests/base never came.
    """
    sh = shutil.which('sh') or shutil.which('bash')
    assert sh is not None
    steps = _ready_steps()
    assert len(steps) >= 2
    for run in steps:
        script = _outputs_of(run)
        out = subprocess.run(
            [sh, '-c', script], env={'said': said}, capture_output=True, text=True, encoding='utf-8', check=True
        )
        assert 'merged=true' in out.stdout, run


def test_a_merge_step_dispatches_nothing_on_an_unmerged_line() -> None:
    sh = shutil.which('sh') or shutil.which('bash')
    assert sh is not None
    for run in _ready_steps():
        script = _outputs_of(run)
        said = 'admitted; NOT merged -- held while judged: x'
        out = subprocess.run(
            [sh, '-c', script], env={'said': said}, capture_output=True, text=True, encoding='utf-8', check=True
        )
        assert 'merged=true' not in out.stdout, run


def test_the_linux_base_part_installs_the_family_toolchain_with_clippy_before_its_tests(tmp_path: Path) -> None:
    """dev-lab #2024: the runner's rustup holds only stable, so the clippy control xfailed in CI and never ran.

    The Linux tests/base row installs :data:`CHANNEL` with clippy, cached, before it syncs; no other row pays for it.
    """
    _hosted(tmp_path)
    steps = workflows(tmp_path)['ci.yml']['jobs']['part']['steps']
    rust = [step for step in steps if CHANNEL in json.dumps(step)]
    assert [step.get('uses', step.get('run', '')).split(' --')[0] for step in rust] == [
        'actions/cache@v4', f'rustup toolchain install {CHANNEL}'
    ]  # fmt: skip
    assert '--component clippy' in rust[1]['run']
    assert all(step['if'] == "${{ matrix.part == 'base' && runner.os == 'Linux' }}" for step in rust)
    assert '@rust-channel@' not in json.dumps(steps), 'the placeholder renders'
    produce = next(at for at, step in enumerate(steps) if 'jobparts produce' in step.get('run', ''))
    assert steps.index(rust[1]) < produce
