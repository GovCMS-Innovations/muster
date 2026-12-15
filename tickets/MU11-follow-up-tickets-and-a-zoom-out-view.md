---
id: MU11
title: "Follow-up tickets and a zoom-out view"
type: story
status: todo
priority: high
labels: ["scope", "observability"]
depends_on: ["MU1"]
---

## Problem

Agents often find loose ends, defects and things the acceptance criteria couldn't foresee, and that work is worth doing. But nothing records where it came from, so one task blends into the next, days go down a rabbit hole, and it is no longer clear which session was working on what or how far the original plan has moved.

## Acceptance

- [ ] A native ticket can carry `spawned_from: <ref>`; `muster new --from REF` sets it, and lint rejects a ref that doesn't exist
- [ ] Small additions done inside a ticket are recorded with `muster note REF --scope "what was added and why"`, kept apart from ordinary notes in `muster log`
- [ ] An agent may start a ticket it spawned itself only one level below a ticket a person assigned; anything deeper waits in backlog for a person to assign
- [ ] `muster tree [REF | --sprint NAME]` shows each planned ticket with what was spawned from it, and done against open for both planned and spawned work
- [ ] The tree marks a ticket whose descendants or scope notes keep growing with no submit, so a rabbit hole shows as a shape
- [ ] `--json` on all of it, so the local model can summarise progress from structure, not from terminal output
