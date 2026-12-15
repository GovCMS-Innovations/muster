"""Columns, checks and the next-work query, from tickets plus workflow.

Columns:

    backlog       not started, not in the active sprint
    ready         in the active sprint, not started
    in_progress   someone is doing the dev work (or the file says so)
    review        submitted; waiting on the current review step
    done          the file says done (and no review is still open)

The column comes from the workflow when there is one and from the
ticket file's status otherwise, so a project that never uses muster's
workflow still shows where it is.
"""

from dataclasses import dataclass

from . import formats
from .state import Flow

COLUMNS = ("backlog", "ready", "in_progress", "review", "done")
PRIORITY_RANK = {p: i for i, p in enumerate(formats.PRIORITIES)}


@dataclass
class Card:
    ticket: formats.Ticket
    flow: Flow
    column: str
    waiting_on: str = ""     # "codex:code", "poss:approve", "claude", ...
    blocked: str = ""        # why it can't move, if it can't
    sprint_pos: int = -1

    def as_dict(self):
        t = self.ticket
        return {"key": t.key, "project": t.project, "id": t.id, "title": t.title,
                "column": self.column, "file_status": t.status, "status_note": t.status_note,
                "priority": t.priority, "type": t.type, "group": t.group,
                "depends_on": t.depends_on, "waiting_on": self.waiting_on,
                "blocked": self.blocked, "owner": self.flow.owner, "dev": self.flow.dev,
                "review": self.flow.review, "stage": self.flow.stage, "round": self.flow.round,
                "task": self.flow.task, "sprint_pos": self.sprint_pos,
                "path": str(t.path)}


def column_of(t, f, in_sprint):
    if f.stage == "review":
        return "review"
    if f.stage == "dev":
        return "in_progress"
    if f.stage == "approved":
        return "done" if t.status == "done" else "review"
    if t.status in ("in_progress", "review", "done"):
        return t.status
    return "ready" if in_sprint else "backlog"


def build(tickets, state):
    by_id = {}
    for t in tickets:
        by_id.setdefault((t.project, t.id), t)
    sprint = state.sprints.get(state.active_sprint, [])
    cards = []
    for t in tickets:
        f = state.flows.get(t.key, Flow())
        pos = sprint.index(t.key) if t.key in sprint else -1
        col = column_of(t, f, pos >= 0)
        c = Card(t, f, col, sprint_pos=pos)
        if t.key not in state.flows:
            pass  # no workflow yet: the file's status is all there is
        elif col == "review":
            if f.reviewer:
                c.waiting_on = ":".join(f.reviewer)
            elif f.stage == "approved":
                c.waiting_on = f"{f.dev or f.owner}: set the ticket file to done"
            else:
                c.waiting_on = "unassigned reviewer"
        elif col == "in_progress":
            c.waiting_on = f.dev or "unassigned dev"
        elif col == "ready":
            c.waiting_on = f.dev or "anyone"
        open_deps = [d for d in t.depends_on
                     if (t.project, d) in by_id and by_id[(t.project, d)].status != "done"]
        if f.blocked:
            c.blocked = f.blocked
        elif open_deps and col in ("backlog", "ready"):
            c.blocked = "waiting on " + ", ".join(open_deps)
        cards.append(c)
    return cards


def lint(tickets, cards):
    """Problems worth fixing, as (ticket key or path, message)."""
    out = []
    seen = {}
    for t in tickets:
        for p in t.problems:
            out.append((t.key, p))
        k = (t.project, t.id)
        if k in seen:
            out.append((t.key, f"id also used by {seen[k].path.name}"))
        else:
            seen[k] = t
    ids = {(t.project, t.id) for t in tickets}
    for t in tickets:
        for d in t.depends_on:
            if (t.project, d) not in ids:
                out.append((t.key, f"depends on {d}, which doesn't exist"))
    for c in cards:
        f, t = c.flow, c.ticket
        if f.stage == "approved" and t.status != "done":
            out.append((t.key, f"approved, but the ticket file still says {t.status}"))
        if t.status == "done" and f.stage in ("dev", "review"):
            out.append((t.key, f"file says done while the workflow is in {f.stage}"))
    return out


def next_work(cards, actor, actor_kind, backlog=False):
    """What `actor` should pick up, best first, as (card, action).

    Rework sent back to them comes first, then reviews waiting on them,
    then the sprint in its order, then (with backlog) the backlog by
    priority. Blocked tickets and other people's work are left out."""
    rework, reviews, sprint, later = [], [], [], []
    for c in cards:
        f = c.flow
        if c.blocked:
            continue
        if c.column == "review" and f.reviewer and f.reviewer[0] == actor:
            reviews.append((c, f"review ({f.reviewer[1]})"))
        elif c.column == "in_progress" and f.dev == actor and f.rework:
            rework.append((c, f"rework (round {f.round})"))
        elif c.column == "ready" and f.dev in ("", actor):
            sprint.append((c, "start"))
        elif backlog and c.column == "backlog" and f.dev in ("", actor):
            later.append((c, "start (backlog)"))
    sprint.sort(key=lambda x: x[0].sprint_pos)
    later.sort(key=lambda x: (PRIORITY_RANK.get(x[0].ticket.priority, 9), x[0].ticket.id))
    if actor_kind == "agent":
        # An agent only reviews or reworks what it was given; new work is
        # handed out by a person (assign), so unassigned sprint work is
        # theirs only once assigned.
        sprint = [x for x in sprint if x[0].flow.dev == actor]
        later = [x for x in later if x[0].flow.dev == actor]
    return rework + reviews + sprint + later
