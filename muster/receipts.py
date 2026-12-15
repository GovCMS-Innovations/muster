"""Receipts: what was checked, reviewed and agreed, tied to one change.

A change going straight to a shared branch (no pull request) needs three
things on record first:

    ci        the project's local checks passed on that change
    review    an agent of a different model family from the dev read the
              diff and found nothing at P0 or P1
    approve   a person agreed to it after the review

Each is a `receipt` event in the workspace log, like every other event,
naming the project, the commit and the change's patch id. The patch id is
a hash of the diff from the merge base with only the parts a rebase moves
taken out (blob ids on `index` lines and the line numbers in hunk
headers); every added, removed and context line is kept byte for byte,
whitespace included. So a review still counts after a clean rebase onto a
newer base that didn't touch the same lines, and stops counting as soon as
the change itself is edited. (`git patch-id` is not used: it ignores
whitespace, so an edit inside a string literal would keep the old id.)

`verify` is what a pre-push hook calls. It answers one question: does this
change, against this base, have all three? It does not judge the work.

What this can't do: stop a person (or an agent with shell access) from
writing a receipt that isn't true, or from pushing with --no-verify. It
makes the steps visible and cheap to check; the rules in each project say
who may record what.
"""

import hashlib
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

KINDS = ("ci", "review", "approve")

# Codex review lists each finding as "- [P0] title" .. "- [P3] title" under
# "Full review comments:"; P0 and P1 block.
FINDING = re.compile(r"^\s*-\s*\[P([0-3])\]", re.M)
# "Full review comments:" for several findings, "Review comment:" for one.
REVIEW_HEADING = re.compile(r"^(Full review comments|Review comments?):[ \t]*$", re.M)

# The command each reviewing agent runs. A project's `review` setting
# replaces codex's. An agent with no command here can't record a review, so
# the receipt always names the agent that actually read the diff.
#
# Codex reviews in a workspace-write sandbox, with no network: a reviewer that
# runs the tests needs somewhere to write their caches (Jest's is under /tmp),
# and in a read-only sandbox it can't, so its report says the tests could not
# run and is refused below. Writing does not weaken the receipt: `still_here`
# refuses the review if the reviewer left any tracked edit or untracked file,
# or moved HEAD, so what was reviewed is still the commit.
REVIEWERS = {
    "codex": ["codex", "review", "-c", 'sandbox_mode="workspace-write"',
              "-c", "sandbox_workspace_write.network_access=false", "--base", "{base}"],
    # Resolve the adapter here, before changing to the reviewed repository.
    # Isolated Python ignores that repo and PYTHONPATH when importing it.
    "claude": [sys.executable, "-I", str(Path(__file__).resolve().with_name("review_claude.py")),
               "--base", "{base}"],
}
HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@")


class ReceiptError(Exception):
    pass


def git(cwd, *args, input=None):
    r = subprocess.run(["git", *args], cwd=cwd, input=input, capture_output=True, text=True)
    if r.returncode != 0:
        raise ReceiptError(f"git {' '.join(args)}: {r.stderr.strip() or r.returncode}")
    return r.stdout


def checkout_for(project, directory=None):
    """The checkout to work in: DIRECTORY (default: here) when it is a
    checkout of PROJECT's repository (a worktree counts), else refuse."""
    d = Path(directory or os.getcwd()).resolve()
    try:
        top = Path(git(d, "rev-parse", "--show-toplevel").strip())
        common = Path(git(d, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())
        want = Path(git(project.repo, "rev-parse", "--path-format=absolute",
                        "--git-common-dir").strip())
    except ReceiptError as e:
        raise ReceiptError(f"{d} is not a checkout of {project.name}: {e}") from None
    if common.resolve() != want.resolve():
        raise ReceiptError(f"{d} is not a checkout of {project.name} ({project.repo})")
    return top


def change(top, rev="HEAD", base=None):
    """(sha, patch id, merge base) for REV against BASE."""
    base = base or "origin/dev"
    sha = git(top, "rev-parse", "--verify", f"{rev}^{{commit}}").strip()
    mb = git(top, "merge-base", base, sha).strip()
    diff = raw_diff(top, mb, sha)
    if not diff.strip():
        raise ReceiptError(f"{rev} has no changes against {base}")
    return sha, patch_id(diff), mb


# Every option that shapes the diff text is pinned, so the same change gives
# the same id on any machine whatever its git config says.
DIFF = ["-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false", "-c", "core.quotePath=true",
        "-c", "diff.suppressBlankEmpty=false", "-c", "diff.interHunkContext=0",
        "diff", "--binary", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
        "--no-relative", "-U3", "--inter-hunk-context=0", "--diff-algorithm=myers",
        "--indent-heuristic", "--src-prefix=a/", "--dst-prefix=b/", "-O/dev/null"]


def raw_diff(top, a, b):
    """The diff as bytes, untouched: no newline translation, so a CRLF
    edit is an edit."""
    r = subprocess.run(["git", *DIFF, a, b], cwd=top, capture_output=True)
    if r.returncode != 0:
        raise ReceiptError(f"git diff {a} {b}: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


def same_change(top, e, sha, mb):
    """Whether receipt E covers commit SHA (on merge base MB).

    The patch id only finds candidates: it drops line numbers so it can
    survive a rebase, which also means two edits to identical text in
    different places share it. This is the real test. The receipt's own
    commit counts as is; any other commit counts only if replaying the
    receipt's change (its commit against its merge base) onto MB gives
    exactly SHA's tree, which is what a clean rebase produces and nothing
    else does."""
    if e.get("sha") == sha:
        return True
    rsha, rmb = e.get("sha"), e.get("merge_base")
    if not rsha or not rmb:
        return False
    r = subprocess.run(["git", "merge-tree", "--write-tree", "--merge-base", rmb, mb, rsha],
                       cwd=top, capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        return False
    want = subprocess.run(["git", "rev-parse", f"{sha}^{{tree}}"], cwd=top,
                          capture_output=True, text=True).stdout.strip()
    return r.stdout.split()[0] == want


def patch_id(diff):
    """A hash of DIFF (bytes) without the parts a clean rebase changes."""
    kept = []
    for ln in diff.split(b"\n"):
        if ln.startswith(b"index "):
            continue
        kept.append(HUNK.sub(b"@@", ln) if ln.startswith(b"@@") else ln)
    return hashlib.sha256(b"\n".join(kept)).hexdigest()[:40]


def require_clean(top):
    """Checks and reviews read the working tree, so it must be the commit:
    no edits and no untracked files (a module left out of the commit could
    still make the checks pass). Ignored files, such as installed
    dependencies, are fine."""
    dirty = git(top, "status", "--porcelain", "--untracked-files=all").strip()
    if dirty:
        raise ReceiptError("the checkout has uncommitted or untracked files; commit or remove "
                           "them first, so the receipt is for what is actually pushed:\n" + dirty)


def running_agent():
    """The agent family this shell belongs to, or "" for a person's shell."""
    if os.environ.get("CLAUDECODE") or os.environ.get("AI_AGENT", "").startswith("claude"):
        return "claude"
    if any(os.environ.get(v) for v in ("CODEX_THREAD_ID", "CODEX_SANDBOX", "CODEX_CI",
                                        "CODEX_SANDBOX_NETWORK_DISABLED", "CODEX_HOME_SESSION")) \
            or os.environ.get("AI_AGENT", "").startswith("codex"):
        return "codex"
    return ""


def cache_dir(sub):
    d = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "muster" / sub
    d.mkdir(parents=True, exist_ok=True)
    return d


def new_log(sub, project, sha, suffix):
    """A fresh file for one run's output; never reused, so a receipt's
    evidence can't be overwritten by a retry or a concurrent run."""
    d = cache_dir(sub)
    while True:
        f = d / f"{project}-{sha[:10]}-{time.strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(3)}{suffix}"
        try:
            f.touch(exist_ok=False)
            return f
        except FileExistsError:
            continue


def run_logged(cmd, cwd, log, merge_stderr=True):
    """Run CMD in CWD, showing its output and keeping a copy in LOG. With
    merge_stderr False only stdout is kept; stderr still shows."""
    with open(log, "w") as f:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT if merge_stderr else None, text=True)
        for chunk in p.stdout:
            sys.stderr.write(chunk)
            f.write(chunk)
        return p.wait()


class UnreadableReview(Exception):
    pass


# Anything that looks like a priority outside the findings list means the
# report is in a shape this parser doesn't know, not that it is clean.
PRIORITY_LIKE = re.compile(r"\bP[0-3]\b|priority", re.I)
LIST_ITEM = re.compile(r"^\s*([-*\u2022+]|\d+[.)]|\[P)")
# A report with no findings list is clean only if it says so in words.
# Anything else (an error, "Reviewer failed to output a response", a
# different format) is refused, so a review that didn't happen can't pass.
SAYS_CLEAN = re.compile(r"\b(found no|did ?n[o']t find any|no|there are no)\s+"
                        r"(actionable |new |blocking |significant |discrete )?"
                        r"(issues|findings|regressions|problems|bugs|defects)\b", re.I)
# ...and doesn't also say the review couldn't be done.
SAYS_FAILED = re.compile(r"\b(could ?n[o']t|cannot|can't|unable to|failed to|did ?n[o']t)\s+"
                         r"(perform|complete|run|finish|do|produce|output|access|read|open|load|review)"
                         r"|\breview (failed|was not|wasn't|could not|couldn't)", re.I)


def findings(text):
    """Count the findings in a codex review report (its stdout): a summary,
    then, when there are findings, a "Full review comments:" heading and one
    "- [Pn] title" entry per finding ("Review comment:" when there is one). A report with no heading is clean only
    if it says it found nothing and nothing in it looks like a priority;
    otherwise it is refused as unreadable rather than guessed at."""
    counts = {f"P{n}": 0 for n in range(4)}
    heads = list(REVIEW_HEADING.finditer(text))
    at, end = (heads[-1].start(), heads[-1].end()) if heads else (-1, -1)
    if SAYS_FAILED.search(text if at < 0 else text[:at]):
        raise UnreadableReview("the report says the review couldn't be done")
    if at < 0:
        if PRIORITY_LIKE.search(text):
            raise UnreadableReview("the report mentions priorities but has no findings list")
        if not SAYS_CLEAN.search(text):
            raise UnreadableReview("the report doesn't plainly say it found no issues")
        return counts
    listed = text[end:]
    for ln in listed.splitlines():
        m = FINDING.match(ln)
        if m:
            counts[f"P{m.group(1)}"] += 1
        elif LIST_ITEM.match(ln) and PRIORITY_LIKE.search(ln):
            # A finding in some other layout could be a P0 or P1; don't drop it.
            # (Description lines under a finding are prose and may say anything.)
            raise UnreadableReview(f"a line in the findings list isn't in the expected form: {ln.strip()[:80]}")
    if not any(counts.values()):
        raise UnreadableReview("the report has a findings heading but no findings under it")
    return counts


def for_change(events, project, patch):
    return [e for e in events
            if e["op"] == "receipt" and e.get("project") == project and e.get("patch") == patch]


def verdict(events, project, patch, dev=None, same=None):
    """What a change has and lacks. Returns (ok, have, missing). SAME, when
    given, is the final test of whether a receipt covers the change
    (same_change, bound to a checkout)."""
    rs = [e for e in for_change(events, project, patch) if same is None or same(e)]
    have, missing = {}, []

    ci = [e for e in rs if e["kind"] == "ci"]
    if ci and ci[-1]["result"] == "pass":
        have["ci"] = ci[-1]
    else:
        missing.append("ci: no passing check" if not ci else "ci: the latest check failed")

    reviews = [e for e in rs if e["kind"] == "review"]
    last = reviews[-1] if reviews else None
    if not last:
        missing.append("review: none")
    elif last["result"] != "clean":
        missing.append(f"review: the latest ({last['by']}) has P0/P1 findings")
    else:
        author = dev or last.get("dev", "")
        if author and last["by"] == author:
            missing.append(f"review: {last['by']} reviewed its own work; "
                           "it needs another model family")
        else:
            have["review"] = last

    if "review" in have:
        # An OK counts for the review it was given after: ok records that
        # review's id, so a later round needs a new OK.
        oks = [e for e in rs if e["kind"] == "approve" and e.get("review") == have["review"]["id"]]
        if oks:
            have["approve"] = oks[-1]
        else:
            missing.append("approve: no person's OK since the review")
    else:
        missing.append("approve: waits on a clean review")
    return not missing, have, missing

