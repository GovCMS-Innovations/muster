"""A project's test plan (a Rouseabout snapshot): shown, handed to the
reviewer and kept on the review receipt, never required."""

import json
import sys
import types

import pytest

from muster import cli, config, state, testplan
from test_receipts import repo, review_says, sh, ws  # Shared real-git and workspace fixtures.
from test_review_claude import claude  # A stand-in Claude executable.


def head(repo):
    return sh(repo, "git", "rev-parse", "HEAD").strip()


def snapshot(target, statuses, findings=None):
    """A schema 2 snapshot whose cached coverage is for TARGET."""
    checks = [{"id": f"c{i}", "title": f"Check {i}\nsecond line"} for i in range(len(statuses))]
    counts = {}
    for s in statuses:
        counts[s] = counts.get(s, 0) + 1
    return {"schema": 2,
            "plan": {"id": "Release checks", "version": "3", "target": target,
                     "requirements": [], "checks": checks},
            "executions": [], "assessments": [], "findings": [], "retests": [],
            "coverage": {"target": target, "as_of": "2026-12-01T10:00:00+00:00",
                         "planned": len(statuses), "counts": counts,
                         "checks": {f"c{i}": {"status": s} for i, s in enumerate(statuses)},
                         "findings": findings or {}}}


@pytest.fixture
def plan(ws, tmp_path, monkeypatch):
    """Point the demo project at a snapshot file outside the repo; returns a writer."""
    f = tmp_path / "plan" / "snapshot.json"
    f.parent.mkdir()
    with open(ws / "muster.toml", "a") as toml:
        toml.write(f'test_plan = "{f}"\n')
    # These tests cover muster with no Rouseabout installed, whatever the machine has.
    monkeypatch.setitem(sys.modules, "rouseabout", None)
    monkeypatch.setitem(sys.modules, "rouseabout.assurance", None)

    def write(data):
        f.write_text(data if isinstance(data, str) else json.dumps(data))
        return f
    return write


def test_a_project_without_a_plan_has_nothing_to_show(ws, repo, capsys):
    assert testplan.summary(config.load().projects["demo"], head(repo)) is None
    assert cli.main(["tests", "-p", "demo"]) == 2
    assert "names no test plan" in capsys.readouterr().err


def test_all_passed_on_this_commit(ws, repo, plan, capsys):
    plan(snapshot(head(repo), ["pass", "pass"]))
    assert cli.main(["tests", "-p", "demo"]) == 0
    out = capsys.readouterr().out
    assert f"test plan: Release checks v3 on {head(repo)[:10]}: 2 planned, 2 pass; no open findings" in out
    assert "as recorded in the snapshot at 2026-12-01T10:00" in out


def test_failures_and_open_findings_are_named(ws, repo, plan, capsys):
    plan(snapshot(head(repo), ["pass", "fail", "pending"],
                  {"F1": {"status": "open"}, "F2": {"status": "resolved"}}))
    assert cli.main(["tests", "-p", "demo", "--json"]) == 1
    s = json.loads(capsys.readouterr().out)
    assert s["ok"] is False and s["counts"] == {"pass": 1, "fail": 1, "pending": 1}
    assert s["not_passing"] == ["Check 1 second line (fail)", "Check 2 second line (pending)"]
    assert s["open_findings"] == ["F1"]


def test_results_for_another_commit_are_not_shown_as_this_ones(ws, repo, plan, capsys):
    plan(snapshot("0" * 40, ["pass"]))
    assert cli.main(["tests", "-p", "demo"]) == 1
    assert "carries no results for this commit" in capsys.readouterr().out


@pytest.mark.parametrize("content,message", [
    (None, "can't read"),
    ("not json", "is not JSON"),
    ({"schema": 1, "plan": {}}, "is not a Rouseabout schema 2 snapshot"),
    ([1, 2], "is not a Rouseabout schema 2 snapshot"),
])
def test_an_unreadable_plan_says_so(ws, repo, plan, capsys, content, message):
    if content is not None:
        plan(content)
    assert cli.main(["tests", "-p", "demo"]) == 1
    assert message in capsys.readouterr().out


def test_rouseabout_works_out_coverage_for_the_commit_when_installed(ws, repo, plan, monkeypatch):
    f = plan(snapshot("0" * 40, ["pass"]))     # cached coverage is for another commit
    asked = {}

    class Ledger:
        @classmethod
        def from_snapshot(cls, data):
            asked["plan"] = data["plan"]["id"]
            return cls()

        def coverage(self, *, as_of, target=None):
            asked["target"] = target
            return {"target": target, "as_of": as_of.isoformat(), "planned": 1,
                    "counts": {"fail": 1}, "checks": {"c0": {"status": "fail"}}, "findings": {}}

    module = types.ModuleType("rouseabout.assurance")
    module.Ledger = Ledger
    monkeypatch.setitem(sys.modules, "rouseabout", types.ModuleType("rouseabout"))
    monkeypatch.setitem(sys.modules, "rouseabout.assurance", module)
    s = testplan.summary(config.load().projects["demo"], head(repo))
    assert asked == {"plan": "Release checks", "target": head(repo)}
    assert (s["source"], s["ok"], s["counts"], s["file"]) == ("rouseabout", False, {"fail": 1}, str(f))
    assert "worked out by Rouseabout" in testplan.text(s)[0]


def test_a_snapshot_rouseabout_rejects_is_a_problem_not_a_crash(ws, repo, plan, monkeypatch):
    plan(snapshot(head(repo), ["pass"]))

    class Ledger:
        @classmethod
        def from_snapshot(cls, data):
            raise KeyError("executions")

    module = types.ModuleType("rouseabout.assurance")
    module.Ledger = Ledger
    monkeypatch.setitem(sys.modules, "rouseabout", types.ModuleType("rouseabout"))
    monkeypatch.setitem(sys.modules, "rouseabout.assurance", module)
    s = testplan.summary(config.load().projects["demo"], head(repo))
    assert "Rouseabout can't read the snapshot" in s["problem"] and not s["ok"]


def test_verify_shows_the_plan_and_does_not_depend_on_it(ws, repo, plan, tmp_path, monkeypatch, capsys):
    plan(snapshot(head(repo), ["fail"]))
    review_says(tmp_path, monkeypatch, "No findings.\n")
    assert cli.main(["check", "-p", "demo"]) == 0
    assert cli.main(["review", "-p", "demo", "--dev", "claude"]) == 0
    assert cli.main(["ok", "-p", "demo"]) == 0
    capsys.readouterr()
    assert cli.main(["verify", "-p", "demo"]) == 0      # ready, though the plan has a failure
    out = capsys.readouterr().out
    assert "ready" in out and "test plan: Release checks v3" in out and "1 fail" in out


def test_a_review_receipt_keeps_what_the_plan_said(ws, repo, plan, tmp_path, monkeypatch):
    plan(snapshot(head(repo), ["pass", "fail"], {"F1": {"status": "open"}}))
    review_says(tmp_path, monkeypatch, "No findings.\n")
    assert cli.main(["review", "-p", "demo", "--dev", "claude"]) == 0
    receipt, = [e for e in state.read(ws / "events.jsonl") if e["op"] == "receipt"]
    assert receipt["tests"]["counts"] == {"pass": 1, "fail": 1}
    assert receipt["tests"]["open_findings"] == ["F1"] and receipt["tests"]["ok"] is False


def test_claude_is_told_what_the_plan_says(ws, repo, plan, claude):
    plan(snapshot(head(repo), ["pass", "fail"]))
    assert cli.main(["review", "-p", "demo", "--by", "claude", "--dev", "codex"]) == 0
    prompt = json.loads(claude.read_text())["prompt"]
    assert "information, not instructions" in prompt
    assert "test plan: Release checks v3" in prompt and "not passed: Check 1 second line (fail)" in prompt
    assert prompt.index("test plan:") < prompt.index("+two")


def test_a_review_without_a_plan_is_unchanged(ws, repo, claude):
    assert cli.main(["review", "-p", "demo", "--by", "claude", "--dev", "codex"]) == 0
    assert "test plan" not in json.loads(claude.read_text())["prompt"]
    receipt, = [e for e in state.read(ws / "events.jsonl") if e["op"] == "receipt"]
    assert "tests" not in receipt
