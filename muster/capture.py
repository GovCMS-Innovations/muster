"""Opt-in handoff of the review request and report to a local Drover pilot."""
import json
import os
import secrets
from contextlib import contextmanager
from http.client import HTTPException
from pathlib import Path

from . import receipts


@contextmanager
def review(project, workspace, args, change, output):
    result = {}
    if not project.drover_token:
        yield result
        return

    try:
        from drover.client import request, send_bundle
    except ImportError:
        raise receipts.ReceiptError("Install Drover before running a governed review") from None

    key = secrets.token_hex(16)
    result["id"] = key
    sha, patch, base = change
    start = {"id": key, "deliverable": args.ticket or project.name, "revision": sha,
             "by": args.by, "for": workspace.me, "purpose": "muster-review"}
    try:
        token = Path(project.drover_token).expanduser().read_text().strip()

        def call(action, data):
            return request("http://127.0.0.1:8787", token, project.name, action, data)

        if call("sessions", start).get("registered") != key:
            raise ValueError("No registration acknowledgement")
    except (ValueError, OSError, HTTPException) as exc:
        raise receipts.ReceiptError(f"Drover registration failed for {key}: {exc}") from None

    try:
        yield result
    finally:
        receipt = result.get("receipt")
        events = [{"channel": "review_request", "value": {
            "title": args.title or "", "base": base, "patch": patch,
            "workspace": workspace.instance, "ticket": args.ticket or ""}}]
        try:
            text = output.read_text(errors="replace") if output.exists() else ""
            if text.strip():
                events.append({"channel": "review_report", "value": text})
            if receipt:
                allowed = ("id", "op", "kind", "ts", "by", "for", "project", "ticket",
                           "sha", "merge_base", "patch", "result", "dev", "findings", "instance")
                events.append({"channel": "muster",
                               "value": {k: receipt[k] for k in allowed if k in receipt}})
            bundle = {"id": key, "events": events, "outcome": "completed" if receipt else "failed",
                      "gaps": [] if receipt else ["interrupted"]}
            pending = receipts.cache_dir("drover") / (key + ".json")
            with open(pending, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
                json.dump(bundle, f)
            response = send_bundle(call, bundle)
            if receipt and not response.get("receipt"):
                raise ValueError("No custody receipt")
            pending.unlink()

        except (ValueError, OSError, HTTPException) as exc:
            raise receipts.ReceiptError(f"Drover delivery failed for {key} ({exc}). "
                                        "Check the local receipt and retry the pending bundle.") from None
