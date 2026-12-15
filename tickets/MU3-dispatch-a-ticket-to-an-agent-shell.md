---
id: MU3
title: "Dispatch a ticket to an agent shell"
type: story
status: todo
priority: high
labels: ["dispatch", "openshell"]
depends_on: ["MU1"]
---

## Problem

Starting work on a ticket means starting a sandbox, naming a branch and pasting the ticket in by hand, and muster never hears about it.

## Acceptance

- [ ] `muster dispatch REF` starts `agent start <repo> --branch ticket/<ID>` with the ticket and its review notes as the first prompt
- [ ] It records `start` with the task name, so the card shows which sandbox has it
- [ ] The prompt tells the agent to set the ticket's status to review in the same commit as the finished work
- [ ] Needs a prompt option on `agent start` in nixos-config (agent.sh), reviewed there separately
