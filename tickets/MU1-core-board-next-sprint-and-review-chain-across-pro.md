---
id: MU1
title: "Core: board, next, sprint and review chain across projects"
type: story
status: review
priority: high
labels: ["core"]
depends_on: []
---

## Problem

Each project keeps its tickets in its own repo, so nothing showed where every project was up to, what was queued, or whose turn a review was. A project's own board only covers that project.

## Acceptance

- [x] Tickets from native repos and repos with a format of their own on one board, columns backlog, ready, in_progress, review, done
- [x] Sprint queue with order; `muster next --for ACTOR` gives rework, then reviews, then sprint work, skipping blocked tickets
- [x] Review chain of people and agents with kinds code, content and approve; return sends work back and counts rounds
- [x] Every event records who did it and the person it was done for
- [x] A project's own format parses identically to that project's own board (statuses and dependencies), checked by a test
- [x] `muster new` claims an id that no branch already holds
