---
id: MU8
title: "Team workspaces and non-dev reviewers"
type: story
status: todo
priority: medium
labels: ["team"]
depends_on: ["MU1"]
---

## Problem

Other devs and non-dev reviewers need their own workspaces, with a shared view of the people and the tickets they share, without anyone's private projects leaking.

## Acceptance

- [ ] A shared people registry a workspace can include
- [ ] Workspaces exchange events for shared projects only (git remote or file), using merge
- [ ] A content review view for non-dev reviewers: the ticket, its acceptance criteria and what changed in plain terms, not the diff
- [ ] People are handles only; no names or emails in tickets or events
