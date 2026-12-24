#!/usr/bin/env python3
"""Verify one already executed T3 test after a coordinator PATH change.

Called under the bookkeeping checkpoint lock. The operator supplies a fresh
native terminal observation, independent of the preserved worker output.

Copyright 2026 Smykla Skalski, MIT License.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from convergence import active_grant, check_dispatch, timestamp
from validation_reuse import ConvergenceError, attest, capture, digest, require


def read_object(path: object) -> tuple[dict[str, Any], str]:
    """Decode and fingerprint exactly the same bytes."""
    if not isinstance(path, str) or not Path(path).is_absolute():
        msg = "T3 recovery requires absolute file paths"
        raise ConvergenceError(msg)
    try:
        content = Path(path).read_bytes()
        value = json.loads(content)
    except (OSError, ValueError) as error:
        msg = "unreadable T3 recovery evidence"
        raise ConvergenceError(msg) from error
    if not isinstance(value, dict):
        msg = "expected T3 recovery object"
        raise ConvergenceError(msg)
    return value, hashlib.sha256(content).hexdigest()


def path_change(checkpoint: dict[str, Any], op: dict[str, Any]) -> dict[str, str]:
    """Keep the original snapshot immutable and compare all other inputs."""
    current = capture(
        op["inputManifest"],
        op["revision"],
        checkpoint["task"].get("acceptanceCriteria", []),
    )
    variables = current["environment"]["variables"]
    before = op["inputSnapshot"]["environment"]["variables"].get("PATH")
    after = variables.get("PATH")
    require(
        before and after and before != after and digest(None) not in (before, after),
        "recovery requires two distinct recorded PATH values",
    )
    variables["PATH"] = before
    require(digest(current) == op["inputs"], "other test inputs changed")
    return {"reservedPathDigest": before, "completionPathDigest": after}


def terminal_worker(
    checkpoint: dict[str, Any],
    op: dict[str, Any],
    report: dict[str, Any],
) -> dict[str, Any]:
    """Match the sole bound, released tester to this reservation."""
    workers = [
        item
        for item in checkpoint.get("workerRecovery", [])
        if item["target"] == {"reservationId": op["id"]}
    ]
    require(len(workers) == 1, "expected exactly one test dispatch")
    worker = workers[0]
    require(
        not worker.get("adopted")
        and worker["owner"] == report["owner"]
        and worker["dispatchId"] == report["dispatchId"]
        and worker["startedAt"]
        and worker["result"]
        and worker["result"]["status"] == "completed"
        and worker["acknowledgedAt"]
        and worker["ownerReleasedAt"],
        "test requires a completed, acknowledged and released worker",
    )
    return worker


def verify_run(
    native: dict[str, Any],
    worker: dict[str, Any],
    report: dict[str, Any],
) -> None:
    """Check terminal identity, actual execution and the original timeline."""
    thread, run = native["thread"], native["run"]
    owner = worker["owner"]
    require(
        owner.startswith("node:delegated-task:")
        and thread["threadId"] == owner.replace("node:", "thread:", 1)
        and thread["activeRunId"] is None
        and thread["status"] == "completed"
        and type(thread["pendingRequestCount"]) is int
        and thread["pendingRequestCount"] == 0
        and thread["latestRunId"] == run["runId"]
        and run["status"] == "completed"
        and run["runId"] in worker["ownerObservation"].rstrip(".").split()
        and run["executedModel"]
        and run["model"] == run["executedModel"]
        and run["providerInstanceId"] in ("claudeAgent", "codex")
        and digest(run) == digest(report["run"]),
        "T3 thread, run or model mismatch",
    )
    require(
        timestamp(worker["registeredAt"])
        <= timestamp(run["startedAt"])
        <= timestamp(worker["startedAt"])
        <= timestamp(worker["result"]["recordedAt"])
        <= timestamp(run["completedAt"])
        <= timestamp(worker["acknowledgedAt"])
        <= timestamp(worker["ownerReleasedAt"]),
        "inconsistent T3 terminal timeline",
    )


CRITERION = re.compile(r"^(?:[-*] )?(?:\*\*)?AC(\d+[a-zA-Z]?)\b")
GAP_ID = re.compile(r"\bAC\d+[a-zA-Z]?\b")
OUTCOME = re.compile(r" - (PASS|UNTESTED|FAIL|BLOCKED)\b")


def verify_tester_rows(lines: list[str], criteria: list[dict[str, Any]]) -> None:
    """Match the tester's plain or Markdown AC list to the ordered report."""
    require(lines.count("Criteria:") == 1, "expected one tester criteria list")
    rows = []
    gaps = []
    for line in lines[lines.index("Criteria:") + 1 :]:
        if line.startswith("Untested:"):
            gaps.append(line.removeprefix("Untested:").strip())
        match = CRITERION.match(line)
        if match:
            outcomes = OUTCOME.findall(line)
            require(outcomes in (["PASS"], ["UNTESTED"]), "ambiguous tester outcome")
            status = "passed" if outcomes == ["PASS"] else "untested"
            rows.append(("ac" + match[1].lower(), status))
    expected = [
        (row["id"].lower().replace("ac-", "ac", 1), row["status"]) for row in criteria
    ]
    missing = {key for key, status in rows if status == "untested"}
    require(
        rows == expected
        and len(gaps) == 1
        and {key.lower() for key in GAP_ID.findall(gaps[0])} == missing,
        "tester criteria or untested details do not match the report",
    )


def partial_verdict(text: str, criteria: list[dict[str, Any]]) -> str:
    """Keep the original wrapper or tester verdict and reject mixed reports."""
    lines = text.rstrip("\r\n").splitlines()
    require(
        bool(lines)
        and text.count("Test Verdict:") + text.count("TEST_ADVERSARY_VERDICT:") == 1,
        "expected exactly one T3 test verdict",
    )
    verdict = lines[-1]
    if verdict == "TEST_ADVERSARY_VERDICT: PASS (partial)":
        verify_tester_rows(lines, criteria)
    else:
        require(
            verdict == "Test Verdict: PASS (partial)",
            "expected partial T3 test verdict",
        )
    return verdict


SHORT_ID = re.compile(r"`([0-9a-f]{7,12})`")
HEAD_COMMAND = re.compile(
    r"\$ (?:python3 -B (/[\w./-]+/isolate[\w-]*\.py) )?git rev-parse HEAD"
)


def verify_short_revision(
    native: dict[str, Any],
    worker: dict[str, Any],
    op: dict[str, Any],
    summary_path: object,
) -> dict[str, str]:
    """Corroborate an abbreviated revision without executing the recorded command."""
    revision = op["revision"]
    message = native["message"]
    head = native["head"]
    prefixes = set(SHORT_ID.findall(message["text"]))
    require(len(prefixes) == 1, "expected one distinct abbreviated commit")
    prefix = prefixes.pop()
    require(
        re.fullmatch(r"[a-f0-9]{40}", revision)
        and revision.startswith(prefix)
        and not re.search(r"\b[a-fA-F0-9]{40}\b", message["text"]),
        "conflicting or invalid abbreviated revision",
    )
    command, _, output = head["text"].partition("\n")
    match = HEAD_COMMAND.fullmatch(command)
    require(
        match
        and output.rstrip("\r\n") == revision
        and head["sourceThreadId"] == message["sourceThreadId"]
        and head["runId"] == message["runId"]
        and head["type"] == "command_execution"
        and head["status"] == "completed"
        and head["createdBy"] is None
        and head["textTruncated"] is False
        and isinstance(head["itemId"], str)
        and head["itemId"].strip()
        and head["itemId"] != message["itemId"]
        and type(head["position"]) is int
        and type(message["position"]) is int
        and 0 < head["position"] < message["position"],
        "expected the original tester's complete HEAD observation",
    )
    summary, checksum = read_object(summary_path)
    require(
        summary["revision"] == revision
        and summary["dispatchId"] == worker["dispatchId"]
        and summary["verdict"] == "PASS (partial)"
        and timestamp(worker["startedAt"])
        <= timestamp(head["updatedAt"])
        <= timestamp(summary["recordedAt"])
        <= timestamp(worker["result"]["recordedAt"]),
        "tester summary or HEAD timeline mismatch",
    )
    try:
        # Git extends a prefix past seven digits when needed for uniqueness.
        unique = subprocess.run(
            ["/usr/bin/env", "git", "rev-parse", "--short=7", "HEAD"],
            cwd=op["inputManifest"]["repository"],
            check=True,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as error:
        msg = "cannot verify the abbreviated commit"
        raise ConvergenceError(msg) from error
    shortest = unique.stdout.strip()
    require(
        re.fullmatch(rb"[0-9a-f]{7,12}", shortest)
        and prefix.encode().startswith(shortest),
        "ambiguous commit",
    )
    return {
        "headItemId": head["itemId"],
        "shortRevision": prefix,
        "summaryDigest": checksum,
    }


def verify_message(
    native: dict[str, Any],
    report: dict[str, Any],
    revision: str,
) -> tuple[str, list[str]]:
    """Keep partial coverage explicit and refuse any conflicting verdict."""
    message = native["message"]
    text = report["response"]
    require(
        message["sourceThreadId"] == native["thread"]["threadId"]
        and message["runId"] == native["run"]["runId"]
        and message["createdBy"] == "agent"
        and message["type"] == "assistant_message"
        and message["status"] == "completed"
        and message["textTruncated"] is False
        and isinstance(message["itemId"], str)
        and message["itemId"].strip()
        and isinstance(text, str)
        and message["text"] == text
        and report["revision"] == revision
        and report["verdict"] == "PASS (partial)"
        and "No test performed:" not in text
        and "Gate failure:" not in text,
        "expected the original partial T3 test response for this revision",
    )
    criteria = report["criteria"]
    require(
        isinstance(criteria, list)
        and {row["status"] for row in criteria} == {"passed", "untested"}
        and all(isinstance(row["id"], str) and row["id"].strip() for row in criteria)
        and len({row["id"] for row in criteria}) == len(criteria),
        "expected passed and untested criteria with distinct IDs",
    )
    return partial_verdict(text, criteria), [
        row["id"] for row in criteria if row["status"] == "untested"
    ]


def recover(checkpoint: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    """Resolve a single approved receipt without dispatching or changing limits."""
    try:
        return recover_checked(checkpoint, request)
    except (KeyError, TypeError, AttributeError) as error:
        msg = "missing or malformed T3 recovery evidence"
        raise ConvergenceError(msg) from error


def recover_checked(
    checkpoint: dict[str, Any],
    request: dict[str, Any],
) -> dict[str, Any]:
    """Record both PATH digests and bind the partial verdict to the native report."""
    tests = [
        item
        for item in checkpoint["convergence"]["reservations"]
        if item["kind"] == "test"
    ]
    require(
        len(tests) == 1 and tests[0]["id"] == request["id"],
        "expected the sole test reservation",
    )
    op = tests[0]
    require(
        op["status"] == "reserved" and "inputSnapshot" in op,
        "recovery requires a pending structured test",
    )
    report, checksum = read_object(request["output"])
    scope = f"t3-test-path:{op['id']}:{op['revision']}:{op['inputs']}:{checksum}"
    grant = active_grant(checkpoint, request["grantId"])
    require(
        grant["source"]["kind"] == "user-reply"
        and grant["scope"] == [scope]
        and grant["limits"] == [],
        "expected an explicit user reply scoped to this test and artifact",
    )
    native, evidence_hash = read_object(request["evidence"])
    worker = terminal_worker(checkpoint, op, report)
    verify_run(native, worker, report)
    verdict, gaps = verify_message(native, report, op["revision"])
    corroboration = {}
    if op["revision"] not in report["response"]:
        corroboration = verify_short_revision(native, worker, op, request["summary"])
    paths = path_change(checkpoint, op)
    check_dispatch(
        checkpoint,
        op,
        recovery_paths=(paths["reservedPathDigest"], paths["completionPathDigest"]),
    )
    audit = {
        **corroboration,
        **paths,
        "grantId": grant["id"],
        "evidenceDigest": evidence_hash,
        "dispatchId": worker["dispatchId"],
        "eventId": worker["result"]["eventId"],
        "runId": native["run"]["runId"],
        "itemId": native["message"]["itemId"],
        "recordedAt": datetime.now(UTC).isoformat(),
    }
    op["outputArtifact"] = {"path": request["output"], "sha256": checksum}
    op["pathRecovery"] = audit
    op["result"] = {
        "verdict": "passed",
        "summary": verdict,
        "untested": gaps,
        "output": request["output"],
        "model": native["run"]["executedModel"],
        "provider": native["run"]["providerInstanceId"],
    }
    op["status"] = "completed"
    attest(checkpoint, op, op["revision"])
    return {"completion": "recorded", "pathRecovery": audit, "untested": gaps}
