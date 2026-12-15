---
id: MU5
title: "Automate the code review step"
type: story
status: todo
priority: high
labels: ["review", "automation"]
depends_on: ["MU3", "MU4"]
---

## Problem

Moving a ticket from dev to review to the next reviewer is still done by hand: noticing a task is awaiting review, running codex-review, reading it, then passing or returning.

## Acceptance

- [ ] When a dispatched task reaches awaiting-review, muster submits the ticket
- [ ] An agent code step runs the review (codex-review on the ticket branch) and attaches the review file to the ticket
- [ ] Any P0 or P1 finding returns the ticket to its dev with the findings as the note; otherwise the step passes
- [ ] Human steps are never automated; they show in `muster next --for <person>`
