"""A project's test plan, when it has one.

Test plans belong to Rouseabout: it records what was planned, what ran
against which revision, how each run was assessed and which findings are
open. muster only reads the result, so a reviewer sees it next to the
checks, the way they would see CI.

A project names its plan in muster.toml:

    [projects.website]
    test_plan = "assurance/snapshot.json"   # a Rouseabout schema 2 snapshot

A relative path is read from the checkout being looked at. When Rouseabout
is installed it works out coverage for the exact commit from the
snapshot's records. Without it muster shows the coverage the snapshot
carries, and only when that was worked out for the same commit.

What muster shows is information. It is not a receipt and `muster verify`
does not depend on it.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

SHOWN = 10      # how many checks that didn't pass are named


def plan_path(project, top=None):
    p = Path(os.path.expanduser(project.test_plan))
    return p if p.is_absolute() else Path(top or project.repo) / p


def _coverage(data, sha):
    """(coverage, source) for SHA, or (None, why not)."""
    try:
        from rouseabout.assurance import Ledger
    except ImportError:
        cached = data.get("coverage")
        if isinstance(cached, dict) and cached.get("target") == sha:
            return cached, "snapshot"
        return None, ("the snapshot carries no results for this commit; "
                      "install Rouseabout to work them out from its records")
    try:
        cov = Ledger.from_snapshot(data).coverage(as_of=datetime.now(timezone.utc), target=sha)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, IndexError) as e:
        return None, f"Rouseabout can't read the snapshot ({type(e).__name__}: {e})"
    return cov, "rouseabout"


def _one_line(text, limit=100):
    return " ".join(str(text).split())[:limit]


def summary(project, sha, top=None):
    """What the project's test plan says about commit SHA: None when the
    project names no plan, else a dict. `problem` is set when the plan
    can't be read; `ok` is true only when every planned check passed on
    this commit and no finding is open."""
    if not project.test_plan:
        return None
    f = plan_path(project, top)
    out = {"file": str(f), "revision": sha, "ok": False, "problem": "", "plan": "", "version": "",
           "source": "", "as_of": "", "planned": 0, "counts": {}, "not_passing": [],
           "open_findings": []}
    try:
        data = json.loads(f.read_text())
    except OSError as e:
        out["problem"] = f"can't read {f} ({e.strerror or e})"
        return out
    except ValueError:
        out["problem"] = f"{f} is not JSON"
        return out
    plan = data.get("plan") if isinstance(data, dict) else None
    if not isinstance(plan, dict) or data.get("schema") != 2:
        out["problem"] = f"{f} is not a Rouseabout schema 2 snapshot"
        return out
    out["plan"], out["version"] = _one_line(plan.get("id", "")), _one_line(plan.get("version", ""))
    cov, source = _coverage(data, sha)
    if cov is None:
        out["problem"] = source
        return out
    try:
        checks = cov["checks"]
        titles = {c["id"]: c.get("title") or c["id"] for c in plan.get("checks", [])}
        out.update(
            source=source, as_of=str(cov.get("as_of", "")), planned=int(cov["planned"]),
            counts={str(k): int(v) for k, v in cov["counts"].items()},
            not_passing=[f"{_one_line(titles.get(i, i))} ({c['status']})"
                         for i, c in checks.items() if c["status"] != "pass"],
            open_findings=sorted(str(i) for i, s in cov.get("findings", {}).items()
                                 if s.get("status") != "resolved"))
    except (KeyError, TypeError, ValueError, AttributeError):
        out["problem"] = f"{f} has coverage muster can't read"
        return out
    out["ok"] = (out["planned"] > 0 and out["counts"] == {"pass": out["planned"]}
                 and not out["open_findings"])
    return out


def text(s, detail=True):
    """A summary as lines for a person, a reviewer's prompt or a log."""
    if s["problem"]:
        return [f"test plan: {s['problem']}"]
    name = f"{s['plan']} v{s['version']}" if s["version"] else s["plan"]
    counts = ", ".join(f"{v} {k}" for k, v in sorted(s["counts"].items())) or "nothing run"
    findings = (f"{len(s['open_findings'])} open finding(s): {', '.join(s['open_findings'][:SHOWN])}"
                if s["open_findings"] else "no open findings")
    how = ("worked out by Rouseabout" if s["source"] == "rouseabout"
           else f"as recorded in the snapshot at {s['as_of'][:16]}")
    lines = [f"test plan: {name} on {s['revision'][:10]}: {s['planned']} planned, {counts}; "
             f"{findings} ({how})"]
    if detail:
        lines += [f"  not passed: {n}" for n in s["not_passing"][:SHOWN]]
        if len(s["not_passing"]) > SHOWN:
            lines.append(f"  ... and {len(s['not_passing']) - SHOWN} more")
    return lines


def brief(s):
    """The part of a summary kept on a review receipt."""
    return {k: s[k] for k in ("plan", "version", "source", "as_of", "planned", "counts",
                              "open_findings", "ok", "problem")}
