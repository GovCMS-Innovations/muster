# muster design

muster is a kanban across projects. Each project keeps its tickets in its own
repo; muster reads them, adds the workflow (sprint, assignments, review steps,
handoffs) and answers "where is everything up to" and "what should this person
or agent pick up next". A local model drives it through `ask`, people use the
CLI, and agents in their shells are handed work by it.

## What lives where

| What | Where | Written by |
|---|---|---|
| What the work is: title, problem, acceptance, dependencies, the author's status | the ticket file, in the project's repo | whoever does the work, in the same commit as the work |
| Who and when: sprint order, owner, dev, review chain, handoffs, notes, blocks | the workspace's `events.jsonl` | `muster` commands, from a person, `ask` or an automation |
| What is true right now: sandbox state, branch heads, PR and CI state | read live, never stored | nobody (planned, MU6) |

Keeping the ticket in the repo means a sandboxed agent, which only gets a copy
of the repo, can read its ticket and mark it done in the commit that does the
work, so a reviewer sees both together. Keeping the workflow outside the repo
means assigning or reordering never needs a commit in someone else's project.

## Columns

`backlog`, `ready` (in the active sprint), `in_progress`, `review`, `done`.

A ticket with workflow events takes its column from them: `start` puts it in
progress, `submit` in review, the last `pass` approves it. A ticket without any
(a project that never uses muster's workflow) takes its column from the file's status, so
every project shows where it is from the first run.

Approval doesn't move a card to done on its own: the ticket file has to say
done as well, and until it does the card stays in review saying so. That keeps
the repo and the board from disagreeing quietly; `muster lint` reports any
ticket where they do.

## People and agents

Everyone who acts is an actor, defined in the workspace's `muster.toml`:

- **People** (`[people.<handle>]`): devs, reviewers who aren't devs, approvers.
  Only a person can own a ticket, since the owner is accountable for it.
- **Agents** (`[agents.<family>]`): claude, codex, any other model family.
  An agent always acts *for* a person: every event records `by` (who did it)
  and `for` (on whose behalf), so the human behind each step is never lost.

People are handles. Names and emails stay out of tickets and events, because
tickets may be public.

## Review chain

`assign` gives a ticket a dev and an ordered review chain of steps, each an
actor and a kind:

- `code`: reads the diff. An agent or a dev.
- `content`: reads the ticket, its acceptance and the outcome, not the diff.
  For reviewers who aren't devs.
- `approve`: signs it off.

The default chain comes from `[workflow] review`, for example
`["codex:code", "poss:approve"]`. `submit` hands the ticket to the first step;
each `pass` moves it along; `return` (with a note saying what to change) sends
it back to the dev and starts the next round. A dev can't be one of its own
reviewers, so claude's work is never only reviewed by claude.

`muster next --for <actor>` gives, in order: work returned to them, reviews
waiting on them, then the sprint in its order. Blocked tickets (an open
dependency or an explicit block) are left out. An agent only gets new work
that was assigned to it; deciding who does what stays with a person.

## Dispatch

`muster dispatch REF` is `start` plus a launch. Under the workspace lock it
checks the ticket can be started by that agent, writes the prompt (the ticket,
the notes from earlier rounds, the test plan's results) and records `start`
with the task and branch. Then it releases the lock and runs the agent's
`dispatch` command with the terminal attached, since a session can last hours.
A launcher that fails leaves the `start` on record with a note after it: the
agent may have got part of the way, and hiding the attempt would be worse.

muster names the branch and the task. It doesn't create the branch or the
sandbox; the launcher does, because isolation is the workspace's choice.
Deciding who is dispatched stays with a person: dispatch only goes to the
ticket's dev, or to the agent named with `--to`.

## Test plans

A test plan is Rouseabout's: requirements, planned checks, executions against
a revision, assessments, findings and retests. muster doesn't keep any of
that. A project names its Rouseabout snapshot in `test_plan`, and muster asks
one question of it: what does the plan say about this commit?

Rouseabout answers when it is installed (`Ledger.from_snapshot(...).coverage`
for the commit). Otherwise muster reads the coverage cached in the snapshot,
and only if it was worked out for the same commit. The answer is shown by
`muster tests` and `muster verify`, given to the reviewer and kept on the
review receipt. It is not a receipt and it gates nothing: who must test what
before release is a project's rule, and belongs with Rouseabout and Drover.

## Workspaces and sync

A workspace (`$MUSTER_HOME`, default `~/.local/share/muster`) belongs to one
person: their projects, their events. The tool repo holds no one's state.

Events have ids that are unique across machines and are never edited, so two
workspaces' logs merge by union (`muster merge`), and replaying them in
`(ts, id)` order gives the same state on every machine. Merging the same file
twice changes nothing. That is the basis for:

- **Team workspaces** (MU8): devs and reviewers exchange events for the
  projects they share, and only those.
- **Team board sync** (MU9): a project that names a `remote` pushes and pulls
  its events to the board its team already uses. That board needs somewhere to
  keep them, recorded under each person's own sign-in; that's a change in the
  project, not in muster.

## Formats

**native**: `tickets/<ID>-<slug>.md` with YAML front matter. Strict: an unknown
status or an id that doesn't match the filename is a lint error, not a guess.
`muster new` claims the next id after every id in the working tree and on every
branch, then commits only the new stub, so two sessions can't take the same
number, as hand-numbered tickets do.

**Your own**: a project that already keeps tickets another way gets a reader,
a function `read(project_name, path, root)` that muster calls for every `.md`
file under the project's tickets directory. It returns a `muster.formats.Ticket`
with a status of todo, in_progress, review, done or unknown, or `None` for a
file that isn't a ticket. Problems it lists on the ticket show in `muster lint`.
The workspace names it:

```toml
[formats.legacy]
reader = "legacy_tickets:read"      # module:function
path = "~/code/legacy-tickets"      # where the module is, unless installed

[projects.archive]
repo = "~/code/archive"
tickets = "docs/tickets"
format = "legacy"
```

The reader runs as part of muster, with your account's access, so only name
code you trust. If the project has a board of its own, test the reader against
that board's parser so the two can't drift apart silently. `muster new` only
claims ids in native projects; others keep their own id tool.

## The local model

`ask` (in nixos-config) puts a local model in front of a fixed menu of
commands with checked arguments. muster is built for that: every command has
`--json`, refs are validated, and anything that changes state is a separate
event that can be read back in `muster log`. Testing showed gemma4 routes
commands well and reviews code badly, so the model maintains the board; it
doesn't judge the work.

## Roadmap

muster's own tickets are in `tickets/`; `muster board -p muster` shows them.
