"""The event log and the workflow state replayed from it.

Every change is one JSON line in events.jsonl:

    {"id": ..., "ts": ..., "instance": "poss-desktop",
     "by": "codex", "for": "poss", "op": "pass", "ticket": "muster:MU3", ...}

`by` is the actor that did it (a person or an agent) and `for` is the
person accountable: an agent always acts for someone. Events are never
edited. Ids are unique across machines, so merging two workspaces' logs is
a union of events, and replaying them in (ts, id) order gives the same
state everywhere; that is what sync builds on.

A ticket's workflow (who and when) lives here. What the work is, and the
status the author gave it, stay in the ticket file in the project repo.
"""

import json
import os
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

OPS = ("sprint_open", "sprint_add", "sprint_remove", "assign", "start", "submit",
       "pass", "return", "note", "block", "unblock", "receipt")


def new_event(ws, op, by=None, ticket=None, **data):
    assert op in OPS, op
    by = by or ws.me
    actor = ws.actor(by)
    on_behalf = data.pop("for_", None) or (by if actor.kind == "human" else ws.me)
    ev = {"id": f"{time.time_ns():016x}-{secrets.token_hex(4)}",
          "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
          "instance": ws.instance, "by": by, "for": on_behalf, "op": op}
    if ticket:
        ev["ticket"] = ticket
    # An empty list is kept: assign --review '' means "no review steps".
    ev.update({k: v for k, v in data.items() if v is not None and v != ""})
    return ev


def read(path):
    if not path.exists():
        return []
    events = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if line.strip():
            try:
                events.append(json.loads(line))
            except ValueError as e:
                raise ValueError(f"{path}:{n}: not JSON: {e}") from None
    return sorted(events, key=lambda e: (e["ts"], e["id"]))


def append(path, ev):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(ev, sort_keys=True) + "\n")
        f.flush()
        os.fsync(f.fileno())


def merge(path, other_events):
    """Add the events this log lacks. Returns how many were new."""
    have = {e["id"] for e in read(path)}
    new = [e for e in other_events if e["id"] not in have]
    for e in sorted(new, key=lambda e: (e["ts"], e["id"])):
        append(path, e)
    return len(new)


@dataclass
class Flow:
    """One ticket's workflow."""
    owner: str = ""             # the accountable person
    dev: str = ""               # who does the work: a person or an agent
    review: list = field(default_factory=list)   # [[actor, kind], ...]
    stage: str = "unassigned"   # unassigned, assigned, dev, review, approved
    step: int = 0               # index into review while in review
    round: int = 1              # goes up each time review returns the work
    rework: bool = False        # returned and not yet picked up again
    task: str = ""              # agent task (agent list) doing the dev work
    blocked: str = ""
    notes: list = field(default_factory=list)    # [(ts, by, text)]
    last: dict = field(default_factory=dict)     # the latest event

    @property
    def reviewer(self):
        if self.stage == "review" and self.step < len(self.review):
            return self.review[self.step]
        return None


@dataclass
class State:
    flows: dict = field(default_factory=dict)    # ticket key -> Flow
    sprints: dict = field(default_factory=dict)  # name -> [ticket keys], in order
    active_sprint: str = ""


def replay(events):
    s = State()
    for e in events:
        op, key = e["op"], e.get("ticket")
        if op == "sprint_open":
            s.active_sprint = e["sprint"]
            s.sprints.setdefault(e["sprint"], [])
            continue
        if op == "sprint_add":
            q = s.sprints.setdefault(e["sprint"], [])
            if key in q:
                q.remove(key)
            q.insert(e["pos"] if isinstance(e.get("pos"), int) else len(q), key)
            continue
        if op == "receipt":
            # Receipts belong to a change, not a ticket's workflow (receipts.py).
            continue
        if op == "sprint_remove":
            q = s.sprints.get(e["sprint"], [])
            if key in q:
                q.remove(key)
            continue
        f = s.flows.setdefault(key, Flow())
        f.last = e
        text = e.get("note")
        if op == "assign":
            f.owner = e.get("owner", f.owner)
            f.dev = e.get("dev", f.dev)
            f.review = e.get("review", f.review)
            if f.stage == "unassigned":
                f.stage = "assigned"
        elif op == "start":
            f.dev = e["by"]
            f.task = e.get("task", "")
            f.stage = "dev"
            f.rework = False
        elif op == "submit":
            f.stage, f.step = ("review", 0) if f.review else ("approved", 0)
            f.rework = False
        elif op == "pass":
            f.step += 1
            if f.step >= len(f.review):
                f.stage = "approved"
        elif op == "return":
            f.stage, f.step = "dev", 0
            f.round += 1
            f.rework = True
        elif op == "block":
            f.blocked = e.get("reason", "blocked")
        elif op == "unblock":
            f.blocked = ""
        if text or op == "note":
            f.notes.append((e["ts"], e["by"], text or e.get("text", "")))
    return s
