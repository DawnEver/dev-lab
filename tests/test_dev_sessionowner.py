"""``dev_lab.dev.sessionowner`` -- a process's owning session is read from its inherited environment."""

from __future__ import annotations

import os
import sys
import time

from lab_commons.launch import popen

from dev_lab.dev import sessionowner


def test_a_childs_inherited_owner_is_read_from_its_environment() -> None:
    """A real child inherits ``CLAUDE_PID``; the reader names it where this platform can read another environment."""
    child = popen([sys.executable, '-c', 'import time; time.sleep(20)'], env_set={'CLAUDE_PID': '424242'})
    try:
        deadline = time.monotonic() + 10
        found = sessionowner.owner(child.pid)
        while found is None and sessionowner.environ_of(child.pid) is None and time.monotonic() < deadline:
            time.sleep(0.1)
            found = sessionowner.owner(child.pid)
        readable = sys.platform.startswith('linux') or os.name == 'nt'
        assert found == (424242 if readable else None)
    finally:
        child.kill()
        child.wait()


def test_an_unreadable_or_absent_process_names_no_owner() -> None:
    assert sessionowner.owner(2**22 + 7) is None
    assert sessionowner._parse('A=1\0=C:=x\0CLAUDE_PID=9\0') == {'A': '1', '=C:': 'x', 'CLAUDE_PID': '9'}
