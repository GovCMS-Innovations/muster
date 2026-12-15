"""muster: tickets across projects, a kanban with review steps, for
people and agents.

    muster board [-p PROJECT]          where every project is up to
    muster next [--for ACTOR]          what to pick up, best first
    muster show REF                    one ticket and its workflow
    muster sprint open NAME | add REF... | remove REF... | show
    muster assign REF [--dev A] [--review a:kind,b:kind] [--owner P]
    muster start | submit | pass REF [--as A] [--note TEXT]
    muster dispatch REF [--to AGENT]   start an agent on a ticket, with its prompt
    muster return REF --note TEXT      send it back to the dev
    muster note REF TEXT | block REF REASON | unblock REF
    muster new -p PROJECT TITLE        claim an id and write a stub
    muster lint | log [REF] | projects | merge FILE | init

    muster check -p PROJECT            run the local checks on HEAD, record it
    muster review -p PROJECT           an agent reviews HEAD (default codex)
    muster ok -p PROJECT [--quote ..]  record a person's OK, after the review
    muster verify -p PROJECT [--rev R] are all three on record for this change?
    muster receipts -p PROJECT         what is on record for this change
    muster tests -p PROJECT [--rev R]  what the project's test plan says, if it has one

REF is PROJECT:ID, or a bare ID when only one project has it. --as says
which actor did it (default: you); an agent's events are recorded as
done for you. Every command takes --json.
"""

import argparse
import os
import fcntl
import json
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from . import board, capture, config, formats, receipts, state, testplan

TOOL_ROOT = Path(__file__).resolve().parent.parent


class Refused(Exception):
    pass


# ---------------------------------------------------------------- loading

class Ctx:
    def __init__(self, ws, projects=None):
        self.ws = ws
        names = projects or list(ws.projects)
        for n in names:
            if n not in ws.projects:
                raise Refused(f"no project '{n}'; there are: {', '.join(ws.projects)}")
        self.tickets = [t for n in names for t in formats.load(ws.projects[n])]
        self.events = state.read(ws.events_path)
        self.state = state.replay(self.events)
        self.cards = board.build(self.tickets, self.state)

    def card(self, ref):
        project, _, tid = ref.rpartition(":")
        hits = [c for c in self.cards if c.ticket.id == tid and (not project or c.ticket.project == project)]
        if not hits:
            raise Refused(f"no ticket '{ref}'")
        if len({c.ticket.project for c in hits}) > 1:
            raise Refused(f"'{tid}' is in {', '.join(sorted({c.ticket.project for c in hits}))}; "
                          f"say PROJECT:{tid}")
        return hits[0]


@contextmanager
def flock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


# Commands that change the workflow. Each runs whole under the workspace
# lock: reading state, checking the transition and appending its event, so
# two concurrent passes can't both see the same reviewer and skip the next.
MUTATING = {"sprint", "assign", "start", "submit", "pass", "return", "note", "block",
            "unblock", "merge"}


def record(ws, ev):
    state.append(ws.events_path, ev)
    return ev


# ---------------------------------------------------------------- output

def emit(args, data, text):
    if args.json:
        print(json.dumps(data, indent=2, default=str))
    else:
        print(text)


def line(c):
    t = c.ticket
    bits = [f"{t.key:<24}", f"{(t.priority or '-'):<8}", t.title[:60]]
    extra = []
    if c.waiting_on:
        extra.append(f"-> {c.waiting_on}")
    if c.blocked:
        extra.append(f"BLOCKED {c.blocked}")
    if c.flow.round > 1:
        extra.append(f"round {c.flow.round}")
    return "  " + " ".join(bits) + ("  [" + "; ".join(extra) + "]" if extra else "")


# ---------------------------------------------------------------- commands

def cmd_board(args, ws):
    ctx = Ctx(ws, args.project)
    by_project = {}
    for c in ctx.cards:
        by_project.setdefault(c.ticket.project, []).append(c)
    data, out = {}, []
    for name, cards in by_project.items():
        cols = {k: [c for c in cards if c.column == k] for k in board.COLUMNS}
        cols["backlog"].sort(key=lambda c: (board.PRIORITY_RANK.get(c.ticket.priority, 9), c.ticket.id))
        cols["ready"].sort(key=lambda c: c.sprint_pos)
        data[name] = {k: [c.as_dict() for c in v] for k, v in cols.items()}
        counts = "  ".join(f"{k} {len(v)}" for k, v in cols.items())
        out.append(f"== {name}   {counts}")
        for k in board.COLUMNS:
            if args.column and k != args.column:
                continue
            if k == "done" and not args.column:
                continue
            shown = cols[k] if args.all else cols[k][:args.limit]
            if not shown:
                continue
            out.append(f" {k}")
            out += [line(c) for c in shown]
            if len(cols[k]) > len(shown):
                out.append(f"  ... {len(cols[k]) - len(shown)} more (--all, or -c {k})")
    sprint = ctx.state.active_sprint
    out.insert(0, f"sprint: {sprint or '(none open)'}")
    emit(args, {"sprint": sprint, "projects": data}, "\n".join(out))


def cmd_next(args, ws):
    ctx = Ctx(ws, args.project)
    who = args.for_ or ws.me
    actor = ws.actor(who)
    work = board.next_work(ctx.cards, who, actor.kind, backlog=args.backlog)[:args.n]
    emit(args, [{"action": a, **c.as_dict()} for c, a in work],
         "\n".join(f"{a:<20}{line(c).strip()}" for c, a in work) or f"nothing for {who}")


def cmd_show(args, ws):
    ctx = Ctx(ws)
    c = ctx.card(args.ref)
    t, f = c.ticket, c.flow
    hist = [e for e in ctx.events if e.get("ticket") == t.key]
    out = [f"{t.key}: {t.title}",
           f"  file     {t.path}",
           f"  status   {t.status}{' - ' + t.status_note if t.status_note else ''}"
           f"   priority {t.priority or '-'}   type {t.type or '-'}",
           f"  column   {c.column}{'   waiting on ' + c.waiting_on if c.waiting_on else ''}",
           f"  owner    {f.owner or '-'}   dev {f.dev or '-'}   round {f.round}"
           f"{'   task ' + f.task if f.task else ''}",
           "  review   " + (" -> ".join(f"{a}:{k}" for a, k in f.review) or "-")]
    if t.depends_on:
        out.append(f"  depends  {', '.join(t.depends_on)}")
    if c.blocked:
        out.append(f"  BLOCKED  {c.blocked}")
    for ts, by, text in f.notes:
        out.append(f"  note     {ts[:16]} {by}: {text}")
    emit(args, {**c.as_dict(), "notes": f.notes, "events": hist}, "\n".join(out))


def cmd_sprint(args, ws):
    ctx = Ctx(ws)
    s = ctx.state
    if args.action == "open":
        if not args.refs or len(args.refs) != 1:
            raise Refused("muster sprint open NAME")
        ev = record(ws, state.new_event(ws, "sprint_open", sprint=args.refs[0]))
        emit(args, ev, f"sprint {args.refs[0]} is open")
        return
    if args.action == "show":
        name = args.refs[0] if args.refs else s.active_sprint
        keys = s.sprints.get(name, [])
        cards = {c.ticket.key: c for c in ctx.cards}
        rows = [cards[k] for k in keys if k in cards]
        emit(args, {"sprint": name, "tickets": [c.as_dict() for c in rows]},
             f"sprint {name or '(none open)'}\n" + "\n".join(
                 f"  {c.column:<12}{line(c).strip()}" for c in rows))
        return
    if not s.active_sprint:
        raise Refused("no sprint is open; muster sprint open NAME")
    evs = []
    for i, ref in enumerate(args.refs):
        key = ctx.card(ref).ticket.key
        if args.action == "add":
            pos = args.pos + i if args.pos is not None else None
            evs.append(record(ws, state.new_event(ws, "sprint_add", ticket=key,
                                                  sprint=s.active_sprint, pos=pos)))
        else:
            evs.append(record(ws, state.new_event(ws, "sprint_remove", ticket=key,
                                                  sprint=s.active_sprint)))
    emit(args, evs, f"{args.action}: {', '.join(e['ticket'] for e in evs)} ({s.active_sprint})")


def cmd_assign(args, ws):
    ctx = Ctx(ws)
    c = ctx.card(args.ref)
    data = {}
    if args.owner:
        if ws.actor(args.owner).kind != "human":
            raise Refused("the owner is accountable, so it has to be a person")
        data["owner"] = args.owner
    elif not c.flow.owner:
        data["owner"] = ws.me
    if args.dev:
        ws.actor(args.dev)
        data["dev"] = args.dev
    if args.review is not None:
        data["review"] = [list(config.parse_step(s.strip(), ws))
                          for s in args.review.split(",") if s.strip()]
    elif not c.flow.review:
        data["review"] = [list(s) for s in ws.review_chain]
    dev = data.get("dev", c.flow.dev)
    if dev and any(a == dev for a, _ in data.get("review", c.flow.review)):
        raise Refused(f"{dev} can't review its own work; change --dev or --review")
    ev = record(ws, state.new_event(ws, "assign", ticket=c.ticket.key, **data))
    emit(args, ev, f"{c.ticket.key}: owner {ev.get('owner', c.flow.owner)}, dev {dev or '-'}, review "
         + " -> ".join(f"{a}:{k}" for a, k in data.get("review", c.flow.review)))


def actor_of(args, ws):
    who = args.as_ or ws.me
    return who, ws.actor(who)


def can_start(c, who, force):
    f = c.flow
    if f.stage in ("review", "approved") and not force:
        raise Refused(f"{c.ticket.key} is in {f.stage}; muster return it first")
    if f.dev and f.dev != who and not force:
        raise Refused(f"{c.ticket.key} is assigned to {f.dev}; --force to take it over")
    if any(a == who for a, _ in f.review):
        raise Refused(f"{who} is a reviewer of {c.ticket.key}, so can't be its dev")


def cmd_start(args, ws):
    c = Ctx(ws).card(args.ref)
    who, _ = actor_of(args, ws)
    can_start(c, who, args.force)
    ev = record(ws, state.new_event(ws, "start", by=who, ticket=c.ticket.key,
                                    task=args.task, note=args.note))
    emit(args, ev, f"{c.ticket.key}: {who} started (for {ev['for']})")


# ---------------------------------------------------------------- dispatch

def dispatch_prompt(c, p, branch, tests):
    """The first thing a dispatched agent reads: what to do, where, what the
    reviewers said last time, then the ticket itself."""
    t, f = c.ticket, c.flow
    try:
        where = t.path.relative_to(p.repo)
    except ValueError:
        where = t.path
    out = [f"You are picking up ticket {t.key}: {t.title}",
           f"Project {p.name}, branch {branch}, round {f.round}.",
           "",
           f"Do the work on branch {branch}, in commits.",
           f"When it is finished, set the ticket's status to review in {where}, in the same "
           "commit as the finished work, so a reviewer sees the work and the ticket together.",
           "Do not set it to done. Review and a person's approval come after you, and you do "
           "not review or approve your own work."]
    if f.notes:
        out += ["", "## Notes from earlier rounds",
                "Returned work comes with the reviewer's note. Deal with these first."
                if f.rework else "What people and reviewers have said about this ticket."]
        out += [f"- {ts[:16]} {by}: {text}" for ts, by, text in f.notes]
    if tests:
        out += ["", "## Tests", "The project has a test plan. For the commit you start from:"]
        out += testplan.text(tests)
    try:
        body = t.path.read_text(errors="replace").strip()
    except OSError as e:
        body = f"(the ticket file could not be read: {e})"
    out += ["", f"## The ticket ({where})", "", body, ""]
    return "\n".join(out)


def fill(command, values):
    """Fill {name} placeholders in one pass, so text that is filled in (a
    ticket quoting `{repo}`, say) is never filled in again."""
    return [re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), a) for a in command]


def cmd_dispatch(args, ws):
    # Check and record under the workspace lock, like every other workflow
    # step. The launcher runs after it is released: a session can last hours.
    with flock(ws.events_path.with_suffix(".lock")):
        c = Ctx(ws).card(args.ref)
        t, f = c.ticket, c.flow
        p = ws.projects[t.project]
        who = args.to or f.dev
        if not who:
            raise Refused(f"{t.key} has no dev; muster assign it, or say --to AGENT")
        actor = ws.actor(who)
        if actor.kind != "agent":
            raise Refused(f"{who} is a person; dispatch starts an agent")
        if not actor.dispatch:
            raise Refused(f"there is no way to start {who}; set `dispatch` under [agents.{who}] "
                          "in muster.toml")
        if not any(h in a for a in actor.dispatch for h in ("{prompt_file}", "{prompt}")):
            raise Refused(f"[agents.{who}] dispatch passes neither {{prompt_file}} nor {{prompt}}, "
                          "so the agent would start without its ticket")
        can_start(c, who, args.force)
        branch = args.branch or f"ticket/{t.id}"
        task = args.task or branch
        sha = subprocess.run(["git", "-C", str(p.repo), "rev-parse", "HEAD"],
                             capture_output=True, text=True).stdout.strip()
        prompt = dispatch_prompt(c, p, branch, testplan.summary(p, sha) if sha else None)
        fills = {"repo": str(p.repo), "branch": branch, "task": task, "ticket": t.id,
                 "project": p.name, "prompt": prompt}
        if args.dry_run:
            cmd = fill(actor.dispatch, {**fills, "prompt": "PROMPT", "prompt_file": "PROMPT_FILE"})
            emit(args, {"ticket": t.key, "agent": who, "branch": branch, "task": task,
                        "command": cmd, "prompt": prompt},
                 f"{t.key}: would start {who} with: {' '.join(cmd)}\n\n{prompt}")
            return 0
        file = receipts.new_log("dispatch", p.name, t.id, ".md")
        file.write_text(prompt)
        cmd = fill(actor.dispatch, {**fills, "prompt_file": str(file)})
        ev = record(ws, state.new_event(ws, "start", by=who, ticket=t.key, task=task,
                                        branch=branch, prompt=str(file)))
    if not args.json:
        print(f"{t.key}: {who} started (for {ev['for']}) on {branch}; prompt {file}", flush=True)
    try:
        code = subprocess.run(cmd, cwd=p.repo).returncode
        failure = f"exited {code}" if code else ""
    except OSError as e:
        code, failure = 127, f"could not run ({e.strerror or e})"
    if failure:
        # The start stays on record, with what happened after it: the agent
        # may have got part of the way.
        with flock(ws.events_path.with_suffix(".lock")):
            record(ws, state.new_event(ws, "note", ticket=t.key,
                                       text=f"dispatch: the launcher for {who} {failure}"))
    emit(args, {**ev, "exit": code},
         f"{t.key}: the launcher for {who} {failure or 'finished'}")
    return 1 if failure else 0


def cmd_submit(args, ws):
    c = Ctx(ws).card(args.ref)
    who, actor = actor_of(args, ws)
    f = c.flow
    if f.stage != "dev" and not args.force:
        raise Refused(f"{c.ticket.key} is {f.stage}, not in dev")
    if who != f.dev and not (actor.kind == "human" and who in (f.owner, ws.me)) and not args.force:
        raise Refused(f"only {f.dev} (or its owner) can submit {c.ticket.key}")
    ev = record(ws, state.new_event(ws, "submit", by=who, ticket=c.ticket.key, note=args.note))
    nxt = f.review[0] if f.review else None
    emit(args, ev, f"{c.ticket.key}: submitted; " +
         (f"waiting on {nxt[0]}:{nxt[1]}" if nxt else "no review steps, so approved"))


def review_step(args, ws, op):
    c = Ctx(ws).card(args.ref)
    who, actor = actor_of(args, ws)
    f = c.flow
    if f.stage != "review" and not args.force:
        raise Refused(f"{c.ticket.key} is {f.stage}, not in review")
    want = f.reviewer
    if want and want[0] != who and not (args.force and actor.kind == "human"):
        raise Refused(f"{c.ticket.key} is waiting on {want[0]}:{want[1]}, not {who}")
    if op == "return" and not args.note:
        raise Refused("say what needs changing: --note")
    ev = record(ws, state.new_event(ws, op, by=who, ticket=c.ticket.key, note=args.note))
    if op == "return":
        msg = f"{c.ticket.key}: back to {f.dev or 'the dev'} for round {f.round + 1}"
    elif f.step + 1 < len(f.review):
        a, k = f.review[f.step + 1]
        msg = f"{c.ticket.key}: passed; next {a}:{k}"
    else:
        msg = f"{c.ticket.key}: approved; set its ticket file to done"
    emit(args, ev, msg)


def cmd_note(args, ws):
    c = Ctx(ws).card(args.ref)
    who, _ = actor_of(args, ws)
    ev = record(ws, state.new_event(ws, "note", by=who, ticket=c.ticket.key, text=" ".join(args.text)))
    emit(args, ev, f"{c.ticket.key}: noted")


def cmd_block(args, ws, op):
    c = Ctx(ws).card(args.ref)
    reason = " ".join(args.reason or []) if op == "block" else None
    if op == "block" and not reason:
        raise Refused("say why: muster block REF REASON")
    ev = record(ws, state.new_event(ws, op, ticket=c.ticket.key, reason=reason))
    emit(args, ev, f"{c.ticket.key}: {op}ed")


def used_ids(project):
    """Every id in the tickets dir of the working tree and of every local
    branch, so a claim can't reuse one sitting on an unmerged branch."""
    ids = {p.name.split("-", 1)[0] for p in project.tickets_dir.glob("*.md")}
    rel = project.tickets_dir.relative_to(project.repo)
    refs = subprocess.run(["git", "-C", str(project.repo), "for-each-ref", "--format=%(refname)",
                           "refs/heads", "refs/remotes"], capture_output=True, text=True).stdout.split()
    for ref in refs:
        names = subprocess.run(["git", "-C", str(project.repo), "ls-tree", "--name-only", ref,
                                f"{rel}/"], capture_output=True, text=True).stdout.split()
        ids |= {Path(n).name.split("-", 1)[0] for n in names}
    return ids


def cmd_new(args, ws):
    p = ws.projects.get(args.project)
    if not p:
        raise Refused(f"no project '{args.project}'")
    if p.format != "native":
        raise Refused(f"{p.name} keeps its own ids ({p.format}); claim one with its own tool")
    if not p.prefix:
        raise Refused(f"project {p.name} has no prefix in muster.toml")
    # One claim at a time per repo, across its worktrees: the lock lives in
    # the git common dir, and covers scanning, writing and committing.
    common = subprocess.run(["git", "-C", str(p.repo), "rev-parse", "--git-common-dir"],
                            capture_output=True, text=True)
    lockdir = (p.repo / common.stdout.strip()) if common.returncode == 0 else p.tickets_dir.parent
    with flock(lockdir / "muster-new.lock"):
        return claim(args, p)


def claim(args, p):
    nums = [int(m.group(1)) for i in used_ids(p) if (m := re.fullmatch(re.escape(p.prefix) + r"(\d+)", i))]
    tid = f"{p.prefix}{max(nums, default=0) + 1}"
    title = " ".join(args.title)
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50]
    path = p.tickets_dir / f"{tid}-{slug}.md"
    p.tickets_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(formats.NATIVE_TEMPLATE.format(id=tid, title_yaml=json.dumps(title), type=args.type,
                                                   priority=args.priority))
    rel = str(path.relative_to(p.repo))
    if not args.no_commit:
        subprocess.run(["git", "-C", str(p.repo), "add", "--", rel], check=True)
        subprocess.run(["git", "-C", str(p.repo), "commit", "-q", "-m", f"Claim {tid}: {title}",
                        "--", rel], check=True)
    emit(args, {"key": f"{p.name}:{tid}", "path": str(path)},
         f"{p.name}:{tid} -> {path}" + ("" if args.no_commit else " (committed)"))


def cmd_lint(args, ws):
    ctx = Ctx(ws, args.project)
    problems = board.lint(ctx.tickets, ctx.cards)
    emit(args, [{"ticket": k, "problem": m} for k, m in problems],
         "\n".join(f"{k}: {m}" for k, m in problems) or "clean")
    return 1 if problems else 0


def subject(e):
    if e["op"] == "receipt":
        return f"{e['project']} {e['kind']} {e['result']} {e['sha'][:10]}"
    return e.get("ticket", e.get("sprint", ""))


def cmd_log(args, ws):
    events = state.read(ws.events_path)
    if args.ref:
        key = Ctx(ws).card(args.ref).ticket.key
        events = [e for e in events if e.get("ticket") == key]
    events = events[-args.n:]
    emit(args, events, "\n".join(
        f"{e['ts'][:16]} {e['by']:<8}{'(' + e['for'] + ')' if e['for'] != e['by'] else '':<8} "
        f"{e['op']:<14}{subject(e)}"
        f"{'  ' + (e.get('note') or e.get('text') or e.get('reason') or '') if e.get('note') or e.get('text') or e.get('reason') else ''}"
        for e in events) or "no events")


def cmd_projects(args, ws):
    rows = []
    for p in ws.projects.values():
        n = len(formats.load(p))
        rows.append({"name": p.name, "repo": str(p.repo), "format": p.format, "tickets": n,
                     "remote": p.remote})
    emit(args, rows, "\n".join(
        f"{r['name']:<18}{r['tickets']:>5}  {r['format']:<15}{r['repo']}"
        f"{'  remote ' + r['remote'] if r['remote'] else ''}" for r in rows))


def cmd_merge(args, ws):
    n = state.merge(ws.events_path, state.read(Path(args.file)))
    emit(args, {"added": n}, f"merged {n} new event(s)")


def cmd_init(args):
    h = Path(args.home) if args.home else config.home()
    f = h / "muster.toml"
    if f.exists():
        raise Refused(f"{f} exists")
    h.mkdir(parents=True, exist_ok=True)
    # The muster project points at a checkout of this repo, never at an
    # installed copy (under nix run that is the read-only store).
    tool = Path(args.muster_repo).expanduser().resolve() if args.muster_repo else TOOL_ROOT
    text = config.STARTER.format(me=args.me, instance=os.uname().nodename)
    if (tool / ".git").exists() and (tool / "tickets").is_dir():
        text += config.MUSTER_PROJECT.format(tool=tool)
    elif args.muster_repo:
        raise Refused(f"{tool} is not a muster checkout")
    f.write_text(text)
    print(f"workspace at {h}; edit {f} to add projects and people")


# ---------------------------------------------------------------- receipts

def receipt_target(args, ws):
    if args.project not in ws.projects:
        raise Refused(f"no project '{args.project}'; there are: {', '.join(ws.projects)}")
    p = ws.projects[args.project]
    top = receipts.checkout_for(p, args.C)
    base = args.base or p.base
    return p, top, base


def receipt_actor(args, ws):
    """Who is recording: --as, else the agent this shell belongs to, else you."""
    who = args.as_ or receipts.running_agent() or ws.me
    return who, ws.actor(who)


def receipt_event(ws, who, p, kind, result, change, base, ticket=None, **data):
    sha, patch, mb = change
    if ticket and ":" not in ticket:
        # The canonical PROJECT:ID, as `muster log` reads it. Not looked up:
        # the ticket may exist only on the branch being checked.
        ticket = f"{p.name}:{ticket}"
    return state.new_event(ws, "receipt", by=who, ticket=ticket, project=p.name, kind=kind,
                           result=result, sha=sha, patch=patch, merge_base=mb, base=base, **data)


def add_receipt(ws, *a, **kw):
    ev = receipt_event(ws, *a, **kw)
    with flock(ws.events_path.with_suffix(".lock")):
        record(ws, ev)
    return ev


def covers(top, ch):
    sha, _, mb = ch
    return lambda e: receipts.same_change(top, e, sha, mb)


def review_command(p, who):
    if who == "codex" and p.review:
        return p.review
    if who not in receipts.REVIEWERS:
        raise Refused(f"there is no review command for {who}; reviewers muster can run: "
                      f"{', '.join(receipts.REVIEWERS)}")
    return receipts.REVIEWERS[who]


def still_here(top, sha, base):
    try:
        receipts.require_clean(top)
    except receipts.ReceiptError:
        raise Refused("tracked files changed while it ran; nothing recorded") from None
    if receipts.change(top, "HEAD", base)[0] != sha:
        raise Refused("HEAD moved while it ran; nothing recorded")


def cmd_check(args, ws):
    p, top, base = receipt_target(args, ws)
    who, _ = receipt_actor(args, ws)
    receipts.require_clean(top)
    ch = receipts.change(top, "HEAD", base)
    sha = ch[0]
    cmd = (args.cmd_[1:] if args.cmd_ and args.cmd_[0] == "--" else args.cmd_) or p.ci
    if not cmd:
        raise Refused(f"project {p.name} has no `ci` command; set one or pass it after --")
    log = receipts.new_log("checks", p.name, sha, ".log")
    code = receipts.run_logged(cmd, top, log)
    # The checks must have run on the commit: HEAD unmoved and nothing tracked
    # edited (an autofixer, say), or the receipt would vouch for other contents.
    still_here(top, sha, base)
    ev = add_receipt(ws, who, p, "ci", "pass" if code == 0 else "fail", ch, base,
                     ticket=args.ticket, command=" ".join(cmd), exit=code, log=str(log))
    emit(args, ev, f"{p.name} {sha[:10]}: checks {ev['result']} (exit {code}); log {log}")
    return 0 if code == 0 else 1


def cmd_review(args, ws):
    p, top, base = receipt_target(args, ws)
    who = args.by
    actor = ws.actor(who)
    if actor.kind != "agent":
        raise Refused("`muster review` runs an agent's review; a person's agreement is `muster ok`")
    dev = args.dev or receipts.running_agent() or ws.me
    if dev == who:
        raise Refused(f"{who} is the dev, so it can't review its own work; "
                      "use another model family")
    receipts.require_clean(top)
    ch = receipts.change(top, "HEAD", base)
    sha = ch[0]
    # The reviewer gets the merge base as a commit, not the branch name, so a
    # fetch during the review can't change which diff it reads.
    cmd = [a.replace("{base}", ch[2]) for a in review_command(p, who)]
    if args.title:
        cmd += ["--title", args.title]
    tests = testplan.summary(p, sha, top)
    if tests:
        print("\n".join(testplan.text(tests)), file=sys.stderr, flush=True)
        if who == "claude":
            cmd += ["--context", "\n".join(testplan.text(tests))]
    out = receipts.new_log("reviews", p.name, sha, ".md")
    with capture.review(p, ws, args, ch, out) as delivery:
        code = receipts.run_logged(cmd, top, out, merge_stderr=False)
        if code != 0:
            raise Refused(f"the review command failed (exit {code}); nothing recorded. Output: {out}")
        still_here(top, sha, base)
        report = out.read_text()
        if not report.strip():
            raise Refused(f"the review printed nothing, so there is no report to record; {out}")
        try:
            counts = receipts.findings(report)
        except receipts.UnreadableReview as e:
            raise Refused(f"can't read the review report ({e}); nothing recorded. Read it: {out}") from None
        result = "findings" if counts["P0"] or counts["P1"] else "clean"
        ev = add_receipt(ws, who, p, "review", result, ch, base, ticket=args.ticket,
                         dev=dev, findings=counts, file=str(out), drover_attempt=delivery.get("id"),
                         tests=testplan.brief(tests) if tests else None)
        delivery["receipt"] = ev
    n = sum(counts.values())
    emit(args, ev, f"{p.name} {sha[:10]}: {who} review {result} "
                   f"({n} finding(s): {', '.join(f'{k} {v}' for k, v in counts.items() if v) or 'none'}); "
                   f"{out}")
    return 0 if result == "clean" else 1


def cmd_ok(args, ws):
    p, top, base = receipt_target(args, ws)
    ch = receipts.change(top, args.rev, base)
    sha, patch, _ = ch
    agent = receipts.running_agent()
    who = args.as_ or agent or ws.me
    actor = ws.actor(who)
    if actor.kind == "agent":
        # An agent only writes down what its person said; their words go on record.
        if not args.quote:
            raise Refused("an agent recording a person's OK must quote them: --quote '...'")
        for_ = args.for_ or ws.me
        if ws.actor(for_).kind != "human":
            raise Refused(f"{for_} is not a person; only a person can agree to a change")
    else:
        for_ = who
    # Read and append under one lock, so the OK is for the review checked here.
    with flock(ws.events_path.with_suffix(".lock")):
        _, have, missing = receipts.verdict(state.read(ws.events_path), p.name, patch,
                                            same=covers(top, ch))
        if "review" not in have:
            raise Refused(f"no clean review of {sha[:10]} yet, so there is nothing to agree to: "
                          + "; ".join(m for m in missing if m.startswith("review")))
        ev = record(ws, receipt_event(ws, who, p, "approve", "ok", ch, base, ticket=args.ticket,
                                      for_=for_, quote=args.quote, review=have["review"]["id"]))
    emit(args, ev, f"{p.name} {sha[:10]}: OK from {for_}" + (f" (recorded by {who})" if who != for_ else ""))


def cmd_verify(args, ws):
    p, top, base = receipt_target(args, ws)
    ch = receipts.change(top, args.rev, base)
    sha, patch, _ = ch
    ok, have, missing = receipts.verdict(state.read(ws.events_path), p.name, patch, args.dev,
                                         same=covers(top, ch))
    data = {"project": p.name, "sha": sha, "patch": patch, "base": base, "ok": ok,
            "have": {k: {"by": v["by"], "for": v["for"], "ts": v["ts"], "sha": v["sha"]}
                     for k, v in have.items()},
            "missing": missing}
    text = [f"{p.name} {sha[:10]} against {base}: {'ready' if ok else 'not ready'}"]
    text += [f"  have {k}: {v['by']}{' for ' + v['for'] if v['for'] != v['by'] else ''} "
             f"{v['ts'][:16]} on {v['sha'][:10]}" for k, v in have.items()]
    text += [f"  missing {m}" for m in missing]
    tests = testplan.summary(p, sha, top)
    if tests:
        # Shown, not required: the plan's results are Rouseabout's, not a receipt.
        data["tests"] = tests
        text += ["  " + line for line in testplan.text(tests, detail=False)]
    emit(args, data, "\n".join(text))
    return 0 if ok else 1


def cmd_tests(args, ws):
    p, top, _ = receipt_target(args, ws)
    if not p.test_plan:
        raise Refused(f"project {p.name} names no test plan; set `test_plan` to its "
                      "Rouseabout snapshot in muster.toml")
    sha = receipts.git(top, "rev-parse", args.rev).strip()
    s = testplan.summary(p, sha, top)
    emit(args, s, "\n".join(testplan.text(s)))
    return 0 if s["ok"] else 1


def cmd_receipts(args, ws):
    p, top, base = receipt_target(args, ws)
    ch = receipts.change(top, args.rev, base)
    sha, patch, _ = ch
    same = covers(top, ch)
    rs = [e for e in receipts.for_change(state.read(ws.events_path), p.name, patch) if same(e)]
    emit(args, rs, "\n".join(
        f"{e['ts'][:16]} {e['kind']:<8}{e['result']:<9}{e['by']:<8}"
        f"{'for ' + e['for'] if e['for'] != e['by'] else '':<10}{e['sha'][:10]}"
        f"{'  ' + e.get('quote', '') if e.get('quote') else ''}"
        f"{'  ' + (e.get('file') or e.get('log') or '') if e.get('file') or e.get('log') else ''}"
        for e in rs) or f"no receipts for {sha[:10]} (patch {patch[:10]})")


# ---------------------------------------------------------------- parser

def parser():
    p = argparse.ArgumentParser(prog="muster", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--home", help="workspace directory (default $MUSTER_HOME)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, **kw):
        sp = sub.add_parser(name, **kw)
        sp.add_argument("--json", action="store_true")
        return sp

    sp = add("board")
    sp.add_argument("-p", "--project", action="append")
    sp.add_argument("-c", "--column", choices=board.COLUMNS)
    sp.add_argument("--limit", type=int, default=8)
    sp.add_argument("--all", action="store_true")
    sp = add("next")
    sp.add_argument("--for", dest="for_")
    sp.add_argument("-p", "--project", action="append")
    sp.add_argument("-n", type=int, default=5)
    sp.add_argument("--backlog", action="store_true", help="include backlog after the sprint")
    sp = add("show")
    sp.add_argument("ref")
    sp = add("sprint")
    sp.add_argument("action", choices=("open", "add", "remove", "show"))
    sp.add_argument("refs", nargs="*")
    sp.add_argument("--pos", type=int, help="add at this position (0 = top)")
    sp = add("assign")
    sp.add_argument("ref")
    sp.add_argument("--owner")
    sp.add_argument("--dev")
    sp.add_argument("--review", help="comma list of actor:kind, kind in code|content|approve")
    for name in ("start", "submit", "pass", "return"):
        sp = add(name)
        sp.add_argument("ref")
        sp.add_argument("--as", dest="as_")
        sp.add_argument("--note")
        sp.add_argument("--force", action="store_true")
        if name == "start":
            sp.add_argument("--task", help="the agent task doing the work")
    sp = add("dispatch", help="start an agent on a ticket, with the ticket as its first prompt")
    sp.add_argument("ref")
    sp.add_argument("--to", help="the agent (default: the ticket's dev)")
    sp.add_argument("--branch", help="default ticket/<ID>")
    sp.add_argument("--task", help="what the card shows as doing the work (default: the branch)")
    sp.add_argument("--dry-run", action="store_true", help="show the command and prompt; record nothing")
    sp.add_argument("--force", action="store_true")
    sp = add("note")
    sp.add_argument("ref")
    sp.add_argument("text", nargs="+")
    sp.add_argument("--as", dest="as_")
    sp = add("block")
    sp.add_argument("ref")
    sp.add_argument("reason", nargs="*")
    sp = add("unblock")
    sp.add_argument("ref")
    sp = add("new")
    sp.add_argument("-p", "--project", required=True)
    sp.add_argument("title", nargs="+")
    sp.add_argument("--type", default="story")
    sp.add_argument("--priority", default="medium", choices=formats.PRIORITIES)
    sp.add_argument("--no-commit", action="store_true")
    sp = add("lint")
    sp.add_argument("-p", "--project", action="append")
    sp = add("log")
    sp.add_argument("ref", nargs="?")
    sp.add_argument("-n", type=int, default=30)
    add("projects")
    sp = add("merge")
    sp.add_argument("file")
    def receipt_args(sp, rev=False):
        sp.add_argument("-p", "--project", required=True)
        sp.add_argument("-C", metavar="DIR", help="the checkout (default: here)")
        sp.add_argument("--base", help="the branch the change goes to (default: the project's)")
        if rev:
            sp.add_argument("--rev", default="HEAD")

    sp = add("check", help="run the project's local checks on HEAD and record the result")
    receipt_args(sp)
    sp.add_argument("--as", dest="as_")
    sp.add_argument("--ticket")
    sp.add_argument("cmd_", nargs=argparse.REMAINDER, metavar="-- COMMAND",
                    help="instead of the project's ci command")
    sp = add("review", help="run an agent's code review of HEAD and record it")
    receipt_args(sp)
    sp.add_argument("--by", default="codex", help="the reviewing agent (default codex)")
    sp.add_argument("--dev", help="who wrote the change (default: this shell's agent, or you)")
    sp.add_argument("--title")
    sp.add_argument("--ticket")
    sp = add("ok", help="record a person's agreement to a reviewed change")
    receipt_args(sp, rev=True)
    sp.add_argument("--as", dest="as_")
    sp.add_argument("--for", dest="for_", help="the person, when an agent records it")
    sp.add_argument("--quote", help="what they said (required when an agent records it)")
    sp.add_argument("--ticket")
    sp = add("verify", help="exit 0 when a change has checks, review and OK")
    receipt_args(sp, rev=True)
    sp.add_argument("--dev")
    sp = add("receipts", help="list the receipts for a change")
    receipt_args(sp, rev=True)
    sp = add("tests", help="what the project's test plan says about a commit")
    receipt_args(sp, rev=True)
    sp = sub.add_parser("init")
    sp.add_argument("--me", required=True, help="your handle")
    sp.add_argument("--muster-repo", help="a muster checkout, to track muster's own tickets")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.cmd == "init":
            return cmd_init(args) or 0
        ws = config.load(args.home)
        handlers = {
            "board": cmd_board, "next": cmd_next, "show": cmd_show, "sprint": cmd_sprint,
            "assign": cmd_assign, "start": cmd_start, "submit": cmd_submit,
            "pass": lambda a, w: review_step(a, w, "pass"),
            "return": lambda a, w: review_step(a, w, "return"),
            "note": cmd_note, "block": lambda a, w: cmd_block(a, w, "block"),
            "unblock": lambda a, w: cmd_block(a, w, "unblock"),
            "new": cmd_new, "lint": cmd_lint, "log": cmd_log, "projects": cmd_projects,
            "merge": cmd_merge, "check": cmd_check, "review": cmd_review, "ok": cmd_ok,
            "verify": cmd_verify, "receipts": cmd_receipts, "dispatch": cmd_dispatch,
            "tests": cmd_tests,
        }
        if args.cmd in MUTATING:
            with flock(ws.events_path.with_suffix(".lock")):
                return handlers[args.cmd](args, ws) or 0
        return handlers[args.cmd](args, ws) or 0
    except (Refused, config.ConfigError, receipts.ReceiptError) as e:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(e)}))
        else:
            print(f"muster: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
