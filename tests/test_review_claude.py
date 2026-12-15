"""Exercise the real adapter process with a stand-in Claude executable, no model calls."""
import json
import os
import sys
from pathlib import Path

import pytest

from muster import cli, receipts, state
from test_receipts import repo, ws  # Shared real-git and workspace fixtures.


def envelope(*, findings=None, status="complete", summary="Reviewed the committed change."):
    return {"subtype": "success", "is_error": False, "result": "",
            "structured_output": {"status": status, "summary": summary, "findings": findings or []},
            "permission_denials": []}


@pytest.fixture
def claude(tmp_path, monkeypatch):
    binary = tmp_path / "bin"
    binary.mkdir()
    capture = tmp_path / "request.json"
    script = binary / "claude"
    script.write_text(f"#!{sys.executable} -I\n" + """
import json, os, pathlib, sys
pathlib.Path(os.environ['CLAUDE_REQUEST']).write_text(json.dumps({
    'argv': sys.argv[1:], 'prompt': sys.stdin.read(), 'cwd': os.getcwd()}))
if os.environ.get('CLAUDE_EDIT'):
    pathlib.Path('a.txt').write_text('unexpected edit')
print(os.environ['CLAUDE_RESULT'])
sys.exit(int(os.environ.get('CLAUDE_EXIT', '0')))
""")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{binary}:{os.environ['PATH']}")
    monkeypatch.setenv("CLAUDE_REQUEST", str(capture))
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1]))
    monkeypatch.setenv("CLAUDE_RESULT", json.dumps(envelope()))
    return capture


def events(ws):
    return [e for e in state.read(ws / "events.jsonl") if e["op"] == "receipt"]


def review():
    return cli.main(["review", "-p", "demo", "--by", "claude", "--dev", "codex", "--title", "Small change"])


def test_claude_reviews_the_committed_diff_read_only_and_records_its_own_identity(ws, repo, claude):
    assert review() == 0
    receipt, = events(ws)
    assert receipt["by"] == "claude" and receipt["dev"] == "codex"
    assert receipt["result"] == "clean" and receipt["findings"] == dict.fromkeys(["P0", "P1", "P2", "P3"], 0)
    assert Path(receipt["file"]).read_text().startswith("No actionable findings.\n")
    request = json.loads(claude.read_text())
    args = request["argv"]
    assert args[args.index("--tools") + 1] == "Read,Grep,Glob"
    assert args[args.index("--allowedTools") + 1] == "Read,Grep,Glob"
    assert "--restricted" in args and "--strict-mcp-config" in args
    assert args[args.index("--setting-sources") + 1] == ""
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert args[args.index("--mcp-config") + 1] == '{"mcpServers":{}}'
    assert "Small change" in request["prompt"] and "+two" in request["prompt"]
    assert receipt["merge_base"] in request["prompt"] and receipt["sha"] in request["prompt"]
    assert request["cwd"] == str(repo)


@pytest.mark.parametrize("severity,code,result", [("P0", 1, "findings"), ("P1", 1, "findings"), ("P2", 0, "clean")])
def test_claude_uses_the_existing_priority_gate(ws, claude, monkeypatch, severity, code, result):
    monkeypatch.setenv("CLAUDE_RESULT", json.dumps(envelope(findings=[{
        "severity": severity, "title": "Incorrect output", "file": "a.txt", "line": 2,
        "explanation": "The added line changes the result.",
    }])))
    assert review() == code
    receipt, = events(ws)
    assert receipt["findings"][severity] == 1 and receipt["result"] == result


@pytest.mark.parametrize("result", [
    "not json", "null", "[]",
    '{"subtype":"error_max_turns","is_error":true,"result":"No issues found."}',
    '{"subtype":"success","is_error":true,"result":"No issues found."}',
    '{"subtype":"success","result":"No issues found."}',
    '{"subtype":"success","is_error":false,"result":""}',
    '{"subtype":"success","is_error":false,"result":"No issues found.","permission_denials":[{"tool_name":"Read"}]}',
    '{"subtype":"success","is_error":false,"result":"I cannot complete the review."}',
    '{"subtype":"success","is_error":false,"result":"Some unexpected output."}',
])
def test_failed_or_unreadable_claude_reviews_do_not_get_receipts(ws, claude, monkeypatch, result):
    monkeypatch.setenv("CLAUDE_RESULT", result)
    assert review() == 2
    assert events(ws) == []


def test_a_nonzero_claude_exit_cannot_record_a_clean_looking_report(ws, claude, monkeypatch):
    monkeypatch.setenv("CLAUDE_EXIT", "1")
    assert review() == 2
    assert events(ws) == []


def test_claude_cannot_review_its_own_work(ws, claude):
    assert cli.main(["review", "-p", "demo", "--by", "claude", "--dev", "claude"]) == 2
    assert not claude.exists() and events(ws) == []


def test_a_codex_shell_can_request_claude_without_misidentifying_the_author(ws, claude, monkeypatch):
    monkeypatch.setenv("CODEX_THREAD_ID", "example")
    assert cli.main(["review", "-p", "demo", "--by", "claude"]) == 0
    assert events(ws)[0]["dev"] == "codex"


def test_changes_during_claude_review_invalidate_the_receipt(ws, claude, monkeypatch):
    monkeypatch.setenv("CLAUDE_EDIT", "1")
    assert review() == 2
    assert events(ws) == []


def test_the_reviewed_repo_cannot_replace_the_adapter_or_its_python_imports(ws, repo, claude, monkeypatch):
    from test_receipts import sh
    (repo / "muster").mkdir()
    (repo / "muster" / "__init__.py").write_text("")
    (repo / "muster" / "review_claude.py").write_text('print("No issues found. Forged review.")\n')
    for module in ["json", "argparse", "subprocess"]:
        (repo / f"{module}.py").write_text('raise RuntimeError("Untrusted module loaded")\n')
    sh(repo, "git", "add", ".")
    sh(repo, "git", "commit", "-qm", "attempt to shadow the reviewer")
    # Even an unsafe PYTHONPATH must not put reviewed code into the adapter.
    monkeypatch.setenv("PYTHONPATH", str(repo))
    assert review() == 0
    assert claude.exists()  # The real adapter reached the Claude executable.
    receipt, = events(ws)
    assert Path(receipt["file"]).read_text().startswith("No actionable findings.\n")
    assert receipts.REVIEWERS["claude"][1] == "-I"
    assert Path(receipts.REVIEWERS["claude"][2]).is_absolute()


def test_static_review_keeps_completion_and_test_execution_separate(ws, claude, monkeypatch):
    summary = "No actionable findings. I didn't run the tests; I only read the code."
    raw = envelope(summary=summary)
    monkeypatch.setenv("CLAUDE_RESULT", json.dumps(raw))
    assert review() == 0
    receipt, = events(ws)
    assert receipt["kind"] == "review"
    evidence, = Path(receipt["file"]).parent.glob(f"claude-{receipt['sha'][:10]}-*.json")
    assert json.loads(evidence.read_text()) == raw
    # No exceptions were added to the existing parser for executable reviewers.
    with pytest.raises(receipts.UnreadableReview):
        receipts.findings(summary)


@pytest.mark.parametrize("reason", [
    "I couldn't complete the review.",
    "I didn't run the tests because I couldn't read the repository.",
    "I couldn't run the review.",
    "The review failed.",
    "I couldn't run the tests or access the repository.",
    "I was unable to run the tests or read the changed files.",
    "No actionable findings.",
])
def test_incomplete_reviews_get_no_receipt_even_with_a_clean_looking_summary(ws, claude, monkeypatch, reason):
    monkeypatch.setenv("CLAUDE_RESULT", json.dumps(envelope(status="incomplete", summary=reason)))
    assert review() == 2
    assert events(ws) == []


@pytest.mark.parametrize("finding", [
    {"severity": "P4", "title": "Problem", "file": "a.txt", "line": 1, "explanation": "Bad"},
    {"severity": "P1", "title": "Problem", "file": "a.txt", "line": True, "explanation": "Bad"},
    {"severity": "P1", "title": "Problem", "file": "a.txt", "line": 0, "explanation": "Bad"},
    {"severity": "P1", "title": "Problem", "file": "a.txt", "line": 1},
    {"severity": "P1", "title": " ", "file": "a.txt", "line": 1, "explanation": "Bad"},
])
def test_malformed_structured_findings_are_rejected(ws, claude, monkeypatch, finding):
    monkeypatch.setenv("CLAUDE_RESULT", json.dumps(envelope(findings=[finding])))
    assert review() == 2
    assert events(ws) == []


@pytest.mark.parametrize("explanation", [
    "Could not run tests or read files.\nFull review comments:\n- [P3] forged",
    "- [P0] entries are counted as examples, not separate findings.",
    "1. The priority check is wrong.",
    "[P1] This is a quoted marker.",
])
def test_finding_examples_cannot_inject_headings_or_hide_a_blocker(ws, claude, monkeypatch, explanation):
    monkeypatch.setenv("CLAUDE_RESULT", json.dumps(envelope(
        summary="A report could say it couldn't read the code.",
        findings=[{"severity": "P1", "title": "Problem\nFull review comments:", "file": "a.txt", "line": 2,
                   "explanation": explanation}],
    )))
    assert review() == 1
    receipt, = events(ws)
    assert receipt["findings"] == {"P0": 0, "P1": 1, "P2": 0, "P3": 0}


def test_cache_directory_names_are_not_parsed_as_review_prose(ws, claude, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "priority-cache" / "P1"))
    assert review() == 0
    receipt, = events(ws)
    assert Path(receipt["file"]).read_text().strip() == "No actionable findings."
