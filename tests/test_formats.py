"""Formats: the native reader, and readers a workspace adds in muster.toml."""

import sys
import textwrap

import pytest

from muster import config, formats

WORKSPACE = """
me = "sam"
[people.sam]
roles = ["dev"]
"""

READER = """
from muster.formats import Ticket

def read(project, path, root):
    if path.name.startswith("skip"):
        return None
    first = path.read_text().splitlines()[0]
    return Ticket(project, path.stem, first, path, status="review",
                  group=path.relative_to(root).parts[0])

not_a_function = 3
"""


@pytest.fixture
def clean(monkeypatch):
    monkeypatch.setattr(formats, "READERS", dict(formats.READERS))
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delenv("MUSTER_USER", raising=False)
    yield
    sys.modules.pop("plainfmt", None)


def workspace(tmp_path, extra):
    home = tmp_path / "home"
    home.mkdir()
    (home / "muster.toml").write_text(WORKSPACE + textwrap.dedent(extra))
    return home


def test_native_skips_files_that_are_not_tickets(tmp_path):
    d = tmp_path / "tickets"
    d.mkdir()
    (d / "README.md").write_text("# notes\n")
    (d / "AB1-one.md").write_text("---\nid: AB1\ntitle: One\nstatus: todo\n---\n")
    project = config.Project("demo", tmp_path, d, "native")
    assert [(t.id, t.status, t.problems) for t in formats.load(project)] == [("AB1", "todo", [])]


def test_a_workspace_format_reads_its_project(tmp_path, clean):
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "plainfmt.py").write_text(READER)
    repo = tmp_path / "repo"
    (repo / "work/epic").mkdir(parents=True)
    (repo / "work/epic/T-1.md").write_text("First\n")
    (repo / "work/epic/skip-me.md").write_text("no\n")
    ws = config.load(workspace(tmp_path, f"""
        [formats.plain]
        reader = "plainfmt:read"
        path = "{plugin}"
        [projects.demo]
        repo = "{repo}"
        tickets = "work"
        format = "plain"
        """))
    got = formats.load(ws.projects["demo"])
    assert [(t.key, t.title, t.status, t.group) for t in got] == [("demo:T-1", "First", "review", "epic")]


@pytest.mark.parametrize("entry,message", [
    ('reader = "plainfmt"', "must be 'module:function'"),
    ('reader = "no_such_module_here:read"', "can't load no_such_module_here:read"),
    ('reader = "plainfmt:missing"', "can't load plainfmt:missing"),
    ('reader = "plainfmt:not_a_function"', "is not a function"),
])
def test_a_bad_format_entry_is_a_config_error(tmp_path, clean, entry, message):
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "plainfmt.py").write_text(READER)
    home = workspace(tmp_path, f"""
        [formats.plain]
        {entry}
        path = "{plugin}"
        """)
    with pytest.raises(config.ConfigError, match=message):
        config.load(home)


def test_native_cannot_be_replaced(tmp_path, clean):
    home = workspace(tmp_path, """
        [formats.native]
        reader = "plainfmt:read"
        """)
    with pytest.raises(config.ConfigError, match="built in"):
        config.load(home)


def test_an_unknown_format_says_how_to_add_it(tmp_path, clean):
    home = workspace(tmp_path, f"""
        [projects.demo]
        repo = "{tmp_path}"
        format = "plain"
        """)
    with pytest.raises(config.ConfigError, match=r"unknown format 'plain'; add a \[formats.plain\]"):
        config.load(home)
