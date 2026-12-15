---
id: MU2
title: "Drive muster from ask"
type: story
status: todo
priority: high
labels: ["ask", "local-model"]
depends_on: ["MU1"]
---

## Problem

The point of the local model is that Poss can say "queue the dispatch work for this sprint and give it to claude" instead of remembering commands. ask's menu has no muster tools yet.

## Acceptance

- [ ] Read tools in ask's menu: board, next, show, sprint show, log
- [ ] Change tools that ask first: sprint add/remove, assign, note, block, start, submit, pass, return
- [ ] Ticket refs are checked against `muster board --json` before anything runs
- [ ] Phrasings for the new tools added to ask's eval.json; gemma4 scores at least as well as on the existing ones
