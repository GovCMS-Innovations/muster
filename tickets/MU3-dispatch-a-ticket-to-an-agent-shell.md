---
id: MU3
title: "Dispatch a ticket to an agent shell"
type: story
status: review
priority: high
labels: ["dispatch", "openshell"]
depends_on: ["MU1"]
---

## Problem

Starting work on a ticket means starting a sandbox, naming a branch and pasting the ticket in by hand, and muster never hears about it.

## Acceptance

- [x] `muster dispatch REF` starts the agent's launcher on branch `ticket/<ID>` with the ticket and its review notes as the first prompt
- [x] It records `start` with the task name, so the card shows what has it
- [x] The prompt tells the agent to set the ticket's status to review in the same commit as the finished work
- [ ] Needs a prompt option on `agent start` in nixos-config (agent.sh), reviewed there separately

## Notes

The launcher is a command each workspace names under `[agents.NAME] dispatch`,
not `agent start` itself, so muster works with any way of running an agent.
The launcher runs in the foreground and names its own sandbox, so muster
can't learn that name: the card shows the branch unless `--task` says
otherwise. Until `agent start` takes a prompt and a name, a small wrapper
script is the launcher.
