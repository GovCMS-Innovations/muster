# muster

muster is a command-line kanban for work done by people and AI agents
together. It reads the tickets each project already keeps in its own repo,
puts them on one board, and records who was asked to do what, who reviewed it
and who approved it.

It answers three questions:

- **Where is everything up to?** `muster board` shows every project's tickets
  in five columns.
- **What should this person or agent pick up next?** `muster next --for claude`
  gives returned work first, then reviews waiting on them, then the sprint in
  order.
- **Was this change checked, reviewed and agreed before it went in?**
  `muster verify` says yes or no for one commit.

muster does not run agents or judge their work. It keeps the queue and the
record, so that a person always decides who does what and a person signs off
at the end.

## How it works

| What | Where it lives |
|---|---|
| The work: title, problem, acceptance, dependencies, status | A Markdown ticket file in the project's own repo |
| The workflow: sprint order, who is assigned, review steps, handoffs, notes | Your workspace, a directory outside every project |
| Receipts: checks passed, review done, a person's OK, each tied to one change | Your workspace |

A ticket lives in the repo so that an agent working in a copy of the repo can
read it and mark it done in the same commit as the work. The workflow lives
outside the repo so that assigning or reordering work never needs a commit in
someone else's project.

Everyone who acts is an actor. People are handles such as `sam`. Agents are
model families such as `claude` or `codex`, and an agent always acts for a
person: every event records who did it and on whose behalf.

## Install

muster needs Python 3.11 or newer, PyYAML and git.

```bash
git clone https://github.com/GovCMS-Innovations/muster.git
cd muster
python3 -m pip install .          # installs the `muster` command
```

With Nix, `nix run . -- board` runs it without installing, and `nix develop`
gives a shell with the test tools. From a checkout, `python3 -m muster` works
in place of `muster`.

## Quick start

Create your workspace. `--me` is your handle.

```bash
muster init --me sam
```

That writes `~/.local/share/muster/muster.toml` (set `MUSTER_HOME` to put it
elsewhere) with you, two agents and a default review chain. Add a project to
it:

```toml
[projects.website]
repo = "~/code/website"       # a git repo
tickets = "tickets"           # where its tickets are, relative to the repo
prefix = "WEB"                # `muster new` claims WEB1, WEB2, ...
```

Then take one ticket all the way through:

```bash
muster new -p website "Add a search page"   # writes and commits tickets/WEB1-add-a-search-page.md
muster sprint open sprint-1
muster sprint add WEB1                      # queue it
muster assign WEB1 --dev claude             # claude builds; the default chain reviews
muster next --for claude                    # start  website:WEB1  Add a search page
muster start WEB1 --as claude
muster submit WEB1 --as claude              # waiting on codex:code
muster pass WEB1 --as codex                 # next: sam:approve
muster pass WEB1                            # approved; set its ticket file to done
muster board
```

The card stays in `review` until the ticket file itself says `status: done`.
Approval and the repo have to agree before a ticket counts as done, and
`muster lint` reports any ticket where they don't.

## Tickets

A native ticket is `tickets/<ID>-<slug>.md` with YAML front matter:

```markdown
---
id: WEB1
title: "Add a search page"
type: story
status: todo            # todo, in_progress, review or done
priority: medium        # critical, high, medium or low
labels: []
depends_on: []          # ids that must be done first
---

## Problem

## Acceptance

- [ ]
```

`muster new` claims the next id after every id in the working tree and on
every branch, so two sessions can't take the same number.

A project that already keeps tickets another way can be read with a format of
its own: a `[formats.NAME]` entry in `muster.toml` naming a reader function.
See [Formats](docs/design.md#formats).

## Day to day

```bash
muster board [-p PROJECT] [-c review]       # where everything is up to
muster next [--for ACTOR]                   # what to pick up, best first
muster show WEB1                            # one ticket and its workflow
muster log WEB1                             # everything that happened to it
muster sprint open NAME | add REF... | remove REF... | show
muster assign WEB1 --dev claude --review codex:code,sam:approve
muster start | submit | pass WEB1 [--as ACTOR] [--note TEXT]
muster return WEB1 --as codex --note "P1: ..."   # send it back to the dev
muster note WEB1 TEXT | block WEB1 REASON | unblock WEB1
muster lint                                 # tickets that are malformed or disagree with the board
muster projects
```

A ticket reference is `PROJECT:ID`, or the bare id when only one project has
it. `--as` says which actor did the step; the default is you. Every command
takes `--json`, so a script or a model can drive muster and read the result.

## Review chain

`assign` gives a ticket a dev and an ordered list of review steps. Each step
is an actor and a kind:

- `code`: reads the diff. An agent or a developer.
- `content`: reads the ticket, its acceptance and the outcome, not the diff.
  For reviewers who aren't developers.
- `approve`: signs it off.

`submit` hands the ticket to the first step, each `pass` moves it along, and
`return` sends it back to the dev with a note and starts the next round. A dev
can't be one of its own reviewers. The default chain is `[workflow] review`
in `muster.toml`.

## Receipts for a change

For a change that goes straight to a shared branch, muster can keep three
things on record, each tied to the exact diff:

```bash
muster check -p website             # run the project's checks on HEAD and record the result
muster review -p website --by codex --dev claude --title "Search page"
muster ok -p website                # a person agrees, after the review
muster verify -p website            # exit 0 only when all three are on record
```

Set the project's `base` (the branch changes go to) and `ci` (the checks
command) in `muster.toml`. `verify` is meant for a pre-push hook.

`muster review` runs a reviewing agent on the committed diff, keeps its report
and records a review receipt. The reviewer must be a different model family
from the one that wrote the change: use `--by claude --dev codex` for work
written by Codex. The chosen CLI (`codex` or `claude`) must be installed and
signed in; muster uses its default model.

- A review with P0 or P1 findings blocks. A failed, incomplete, denied or
  unreadable review produces no receipt.
- A receipt survives a clean rebase and stops counting as soon as the change
  itself is edited.
- Claude reviews use file-reading tools only: no shell, edits, hooks or MCP
  servers. Muster keeps Claude's structured result beside the report and
  validates both. The review does not run tests; `muster check` does.
- Use `-C /path/to/worktree` to review a clean worktree without unrelated
  uncommitted work.

Receipts make the steps visible and cheap to check. They can't stop someone
with shell access from recording one that isn't true, or from pushing with
`--no-verify`.

## More than one workspace

A workspace belongs to one person. Its log is append-only, and
`muster merge FILE` takes in another workspace's events. Merging the same
file twice changes nothing, and every machine that has the same events shows
the same board.

## Optional Drover review capture

For synthetic pilot work only. Install the matching Drover package in the
same Python environment and start a local receiver for the project on
127.0.0.1 port 8787. In the relevant project table in muster.toml add the collector path.

```toml
drover_token = "~/drover-example/supplier.token"
```

Keep that collector credential outside the checkout. Use the same project
name on both sides. With this setting every `muster review` registers a new
attempt before starting the reviewer. Use `--ticket` to identify the
deliverable. Without a ticket the project name is used. The reviewed commit
identifies the revision. A registration failure prevents launch.

Muster automatically submits the review title, base and patch identifiers,
ticket, workspace, reviewer output and selected receipt metadata. Review
text can contain private material. This pilot captures only the request and
report visible to Muster, without scanning session history or sending the
diff, command line, stderr or other workspace events. A failed reviewer leaves
an interrupted attempt. A completed review with findings keeps those findings.

Local receipts remain valid independently of delivery. On a submission error
Muster returns status 2. Retry a saved bundle with the original collector
credential and project. Replace ATTEMPT with the ID in the error message.

```sh
python3 -m drover submit website "${XDG_CACHE_HOME:-$HOME/.cache}/muster/drover/ATTEMPT.json" --token ~/drover-example/supplier.token
```

Protect the cached file and remove it after verified delivery. Omit the
setting to keep reviews entirely local. This feature does not change
`muster check`, approval or merge rules.

## Status

Version 0.1.0, in daily use by its author and still changing. What is planned
is in [tickets/](tickets), and `muster board -p muster` shows it. The design
and its reasons are in [docs/design.md](docs/design.md).

## Develop

```bash
nix develop            # or any Python 3.11+ with pyyaml and pytest
python3 -m pytest
```

## Licence

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Anyone,
vendors included, can use muster, change it and ship it in their own products.
