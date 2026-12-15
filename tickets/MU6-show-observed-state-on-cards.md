---
id: MU6
title: "Show observed state on cards"
type: story
status: todo
priority: medium
labels: ["observability"]
depends_on: ["MU1"]
---

## Problem

The board shows what was recorded, not what is true now: a sandbox may have died, a branch may have moved since its review, a PR may have merged.

## Acceptance

- [ ] Cards show the agent task state from agent's records
- [ ] A review is flagged stale when the branch head is newer than the commit reviewed
- [ ] PR state and CI shown when the project has a GitHub remote; nothing breaks without one
- [ ] Observed facts are read, never written to the event log
