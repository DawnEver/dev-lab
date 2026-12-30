"""The rows an install places for sudo are read by ``visudo`` first (:mod:`dev_lab.ops.sudoers`)."""

from __future__ import annotations

import shutil

import pytest

from dev_lab.ops.access import files
from dev_lab.ops.consentrole import Access
from dev_lab.ops.sudoers import SUDOERS, refuse_unparsed

#: A fixed command whose arguments hold what sudoers reads as syntax, each such character as the glob ``?``.
ONCE = (
    '/usr/local/bin/uv run --no-project --python 3.14 --with tool?ops? @ git+https?//forge.example/a/tool.git@main '
    '-- python -m tool.ops --config /etc/tool/supervise.toml upgrade'
)


def test_what_access_renders_is_what_visudo_reads() -> None:
    rendered = files(Access(account='ops', keys=(), commands=('/usr/bin/systemctl restart *', ONCE)))
    assert any(name.startswith(SUDOERS) for name in rendered)
    refuse_unparsed(rendered)


def test_a_row_sudo_cannot_parse_is_refused_before_it_is_written() -> None:
    bad = {f'{SUDOERS}ops': 'ops ALL=(root NOPASSWD: /bin/true\n', 'etc/other': 'ops ALL=(root\n'}
    if shutil.which('visudo', path='/usr/sbin:/usr/bin:/sbin') is None:
        refuse_unparsed(bad)  # a workstation renders for others: nothing here reads sudoers
        return
    with pytest.raises(ValueError, match=r'visudo refuses etc/sudoers\.d/ops, nothing was written'):
        refuse_unparsed(bad)
