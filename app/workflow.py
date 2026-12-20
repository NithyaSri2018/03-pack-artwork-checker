"""Approval workflow (rule 4) as a state machine derived ONLY from the event log.

  upload -> Design lead -> Brand manager -> Regulatory -> Quality -> Print vendor -> READY_TO_PRINT

* A rejection (comment required) sends the version back to design; that version is finished (REJECTED).
* A new upload is a new version and restarts at step 1. A version still in review is SUPERSEDED by it.
* The uploader of a version cannot approve it. Only the role whose turn it is may act.
* Only one version per artwork is READY_TO_PRINT: when a newer one becomes ready, the older one is SUPERSEDED.
* The tool never sets READY_TO_PRINT by itself; it needs all five human approvals.
"""
import json
from datetime import datetime
from typing import Dict, List

from fastapi import HTTPException

from .config import APPROVAL_STEPS, STEP_LABELS, UPLOAD_ROLES


def _t(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def replay(events: List[dict]) -> Dict[int, dict]:
    """Rebuild every version's state from its artwork's events (already ordered by seq)."""
    versions: Dict[int, dict] = {}
    for e in events:
        payload = json.loads(e["payload"]) if isinstance(e["payload"], str) else e["payload"]
        n = e["version"]
        actor = {"id": e["actor_id"], "name": e["actor_name"], "role": e["actor_role"]}
        if e["type"] == "UPLOADED":
            for v in versions.values():
                if v["status"] == "IN_REVIEW":
                    v["status"], v["superseded_by"] = "SUPERSEDED", n
            versions[n] = {
                "version": n, "uploaded_by": actor, "uploaded_at": e["ts"], "filename": payload["filename"],
                "file": payload["file"], "sha256": payload["sha256"], "check": payload["check"],
                "status": "IN_REVIEW", "approvals": [], "rejection": None, "superseded_by": None, "seq": e["seq"],
            }
        elif e["type"] in ("APPROVED", "REJECTED") and n in versions:
            v = versions[n]
            started = v["approvals"][-1]["at"] if v["approvals"] else v["uploaded_at"]
            step = payload["step"]
            rec = {"step": step, "label": STEP_LABELS[step], "by": actor, "at": e["ts"], "comment": payload.get("comment", ""),
                   "started_at": started, "duration_s": (_t(e["ts"]) - _t(started)).total_seconds()}
            if e["type"] == "APPROVED":
                rec["open_findings_at_approval"] = payload.get("open_findings", 0)
                v["approvals"].append(rec)
                if len(v["approvals"]) == len(APPROVAL_STEPS):
                    for o in versions.values():
                        if o is not v and o["status"] == "READY_TO_PRINT":
                            o["status"], o["superseded_by"] = "SUPERSEDED", n
                    v["status"] = "READY_TO_PRINT"
            else:
                v["rejection"] = rec
                v["status"] = "REJECTED"
    return versions


def describe(versions: Dict[int, dict], now: datetime) -> dict:
    """Add 'who is it waiting on / for how long' and the final-version pointer."""
    latest = max(versions) if versions else None
    for n, v in versions.items():
        v["current_step"] = v["waiting_on"] = v["waiting_since"] = None
        if v["status"] == "IN_REVIEW":
            v["current_step"] = APPROVAL_STEPS[len(v["approvals"])]
            v["waiting_on"] = STEP_LABELS[v["current_step"]]
            v["waiting_since"] = v["approvals"][-1]["at"] if v["approvals"] else v["uploaded_at"]
        elif v["status"] == "REJECTED" and n == latest:
            v["waiting_on"] = "Designer (upload a corrected version)"
            v["waiting_since"] = v["rejection"]["at"]
        if v["waiting_since"]:
            v["waiting_for_s"] = (now - _t(v["waiting_since"])).total_seconds()
        steps = v["approvals"] + ([v["rejection"]] if v["rejection"] else [])
        end = None
        if v["status"] == "READY_TO_PRINT" or (v["status"] == "SUPERSEDED" and len(v["approvals"]) == len(APPROVAL_STEPS)):
            end = v["approvals"][-1]["at"]
        v["total_review_s"] = (_t(end) - _t(v["uploaded_at"])).total_seconds() if end else None
        v["steps_done"] = len(steps)
    ready = next((v["version"] for v in versions.values() if v["status"] == "READY_TO_PRINT"), None)
    return {"latest_version": latest, "ready_version": ready}


def check_can_upload(user: dict):
    if user["role"] not in UPLOAD_ROLES:
        raise HTTPException(403, f"Your role ({STEP_LABELS.get(user['role'], user['role'])}) cannot upload artwork. Only designers and the design lead can.")


def check_can_act(version: dict, user: dict, action: str, latest: int):
    if version["status"] != "IN_REVIEW":
        raise HTTPException(409, f"Version {version['version']} is {version['status'].replace('_', ' ').lower()}; it cannot be {action}d.")
    if version["version"] != latest:
        raise HTTPException(409, f"Version {version['version']} has been superseded by a newer version.")
    step = APPROVAL_STEPS[len(version["approvals"])]
    if user["role"] != step:
        raise HTTPException(403, f"It is the {STEP_LABELS[step]}'s turn. Your role ({STEP_LABELS.get(user['role'], user['role'])}) cannot {action} this version now.")
    if action == "approve" and user["id"] == version["uploaded_by"]["id"]:
        raise HTTPException(403, "You uploaded this version, so you cannot approve it.")
