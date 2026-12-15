"""Reading tickets out of project repos.

A format is a reader: `read(project_name, path, root)` is called for every
.md file under a project's tickets directory and returns a Ticket, or None
for a file that is not a ticket. A ticket comes out with a canonical
status: todo, in_progress, review, done or unknown.

native is built in: tickets/<ID>-<slug>.md with YAML front matter. Strict:
an unknown status or a missing id is a lint error, not a guess.

A project that already keeps tickets some other way gets a reader of its
own, named in the workspace's muster.toml (see config.py) and added here
with `register`. Ticket, FRONT, norm_priority and as_list are there for
readers to use.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

STATUSES = ("todo", "in_progress", "review", "done")
PRIORITIES = ("critical", "high", "medium", "low")


@dataclass
class Ticket:
    project: str
    id: str
    title: str
    path: Path
    status: str = "todo"
    status_note: str = ""
    type: str = ""
    priority: str = ""
    labels: list = field(default_factory=list)
    depends_on: list = field(default_factory=list)
    group: str = ""
    problems: list = field(default_factory=list)

    @property
    def key(self):
        return f"{self.project}:{self.id}"


def norm_priority(raw):
    p = (raw or "").strip().lower()
    for name in PRIORITIES:
        if p.startswith(name):
            return name
    return ""


def as_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return [str(v).strip() for v in value if str(v).strip()]


# ---------------------------------------------------------------- native

FRONT = re.compile(r"\A---\n(.*?)\n---\n?", re.S)
# A ticket file starts with its id: MU3-..., P12a-..., EC2-B-...
ID_PREFIX = re.compile(r"^([A-Z]+\d+[a-z]?(?:-[A-Z0-9]+)?)")
NATIVE_STATUS = {"todo": "todo", "in_progress": "in_progress", "in progress": "in_progress",
                 "review": "review", "done": "done"}


def read_native(project, path, root=None):
    if not ID_PREFIX.match(path.name):
        return None  # not a ticket file (a README, notes)
    text = path.read_text()
    m = FRONT.match(text)
    stem_id = path.name.split("-", 1)[0]
    if not m:
        return Ticket(project, stem_id, path.stem, path, status="unknown",
                      problems=["no YAML front matter"])
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        return Ticket(project, stem_id, path.stem, path, status="unknown",
                      problems=[f"front matter is not YAML: {e}"])
    problems = []
    tid = str(meta.get("id") or "")
    if tid != stem_id:
        problems.append(f"id '{tid}' does not match the filename prefix '{stem_id}'")
    raw = str(meta.get("status") or "").strip().lower()
    status = NATIVE_STATUS.get(raw, "unknown")
    if status == "unknown":
        problems.append(f"status '{raw}' is not one of {', '.join(STATUSES)}")
    return Ticket(project, tid or stem_id, str(meta.get("title") or path.stem), path,
                  status=status, status_note=str(meta.get("note") or ""),
                  type=str(meta.get("type") or "").lower(),
                  priority=norm_priority(str(meta.get("priority") or "")),
                  labels=as_list(meta.get("labels")), depends_on=as_list(meta.get("depends_on")),
                  group=str(meta.get("epic") or ""), problems=problems)


NATIVE_TEMPLATE = """---
id: {id}
title: {title_yaml}
type: {type}
status: todo
priority: {priority}
labels: []
depends_on: []
---

## Problem

## Acceptance

- [ ]
"""


# ---------------------------------------------------------------- loading

READERS = {"native": read_native}


def register(name, reader):
    """Add a format: reader(project_name, path, root) -> Ticket or None."""
    READERS[name] = reader


def load(project):
    """All tickets of one registered project (a config.Project)."""
    root = project.tickets_dir
    if not root.is_dir():
        return []
    read = READERS[project.format]
    out = []
    for path in sorted(root.rglob("*.md")):
        t = read(project.name, path, root)
        if t:
            out.append(t)
    return out
