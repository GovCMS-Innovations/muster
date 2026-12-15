---
id: MU9
title: "Sync a project's workflow with its team board"
type: story
status: todo
priority: medium
labels: ["sync"]
depends_on: ["MU8"]
---

## Problem

Some projects already have a board the whole team looks at. Review steps taken in muster should show there, and steps taken by colleagues there should come back, for the tickets both sides share.

## Acceptance

- [ ] The team board stores ticket workflow events with the person who made each one, from their own sign-in, not a shared key
- [ ] muster pushes and pulls events for projects that name a `remote`; private projects never leave the workspace
- [ ] Merging is the same union of events as MU8, so repeating a sync changes nothing
- [ ] The board's side is that project's own ticket and goes through its own review, since it touches auth
