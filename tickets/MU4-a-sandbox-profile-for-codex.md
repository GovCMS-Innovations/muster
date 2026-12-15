---
id: MU4
title: "A sandbox profile for Codex"
type: story
status: todo
priority: high
labels: ["openshell", "codex"]
depends_on: []
---

## Problem

Codex runs on the host with only its own read-only sandbox setting. Before it does dev work or reviews unattended it needs the same OpenShell isolation Claude has.

## Acceptance

- [ ] An OpenShell provider and policy for Codex in nixos-config, like the Claude one
- [ ] `agent start --agent codex <repo>` runs Codex in a sandbox; collection and verification unchanged
- [ ] codex-review can run inside that sandbox instead of on the host

## Running a project's tests inside the sandbox (found 2026-12-11)

Moving the review in is also what lets Codex run the tests it reviews. On the
host it cannot: in its own sandbox rootless podman fails (no-new-privileges
forbids the setuid `newuidmap`, and `/run/user/1000/libpod` is read-only), and
with `network_access=false` it cannot open a local listening socket either, so
nothing needing Postgres or a browser runs. Reaching the host's podman socket
from that sandbox does work with network access on, but the socket is the
whole user account, so it was not taken.

An OpenShell sandbox cannot start containers either (network mode none, no
podman inside), so the tests have to run in place, with their tools in the
image. One project now has that runner: a script starts Postgres as a process
from a temporary folder and runs the whole suite, Chrome e2e included (1,406
tests, about 30 s). Its local CI script picks it when there is no container
engine and the tools it needs are on PATH.

- [ ] The agent image (`tools` in nixos-config `hosts/desktop/openshell.nix`) carries `postgresql_15`, `poppler-utils` and `chromium`, with `PUPPETEER_EXECUTABLE_PATH` set to that chromium (a flake change: nixagent's or Poss's)
- [ ] The repo's packages: the sandbox gets a git bundle with no `node_modules`, so `npm ci` needs registry.npmjs.org approved in the policy, or the packages arrive another way
- [ ] Before Codex runs workloads in there, the check `openshell.nix` itself marks untested: a sandbox cannot reach the gateway API
- [ ] muster's codex reviewer runs through `agent start --agent codex` and collects the review from `/sandbox/artifacts`; `still_here`'s guarantee (the reviewed commit is unchanged) holds because the sandbox works on a copy
