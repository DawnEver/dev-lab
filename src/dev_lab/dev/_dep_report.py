"""What one ``dep`` change did (:class:`Report`): the record :mod:`dev_lab.dev.dep`'s door returns and prints."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ['Report']


@dataclass(frozen=True, slots=True)
class Report:
    """What the door did, in the terms the invariant is stated in -- and what it could not check."""

    repo: str
    prefix: str
    argv: tuple[str, ...]
    returncode: int | None
    before: str
    after: str | None
    retired: tuple[str, ...]
    gaps: tuple[str, ...]

    @property
    def moved(self) -> bool:
        """Did the environment change? ``False`` for a dry run, which changed nothing by construction."""
        return self.after is not None and self.after != self.before

    def render(self) -> str:
        """The lines a caller prints. Every gap is rendered, because a silent skip is a vacuous green."""
        if len(self.argv) > 1 and self.argv[1] == 'lock':
            verb = 'would resolve' if self.returncode is None else 'resolved'
        else:
            verb = 'would install' if self.returncode is None else 'installed'
        lines = [
            f'{self.repo}: {verb} into {self.prefix}',
            f'  command: {" ".join(self.argv)}',
            f'  env_key: {self.before} -> {self.after or "(unchanged: nothing ran)"}',
        ]
        if self.returncode not in (None, 0):
            lines.append(f'  the command FAILED with exit code {self.returncode}; the checks below still ran')
        lines.extend(f'  retired {path} -- env_key has moved' for path in self.retired)
        if self.moved and not self.retired:
            lines.append('  env_key moved and no anchor existed to retire')
        lines.extend(f'  {gap}' for gap in self.gaps)
        return '\n'.join(lines)
