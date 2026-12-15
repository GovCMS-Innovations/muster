---
id: MU7
title: "Sprint runner"
type: story
status: todo
priority: medium
labels: ["dispatch", "automation"]
depends_on: ["MU2", "MU5"]
---

## Problem

With tickets queued and assigned, someone still has to start each one as a slot frees up.

## Acceptance

- [ ] `muster run` keeps up to the OpenShell limit of shells busy from `muster next` for each assigned agent
- [ ] It never starts unassigned work; a person assigns, the runner only dispatches
- [ ] It stops cleanly, and everything it did is in the event log
