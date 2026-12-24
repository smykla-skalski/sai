#!/usr/bin/env python3
"""Persist worker receipts and reconcile resume diagnostics under the checkpoint lock.

Called through bookkeeping.py record-worker-event / reconcile-workers.
Returns JSON fields; invalid state raises StateError (CLI exit 2).

Copyright 2026 Smykla Skalski, MIT License.
"""

from __future__ import annotations

import copy
import json
from datetime import datetime
from typing import Any, Final

from checkpoint_state import StateError, commit_id, non_empty, require, utc_timestamp

MAX_RECORDS: Final[int] = 256
MAX_FAILURE_NOTE: Final[int] = 512


def timestamp(value: object, field: str) -> datetime:
    """Parse a strict UTC instant."""
    return datetime.fromisoformat(utc_timestamp(value, field))


def held(checkpoint: dict[str, Any], dispatch_id: str | None) -> bool:
    """Retain ownership until an explicit host terminal observation."""
    if dispatch_id is None:
        return False
    record = next(
        (
            item
            for item in checkpoint.get("workerRecovery", [])
            if item["dispatchId"] == dispatch_id
        ),
        None,
    )
    return record is None or record["ownerReleasedAt"] is None


def validate(checkpoint: dict[str, Any]) -> None:
    """Validate bounded per-dispatch state without copying workflow results."""
    records = checkpoint.get("workerRecovery", [])
    require(
        isinstance(records, list) and len(records) <= MAX_RECORDS,
        "workerRecovery exceeds bounded receipt storage",
    )
    identities: set[str] = set()
    for item in records:
        require(
            isinstance(item, dict)
            and set(item).difference({"adopted"})
            == {
                "dispatchId",
                "target",
                "owner",
                "registeredAt",
                "deadlineAt",
                "startedAt",
                "result",
                "acknowledgedAt",
                "ownerReleasedAt",
                "ownerObservation",
                "lastReconciledAt",
            },
            "invalid worker recovery fields",
        )
        identity = non_empty(item["dispatchId"], "dispatchId")
        require(identity not in identities, "duplicate worker recovery dispatchId")
        identities.add(identity)
        if item["owner"] is not None:
            non_empty(item["owner"], "owner")
        require(
            isinstance(item["target"], dict)
            and set(item["target"])
            in (
                {"issueUrl"},
                {"reservationId"},
                {"pullRequestUrl", "headSha"},
            ),
            "worker target requires issueUrl, reservationId or pullRequestUrl/headSha",
        )
        for value in item["target"].values():
            non_empty(value, "worker target")
        if "headSha" in item["target"]:
            commit_id(item["target"]["headSha"], "hosted waiter headSha")
        registered = timestamp(item["registeredAt"], "registeredAt")
        require(isinstance(item.get("adopted", False), bool), "invalid adopted flag")
        if item.get("adopted", False):
            require(
                item["deadlineAt"] is None,
                "adopted legacy deadline must be unknown",
            )
        else:
            require(
                timestamp(item["deadlineAt"], "deadlineAt") > registered,
                "deadlineAt must follow registration",
            )
        for field in (
            "startedAt",
            "acknowledgedAt",
            "ownerReleasedAt",
            "lastReconciledAt",
        ):
            if item[field] is not None:
                require(
                    timestamp(item[field], field) >= registered,
                    f"{field} precedes registration",
                )
        validate_observations(item, registered)


def validate_observations(item: dict[str, Any], registered: datetime) -> None:
    """Reject malformed receipts and contradictory causal observations."""
    result = item["result"]
    require(
        item["owner"] is not None or (item["startedAt"] is None and result is None),
        "worker observations require a bound native owner",
    )
    if result is not None:
        require(
            isinstance(result, dict)
            and set(result)
            == {
                "eventId",
                "status",
                "checkpointPath",
                "recordedAt",
            },
            "invalid worker result receipt",
        )
        for field in ("eventId", "checkpointPath"):
            non_empty(result[field], field)
        require(
            isinstance(result["status"], str)
            and result["status"] in {"completed", "failed", "blocked"},
            "invalid worker result status",
        )
        require(
            timestamp(result["recordedAt"], "recordedAt") >= registered,
            "result precedes registration",
        )
        if item["startedAt"] is not None:
            require(
                timestamp(result["recordedAt"], "recordedAt")
                >= timestamp(item["startedAt"], "startedAt"),
                "result precedes execution observation",
            )
    require(
        item["acknowledgedAt"] is None or result is not None,
        "acknowledgement requires a result receipt",
    )
    require(
        (item["ownerReleasedAt"] is None) == (item["ownerObservation"] is None),
        "owner release requires host observation",
    )
    if item["ownerObservation"] is not None:
        non_empty(item["ownerObservation"], "ownerObservation")
    if item["acknowledgedAt"] is not None:
        require(
            timestamp(item["acknowledgedAt"], "acknowledgedAt")
            >= timestamp(result["recordedAt"], "recordedAt"),
            "acknowledgement precedes result",
        )
    if item["ownerReleasedAt"] is not None:
        for instant in worker_instants(
            item,
            include_release=False,
            include_acknowledgement=False,
        ):
            require(
                timestamp(item["ownerReleasedAt"], "ownerReleasedAt") >= instant,
                "owner release precedes known worker facts",
            )


def worker_instants(
    record: dict[str, Any],
    *,
    include_release: bool = True,
    include_acknowledgement: bool = True,
) -> list[datetime]:
    """Return causal observations, excluding diagnostic read timestamps."""
    fields = ["registeredAt", "startedAt"]
    if include_acknowledgement:
        fields.append("acknowledgedAt")
    if include_release:
        fields.append("ownerReleasedAt")
    instants = [
        timestamp(record[field], field) for field in fields if record[field] is not None
    ]
    if record["result"] is not None:
        instants.append(timestamp(record["result"]["recordedAt"], "recordedAt"))
    return instants


def resolve_target(
    checkpoint: dict[str, Any],
    target: dict[str, Any],
    dispatch: str,
    *,
    allow_terminal: bool = False,
) -> str | None:
    """Bind recovery to a child, gate reservation or current PR head."""
    if set(target) == {"pullRequestUrl", "headSha"}:
        commit_id(target["headSha"], "hosted waiter headSha")
        delivery = checkpoint["delivery"]
        require(
            target["pullRequestUrl"] == delivery.get("pullRequestUrl")
            and target["headSha"] == delivery.get("pullRequestHead")
            and target["headSha"] == checkpoint["workflow"]["revision"]
            and delivery.get("pullRequestState") == "open"
            and checkpoint["workflow"]["status"] == "active",
            "hosted waiter requires the active checkpoint PR and head",
        )
        return None
    if set(target) == {"issueUrl"}:
        graph = checkpoint.get("orchestration") or {"children": []}
        child = next(
            (
                item
                for item in graph["children"]
                if item["issueUrl"] == target["issueUrl"]
            ),
            None,
        )
        if not (
            child is not None
            and child["dispatchId"] == dispatch
            and child["status"]
            in ({"running", "blocked", "failed"} if allow_terminal else {"running"})
        ):
            message = "worker requires active child dispatch"
            raise StateError(message)
        return child["worker"]
    require(set(target) == {"reservationId"}, "invalid worker target")
    receipt = next(
        (
            item
            for item in checkpoint["convergence"]["reservations"]
            if item["id"] == target["reservationId"]
        ),
        None,
    )
    require(
        receipt is not None
        and receipt["status"]
        in ({"reserved", "completed"} if allow_terminal else {"reserved"}),
        "worker requires pending gate reservation",
    )
    return None


def record_event(checkpoint: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    """Record one worker transition; results never attest a passing workflow gate."""
    require(
        set(event) == {"dispatchId", "kind", "at", "data"},
        "worker event requires dispatchId, kind, at and data",
    )
    dispatch = non_empty(event["dispatchId"], "dispatchId")
    at = timestamp(event["at"], "at")
    data = event["data"]
    require(isinstance(data, dict), "worker event data must be an object")
    records = checkpoint.setdefault("workerRecovery", [])
    record = next((item for item in records if item["dispatchId"] == dispatch), None)
    kind = event["kind"]
    if kind in {"register", "adopt"}:
        return register(checkpoint, event, record)
    if record is None:
        message = "unknown worker dispatch"
        raise StateError(message)
    require(
        at >= timestamp(record["registeredAt"], "registeredAt"),
        "worker event precedes registration",
    )
    if kind in {"bind-owner", "release-closed-gate", "release-failed-launch"}:
        return owner_event(checkpoint, record, event)
    require(
        record["owner"] is not None or kind == "release-owner",
        "bind native owner before worker execution",
    )
    if kind == "started":
        require(not data, "started data must be empty")
        if record["startedAt"] == event["at"]:
            return {"dispatchId": dispatch, "applied": False}
        require(
            record["result"] is None and record["ownerReleasedAt"] is None,
            "worker already terminal",
        )
        field, value = "startedAt", event["at"]
    elif kind == "result":
        require(
            set(data) == {"eventId", "status", "checkpointPath"},
            "result requires eventId, status and checkpointPath",
        )
        field, value = "result", {**copy.deepcopy(data), "recordedAt": event["at"]}
        if record["result"] == value:
            return {"dispatchId": dispatch, "applied": False}
        require(record["ownerReleasedAt"] is None, "worker owner already released")
    elif kind == "acknowledge":
        require(
            set(data) == {"eventId"}
            and record["result"] is not None
            and data["eventId"] == record["result"]["eventId"],
            "acknowledgement requires matching result eventId",
        )
        require(
            at >= timestamp(record["result"]["recordedAt"], "recordedAt"),
            "acknowledgement precedes result",
        )
        field, value = "acknowledgedAt", event["at"]
    elif kind == "release-owner":
        require(
            set(data) == {"hostStatus", "observation"}
            and isinstance(data["hostStatus"], str)
            and data["hostStatus"]
            in {"completed", "done", "closed", "exited", "not-created"},
            "owner release requires terminal native task status",
        )
        require(
            (record["owner"] is None) == (data["hostStatus"] == "not-created"),
            "not-created status requires an unbound launch",
        )
        observation = non_empty(data["observation"], "host observation")
        require(
            record["ownerObservation"] in {None, observation},
            "owner observation already recorded",
        )
        record["ownerObservation"] = observation
        field, value = "ownerReleasedAt", event["at"]
    else:
        message = "invalid worker event kind"
        raise StateError(message)
    previous = record[field]
    require(previous is None or previous == value, "worker transition already recorded")
    record[field] = value
    return {"dispatchId": dispatch, "applied": previous is None}


def reconcile(
    checkpoint: dict[str, Any],
    observation: dict[str, Any],
) -> dict[str, Any]:
    """Classify durable facts at a caller-observed UTC resume instant."""
    require(set(observation) == {"at"}, "reconcile-workers requires at")
    at = timestamp(observation["at"], "at")
    diagnostics = []
    for record in checkpoint.get("workerRecovery", []):
        require(
            at >= timestamp(record["registeredAt"], "registeredAt"),
            "reconciliation precedes registration",
        )
        require(
            all(at >= instant for instant in worker_instants(record)),
            "reconciliation precedes known worker facts",
        )
        if record["lastReconciledAt"] is not None:
            require(
                at >= timestamp(record["lastReconciledAt"], "lastReconciledAt"),
                "reconciliation moves backwards",
            )
        result = record["result"]
        state = (
            (
                "completed-but-undelivered"
                if record["acknowledgedAt"] is None
                else "acknowledged"
            )
            if result
            else ("executing-observed" if record["startedAt"] else "queued-unobserved")
        )
        diagnostics.append(
            {
                "dispatchId": record["dispatchId"],
                "state": state,
                "deadlineExceeded": None
                if record["deadlineAt"] is None
                else at >= timestamp(record["deadlineAt"], "deadlineAt"),
                "ownerHeld": record["ownerReleasedAt"] is None,
                "owner": record["owner"],
                "result": copy.deepcopy(result),
            },
        )
        record["lastReconciledAt"] = observation["at"]
    return {"workers": diagnostics}


def register(
    checkpoint: dict[str, Any],
    event: dict[str, Any],
    record: dict[str, Any] | None,
) -> dict[str, Any]:
    """Reserve recovery state before native launch."""
    data, dispatch = event["data"], event["dispatchId"]
    adopted = event["kind"] == "adopt"
    records = checkpoint["workerRecovery"]
    at = timestamp(event["at"], "at")
    require(
        set(data) == {"target", "owner", "deadlineAt"},
        "register requires target, owner and deadlineAt",
    )
    if record is not None:
        require(
            record.get("adopted", False) == adopted
            and all(
                record[key] == value for key, value in data.items() if key != "owner"
            )
            and (data["owner"] is None or record["owner"] == data["owner"])
            and record["registeredAt"] == event["at"],
            "dispatch already registered with different content",
        )
        return {"dispatchId": dispatch, "applied": False}
    require(
        len(records) < MAX_RECORDS,
        "worker receipt storage full; archive the completed run before dispatch",
    )
    owner = data["owner"]
    if owner is not None:
        non_empty(owner, "owner")
    require(isinstance(data["target"], dict), "target must be an object")
    existing_owner = resolve_target(
        checkpoint,
        data["target"],
        dispatch,
        allow_terminal=adopted,
    )
    require(
        owner is None or existing_owner is None or existing_owner == owner,
        "owner does not match child dispatch",
    )
    require(
        not any(
            item["target"] == data["target"] and item["ownerReleasedAt"] is None
            for item in records
        ),
        "target still has an active or unknown owner",
    )
    if adopted:
        require(data["deadlineAt"] is None, "legacy adoption requires unknown deadline")
    else:
        require(
            timestamp(data["deadlineAt"], "deadlineAt") > at,
            "deadlineAt must follow registration",
        )
    records.append(
        {
            "dispatchId": dispatch,
            **copy.deepcopy(data),
            "registeredAt": event["at"],
            "startedAt": None,
            "result": None,
            "acknowledgedAt": None,
            "ownerReleasedAt": None,
            "ownerObservation": None,
            "lastReconciledAt": None,
            **({"adopted": True} if adopted else {}),
        },
    )
    return {"dispatchId": dispatch, "applied": True}


def bind_owner(
    checkpoint: dict[str, Any],
    record: dict[str, Any],
    data: dict[str, Any],
) -> dict[str, Any]:
    """Bind the actual native owner once; allow parent/child retries."""
    dispatch = record["dispatchId"]
    require(
        set(data) in ({"owner"}, {"owner", "worktree", "branch"}),
        "bind-owner requires owner and optionally worktree and branch",
    )
    checkout = "worktree" in data
    require(
        not checkout or "issueUrl" in record["target"],
        "checkout requires an issue worker",
    )
    owner = non_empty(data["owner"], "owner")
    if record["owner"] == owner and not checkout:
        return {"dispatchId": dispatch, "applied": False}
    require(record["ownerReleasedAt"] is None, "worker owner already released")
    expected = resolve_target(
        checkpoint,
        record["target"],
        dispatch,
        allow_terminal=record.get("adopted", False),
    )
    require(
        expected is None or expected == owner,
        "owner does not match child dispatch",
    )
    require(
        record["owner"] is None or record["owner"] == owner,
        "worker already bound to another owner",
    )
    applied = record["owner"] is None
    if "issueUrl" in record["target"]:
        child = next(
            item
            for item in checkpoint["orchestration"]["children"]
            if item["issueUrl"] == record["target"]["issueUrl"]
        )
        bind_issue_checkout(child, data)
        child["worker"] = owner
    record["owner"] = owner
    return {"dispatchId": dispatch, "applied": applied}


def owner_event(
    checkpoint: dict[str, Any],
    record: dict[str, Any],
    event: dict[str, Any],
) -> dict[str, Any]:
    """Route owner binding events, which may arrive before execution facts."""
    if event["kind"] == "bind-owner":
        return bind_owner(checkpoint, record, event["data"])
    if event["kind"] == "release-failed-launch":
        return release_failed_launch(checkpoint, record, event)
    return release_closed_gate(checkpoint, record, event)


def failed_launch_evidence(data: dict[str, Any], owner: str) -> datetime:
    """Match the terminal T3 task to its idle thread and latest failed run."""
    require(
        set(data) == {"task", "thread", "run", "observation"}
        and all(isinstance(data[key], dict) for key in ("task", "thread", "run")),
        "failed launch requires task, thread, run and observation",
    )
    task, thread, run = data["task"], data["thread"], data["run"]
    run_id = non_empty(task.get("childRunId"), "childRunId")
    thread_id = non_empty(task.get("childThreadId"), "childThreadId")
    require(
        task
        == {
            "taskId": owner,
            "childNodeId": owner,
            "childThreadId": thread_id,
            "childRunId": run_id,
            "latestTerminalRunId": run_id,
            "status": "failed",
            "latestTerminalStatus": "failed",
            "workState": "result_available",
            "executedModel": None,
            "pendingApproval": None,
            "hasPendingChildRuns": False,
            "hasPendingQuestion": False,
            "waitTimedOut": False,
        }
        and task["hasPendingChildRuns"] is False
        and task["hasPendingQuestion"] is False
        and task["waitTimedOut"] is False,
        "expected the bound failed task without model execution or pending work",
    )
    require(
        thread
        == {
            "threadId": thread_id,
            "latestRunId": run_id,
            "status": "failed",
            "activeRunId": None,
            "pendingRequestCount": 0,
        }
        and type(thread["pendingRequestCount"]) is int,
        "expected the matching failed thread without active or pending work",
    )
    require(
        set(run) == {"runId", "status", "completedAt"}
        and run["runId"] == run_id
        and run["status"] == "failed",
        "expected the latest failed run",
    )
    require(
        len(non_empty(data["observation"], "pre-start failure evidence"))
        <= MAX_FAILURE_NOTE,
        "summarize the pre-start failure in at most 512 characters",
    )
    return timestamp(run["completedAt"], "completedAt")


def release_failed_launch(
    checkpoint: dict[str, Any],
    record: dict[str, Any],
    event: dict[str, Any],
) -> dict[str, Any]:
    """Release a failed pre-start reviewer without refunding or attesting its gate."""
    reservation_id = record["target"].get("reservationId")
    require(
        not record.get("adopted")
        and record["startedAt"] is None
        and record["result"] is None
        and any(
            item["id"] == reservation_id
            and item["kind"] == "review"
            and item["status"] == "completed"
            and item["result"]["verdict"] == "failed"
            and item["result"].get("findings") == []
            for item in checkpoint["convergence"]["reservations"]
        ),
        "expected a failed review without execution, a worker result or findings",
    )
    owner = non_empty(record["owner"], "bound reviewer")
    completed = failed_launch_evidence(event["data"], owner)
    require(
        timestamp(record["registeredAt"], "registeredAt")
        <= completed
        <= timestamp(event["at"], "at"),
        "failed run must finish between registration and release",
    )
    observation = json.dumps(
        {"kind": event["kind"], **event["data"]}, sort_keys=True, separators=(",", ":")
    )
    return release_gate_owner(record, event, owner, observation)


def release_closed_gate(
    checkpoint: dict[str, Any],
    record: dict[str, Any],
    event: dict[str, Any],
) -> dict[str, Any]:
    """Bind and release the native owner of a gate whose reservation already closed.

    Records no result or execution observation, so it never attests a gate.
    """
    data = event["data"]
    require(
        set(data) == {"owner", "hostStatus", "observation"},
        "release-closed-gate requires owner, hostStatus and observation",
    )
    require(
        set(record["target"]) == {"reservationId"},
        "release-closed-gate requires a gate reservation target",
    )
    receipt = next(
        (
            item
            for item in checkpoint["convergence"]["reservations"]
            if item["id"] == record["target"]["reservationId"]
        ),
        None,
    )
    require(
        receipt is not None and receipt["status"] == "completed",
        "release-closed-gate requires a completed gate reservation; "
        "use bind-owner and release-owner while it is reserved",
    )
    owner = non_empty(data["owner"], "owner")
    require(
        isinstance(data["hostStatus"], str)
        and data["hostStatus"] in {"completed", "done", "closed", "exited"},
        "owner release requires terminal native task status",
    )
    observation = non_empty(data["observation"], "host observation")
    return release_gate_owner(record, event, owner, observation)


def release_gate_owner(
    record: dict[str, Any], event: dict[str, Any], owner: str, observation: str
) -> dict[str, Any]:
    """Persist one terminal observation and accept only exact replays."""
    dispatch = record["dispatchId"]
    if (
        record["owner"] == owner
        and record["ownerObservation"] == observation
        and record["ownerReleasedAt"] == event["at"]
    ):
        return {"dispatchId": dispatch, "applied": False}
    require(record["ownerReleasedAt"] is None, "worker owner already released")
    require(
        record["owner"] is None or record["owner"] == owner,
        "worker already bound to another owner",
    )
    record["owner"] = owner
    record["ownerObservation"] = observation
    record["ownerReleasedAt"] = event["at"]
    return {"dispatchId": dispatch, "applied": True}


def bind_issue_checkout(child: dict[str, Any], data: dict[str, Any]) -> None:
    """Bind the checkout at the same time as the worker owns the dispatch."""
    for field in ("worktree", "branch"):
        value = non_empty(data.get(field, child[field]), field)
        require(
            child[field] in (None, value),
            f"worker already bound to a different {field}",
        )
        child[field] = value
