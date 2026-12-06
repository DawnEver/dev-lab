"""ONE ISSUE BY ITS ROLE LABEL: the finder a role-named issue (the D410 board) is read through; the forge is a fake."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dev_lab.dev.forgelabels import NotOneIssue, labeled_issues, one_labeled_issue


class _Client:
    def __init__(self, *numbers: int) -> None:
        self.numbers, self.asked = numbers, []

    def issue_list(self, *, state: str, limit: int, labels: tuple[str, ...]) -> list[SimpleNamespace]:
        self.asked.append((state, labels))
        del limit
        return [SimpleNamespace(number=n) for n in self.numbers]


def test_labeled_issues_reads_the_open_carriers_of_the_label() -> None:
    client = _Client(706, 705)
    assert labeled_issues(client, 'board') == (705, 706)  # type: ignore[arg-type]
    assert client.asked == [('open', ('board',))]


def test_one_carrier_is_the_issue() -> None:
    assert one_labeled_issue([705], 'board', 'o/r') == 705


@pytest.mark.parametrize(('numbers', 'said'), [((), 'no open issue'), ((705, 706), r'2 open issues \(#705, #706\)')])
def test_zero_or_two_carriers_are_refused_by_name(numbers: tuple[int, ...], said: str) -> None:
    with pytest.raises(NotOneIssue, match=rf'(?s)o/r: {said} carry the label `board`.*Door: `forge issue label'):
        one_labeled_issue(numbers, 'board', 'o/r')
