"""Exercise gate reuse and invalidation through the real bookkeeping CLI.

Copyright 2026 Smykla Skalski, MIT License.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import test_ship_it_reservations as reservations


class ValidationReuseTest(reservations.ReservationFixture):
    def setUp(self) -> None:
        super().setUp()
        self.repository = Path(self.directory.name) / "repository"
        self.repository.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.test")
        for name, text in (
            ("src/behavior", "source"),
            ("dependency", "lock"),
            ("policy", "required"),
            ("unrelated", "documentation"),
        ):
            path = self.repository / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.commit()
        self.spec: dict[str, Any] = {
            "repository": str(self.repository),
            "source": ["src"],
            "dependencies": ["dependency"],
            "policy": ["policy"],
            "command": ["python", "check.py"],
            "environment": {
                "variables": ["SAI_REUSE_TEST_ENV"],
                "facts": {"python": sys.version},
            },
            "policyFacts": {"requiredChecks": ["CI"]},
        }
        self.manifest = Path(self.directory.name) / "inputs.json"
        self.output = Path(self.directory.name) / "output.txt"
        self.output.write_text("Review Verdict: CLEAN\n")
        self.save_manifest()

    def git(self, *arguments: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(self.repository), *arguments],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        return result.stdout.strip()

    def commit(self) -> None:
        self.git("add", ".")
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        self.revision = self.git("rev-parse", "HEAD")
        document = self.read()
        document["workflow"]["revision"] = self.revision
        self.write(document)

    def save_manifest(self) -> None:
        self.manifest.write_text(json.dumps(self.spec))

    def structured(
        self, identity: str = "initial", kind: str = "review", *extra: str
    ) -> subprocess.CompletedProcess[str]:
        return self.cli(
            "reserve",
            "--checkpoint",
            str(self.path),
            "--id",
            identity,
            "--kind",
            kind,
            "--revision",
            self.revision,
            "--inputs-json",
            str(self.manifest),
            *extra,
        )

    def assess(self, kind: str = "review") -> dict:
        return self.assert_ok(
            self.cli(
                "assess",
                "--checkpoint",
                str(self.path),
                "--kind",
                kind,
                "--revision",
                self.revision,
                "--inputs-json",
                str(self.manifest),
            )
        )

    def complete(self, verdict: str = "passed", kind: str = "review") -> None:
        self.assertTrue(self.assert_ok(self.structured(kind=kind))["dispatch"])
        result: dict[str, Any] = {"verdict": verdict, "output": str(self.output)}
        if kind == "review":
            result["findings"] = []
        self.assert_ok(self.finish("initial", result))

    def prepare_path_recovery(
        self,
        *,
        ending: str = "Test Verdict: PASS (partial)",
        shared_path: bool = False,
        abbreviated: bool = False,
    ) -> None:
        if shared_path:
            self.spec["environment"]["variables"].extend(["PATH", "SAI_REVIEW_ONLY"])
            self.save_manifest()
        self.complete()
        if shared_path:
            self.spec["environment"]["variables"].remove("SAI_REVIEW_ONLY")
        else:
            self.spec["environment"]["variables"].append("PATH")
        self.save_manifest()
        self.assert_ok(self.structured("manual", "test"))
        self.report = self.output.with_name("report.json")
        self.proof = self.output.with_name("native.json")
        document = self.read()
        op = document["convergence"]["reservations"][-1]
        owner = "node:delegated-task:one"
        thread = "thread:delegated-task:one"
        run = {
            "runId": "run:one",
            "model": "claude-model",
            "executedModel": "claude-model",
            "providerInstanceId": "claudeAgent",
            "status": "completed",
            "startedAt": "2026-10-15T21:00:02Z",
            "completedAt": "2026-10-15T21:00:05Z",
        }
        shown = f"`{self.revision[:7]}`" if abbreviated else self.revision
        response = f"HEAD {shown}\nOffline only\n{ending}"
        result = {
            "owner": owner,
            "dispatchId": "tester",
            "run": run,
            "revision": self.revision,
            "verdict": "PASS (partial)",
            "response": response,
            "criteria": [
                {"id": "ac1", "status": "passed"},
                {"id": "ac2", "status": "untested"},
            ],
        }
        self.report.write_text(json.dumps(result))
        observed: dict[str, Any] = {
            "thread": {
                "threadId": thread,
                "latestRunId": run["runId"],
                "status": "completed",
                "activeRunId": None,
                "pendingRequestCount": 0,
            },
            "run": run,
            "message": {
                "itemId": "message:1",
                "runId": run["runId"],
                "text": response,
                "sourceThreadId": thread,
                "createdBy": "agent",
                "type": "assistant_message",
                "status": "completed",
                "textTruncated": False,
            },
        }
        if abbreviated:
            observed["message"]["position"] = 5
            observed["head"] = {
                "itemId": "command:1",
                "position": 3,
                "sourceThreadId": thread,
                "runId": run["runId"],
                "createdBy": None,
                "type": "command_execution",
                "status": "completed",
                "textTruncated": False,
                "text": f"$ python3 -B /lab/isolate.py git rev-parse HEAD\n{self.revision}",
                "updatedAt": "2026-10-15T21:00:03Z",
            }
            self.summary = self.output.with_name("summary.json")
            self.summary.write_text(
                json.dumps(
                    {
                        "revision": self.revision,
                        "dispatchId": "tester",
                        "verdict": "PASS (partial)",
                        "recordedAt": "2026-10-15T21:00:03.5Z",
                    }
                )
            )
        self.proof.write_text(json.dumps(observed))
        document["workerRecovery"].append(
            {
                "dispatchId": "tester",
                "owner": owner,
                "target": {"reservationId": "manual"},
                "registeredAt": "2026-10-15T21:00:01Z",
                "deadlineAt": "2026-10-15T21:30:01Z",
                "startedAt": "2026-10-15T21:00:03Z",
                "acknowledgedAt": "2026-10-15T21:00:06Z",
                "ownerReleasedAt": "2026-10-15T21:00:07Z",
                "lastReconciledAt": None,
                "ownerObservation": "T3 completed run:one.",
                "result": {
                    "eventId": "terminal",
                    "status": "completed",
                    "checkpointPath": str(self.path),
                    "recordedAt": "2026-10-15T21:00:04Z",
                },
            }
        )
        self.write(document)
        checksum = hashlib.sha256(self.report.read_bytes()).hexdigest()
        grant = {
            "id": "restore",
            "status": "active",
            "limits": [],
            "scope": [f"t3-test-path:manual:{self.revision}:{op['inputs']}:{checksum}"],
            "source": {
                "kind": "user-reply",
                "request": "Allow this one PATH change?",
                "message": "Yes, only this test",
                "reference": "user:2",
            },
        }
        self.assert_ok(
            self.cli(
                "add-grant",
                "--checkpoint",
                str(self.path),
                "--grant-json",
                json.dumps(grant),
            )
        )

    def recover_test(self) -> subprocess.CompletedProcess[str]:
        request = {
            "id": "manual",
            "grantId": "restore",
            "output": str(self.report),
            "evidence": str(self.proof),
        }
        if hasattr(self, "summary"):
            request["summary"] = str(self.summary)
        return self.cli(
            "recover-test-path",
            "--checkpoint",
            str(self.path),
            "--recovery-json",
            json.dumps(request),
        )

    def test_short_revision_needs_matching_command_and_tester_summary(self) -> None:
        self.prepare_path_recovery(abbreviated=True)
        before = self.read()
        proof = json.loads(self.proof.read_text())
        summary = self.summary.read_bytes()
        with patch.dict(
            os.environ, PATH=os.environ["PATH"] + os.pathsep + str(self.repository)
        ):
            for key, value in (
                ("runId", "run:other"),
                ("sourceThreadId", "other"),
                ("textTruncated", True),
                ("status", "failed"),
                ("position", 6),
                ("updatedAt", "2026-10-15T21:00:04Z"),
                ("text", f"$ echo git rev-parse HEAD\n{self.revision}"),
                ("text", "$ git rev-parse HEAD\n" + "0" * 40),
            ):
                with self.subTest(field=key):
                    altered = copy.deepcopy(proof)
                    altered["head"][key] = value
                    self.proof.write_text(json.dumps(altered))
                    self.assert_denied(self.recover_test())
            self.proof.write_text(json.dumps(proof))
            for key in ("dispatchId", "revision", "verdict", "recordedAt"):
                altered = json.loads(summary)
                altered[key] = "different"
                self.summary.write_text(json.dumps(altered))
                self.assert_denied(self.recover_test())
            self.assertEqual(self.read(), before)
            self.summary.write_bytes(summary)
            result = self.assert_ok(self.recover_test())
            audit = result["pathRecovery"]
            self.assertEqual(audit["headItemId"], "command:1")
            self.assertEqual(audit["shortRevision"], self.revision[:7])
            self.assertEqual(
                audit["summaryDigest"], hashlib.sha256(summary).hexdigest()
            )
            self.assertEqual(result["untested"], ["ac2"])

    def test_t3_path_recovery_is_single_use_and_revision_bound(self) -> None:
        self.prepare_path_recovery()
        before = self.read()
        self.assert_denied(self.recover_test())
        with patch.dict(
            os.environ, PATH=os.environ["PATH"] + os.pathsep + str(self.repository)
        ):
            self.assert_denied(
                self.finish("manual", {"verdict": "passed", "output": str(self.report)})
            )
            audit = self.assert_ok(self.recover_test())["pathRecovery"]
            self.assertNotEqual(
                audit["reservedPathDigest"], audit["completionPathDigest"]
            )
            self.assert_denied(self.recover_test())
        after = self.read()
        for field in ("workerRecovery", "authorization"):
            self.assertEqual(after[field], before[field])
        for field in (
            "reviewCycles",
            "broadTestRuns",
            "fullQualityGateRuns",
            "fixPasses",
        ):
            self.assertEqual(after["convergence"][field], before["convergence"][field])
        test = after["convergence"]["reservations"][-1]
        self.assertEqual(
            test["inputSnapshot"],
            before["convergence"]["reservations"][-1]["inputSnapshot"],
        )
        self.assertEqual(test["result"]["untested"], ["ac2"])
        self.assertEqual(test["pathRecovery"], audit)
        self.assertEqual(after["gateVerdicts"][-1]["status"], "passed")
        self.move_head("unrelated")
        self.assertIn(
            "recovery-bound-to-original-revision", self.assess("test")["reasons"]
        )

    def test_t3_path_recovery_preserves_tester_verdict(self) -> None:
        verdict = "TEST_ADVERSARY_VERDICT: PASS (partial)"
        self.prepare_path_recovery(
            shared_path=True,
            ending="Criteria:\n- **AC1.** Replay - PASS.\nAC2. Export - UNTESTED\nUntested: AC2 offline\n"
            f"Tested replay.\n{verdict}\n",
        )
        original = self.report.read_bytes()
        before = self.read()
        with patch.dict(
            os.environ, PATH=os.environ["PATH"] + os.pathsep + str(self.repository)
        ):
            self.assert_ok(self.recover_test())
        result = self.read()["convergence"]["reservations"][-1]["result"]
        self.assertEqual(result["summary"], verdict)
        self.assertEqual(result["untested"], ["ac2"])
        self.assertEqual(self.report.read_bytes(), original)
        after = self.read()
        self.assertEqual(before["gateVerdicts"], after["gateVerdicts"][:-1])
        self.assertEqual(
            before["convergence"]["reservations"][0],
            after["convergence"]["reservations"][0],
        )

    def test_t3_path_recovery_rechecks_review_inputs_and_artifact(self) -> None:
        self.prepare_path_recovery(shared_path=True)
        before = self.read()
        direct = dict(before["gateVerdicts"][0], provider="claude-code")
        direct.pop("provenance")
        before["gateVerdicts"].insert(0, direct)
        self.write(before)
        with patch.dict(
            os.environ, PATH=os.environ["PATH"] + os.pathsep + str(self.repository)
        ):
            with patch.dict(os.environ, SAI_REVIEW_ONLY="changed"):
                self.assert_denied(self.recover_test())
            self.output.write_text("changed review")
            self.assert_denied(self.recover_test())
        self.assertEqual(before, self.read())

    def test_t3_path_recovery_rejects_ambiguous_verdicts(self) -> None:
        verdict = "TEST_ADVERSARY_VERDICT: PASS (partial)"
        details = "Criteria:\n- AC1. Replay - PASS\n- AC2. Export - UNTESTED\nUntested: AC2 offline\n"
        initial = self.read()
        for ending in (
            verdict,
            details.replace("AC2 offline", " ") + verdict,
            details.replace("AC2 offline", "AC1 offline") + verdict,
            details.replace(" - PASS", " - FAIL") + verdict,
            details.replace(" - UNTESTED", " - PASS") + verdict,
            details.replace("AC2.", "AC3.") + verdict,
            f"Untested: AC2 offline\n{verdict}",
            f"{details}Test Verdict: FAIL\n{verdict}",
            f"{details}{verdict}\nTest Verdict: PASS (partial)",
            f"{details}{verdict}\n{verdict}",
            f"{details}quoted {verdict}",
            f"{details}{verdict}\nextra",
            f"{details}TEST_ADVERSARY_VERDICT: BLOCKED",
            "prefix Test Verdict: PASS (partial)",
        ):
            with self.subTest(ending=ending):
                self.write(copy.deepcopy(initial))
                self.prepare_path_recovery(ending=ending)
                before = self.read()
                with patch.dict(
                    os.environ,
                    PATH=os.environ["PATH"] + os.pathsep + str(self.repository),
                ):
                    self.assert_denied(self.recover_test())
                self.assertEqual(self.read(), before)

    def test_t3_path_recovery_requires_matching_evidence(self) -> None:
        self.prepare_path_recovery()
        before = self.read()
        proof = json.loads(self.proof.read_text())
        with patch.dict(
            os.environ, PATH=os.environ["PATH"] + os.pathsep + str(self.repository)
        ):
            for part, key, value in (
                ("thread", "activeRunId", "new"),
                ("thread", "pendingRequestCount", 1),
                ("thread", "threadId", "other"),
                ("thread", "latestRunId", "later"),
                ("run", "executedModel", None),
                ("run", "status", "failed"),
                ("message", "text", "Test Verdict: PASS"),
                ("message", "createdBy", "user"),
                ("message", "textTruncated", True),
                ("message", "runId", "another"),
            ):
                with self.subTest(field=key):
                    changed = copy.deepcopy(proof)
                    changed[part][key] = value
                    self.proof.write_text(json.dumps(changed))
                    self.assert_denied(self.recover_test())
                    self.assertEqual(self.read(), before)
            self.proof.write_text(json.dumps(proof))
            with patch.dict(os.environ, SAI_REUSE_TEST_ENV="different"):
                self.assert_denied(self.recover_test())
            for key, replacement in (
                ("scope", ["t3-test-path"]),
                ("status", "revoked"),
            ):
                changed = copy.deepcopy(before)
                changed["authorization"]["grants"][-1][key] = replacement
                self.write(changed)
                self.assert_denied(self.recover_test())
            for key, observation in (
                ("owner", "node:delegated-task:other"),
                ("ownerObservation", "T3 run:one-more"),
                ("acknowledgedAt", None),
            ):
                changed = copy.deepcopy(before)
                changed["workerRecovery"][-1][key] = observation
                self.write(changed)
                self.assert_denied(self.recover_test())
            self.write(before)
            self.report.write_text(self.report.read_text() + " ")
            self.assert_denied(self.recover_test())
            self.assertEqual(self.read(), before)

    def test_empty_inputs_manifest_is_rejected_without_a_decision(self) -> None:
        before = self.read()
        for command, identity in (("assess", ()), ("reserve", ("--id", "empty"))):
            with self.subTest(command=command):
                result = self.cli(
                    command,
                    "--checkpoint",
                    str(self.path),
                    *identity,
                    "--kind",
                    "review",
                    "--revision",
                    self.revision,
                    "--inputs-json",
                    "",
                )
                self.assert_denied(result)
                self.assertIn("must be non-empty", result.stderr)
        self.assertEqual(self.read(), before)

    def test_unchanged_inputs_new_identity_reuses_without_consuming(self) -> None:
        self.complete()
        before = self.read()["convergence"]["reviewCycles"]
        receipt = self.assert_ok(self.structured("repeat"))
        self.assertFalse(receipt["dispatch"])
        self.assertEqual(receipt["reservation"]["result"]["verdict"], "passed")
        self.assertEqual(receipt["validity"]["status"], "reusable")
        self.assertEqual(self.read()["convergence"]["reviewCycles"], before)

    def test_unrelated_integration_carries_review_provenance_to_current_head(
        self,
    ) -> None:
        self.complete()
        original = self.revision
        (self.repository / "unrelated").write_text("updated docs")
        self.commit()
        self.assertFalse(self.assert_ok(self.structured("integrated"))["dispatch"])
        verdict = self.read()["gateVerdicts"][-1]
        self.assertEqual(verdict["revision"], self.revision)
        self.assertEqual(verdict["provenance"]["originalRevision"], original)
        self.assertTrue(self.assert_ok(self.structured("test", "test"))["dispatch"])

    def test_every_relevant_dimension_records_precise_invalidation(self) -> None:
        self.complete()
        for name in ("source", "dependencies", "policy"):
            path = {
                "source": "src/behavior",
                "dependencies": "dependency",
                "policy": "policy",
            }[name]
            (self.repository / path).write_text(name + " changed")
        self.spec["command"].append("--strict")
        self.spec["environment"]["facts"]["python"] = "different runtime"
        self.spec["policyFacts"]["requiredChecks"].append("security")
        self.save_manifest()
        self.commit()
        decision = self.assess()
        self.assertEqual(decision["status"], "invalid")
        self.assertEqual(
            set(decision["reasons"]),
            {
                "source",
                "dependencies",
                "policy",
                "command",
                "environment",
                "policyFacts",
            },
        )
        self.assertEqual(self.read()["gateVerdicts"][0]["status"], "stale")
        self.assert_denied(self.structured("test", "test"))

    def test_source_directory_detects_new_file_and_changed_criteria(self) -> None:
        self.complete()
        (self.repository / "src/new").write_text("new behavior")
        self.commit()
        document = self.read()
        document["task"]["acceptanceCriteria"] = ["new criterion"]
        self.write(document)
        self.assertEqual(
            set(self.assess()["reasons"]), {"source", "acceptanceCriteria"}
        )

    def test_failed_and_blocked_results_remain_unsatisfied_when_reused(self) -> None:
        self.complete("failed")
        result = self.assert_ok(self.structured("repeat"))
        self.assertFalse(result["dispatch"])
        self.assertEqual(result["reservation"]["result"]["verdict"], "failed")
        self.assertEqual(self.read()["gateVerdicts"], [])
        self.assert_denied(self.structured("test", "test"))

    def test_pending_result_cannot_redispatch_or_attest_clean(self) -> None:
        self.assert_ok(self.structured())
        self.assertFalse(self.assert_ok(self.structured())["dispatch"])
        self.assert_denied(self.structured("new-id"))
        self.assertIn("incomplete-result", self.assess()["reasons"])
        self.assertEqual(self.read()["gateVerdicts"], [])

    def test_modified_output_invalidates_result_even_with_unchanged_inputs(
        self,
    ) -> None:
        self.complete()
        self.output.write_text("different evidence")
        self.assertEqual(self.assess()["reasons"], ["unverifiable-output"])
        self.assert_denied(self.structured("repeat"))

    def test_missing_output_cannot_complete_a_gate(self) -> None:
        self.assert_ok(self.structured())
        result = self.finish(
            "initial",
            {
                "verdict": "passed",
                "findings": [],
                "output": str(self.output.with_name("missing")),
            },
        )
        self.assert_denied(result)
        self.assertEqual(
            self.read()["convergence"]["reservations"][0]["status"], "reserved"
        )

    def test_environment_variable_is_captured_without_manual_fingerprint(self) -> None:
        self.complete()
        original = os.environ.get("SAI_REUSE_TEST_ENV")
        try:
            os.environ["SAI_REUSE_TEST_ENV"] = "changed"
            self.assertEqual(self.assess()["reasons"], ["environment"])
        finally:
            if original is None:
                os.environ.pop("SAI_REUSE_TEST_ENV", None)
            else:
                os.environ["SAI_REUSE_TEST_ENV"] = original

    def test_dirty_worktree_and_mismatched_head_fail_closed(self) -> None:
        (self.repository / "src/behavior").write_text("uncommitted")
        self.assert_denied(self.structured())
        self.assertEqual(self.read()["convergence"].get("reviewCycles", 0), 0)

    def test_quality_reuses_completed_result_after_its_allowance_is_spent(self) -> None:
        self.complete(kind="quality")
        result = self.assert_ok(self.structured("repeat", "quality"))
        self.assertFalse(result["dispatch"])
        self.assertEqual(self.read()["convergence"]["fullQualityGateRuns"], 1)
        self.assertEqual(self.read()["gateVerdicts"][-1]["gate"], "local-checks")

    def test_current_inputs_must_still_match_at_completion(self) -> None:
        self.assert_ok(self.structured())
        original = self.path.read_bytes()
        (self.repository / "src/behavior").write_text("changed while executing")
        result = self.finish(
            "initial", {"verdict": "passed", "findings": [], "output": str(self.output)}
        )
        self.assert_denied(result)
        self.assertEqual(self.path.read_bytes(), original)

    def move_head(self, name: str = "src/behavior", text: str = "fix") -> str:
        original = self.revision
        (self.repository / name).write_text(text)
        self.commit()
        return original

    def test_pending_receipt_finishes_at_its_reserved_revision_after_head_moves(
        self,
    ) -> None:
        self.assert_ok(self.structured())
        reserved = self.move_head()
        before = self.read()["convergence"]["reviewCycles"]
        self.assert_ok(
            self.finish(
                "initial",
                {"verdict": "passed", "findings": [], "output": str(self.output)},
            )
        )
        document = self.read()
        receipt = document["convergence"]["reservations"][0]
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(receipt["revision"], reserved)
        self.assertEqual(document["convergence"]["reviewCycles"], before)
        self.assertEqual(document["convergence"]["reviewedRevision"], reserved)
        self.assertEqual(document["gateVerdicts"][-1]["revision"], reserved)
        self.assertEqual(self.assess()["status"], "invalid")
        self.assert_denied(self.structured("test-1", "test"))

    def test_unrelated_fix_after_pending_receipt_carries_the_result(self) -> None:
        self.assert_ok(self.structured())
        self.move_head("unrelated", "changed documentation")
        self.assert_ok(
            self.finish(
                "initial",
                {"verdict": "passed", "findings": [], "output": str(self.output)},
            )
        )
        receipt = self.assert_ok(self.structured("current"))
        self.assertFalse(receipt["dispatch"])
        verdicts = self.read()["gateVerdicts"]
        self.assertEqual(verdicts[-1]["revision"], self.revision)
        self.assertEqual(verdicts[-1]["provider"], "ship-it-validation-reuse")

    def test_pending_receipt_cannot_finish_from_unrelated_history(self) -> None:
        self.assert_ok(self.structured())
        self.git("checkout", "-q", "--orphan", "unrelated-history")
        self.move_head()
        original = self.path.read_bytes()
        self.assert_denied(
            self.finish(
                "initial",
                {"verdict": "passed", "findings": [], "output": str(self.output)},
            )
        )
        self.assertEqual(self.path.read_bytes(), original)

    def test_same_identity_cannot_change_request_on_cache_hit(self) -> None:
        self.complete()
        self.assert_denied(
            self.structured("initial", "review", "--reason", "changed request")
        )

    def test_same_identity_cannot_return_passing_unverifiable_evidence(self) -> None:
        self.complete()
        self.output.write_text("modified output")
        self.assert_denied(self.structured())
        document = self.read()
        self.assertEqual(document["gateVerdicts"][0]["status"], "stale")
        self.assertEqual(
            document["convergence"]["validityDecisions"][-1]["reasons"],
            ["unverifiable-output"],
        )
        self.assertEqual(document["convergence"]["reviewCycles"], 1)
        self.assert_denied(self.structured("test-after-invalid-retry", "test"))

    def test_corrupted_review_output_cannot_authorize_test_without_assessment(
        self,
    ) -> None:
        self.complete()
        self.output.write_text("corrupted after completion")

        self.assert_denied(self.structured("manual-test", "test"))

        document = self.read()
        self.assertEqual(document["convergence"]["broadTestRuns"], 0)
        self.assertEqual(document["gateVerdicts"][0]["status"], "stale")
        self.assertEqual(
            document["convergence"]["validityDecisions"][-1]["reasons"],
            ["unverifiable-output"],
        )

    def test_changed_runtime_invalidates_review_before_test_dispatch(self) -> None:
        self.complete()
        original = os.environ.get("SAI_REUSE_TEST_ENV")
        try:
            os.environ["SAI_REUSE_TEST_ENV"] = "different runtime"
            self.assert_denied(self.structured("manual-test", "test"))
            self.assertEqual(
                self.read()["convergence"]["validityDecisions"][-1]["reasons"],
                ["environment"],
            )
        finally:
            if original is None:
                os.environ.pop("SAI_REUSE_TEST_ENV", None)
            else:
                os.environ["SAI_REUSE_TEST_ENV"] = original

    def test_symlink_scope_and_unknown_manifest_field_fail_closed(self) -> None:
        (self.repository / "src/link").symlink_to(self.output)
        self.commit()
        self.assert_denied(self.structured())

    def test_failed_test_has_no_passing_attestation_when_reused(self) -> None:
        self.complete()
        self.assert_ok(self.structured("manual-test", "test"))
        self.assert_ok(
            self.finish(
                "manual-test", {"verdict": "failed", "output": str(self.output)}
            )
        )
        result = self.assert_ok(self.structured("repeat", "test"))
        self.assertFalse(result["dispatch"])
        self.assertEqual(result["reservation"]["result"]["verdict"], "failed")
        self.assertEqual(
            [verdict["gate"] for verdict in self.read()["gateVerdicts"]],
            ["adversarial-review"],
        )

    def test_missing_declared_inputs_cannot_start_passing_coverage(self) -> None:
        for dimension in ("source", "dependencies", "policy"):
            with self.subTest(dimension=dimension):
                original = self.spec[dimension]
                self.spec[dimension] = ["absent-declared-path"]
                self.save_manifest()

                self.assert_denied(self.structured())

                document = self.read()
                self.assertEqual(document["convergence"]["reviewCycles"], 0)
                self.assertEqual(document["gateVerdicts"], [])
                self.assertEqual(
                    document["convergence"]["validityDecisions"][-1]["reasons"],
                    [dimension, "unverifiable-inputs"],
                )
                self.spec[dimension] = original

    def test_missing_new_declaration_persists_invalidation_and_blocks_reuse(
        self,
    ) -> None:
        self.complete()
        self.spec["dependencies"] = ["absent-declared-path"]
        self.save_manifest()

        self.assert_denied(self.structured("new-head"))

        document = self.read()
        self.assertEqual(document["convergence"]["reviewCycles"], 1)
        self.assertEqual(document["gateVerdicts"][0]["status"], "stale")
        self.assertEqual(
            document["convergence"]["validityDecisions"][-1]["reasons"],
            ["dependencies", "unverifiable-inputs"],
        )

    def test_empty_dependency_declaration_remains_valid(self) -> None:
        self.spec["dependencies"] = []
        self.save_manifest()

        self.complete()

        self.assertFalse(self.assert_ok(self.structured("repeat"))["dispatch"])

    def sync_revision(self) -> None:
        self.revision = self.git("rev-parse", "HEAD")
        document = self.read()
        document["workflow"]["revision"] = self.revision
        self.write(document)

    def write_file(self, name: str, text: str) -> None:
        path = self.repository / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def start_change(self) -> None:
        """Fork `base` from the fixture and commit the change on `feature`."""
        lines = "".join(f"line {number}\n" for number in range(1, 9))
        self.write_file("src/shared", lines)
        self.write_file("src/old", "obsolete")
        self.write_file("lib/helper", lines)
        self.commit()
        self.git("branch", "base")
        self.git("checkout", "-q", "-b", "feature")
        self.write_file("src/shared", lines.replace("line 1\n", "feature 1\n"))
        self.write_file("src/added", "new behavior")
        (self.repository / "src/old").unlink()
        self.commit()
        self.spec["relevance"] = {"base": "base", "reads": ["lib"]}
        self.save_manifest()

    def advance_base(self, name: str, text: str) -> None:
        self.git("checkout", "-q", "base")
        self.write_file(name, text)
        self.commit()
        self.git("checkout", "-q", "feature")
        self.git("-c", "commit.gpgsign=false", "merge", "--no-edit", "-q", "base")
        self.sync_revision()

    def test_unrelated_main_merge_keeps_verdicts_reusable(self) -> None:
        self.start_change()
        self.complete()
        self.assert_ok(self.structured("manual-test", "test"))
        self.assert_ok(
            self.finish(
                "manual-test", {"verdict": "passed", "output": str(self.output)}
            )
        )
        original = self.revision
        self.advance_base("src/mainline", "unrelated upstream behavior")
        self.assertNotEqual(self.revision, original)

        decision = self.assess()
        self.assertEqual(decision["status"], "reusable")
        for kind in ("review", "test"):
            receipt = self.assert_ok(self.structured(f"merged-{kind}", kind))
            self.assertFalse(receipt["dispatch"])
        document = self.read()
        self.assertEqual(document["convergence"]["reviewCycles"], 1)
        self.assertEqual(document["convergence"]["broadTestRuns"], 1)
        carried = [
            verdict
            for verdict in document["gateVerdicts"]
            if verdict["revision"] == self.revision
        ]
        self.assertEqual(
            {verdict["gate"] for verdict in carried},
            {"adversarial-review", "adversarial-test"},
        )
        self.assertTrue(
            all(
                verdict["provenance"]["originalRevision"] == original
                for verdict in carried
            )
        )

    def test_whole_tree_manifest_still_goes_stale_and_names_the_file(self) -> None:
        self.start_change()
        del self.spec["relevance"]
        self.save_manifest()
        self.complete()
        self.advance_base("src/mainline", "unrelated upstream behavior")

        decision = self.assess()

        self.assertEqual(decision["status"], "invalid")
        self.assertEqual(decision["reasons"], ["source"])
        self.assertEqual(
            decision["changedFiles"],
            [{"dimension": "source", "path": "src/mainline", "change": "added"}],
        )
        self.assertEqual(self.read()["gateVerdicts"][0]["status"], "stale")

    def test_main_merge_touching_a_diff_file_goes_stale_and_names_it(self) -> None:
        self.start_change()
        self.complete()
        lines = self.git("show", "base:src/shared") + "\n"
        self.advance_base("src/shared", lines.replace("line 8\n", "mainline 8\n"))

        decision = self.assess()

        self.assertEqual(decision["status"], "invalid")
        self.assertEqual(
            decision["changedFiles"],
            [{"dimension": "source", "path": "src/shared", "change": "modified"}],
        )
        self.assertEqual(self.read()["gateVerdicts"][0]["status"], "stale")
        self.assert_denied(self.structured("manual-test", "test"))

    def test_main_merge_touching_a_read_file_goes_stale_and_names_it(self) -> None:
        self.start_change()
        self.complete()
        self.advance_base("lib/helper", "rewritten upstream helper")

        decision = self.assess()

        self.assertEqual(decision["status"], "invalid")
        self.assertEqual(
            decision["changedFiles"],
            [{"dimension": "source", "path": "lib/helper", "change": "modified"}],
        )

    def test_main_merge_adding_a_file_under_a_read_directory_goes_stale(self) -> None:
        self.start_change()
        self.complete()
        self.advance_base("lib/fresh", "new upstream helper")

        decision = self.assess()

        self.assertEqual(decision["status"], "invalid")
        self.assertEqual(
            decision["changedFiles"],
            [{"dimension": "source", "path": "lib/fresh", "change": "added"}],
        )

    def test_main_merge_touching_policy_or_dependency_goes_stale(self) -> None:
        self.start_change()
        self.complete()
        self.advance_base("policy", "tightened upstream policy")

        decision = self.assess()

        self.assertEqual(decision["reasons"], ["policy"])
        self.assertEqual(
            decision["changedFiles"],
            [{"dimension": "policy", "path": "policy", "change": "modified"}],
        )

    def test_a_new_commit_in_the_diff_goes_stale(self) -> None:
        self.start_change()
        self.complete()
        self.write_file("src/another", "second change file")
        self.commit()

        decision = self.assess()

        self.assertEqual(decision["status"], "invalid")
        self.assertEqual(
            decision["changedFiles"],
            [{"dimension": "source", "path": "src/another", "change": "added"}],
        )

    def test_unusable_relevance_declarations_fail_closed(self) -> None:
        self.start_change()
        for relevance in (
            {"base": "missing-ref", "reads": []},
            {"base": "feature", "reads": ["lib"]},
            {"base": "-p", "reads": []},
            {"base": "base with space", "reads": []},
            {"base": "^base", "reads": []},
            {"base": "base", "reads": ["absent-declared-path"]},
            {"base": "base", "reads": "lib"},
            {"base": "base"},
        ):
            with self.subTest(relevance=relevance):
                self.spec["relevance"] = relevance
                self.save_manifest()

                self.assert_denied(self.structured())

                document = self.read()
                self.assertEqual(document["convergence"]["reviewCycles"], 0)
                self.assertEqual(document["gateVerdicts"], [])

    def test_unusable_relevance_invalidates_a_prior_result(self) -> None:
        self.start_change()
        self.complete()
        self.spec["relevance"] = {"base": "missing-ref", "reads": ["lib"]}
        self.save_manifest()

        self.assert_denied(self.structured("repeat"))

        document = self.read()
        self.assertEqual(document["gateVerdicts"][0]["status"], "stale")
        self.assertIn(
            "unverifiable-inputs",
            document["convergence"]["validityDecisions"][-1]["reasons"],
        )

    def test_relevance_symlink_read_fails_closed(self) -> None:
        self.start_change()
        (self.repository / "lib/link").symlink_to(self.output)
        self.commit()

        self.assert_denied(self.structured())

    def test_widening_reads_changes_the_scope_and_goes_stale(self) -> None:
        self.start_change()
        self.complete()
        self.spec["relevance"]["reads"] = ["lib", "policy"]
        self.save_manifest()

        decision = self.assess()

        self.assertEqual(decision["status"], "invalid")
        self.assertIn("scope", decision["reasons"])

    def test_identical_upstream_change_to_a_diff_file_goes_stale(self) -> None:
        self.start_change()
        self.complete()
        self.advance_base("src/shared", (self.repository / "src/shared").read_text())

        decision = self.assess()

        self.assertEqual(decision["status"], "invalid")
        self.assertEqual(
            [entry["path"] for entry in decision["changedFiles"]], ["src/shared"]
        )
