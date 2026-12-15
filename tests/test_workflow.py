import json
from pathlib import Path

import pytest

from muster import board, cli, config, formats, state


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """A workspace with one native project holding three tickets."""
    repo = tmp_path / "proj"
    (repo / "tickets").mkdir(parents=True)
    for tid, title, status, prio, deps in [
        ("DM1", "First thing", "todo", "high", []),
        ("DM2", "Second: with a colon", "todo", "medium", ["DM1"]),
        ("DM3", "Already going", "in_progress", "low", []),
    ]:
        (repo / "tickets" / f"{tid}-x.md").write_text(
            formats.NATIVE_TEMPLATE.format(id=tid, title_yaml=json.dumps(title), type="story",
                                           priority=prio)
            .replace("status: todo", f"status: {status}")
            .replace("depends_on: []", f"depends_on: {json.dumps(deps)}"))
    home = tmp_path / "ws"
    home.mkdir()
    (home / "muster.toml").write_text(f"""
me = "poss"
instance = "test"
[people.poss]
roles = ["dev", "review", "approve"]
[people.sam]
roles = ["content", "approve"]
[agents.claude]
[agents.codex]
[projects.demo]
repo = "{repo}"
format = "native"
prefix = "DM"
[workflow]
review = ["codex:code", "sam:content", "poss:approve"]
""")
    monkeypatch.setenv("MUSTER_HOME", str(home))
    monkeypatch.delenv("MUSTER_USER", raising=False)
    return home


def run(*argv):
    return cli.main(list(argv))


def cards():
    ws = config.load()
    return {c.ticket.id: c for c in cli.Ctx(ws).cards}


def test_native_parse_quotes_titles(ws):
    c = cards()
    assert c["DM2"].ticket.title == "Second: with a colon"
    assert c["DM2"].ticket.depends_on == ["DM1"]
    assert c["DM3"].column == "in_progress"


def test_sprint_order_and_blocking(ws):
    assert run("sprint", "open", "s1") == 0
    assert run("sprint", "add", "DM2", "DM1") == 0
    c = cards()
    assert c["DM1"].column == c["DM2"].column == "ready"
    assert c["DM2"].blocked == "waiting on DM1"
    nxt = board.next_work(list(c.values()), "poss", "human")
    assert [x[0].ticket.id for x in nxt] == ["DM1"]   # DM2 is blocked
    assert run("sprint", "add", "DM1", "--pos", "0") == 0
    assert config.load() and state.replay(state.read(config.load().events_path)).sprints["s1"] \
        == ["demo:DM1", "demo:DM2"]


def test_full_review_chain_with_agents_and_people(ws):
    run("sprint", "open", "s1")
    run("sprint", "add", "DM1")
    assert run("assign", "DM1", "--dev", "claude") == 0
    # The chain comes from [workflow]; claude can't review its own work.
    assert run("assign", "DM1", "--review", "claude:code") == 2
    assert run("start", "DM1", "--as", "claude", "--task", "proj-1") == 0
    assert run("submit", "DM1", "--as", "codex") == 2          # not codex's to submit
    assert run("submit", "DM1", "--as", "claude") == 0
    c = cards()["DM1"]
    assert c.column == "review" and c.waiting_on == "codex:code"
    assert [x[1] for x in board.next_work([c], "codex", "agent")] == ["review (code)"]
    assert run("pass", "DM1", "--as", "sam") == 2              # not sam's turn yet
    assert run("return", "DM1", "--as", "codex") == 2          # needs a note
    assert run("return", "DM1", "--as", "codex", "--note", "P1: missing guard") == 0
    c = cards()["DM1"]
    assert c.column == "in_progress" and c.flow.round == 2
    assert [x[1] for x in board.next_work([c], "claude", "agent")] == ["rework (round 2)"]
    run("submit", "DM1", "--as", "claude")
    assert run("pass", "DM1", "--as", "codex") == 0
    assert cards()["DM1"].waiting_on == "sam:content"          # a non-dev reviewer
    assert run("pass", "DM1", "--as", "sam") == 0
    assert run("pass", "DM1") == 0                              # poss approves
    c = cards()["DM1"]
    # Approved, but the ticket file still says todo: it stays visible.
    assert c.column == "review" and "set the ticket file to done" in c.waiting_on
    ws_ = config.load()
    problems = board.lint(cli.Ctx(ws_).tickets, cli.Ctx(ws_).cards)
    assert any("approved, but the ticket file" in m for _, m in problems)
    ev = state.read(ws_.events_path)
    by_codex = [e for e in ev if e["by"] == "codex"]
    assert by_codex and all(e["for"] == "poss" for e in by_codex)  # agents act for a person


def test_agents_get_only_assigned_new_work(ws):
    run("sprint", "open", "s1")
    run("sprint", "add", "DM1")
    c = list(cards().values())
    assert board.next_work(c, "claude", "agent") == []
    assert [x[0].ticket.id for x in board.next_work(c, "poss", "human")] == ["DM1"]
    run("assign", "DM1", "--dev", "claude")
    c = list(cards().values())
    assert [x[0].ticket.id for x in board.next_work(c, "claude", "agent")] == ["DM1"]


def test_owner_must_be_a_person(ws):
    assert run("assign", "DM1", "--owner", "claude") == 2


def test_merge_is_idempotent(ws, tmp_path):
    run("note", "DM1", "hello")
    ws_ = config.load()
    other = tmp_path / "other.jsonl"
    other.write_text(ws_.events_path.read_text())
    ev = state.new_event(ws_, "note", ticket="demo:DM1", text="from elsewhere")
    state.append(other, ev)
    assert state.merge(ws_.events_path, state.read(other)) == 1
    assert state.merge(ws_.events_path, state.read(other)) == 0
    assert len(state.read(ws_.events_path)) == 2


def test_new_claims_next_id_and_commits(ws, tmp_path):
    import subprocess
    repo = tmp_path / "proj"
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                    "commit", "-q", "--allow-empty", "-m", "init"], check=True)
    # An unmerged branch holding DM7 must not be reused.
    subprocess.run(["git", "-C", str(repo), "switch", "-q", "-c", "side"], check=True)
    (repo / "tickets" / "DM7-side.md").write_text("x")
    subprocess.run(["git", "-C", str(repo), "add", "tickets/DM7-side.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                    "commit", "-q", "-m", "side"], check=True)
    subprocess.run(["git", "-C", str(repo), "switch", "-q", "-"], check=True)
    (repo / "tickets" / "DM7-side.md").unlink(missing_ok=True)
    assert run("new", "-p", "demo", "Add", "a", "thing:", "here", "--no-commit") == 0
    made = sorted(p.name for p in (repo / "tickets").glob("DM8-*.md"))
    assert made == ["DM8-add-a-thing-here.md"]
    t = formats.read_native("demo", repo / "tickets" / made[0])
    assert t.title == "Add a thing: here" and not t.problems


# ---------------------------------------------------------------- codex round 1 findings

def to_review(*chain):
    run("assign", "DM1", "--dev", "claude", "--review", ",".join(chain))
    run("start", "DM1", "--as", "claude")
    run("submit", "DM1", "--as", "claude")


def test_validation_happens_under_the_lock(ws):
    """Two concurrent passes by codex must not both succeed and skip sam."""
    import threading
    to_review("codex:code", "sam:content")
    ws_ = config.load()
    result = {}
    with cli.flock(ws_.events_path.with_suffix(".lock")):
        t = threading.Thread(target=lambda: result.setdefault("rc", run("pass", "DM1", "--as", "codex")))
        t.start()
        t.join(0.3)
        assert t.is_alive()                       # waiting on the lock, not done
        # The other process wins the race.
        state.append(ws_.events_path, state.new_event(ws_, "pass", by="codex", ticket="demo:DM1"))
    t.join(5)
    assert result["rc"] == 2                      # now waiting on sam, so refused
    assert cards()["DM1"].waiting_on == "sam:content"


def test_id_claims_are_serialised(ws, tmp_path):
    import subprocess
    import threading
    repo = tmp_path / "proj"
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    common = repo / ".git"
    result = {}
    with cli.flock(common / "muster-new.lock"):
        t = threading.Thread(target=lambda: result.setdefault(
            "rc", run("new", "-p", "demo", "Second", "--no-commit")))
        t.start()
        t.join(0.3)
        assert t.is_alive()
        (repo / "tickets" / "DM4-first.md").write_text("claimed meanwhile")
    t.join(5)
    assert result["rc"] == 0
    assert (repo / "tickets" / "DM5-second.md").exists()   # not a second DM4


def test_empty_review_chain_clears_it(ws):
    run("assign", "DM1", "--dev", "claude")
    assert cards()["DM1"].flow.review
    run("assign", "DM1", "--review", "")
    assert cards()["DM1"].flow.review == []


def test_blocked_reviews_are_not_handed_out(ws):
    to_review("codex:code")
    run("block", "DM1", "waiting", "on", "legal")
    assert board.next_work(list(cards().values()), "codex", "agent") == []


def test_rework_survives_later_notes(ws):
    to_review("codex:code")
    run("return", "DM1", "--as", "codex", "--note", "fix it")
    run("note", "DM1", "an unrelated note")
    run("block", "DM1", "x")
    run("unblock", "DM1")
    got = board.next_work(list(cards().values()), "claude", "agent")
    assert [a for _, a in got] == ["rework (round 2)"]
    run("start", "DM1", "--as", "claude")
    assert board.next_work(list(cards().values()), "claude", "agent") == []


def test_init_never_points_at_an_installed_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "TOOL_ROOT", tmp_path / "site-packages")
    home = tmp_path / "w"
    assert cli.main(["--home", str(home), "init", "--me", "poss"]) == 0
    assert "[projects.muster]" not in (home / "muster.toml").read_text()
    assert cli.main(["--home", str(tmp_path / "w2"), "init", "--me", "poss",
                     "--muster-repo", str(tmp_path)]) == 2
