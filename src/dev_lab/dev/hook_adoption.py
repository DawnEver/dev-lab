"""ONE repo's half of the shared deny registry: the remedies IT offers, and what it may ship.

THE HALF A SHARED REGISTRY CANNOT HOLD. A deny rule's STATEMENT is universal and is authored once
in :mod:`dev_lab.dev.hooks`. Its REMEDY is a file in a tree, and a tree belongs to one repo:
``scripts/hooks/with-retry.sh`` resolves in exactly one checkout on earth. So the two halves have
different owners and live in different modules -- the same ID-plus-mechanism split
:class:`dev_lab.dev.rules.Adoption` already uses for rule statements, not a second scheme.

A RULE WHOSE REMEDY DOES NOT EXIST HERE IS NOT SHIPPED HERE. That is the design, and it is not a
convenience: a deny rule whose exit does not exist in the repo reading it leaves an agent with
disobey or stop, and the first is what actually happens. So :func:`deny_rules` DROPS such a rule
rather than softening its reason, :func:`unremedied` makes the resulting gap visible instead of
silent, and :func:`assert_shippable` refuses a remedy whose file the tree does not track.

A REPO DECLARES ITS ADOPTION AS DATA by default: ``[tool.dev_lab.hook_adoption]`` in its pyproject
(:func:`adoption_from_table`; ``remedies.<RULE-ID> = { kind, command }``, ``command`` spelling the interpreter
``{python}``), rendered by ``python -m dev_lab.dev.hook_adoption`` with no ``--adoption``. A module is the
alternative for a repo with LOCAL rows, which data cannot hold.

THE CONSUMPTION RECIPE as a module, for the three repos that have nothing today. The wiring is a separate change
and is deliberately not performed from here::

    # <repo>/scripts/repo/write_deny_rules.py
    from pathlib import Path
    from dev_lab.dev.hooks import Remedy
    from dev_lab.dev.hook_adoption import HookAdoption, render
    from dev_lab.dev.venvpath import current_os_name, venv_interpreter

    PYTHON = venv_interpreter(os_name=current_os_name())
    VERIFY = Remedy('verdict-entry-point', f'{PYTHON} -m dev_lab.dev.verify')
    ADOPTION = HookAdoption(
        app_name='consumer-b',
        remedies={'BARE-TEST-INVOCATION': VERIFY, 'PUSH-NO-VERIFY': VERIFY},
        declared_absent=frozenset({'NETWORK-VERB', 'RAW-PROCESS-KILL'}),
    )
    Path('.claude/hooks/deny-rules.json').write_text(render(ADOPTION), encoding='utf-8')

THE INTERPRETER IS RESOLVED AND NEVER SPELLED, and that line is the reason this recipe was
rewritten on 2026-09-19. It used to read ``.venv/Scripts/python.exe`` literally, and it was copied
VERBATIM into ``scripts/deny_rules.py`` in two consuming repos, where it became live code naming a
file macOS does not have. A RECIPE IS NOT A DOCSTRING -- it is source somebody will paste, so a
platform-blind spelling in one is a platform-blind spelling in every repo that adopts the kit, and
prose is exactly where a retired spelling survives longest. A ``Remedy.command`` is shown VERBATIM
to a refused agent and so must stay CONCRETE for the box that is running; making the tracked
``permissions.allow`` row portable is a separate job and belongs to
:func:`dev_lab.dev.allow_adoption.glob_for`, which normalizes it.

The repo then commits that JSON and points a ``PreToolUse`` ``Bash|PowerShell`` matcher in `.claude/settings.json`
at the engine with the file as ``argv[2]``. The rendered rows carry exactly the engine's own field
names -- ``name``, ``pattern``, ``matches``, ``allow``, ``reason`` -- so nothing translates between
the halves, and a suite in the consuming repo calls :func:`assert_shippable` plus a comparison of
the committed file against :func:`render` so the two cannot drift.
"""

from __future__ import annotations

import argparse
import json
import runpy
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast

from lab_commons.log import emit

from dev_lab.dev._deny_rows import retired_row
from dev_lab.dev.agent_wiring import RULES_REL
from dev_lab.dev.hooks import DENY_RULES, SEVERITIES, DenyRule, Remedy, UnremediedRule, rules_by_id
from dev_lab.dev.venvpath import current_os_name, venv_interpreter

__all__ = [
    'ADOPTION_TABLE',
    'HookAdoption',
    'adoption_from_table',
    'assert_shippable',
    'deny_rules',
    'main',
    'needing',
    'remedy_gaps',
    'render',
    'repo_rules',
    'unremedied',
    'waived',
]


@dataclass(frozen=True, slots=True)
class HookAdoption:
    """ONE repo's remedies for the shared rules it ships, and the rules it declares it cannot.

    *remedies* maps a rule ID to the exit THIS repo offers. *declared_absent* is the honest other
    side: a rule this repo does not ship, ON RECORD, because it has no exit to offer yet. A rule in
    NEITHER set is the silent case, and :func:`unremedied` is what makes it visible -- a rule that is
    quietly not shipped is indistinguishable from one nobody has looked at.

    Construction refuses a rule listed in BOTH, for the reason
    :class:`dev_lab.dev.rules.Adoption` gives: the contradiction is what lets a stale entry sit
    there reading as shipped while being waived.

    *severities* raises (or lowers) a family row's severity in THIS repo -- ``{'NETWORK-VERB': 'deny'}`` --
    instead of a local copy of the row: one shape, one reason, one door (2026-11-16, BARE-NETWORK-GIT).
    """

    app_name: str
    remedies: Mapping[str, Remedy] = field(default_factory=dict)
    declared_absent: frozenset[str] = frozenset()
    severities: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Refuse an adoption that cannot name the repo it speaks for, at construction."""
        if not self.app_name.strip():
            msg = 'an adoption with no app_name cannot report WHICH repo is missing a remedy.'
            raise ValueError(msg)
        both = sorted(set(self.remedies) & self.declared_absent)
        if both:
            msg = (
                f'{self.app_name} both remedies and declares absent: {both}. One of the two is stale, and a '
                f'row that reads as shipped while being waived is the failure this registry cannot see.'
            )
            raise ValueError(msg)


#: The pyproject table declaring a repo's adoption as DATA, the alternative to an adoption module.
ADOPTION_TABLE = 'tool.dev_lab.hook_adoption'
_TABLE_KEYS = frozenset({'app_name', 'remedies', 'declared_absent', 'severities'})
_REMEDY_KEYS = frozenset({'kind', 'command', 'allow', 'path'})


def _known_keys(raw: Mapping[str, object], known: frozenset[str], where: str) -> None:
    if unknown := sorted(set(raw) - known):
        msg = f'[{where}] has unknown keys {unknown}; known: {sorted(known)}'
        raise ValueError(msg)


def _mapping(value: object, refusal: str) -> dict[str, object]:
    """*value* as a string-keyed table; ValueError(*refusal*) when it is not one."""
    if isinstance(value, dict):
        return {str(key): one for key, one in cast('dict[object, object]', value).items()}
    raise ValueError(refusal)


def _optional(value: object) -> str | None:
    return None if value is None else str(value)


def adoption_from_table(table: Mapping[str, object], *, app_name: str) -> HookAdoption:
    """The :class:`HookAdoption` a ``[tool.dev_lab.hook_adoption]`` table declares, *app_name* its default name.

    ``remedies.<RULE-ID> = { kind, command, allow?, path? }``; ``{python}`` in a command is THIS box's venv
    interpreter (:func:`dev_lab.dev.venvpath.venv_interpreter`), resolved at render and never spelled in data.
    ``declared_absent`` is a list of rule IDs; ``severities`` maps a rule ID to its severity here.

    Raises:
        ValueError: an unknown key or a value of the wrong shape, named -- a typo in data ships nothing silently.

    """
    _known_keys(table, _TABLE_KEYS, ADOPTION_TABLE)
    absent = table.get('declared_absent', [])
    if not isinstance(absent, list) or not all(isinstance(one, str) for one in cast('list[object]', absent)):
        msg = f'[{ADOPTION_TABLE}] declared_absent is a list of rule IDs, got {absent!r}'
        raise ValueError(msg)
    raw_remedies = _mapping(table.get('remedies', {}), f'[{ADOPTION_TABLE}] remedies is a table keyed by rule ID')
    severities = _mapping(table.get('severities', {}), f'[{ADOPTION_TABLE}] severities is a table keyed by rule ID')
    python = venv_interpreter(os_name=current_os_name())
    remedies: dict[str, Remedy] = {}
    for rule_id, value in raw_remedies.items():
        where = f'{ADOPTION_TABLE}.remedies.{rule_id}'
        raw = _mapping(value, f'[{where}] is a table {{ kind, command, allow?, path? }}, got {value!r}')
        _known_keys(raw, _REMEDY_KEYS, where)
        command = str(raw.get('command', '')).replace('{python}', python)
        remedies[rule_id] = Remedy(
            str(raw.get('kind', '')), command, _optional(raw.get('allow')), _optional(raw.get('path'))
        )
    return HookAdoption(
        app_name=str(table.get('app_name', app_name)),
        remedies=remedies,
        declared_absent=frozenset(str(one) for one in cast('list[object]', absent)),
        severities={str(key): str(value) for key, value in severities.items()},
    )


def _declared(root: Path) -> tuple[HookAdoption, Sequence[DenyRule]] | None:
    """*root*'s ``[tool.dev_lab.hook_adoption]`` adoption (no local rows: data cannot hold one), else ``None``."""
    manifest = root / 'pyproject.toml'
    data = tomllib.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else {}
    table = data.get('tool', {}).get('dev_lab', {}).get('hook_adoption')
    if table is None:
        return None
    return adoption_from_table(table, app_name=str(data.get('project', {}).get('name', root.name))), ()


def needing(rules: Sequence[DenyRule]) -> frozenset[str]:
    """The rules an adoption has to answer for: those whose exit is a file in a repo.

    A rule whose remedy is a plain git verb ships EVERYWHERE and is not accounted for, because there
    is nothing a repo could supply and nothing it could sensibly decline -- asking it to list one
    would be bookkeeping that only ever has one right answer, and a check with one right answer
    teaches a reader to type it without reading.
    """
    return frozenset(rule.id for rule in rules if rule.needs is not None)


def unremedied(rules: Sequence[DenyRule], adoption: HookAdoption) -> tuple[str, ...]:
    """Rule IDs *adoption* neither remedies nor declares absent -- the gap nobody looked at.

    IDs rather than a count, because the set is what an adopting repo pins: a repo that dropped one
    rule while picking up another would compare equal on a number.
    """
    return tuple(sorted(needing(rules) - set(adoption.remedies) - set(adoption.declared_absent)))


def waived(rules: Sequence[DenyRule], adoption: HookAdoption) -> tuple[str, ...]:
    """The rules *adoption* declares absent, sorted -- the visible gap, not a silent one."""
    return tuple(sorted(set(rules_by_id(rules)) & set(adoption.declared_absent)))


def deny_rules(adoption: HookAdoption, rules: Sequence[DenyRule] = DENY_RULES) -> tuple[dict[str, str], ...]:
    """The rows *adoption* can HONESTLY ship, in registry order.

    A rule needing an artifact this repo does not supply is DROPPED, not softened -- see this
    module's docstring for why that is the design rather than a shortcut.

    Raises:
        UnremediedRule: the adoption names an ID the registry does not define -- a typo remedies
            nothing and says so nowhere -- or supplies a remedy answering a different kind, which
            :meth:`dev_lab.dev.hooks.DenyRule.reason` refuses.

    """
    known = rules_by_id(rules)
    strangers = sorted((set(adoption.remedies) | set(adoption.declared_absent)) - set(known))
    if strangers:
        retired = '; '.join(f'{one} is retired, name {retired_row(one)}' for one in strangers if retired_row(one))
        msg = (
            f'{adoption.app_name} names {strangers}, which the deny registry does not define. A typo in an ID '
            f'ships nothing and reports nothing, which is how a rule quietly stops being enforced.'
            + (f' ({retired})' if retired else '')
        )
        raise UnremediedRule(msg)
    _check_severities(adoption, known)
    unconditional = sorted(adoption.declared_absent - needing(rules))
    if unconditional:
        msg = (
            f'{adoption.app_name} declares {unconditional} absent, but those rules need nothing from a repo '
            f'and ship anyway. A waiver that does not waive anything reads as a decision and is not one.'
        )
        raise UnremediedRule(msg)
    out: list[dict[str, str]] = []
    for rule in rules:
        remedy = adoption.remedies.get(rule.id)
        if rule.needs is not None and remedy is None:
            continue
        severity = adoption.severities.get(rule.id, rule.severity)
        out.append(replace(rule, severity=severity).rendered(remedy))
    return tuple(out)


def _check_severities(adoption: HookAdoption, known: Mapping[str, DenyRule]) -> None:
    """Refuse an override naming no row, no severity, or the severity the row already has."""
    for rule_id, severity in sorted(adoption.severities.items()):
        problem = (
            'the deny registry does not define it'
            if rule_id not in known
            else f'{severity!r} is not a severity ({sorted(SEVERITIES)})'
            if severity not in SEVERITIES
            else f'the row is {severity!r} already, so the override changes nothing'
            if known[rule_id].severity == severity
            else ''
        )
        if problem:
            msg = f'{adoption.app_name} overrides the severity of {rule_id}: {problem}.'
            raise UnremediedRule(msg)


def render(adoption: HookAdoption, rules: Sequence[DenyRule] = DENY_RULES, local: Sequence[DenyRule] = ()) -> str:
    """The shippable rows, then the repo's *local* rows, as the engine's JSON file, indented.

    *local* is the population a shared registry cannot hold -- rows whose reason is true of one repo
    only -- rendered after the family's and never in place of one. Indented because the file is
    COMMITTED in the consuming repo and read in diffs by people: a one-line blob would make every
    rule change look like the same change.

    Raises:
        UnremediedRule: a local row reuses a family id -- a repo-local copy of a shared rule is the
            fork this split exists to prevent.

    """
    shadowed = sorted({rule.id for rule in local} & set(rules_by_id(rules)))
    if shadowed:
        msg = (
            f'{adoption.app_name} declares local rows {shadowed}, which the family registry already defines. '
            f'Adopt the registry row and supply a remedy, or argue the difference upstream.'
        )
        raise UnremediedRule(msg)
    out = (*deny_rules(adoption, rules), *(rule.rendered() for rule in local))
    return json.dumps(out, indent=2, ensure_ascii=False) + '\n'


def remedy_gaps(adoption: HookAdoption, tracked: Iterable[str]) -> tuple[str, ...]:
    """Every supplied remedy whose file is not TRACKED in the adopting tree, named with its rule.

    Takes the tracked set as an argument rather than fetching it, so a control can drive THIS
    function against a planted tree instead of re-implementing it and agreeing with itself. A remedy
    with no ``path`` contributes nothing: a plain git verb has no file to find.
    """
    have = frozenset(tracked)
    return tuple(
        f'{name}: the {remedy.kind} remedy runs {remedy.path}, which is not a tracked file'
        for name, remedy in sorted(adoption.remedies.items())
        if remedy.path is not None and remedy.path not in have
    )


def assert_shippable(adoption: HookAdoption, tracked: Iterable[str], rules: Sequence[DenyRule] = DENY_RULES) -> None:
    """Raise unless *adoption* accounts for every rule and every remedy it names really exists.

    THE ADOPTING REPO'S ENTRY POINT. Three refusals, each naming the repo:

    * a rule neither remedied nor declared absent -- silently not shipped;
    * an ID that is not a rule, a waiver of a rule that ships anyway, or a remedy answering a
      different kind -- delegated to :func:`deny_rules`, which already refuses all three;
    * a remedy naming a file the tree does not track. TRACKED rather than merely present, for the
      reason :func:`dev_lab.dev.rules.tracked_files` gives: a file in one working copy is not a
      file the fleet has, so an exit resting on it is an exit nobody else can take.

    Raises:
        UnremediedRule: any of the above.

    """
    silent = unremedied(rules, adoption)
    if silent:
        msg = (
            f'{adoption.app_name} neither remedies nor declares absent {len(silent)} deny rule(s):\n  '
            + '\n  '.join(silent)
            + '\nSupply the remedy this repo offers, or list it in declared_absent so the gap is on record. '
            'A rule that is quietly not shipped looks exactly like one nobody has read.'
        )
        raise UnremediedRule(msg)
    deny_rules(adoption, rules)
    gaps = remedy_gaps(adoption, tracked)
    if gaps:
        msg = (
            f'{adoption.app_name} offers {len(gaps)} remedy/remedies that do not exist in its tree:\n  '
            + '\n  '.join(gaps)
            + '\nBuild the remedy, or declare the rule absent. A refusal pointing at a missing file is the '
            'sealed road wearing a signpost.'
        )
        raise UnremediedRule(msg)


def _example_table() -> str:
    """A pasteable ``[tool.dev_lab.hook_adoption]`` answering every rule a repo must (absent), one remedy shown."""
    ids = ', '.join(f'"{rule_id}"' for rule_id in sorted(needing(DENY_RULES)))
    return (
        f'[{ADOPTION_TABLE}]\n'
        f'declared_absent = [{ids}]\n'
        '# move a rule from declared_absent to a remedy once its door exists, e.g.\n'
        f'# [{ADOPTION_TABLE}.remedies.BARE-TEST-INVOCATION]\n'
        '# kind = "verdict-entry-point"\n'
        '# command = "{python} -m dev_lab.dev.verify"'
    )


def repo_rules(root: Path, adoption: Path | None = None) -> tuple[str, str]:
    """*root*'s rendered rules file and where its adoption came from.

    The adoption is *adoption* (a module path from *root*), else *root*'s ``[tool.dev_lab.hook_adoption]`` table.
    RAISES :class:`SystemExit` naming the door when neither or both declare it -- what ``agent_guard --install``
    renders with the engine and :func:`main` writes.
    """
    declared = _declared(root)
    if adoption is not None and declared is not None:
        msg = f'{root}: both --adoption {adoption.as_posix()} and [{ADOPTION_TABLE}] declare it -- keep one'
        raise SystemExit(msg)
    if adoption is not None:
        module = runpy.run_path(str(root / adoption))
        return render(module['ADOPTION'], local=module.get('LOCAL_RULES', ())), adoption.as_posix()
    if declared is not None:
        (table, local) = declared
        return render(table, local=local), f'[{ADOPTION_TABLE}]'
    msg = (
        f'{root}: no adoption to render -- declare [{ADOPTION_TABLE}] in its pyproject.toml (remedies, '
        'declared_absent, severities), or pass --adoption <module> declaring ADOPTION. '
        f'Each rule below is answered by a remedy or declared absent; this table declares every one absent:\n'
        f'{_example_table()}'
    )
    raise SystemExit(msg)


def main(argv: Sequence[str] | None = None) -> int:
    """``[--adoption <module>] [--repo R]``: write R's rules file from its adoption.

    The adoption is DATA -- R's ``[tool.dev_lab.hook_adoption]`` table (:func:`adoption_from_table`) -- or, with
    ``--adoption``, a module's ``ADOPTION`` and optional ``LOCAL_RULES`` (the rows the family registry cannot hold,
    rendered after the family's). The renderer of ``.claude/hooks/deny-rules.json``
    (:data:`dev_lab.dev._famfiles_registry.RENDERERS`), re-run by a relock.
    """
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.hook_adoption', description=main.__doc__)
    parser.add_argument('--repo', type=Path, default=Path.cwd())
    parser.add_argument('--adoption', type=Path, help='a module declaring ADOPTION, from --repo; else the table')
    args = parser.parse_args(argv)
    root = args.repo.resolve()
    text, source = repo_rules(root, args.adoption)
    target = root / RULES_REL
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding='utf-8')
    emit(f'[hook-adoption] wrote {RULES_REL} from {source}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
