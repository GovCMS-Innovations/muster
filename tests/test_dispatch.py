"""muster dispatch: start an agent on a ticket with the ticket as its prompt."""

import json
import sys
from types import SimpleNamespace

import pytest

from muster import cli, config, formats

# A stand-in launcher: writes what it was given to a file, exits as told.
LAUNCHER = """
import json, sys
out, code, *argv = sys.argv[1:]
prompt = open(argv[argv.index("--prompt-file") + 1]).read()
json.dump({"argv": argv, "prompt": prompt}, open(out, "w"))
sys.exit(int(code))
"""


@pytest.fixture
def ws(tmp_path, monkeypatch):
    repo = tmp_path / "proj"
    (repo / "tickets").mkdir(parents=True)
    (repo / "tickets" / "DM1-x.md").write_text(
        formats.NATIVE_TEMPLATE.format(id="DM1", title_yaml=json.dumps("First thing"), type="story",
                                       priority="high")
        + "\nMentions {repo} and {prompt_file} in passing.\n")
    launcher = tmp_path / "launch.py"
    launcher.write_text(LAUNCHER)
    home = tmp_path / "ws"
    home.mkdir()

    def write(code=0, dispatch=None):
        cmd = dispatch if dispatch is not None else [
            sys.executable, str(launcher), str(tmp_path / "got.json"), str(code),
            "{repo}", "--branch", "{branch}", "--task", "{task}", "--prompt-file", "{prompt_file}"]
        (home / "muster.toml").write_text(f"""
me = "poss"
instance = "test"
[people.poss]
[agents.claude]
dispatch = {json.dumps(cmd)}
[agents.codex]
[projects.demo]
repo = "{repo}"
prefix = "DM"
[workflow]
review = ["codex:code", "poss:approve"]
""")
    write()
    monkeypatch.setenv("MUSTER_HOME", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("MUSTER_USER", raising=False)
    return SimpleNamespace(rewrite=write, got=tmp_path / "got.json", repo=repo)


def run(*argv):
    return cli.main(list(argv))


def flow(ref="DM1"):
    return cli.Ctx(config.load()).card(ref).flow


def test_dispatch_starts_the_agent_with_the_ticket_and_records_start(ws):
    assert run("assign", "DM1", "--dev", "claude") == 0
    assert run("dispatch", "DM1") == 0
    got = json.loads(ws.got.read_text())
    assert got["argv"][:5] == [str(ws.repo), "--branch", "ticket/DM1", "--task", "ticket/DM1"]
    assert "ticket demo:DM1: First thing" in got["prompt"]
    assert "status to review in tickets/DM1-x.md, in the same commit" in got["prompt"]
    assert "title: \"First thing\"" in got["prompt"]
    # Text from the ticket is passed through as written, not filled in again.
    assert "Mentions {repo} and {prompt_file} in passing." in got["prompt"]
    f = flow()
    assert (f.stage, f.dev, f.task) == ("dev", "claude", "ticket/DM1")


def test_a_returned_ticket_carries_the_reviewers_note(ws):
    run("assign", "DM1", "--dev", "claude")
    run("start", "DM1", "--as", "claude")
    run("submit", "DM1", "--as", "claude")
    run("return", "DM1", "--as", "codex", "--note", "P1: the total is wrong")
    assert run("dispatch", "DM1", "--branch", "fix/DM1", "--task", "box-7") == 0
    got = json.loads(ws.got.read_text())
    assert "round 2" in got["prompt"]
    assert "Deal with these first." in got["prompt"]
    assert "codex: P1: the total is wrong" in got["prompt"]
    assert got["argv"][2:5] == ["fix/DM1", "--task", "box-7"]
    assert flow().task == "box-7"


def test_dry_run_shows_the_prompt_and_records_nothing(ws, capsys):
    run("assign", "DM1", "--dev", "claude")
    assert run("dispatch", "DM1", "--dry-run", "--json") == 0
    data = json.loads(capsys.readouterr().out.split("\n", 1)[1])
    assert data["branch"] == "ticket/DM1" and "PROMPT_FILE" in data["command"]
    assert "First thing" in data["prompt"]
    assert not ws.got.exists()
    assert flow().stage == "assigned"


def test_a_failed_launcher_is_noted_on_the_ticket(ws):
    ws.rewrite(code=3)
    run("assign", "DM1", "--dev", "claude")
    assert run("dispatch", "DM1") == 1
    f = flow()
    assert f.stage == "dev"
    assert f.notes[-1][2] == "dispatch: the launcher for claude exited 3"


def test_a_missing_launcher_is_noted_on_the_ticket(ws):
    ws.rewrite(dispatch=["no-such-launcher-here", "{prompt_file}"])
    assert run("dispatch", "DM1", "--to", "claude") == 1
    assert "could not run" in flow().notes[-1][2]


@pytest.mark.parametrize("setup,argv,message", [
    ([], ["dispatch", "DM1"], "has no dev"),
    ([], ["dispatch", "DM1", "--to", "poss"], "is a person"),
    ([], ["dispatch", "DM1", "--to", "codex"], "no way to start codex"),
    ([["assign", "DM1", "--dev", "claude", "--review", "codex:code"]],
     ["dispatch", "DM1", "--to", "codex"], "there is no way to start codex"),
    ([["assign", "DM1", "--dev", "codex", "--review", "claude:code"]],
     ["dispatch", "DM1", "--to", "claude"], "is assigned to codex"),
    ([["assign", "DM1", "--dev", "claude"], ["start", "DM1", "--as", "claude"],
      ["submit", "DM1", "--as", "claude"]], ["dispatch", "DM1"], "is in review"),
])
def test_dispatch_refuses(ws, capsys, setup, argv, message):
    for s in setup:
        assert run(*s) == 0
    capsys.readouterr()
    assert run(*argv) == 2
    assert message in capsys.readouterr().err
    assert not ws.got.exists()


def test_a_launcher_that_drops_the_prompt_is_refused(ws, capsys):
    ws.rewrite(dispatch=["start-agent", "{repo}", "--branch", "{branch}"])
    assert run("dispatch", "DM1", "--to", "claude") == 2
    assert "would start without its ticket" in capsys.readouterr().err
    assert flow().stage == "unassigned"
