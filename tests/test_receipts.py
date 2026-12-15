import json
import subprocess
from pathlib import Path

import pytest

from muster import cli, receipts, state


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    """A project repo with a `dev` branch and a feature commit on top of it."""
    r = tmp_path / "proj"
    r.mkdir()
    sh(r, "git", "init", "-q", "-b", "dev")
    sh(r, "git", "config", "user.email", "t@example.invalid")
    sh(r, "git", "config", "user.name", "t")
    (r / "a.txt").write_text("one\n")
    sh(r, "git", "add", "a.txt")
    sh(r, "git", "commit", "-qm", "base")
    sh(r, "git", "checkout", "-qb", "work")
    (r / "a.txt").write_text("one\ntwo\n")
    sh(r, "git", "commit", "-qam", "change")
    return r


@pytest.fixture
def ws(tmp_path, repo, monkeypatch):
    home = tmp_path / "ws"
    home.mkdir()
    (home / "muster.toml").write_text(f"""
me = "poss"
instance = "test"
[people.poss]
roles = ["dev", "review", "approve"]
[agents.claude]
[agents.codex]
[projects.demo]
repo = "{repo}"
format = "native"
prefix = "DM"
base = "dev"
ci = "true"
review = ["sh", "-c", "cat $REVIEW_TEXT"]
""")
    (repo / "tickets").mkdir()
    monkeypatch.setenv("MUSTER_HOME", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.chdir(repo)
    # The tests run inside an agent's shell; start each as a person's shell.
    for v in ("CLAUDECODE", "AI_AGENT", "CODEX_SANDBOX", "CODEX_HOME_SESSION", "CODEX_THREAD_ID",
              "CODEX_CI", "CODEX_SANDBOX_NETWORK_DISABLED"):
        monkeypatch.delenv(v, raising=False)
    return home


def run(*argv):
    return cli.main(list(argv))


def review_says(tmp_path, monkeypatch, text):
    f = tmp_path / "review.txt"
    f.write_text(text)
    monkeypatch.setenv("REVIEW_TEXT", str(f))


def verify_json(capsys, *extra):
    capsys.readouterr()
    code = run("verify", "-p", "demo", "--json", *extra)
    return code, json.loads(capsys.readouterr().out)


def test_full_chain_makes_a_change_ready(ws, tmp_path, monkeypatch, capsys):
    review_says(tmp_path, monkeypatch, "Looks fine.\n\nFull review comments:\n\n- [P2] a nit\n")
    assert run("check", "-p", "demo") == 0
    assert run("review", "-p", "demo", "--by", "codex", "--dev", "claude") == 0
    code, v = verify_json(capsys)
    assert code == 1 and v["missing"] == ["approve: no person's OK since the review"]
    assert run("ok", "-p", "demo") == 0
    code, v = verify_json(capsys)
    assert code == 0 and v["ok"] and set(v["have"]) == {"ci", "review", "approve"}


def test_p1_finding_blocks(ws, tmp_path, monkeypatch, capsys):
    review_says(tmp_path, monkeypatch, "Full review comments:\n\n- [P1] lock leaks — a.txt:1\n")
    run("check", "-p", "demo")
    assert run("review", "-p", "demo", "--dev", "claude") == 1
    # Nothing to agree to while the latest review has findings.
    assert run("ok", "-p", "demo") == 2
    code, v = verify_json(capsys)
    assert code == 1 and any("P0/P1" in m for m in v["missing"])


def test_a_dev_cannot_review_itself(ws, tmp_path, monkeypatch):
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    assert run("review", "-p", "demo", "--by", "claude", "--dev", "claude") == 2


def test_failed_check_is_recorded_and_blocks(ws, tmp_path, monkeypatch, capsys):
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    assert run("check", "-p", "demo", "--", "false") == 1
    run("review", "-p", "demo", "--dev", "claude")
    run("ok", "-p", "demo")
    code, v = verify_json(capsys)
    assert code == 1 and v["missing"] == ["ci: the latest check failed"]


def test_receipts_survive_a_clean_rebase_but_not_an_edit(ws, repo, tmp_path, monkeypatch, capsys):
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    run("check", "-p", "demo")
    run("review", "-p", "demo", "--dev", "claude")
    run("ok", "-p", "demo")
    # Someone else lands an unrelated commit on dev; the work is rebased onto it.
    sh(repo, "git", "checkout", "-q", "dev")
    (repo / "b.txt").write_text("other\n")
    sh(repo, "git", "add", "b.txt")
    sh(repo, "git", "commit", "-qm", "other work")
    sh(repo, "git", "checkout", "-q", "work")
    sh(repo, "git", "rebase", "-q", "dev")
    code, _ = verify_json(capsys)
    assert code == 0
    # Editing the change itself needs fresh receipts.
    (repo / "a.txt").write_text("one\ntwo\nthree\n")
    sh(repo, "git", "commit", "-qam", "more")
    code, v = verify_json(capsys)
    assert code == 1 and "ci: no passing check" in v["missing"]


def test_ok_before_the_review_does_not_count(ws, tmp_path, monkeypatch, capsys):
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    run("check", "-p", "demo")
    run("review", "-p", "demo", "--dev", "claude")
    run("ok", "-p", "demo")
    review_says(tmp_path, monkeypatch, "Round two: no issues found.\n")
    run("review", "-p", "demo", "--dev", "claude")   # a second round, after the OK
    code, v = verify_json(capsys)
    assert code == 1 and v["missing"] == ["approve: no person's OK since the review"]


def test_an_agent_recording_an_ok_must_quote_the_person(ws, tmp_path, monkeypatch):
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    run("check", "-p", "demo")
    run("review", "-p", "demo", "--dev", "claude")
    monkeypatch.setenv("CLAUDECODE", "1")
    assert run("ok", "-p", "demo") == 2
    assert run("ok", "-p", "demo", "--quote", "that sounds good") == 0
    ev = [e for e in state.read(ws / "events.jsonl") if e.get("kind") == "approve"][-1]
    assert ev["by"] == "claude" and ev["for"] == "poss" and ev["quote"] == "that sounds good"


def test_uncommitted_changes_are_refused(ws, repo):
    (repo / "a.txt").write_text("dirty\n")
    assert run("check", "-p", "demo") == 2


def test_another_repository_is_refused(ws, tmp_path, monkeypatch):
    other = tmp_path / "other"
    other.mkdir()
    sh(other, "git", "init", "-q")
    assert run("check", "-p", "demo", "-C", str(other)) == 2


def test_verify_takes_an_explicit_rev_and_base(ws, repo, tmp_path, monkeypatch, capsys):
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    run("check", "-p", "demo")
    run("review", "-p", "demo", "--dev", "claude")
    run("ok", "-p", "demo")
    sha = sh(repo, "git", "rev-parse", "HEAD").strip()
    base = sh(repo, "git", "rev-parse", "dev").strip()
    sh(repo, "git", "checkout", "-q", "dev")    # verify from anywhere in the repo, as a hook does
    code, v = verify_json(capsys, "--rev", sha, "--base", base)
    assert code == 0 and v["sha"] == sha


def test_receipts_do_not_disturb_ticket_workflow(ws):
    run("check", "-p", "demo")
    s = state.replay(state.read(ws / "events.jsonl"))
    assert s.flows == {}


def test_findings_parser_reads_only_the_final_list():
    text = ("reading code that mentions [P1] in a string\n"
            "Full review comments:\n\n- [P1] old\n"
            "No [P0] or [P1] issues remain.\n"
            "Full review comments:\n\n- [P0] a\n  detail line\n- [P1] b\n- [P1] c\n- [P3] d\n")
    assert receipts.findings(text) == {"P0": 1, "P1": 2, "P2": 0, "P3": 1}
    zero = {f"P{n}": 0 for n in range(4)}
    one = ("The gate can be skipped.\n\nReview comment:\n\n"
           "- [P1] Detect Codex sessions \u2014 scripts/githooks/pre-push:60-63\n  detail\n")
    assert receipts.findings(one)["P1"] == 1
    assert receipts.findings("I found no actionable regressions.") == zero
    assert receipts.findings("I found no issues. The error handling changes look correct.") == zero
    assert receipts.findings("Full review comments:\n\n- [P2] Keep queue order\n"
                             "  The priority field is dropped when tasks are enqueued.\n")["P2"] == 1
    for odd in ("No [P0] or [P1] findings.", "Reviewer failed to output a response.", "",
                "I did not find the repository, so I could not perform the review.",
                "No issues found, but the review failed partway.",
                "I could not complete the review.\n\nFull review comments:\n\n- [P2] A minor issue\n",
                "Full review comments:\n\n- [P2] minor\n- **[P1] Critical regression**\n", '{"priority": 1, "title": "x"}',
                "Full review comments:\n\n* P1: x\n"):
        with pytest.raises(receipts.UnreadableReview):
            receipts.findings(odd)


def test_an_unreadable_review_is_not_recorded(ws, tmp_path, monkeypatch):
    review_says(tmp_path, monkeypatch, '{"findings": [{"priority": 1}]}\n')
    assert run("review", "-p", "demo", "--dev", "claude") == 2
    assert not [e for e in state.read(ws / "events.jsonl") if e["op"] == "receipt"]


def test_a_whitespace_edit_inside_a_string_needs_new_receipts(ws, repo, tmp_path, monkeypatch, capsys):
    (repo / "a.txt").write_text('one\nmsg = "a b"\n')
    sh(repo, "git", "commit", "-qam", "string")
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    run("check", "-p", "demo")
    run("review", "-p", "demo", "--dev", "claude")
    run("ok", "-p", "demo")
    assert verify_json(capsys)[0] == 0
    (repo / "a.txt").write_text('one\nmsg = "ab"\n')
    sh(repo, "git", "commit", "-q", "--amend", "-am", "string")
    assert verify_json(capsys)[0] == 1


def test_a_reviewer_muster_cannot_run_is_refused(ws, tmp_path, monkeypatch):
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    monkeypatch.delitem(receipts.REVIEWERS, "claude")
    assert run("review", "-p", "demo", "--by", "claude", "--dev", "codex") == 2


def test_a_check_that_edits_tracked_files_is_not_recorded(ws, repo):
    assert run("check", "-p", "demo", "--", "sh", "-c", "echo fixed > a.txt") == 2
    assert not [e for e in state.read(ws / "events.jsonl") if e["op"] == "receipt"]


def test_each_run_keeps_its_own_output(ws, tmp_path, monkeypatch):
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    run("review", "-p", "demo", "--dev", "claude")
    run("review", "-p", "demo", "--dev", "claude")
    files = [e["file"] for e in state.read(ws / "events.jsonl") if e["op"] == "receipt"]
    assert len(set(files)) == 2


def test_a_line_ending_edit_needs_new_receipts(ws, repo):
    before = receipts.change(repo, "HEAD", "dev")[1]
    (repo / "a.txt").write_bytes(b"one\ntwo\r\n")
    sh(repo, "git", "commit", "-q", "--amend", "-am", "crlf")
    assert receipts.change(repo, "HEAD", "dev")[1] != before


def test_untracked_files_are_refused(ws, repo):
    (repo / "forgot.py").write_text("x = 1\n")
    assert run("check", "-p", "demo") == 2


def test_the_id_ignores_local_diff_settings(ws, repo, tmp_path):
    (repo / "z.txt").write_text("z\n")
    sh(repo, "git", "add", "z.txt")
    sh(repo, "git", "commit", "-qm", "second file")
    order = tmp_path / "order"
    order.write_text("z.txt\na.txt\n")
    before = receipts.change(repo, "HEAD", "dev")[1]
    for k, v in (("diff.noprefix", "true"), ("diff.context", "8"), ("diff.algorithm", "patience"),
                 ("diff.renames", "copies"), ("diff.interHunkContext", "100"),
                 ("diff.suppressBlankEmpty", "true"), ("diff.orderFile", str(order))):
        sh(repo, "git", "config", k, v)
    assert receipts.change(repo, "HEAD", "dev")[1] == before


def test_moving_an_edit_to_identical_text_elsewhere_needs_new_receipts(ws, repo, tmp_path,
                                                                        monkeypatch, capsys):
    block = "def f():\n    return 1\n\n\n"
    sh(repo, "git", "checkout", "-q", "dev")
    (repo / "c.py").write_text(block * 2)
    sh(repo, "git", "add", "c.py")
    sh(repo, "git", "commit", "-qm", "two identical blocks")
    sh(repo, "git", "checkout", "-q", "-B", "work", "dev")
    (repo / "c.py").write_text(block.replace("1", "2") + block)
    sh(repo, "git", "commit", "-qam", "edit the first")
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    run("check", "-p", "demo")
    run("review", "-p", "demo", "--dev", "claude")
    run("ok", "-p", "demo")
    assert verify_json(capsys)[0] == 0
    (repo / "c.py").write_text(block + block.replace("1", "2"))
    sh(repo, "git", "commit", "-q", "--amend", "-am", "edit the second instead")
    code, v = verify_json(capsys)
    assert code == 1 and "ci: no passing check" in v["missing"]


def test_an_empty_review_is_not_recorded(ws, tmp_path, monkeypatch):
    review_says(tmp_path, monkeypatch, "")
    assert run("review", "-p", "demo", "--dev", "claude") == 2
    assert not [e for e in state.read(ws / "events.jsonl") if e["op"] == "receipt"]


def test_an_ok_names_the_review_it_agrees_to(ws, tmp_path, monkeypatch):
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    run("review", "-p", "demo", "--dev", "claude")
    run("ok", "-p", "demo")
    evs = [e for e in state.read(ws / "events.jsonl") if e["op"] == "receipt"]
    assert evs[1]["review"] == evs[0]["id"]


def test_the_reviewer_is_given_the_merge_base_commit(ws, repo, tmp_path, monkeypatch):
    seen = tmp_path / "seen"
    cfg = ws / "muster.toml"
    cfg.write_text(cfg.read_text().replace(
        'review = ["sh", "-c", "cat $REVIEW_TEXT"]',
        f'review = ["sh", "-c", "echo $0 > {seen}; echo No issues found.", "{{base}}"]'))
    assert run("review", "-p", "demo", "--dev", "claude") == 0
    assert seen.read_text().strip() == sh(repo, "git", "merge-base", "dev", "HEAD").strip()


def test_a_ticket_reference_is_stored_canonically(ws, repo):
    (repo / "tickets" / "DM1-x.md").write_text(
        '---\nid: DM1\ntitle: "x"\ntype: story\nstatus: todo\npriority: high\nlabels: []\ndepends_on: []\n---\n')
    sh(repo, "git", "add", "tickets")
    sh(repo, "git", "commit", "-qm", "ticket")
    assert run("check", "-p", "demo", "--ticket", "DM1") == 0
    ev = [e for e in state.read(ws / "events.jsonl") if e["op"] == "receipt"][-1]
    assert ev["ticket"] == "demo:DM1"


def test_a_codex_shell_is_recognised(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_THREAD_ID", "t1")
    assert receipts.running_agent() == "codex"
    review_says(tmp_path, monkeypatch, "No issues found.\n")
    # codex as the dev can't then review the change itself.
    assert run("review", "-p", "demo", "--by", "codex") == 2


def test_registered_review_capture(ws, tmp_path, monkeypatch):
    import types
    import sys

    (ws / "token").write_text("synthetic")
    with (ws / "muster.toml").open("a") as f:
        f.write(f'drover_token = "{ws / "token"}"\n')
    order = []
    bundles = []

    def request(url, token, project, action, data):
        assert project == "demo" and action == "sessions"
        order.append("register")
        return {"registered": data["id"]}

    def submit(call, bundle):
        order.append("submit")
        bundles.append(bundle)
        return {"receipt": "held"}

    fake = types.ModuleType("drover.client")
    fake.request = request
    fake.send_bundle = submit
    monkeypatch.setitem(sys.modules, "drover.client", fake)
    original = receipts.run_logged

    def logged(*args, **kwargs):
        order.append("launch")
        return original(*args, **kwargs)

    monkeypatch.setattr(receipts, "run_logged", logged)
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    command = ["review", "-p", "demo", "--dev", "claude", "--ticket", "DM1"]
    assert run(*command) == 0
    assert order == ["register", "launch", "submit"]
    events = bundles[0]["events"]
    assert [e["channel"] for e in events] == ["review_request", "review_report", "muster"]
    assert "file" not in events[-1]["value"]
    assert state.read(ws / "events.jsonl")[-1]["drover_attempt"] == bundles[0]["id"]
    review_says(tmp_path, monkeypatch, "")
    assert run(*command) == 2
    assert bundles[-1]["gaps"] == ["interrupted"]

    def unavailable(*args):
        raise OSError("offline")

    fake.request = unavailable
    order.clear()
    assert run(*command) == 2
    assert not order
    fake.request = request
    fake.send_bundle = unavailable
    review_says(tmp_path, monkeypatch, "I found no actionable regressions.\n")
    assert run(*command) == 2
    pending, = receipts.cache_dir("drover").glob("*.json")
    assert pending.stat().st_mode & 0o077 == 0
    assert json.loads(pending.read_text())["id"] == pending.stem
