"""The workspace: who you are, your projects, the people and agents.

A workspace is a directory ($MUSTER_HOME, default ~/.local/share/muster)
holding muster.toml and events.jsonl. It belongs to one person: their
projects, their view of the team. It can be a git repo of its own for
history. The muster tool repo holds no one's state.

muster.toml:

    me = "poss"                 # this workspace's person; MUSTER_USER overrides
    instance = "poss-desktop"   # this machine, stamped on every event

    [people.poss]
    roles = ["dev", "review", "approve"]

    [people.sam]                # a non-dev reviewer
    roles = ["content", "approve"]

    [agents.claude]             # an agent family; it always runs for a person
    roles = ["dev", "review"]
    # `muster dispatch` runs this to start the agent on a ticket. It fills in
    # {repo}, {branch}, {task}, {ticket}, {project}, {prompt_file} and {prompt}.
    dispatch = ["start-agent", "{repo}", "--branch", "{branch}", "--prompt-file", "{prompt_file}"]

    [agents.codex]
    roles = ["review", "dev"]

    [projects.website]
    repo = "~/code/website"
    tickets = "docs/tickets"
    format = "native"
    prefix = "WEB"
    base = "origin/dev"                 # receipts: the branch changes go to
    ci = "scripts/ci-local.sh"          # receipts: `muster check` runs this
    # review = [...]                    # receipts: default is codex review --base {base}
    test_plan = "assurance/snapshot.json"   # a Rouseabout snapshot (see testplan.py)

    [projects.muster]
    repo = "~/code/muster"
    tickets = "tickets"
    format = "native"
    prefix = "MU"

    [formats.legacy]            # a ticket format of your own (see formats.py)
    reader = "legacy_tickets:read"      # module:function
    path = "~/code/legacy-tickets"      # where the module is, unless installed

    [projects.archive]
    repo = "~/code/archive"
    tickets = "docs/tickets"
    format = "legacy"

    [workflow]                  # default review chain for new assignments
    review = ["codex:code", "poss:approve"]

People are handles. Names, emails and anything else personal stay out of
tickets, which may be public.
"""

import importlib
import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import formats

REVIEW_KINDS = ("code", "content", "approve")


class ConfigError(Exception):
    pass


@dataclass
class Project:
    name: str
    repo: Path
    tickets_dir: Path
    format: str
    prefix: str = ""
    remote: str = ""
    base: str = "origin/dev"        # what receipts diff against
    ci: list = field(default_factory=list)       # the local checks command
    review: list = field(default_factory=list)   # the review command; {base} is filled in
    drover_token: str = ""
    test_plan: str = ""             # a Rouseabout snapshot, when the project has a test plan


@dataclass
class Actor:
    id: str
    kind: str          # "human" or "agent"
    roles: list = field(default_factory=list)
    dispatch: list = field(default_factory=list)   # agents: the command that starts one on a ticket


@dataclass
class Workspace:
    home: Path
    me: str
    instance: str
    people: dict
    agents: dict
    projects: dict
    review_chain: list

    @property
    def events_path(self):
        return self.home / "events.jsonl"

    def actor(self, actor_id):
        if actor_id in self.people:
            return self.people[actor_id]
        if actor_id in self.agents:
            return self.agents[actor_id]
        raise ConfigError(f"no person or agent '{actor_id}'; "
                          f"people: {', '.join(self.people)}; agents: {', '.join(self.agents)}")


def home():
    return Path(os.environ.get("MUSTER_HOME",
                               Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "muster"))


def parse_step(text, ws):
    """'codex:code' -> ('codex', 'code'). A bare id gets its default kind:
    code for agents, approve for people."""
    actor_id, _, kind = text.partition(":")
    actor = ws.actor(actor_id)
    kind = kind or ("code" if actor.kind == "agent" else "approve")
    if kind not in REVIEW_KINDS:
        raise ConfigError(f"review kind '{kind}' is not one of {', '.join(REVIEW_KINDS)}")
    return actor_id, kind


def _cmd(v):
    """A command as a list; a string is split on spaces."""
    if v is None:
        return []
    return list(v) if isinstance(v, list) else v.split()


def _register_formats(raw):
    """[formats.NAME] entries: import each reader and add it to formats."""
    for name, f in raw.items():
        if name == "native":
            raise ConfigError("format 'native' is built in and can't be replaced")
        module, _, func = str(f.get("reader", "")).partition(":")
        if not module or not func:
            raise ConfigError(f"format {name}: reader must be 'module:function'")
        if f.get("path"):
            where = os.path.expanduser(f["path"])
            if where not in sys.path:
                sys.path.append(where)
        try:
            reader = getattr(importlib.import_module(module), func)
        except Exception as e:
            raise ConfigError(f"format {name}: can't load {module}:{func}: "
                              f"{type(e).__name__}: {e}") from e
        if not callable(reader):
            raise ConfigError(f"format {name}: {module}:{func} is not a function")
        formats.register(name, reader)


def load(path=None):
    h = Path(path) if path else home()
    f = h / "muster.toml"
    if not f.exists():
        raise ConfigError(f"no workspace at {h}; run `muster init`")
    raw = tomllib.loads(f.read_text())
    people = {k: Actor(k, "human", list(v.get("roles", []))) for k, v in raw.get("people", {}).items()}
    agents = {k: Actor(k, "agent", list(v.get("roles", [])), _cmd(v.get("dispatch")))
              for k, v in raw.get("agents", {}).items()}
    clash = set(people) & set(agents)
    if clash:
        raise ConfigError(f"{', '.join(sorted(clash))} is both a person and an agent")
    _register_formats(raw.get("formats", {}))
    projects = {}
    for name, p in raw.get("projects", {}).items():
        repo = Path(os.path.expanduser(p["repo"]))
        fmt = p.get("format", "native")
        if fmt not in formats.READERS:
            raise ConfigError(f"project {name}: unknown format '{fmt}'; "
                              f"add a [formats.{fmt}] entry to {f}")
        projects[name] = Project(name, repo, repo / p.get("tickets", "tickets"), fmt,
                                 p.get("prefix", ""), p.get("remote", ""),
                                 p.get("base", "origin/dev"), _cmd(p.get("ci")),
                                 _cmd(p.get("review")), p.get("drover_token", ""),
                                 str(p.get("test_plan", "")))
    me = os.environ.get("MUSTER_USER") or raw.get("me", "")
    if me not in people:
        raise ConfigError(f"me = '{me}' is not in [people]; set it in {f} or MUSTER_USER")
    ws = Workspace(h, me, raw.get("instance") or os.uname().nodename, people, agents, projects, [])
    ws.review_chain = [parse_step(s, ws) for s in raw.get("workflow", {}).get("review", [])]
    return ws


STARTER = """# muster workspace. See muster/config.py for every key.
me = "{me}"
instance = "{instance}"

[people.{me}]
roles = ["dev", "review", "approve"]

[agents.claude]
roles = ["dev", "review"]

[agents.codex]
roles = ["review", "dev"]

[workflow]
review = ["codex:code", "{me}:approve"]
"""

MUSTER_PROJECT = """
[projects.muster]
repo = "{tool}"
tickets = "tickets"
format = "native"
prefix = "MU"
"""
