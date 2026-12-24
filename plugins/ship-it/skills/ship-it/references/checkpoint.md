# Durable ship-it checkpoint

## Worker recovery commands

`bookkeeping.py record-worker-event --checkpoint FILE --event-json OBJECT` accepts exactly `dispatchId`, `kind`, `at` (RFC 3339 UTC) and `data`. Register before native launch with `owner: null`; pass the checkpoint and dispatch ID to the worker, which binds its native identity before entry or result recording. The parent can repeat the same binding after spawn returns. Persist a worker's result before native messaging; retain the same event ID and timestamp on retries. Contradictory causal timestamps fail without changing the checkpoint.

| kind | data |
| :-- | :-- |
| `register` | `target: {issueUrl: URL}` for an existing running orchestration dispatch, or `target: {reservationId: ID}` for a pending gate reservation, or `target: {pullRequestUrl: URL, headSha: SHA}` for a hosted-state waiter matching the checkpoint’s open PR, delivery head and workflow revision while active; `owner` is null before launch (or the native worker ID for an already observed owner); `deadlineAt` is a later UTC instant |
| `adopt` | Same target and owner fields for a legacy running/blocked/failed child or reserved/completed gate; `deadlineAt` must be null because no deadline observation is available. Use a stable dispatch ID; adoption does not release ownership |
| `bind-owner` | Supply the native `owner` ID. Include `worktree` and `branch` when the host assigns the checkout at launch. The first binding records all supplied values together. Retries must match the existing binding. |
| `started` | `{}` |
| `result` | `eventId`, `status: completed\|blocked\|failed`, `checkpointPath` |
| `acknowledge` | `eventId` matching the durable result |
| `release-owner` | `hostStatus: completed\|done\|closed\|exited`, `observation` containing the native terminal evidence; an unbound failed launch instead requires `not-created` and explicit host failure evidence |
| `release-failed-launch` | `task`, `thread`, `run` and `observation` as specified in [T3 Code](t3-code.md#failed-review-launch). Releases only a bound reviewer whose failed reservation closed before model execution. Replay the same evidence and UTC timestamp. |
| `release-closed-gate` | `owner` (the actual native owner), `hostStatus: completed\|done\|closed\|exited` and `observation` with the native terminal evidence, for a gate whose reservation finished before its owner was bound. It needs a completed reservation target and an unbound (or identically bound) record, binds and releases the owner in one step and records no `started` or `result`, so it never attests the gate. Retry with the same values and timestamp |

`bookkeeping.py reconcile-workers --checkpoint FILE --observation-json '{"at":"2026-10-16T04:15:00Z"}'` returns one diagnostic per dispatch with its state, UTC deadline comparison, retained ownership and result receipt. Run once on parent resume before subsequent gates or delivery. It records only the latest reconciliation instant; it does not fabricate native delivery observations or update gates, counters, grants or orchestration results. The optional `workerRecovery` array retains one immutable result receipt per dispatch and at most 256 dispatches, including owner release evidence. Legacy checkpoints without it remain valid.

Hosted-state targets require no gate reservation and consume no convergence allowance. Register with a stable dispatch ID and a future deadline, then bind the native waiter owner. Retry the same registration on resume; an unreleased target rejects another dispatch. Timeout does not release ownership: stop the waiter and record explicit native terminal evidence with `release-owner` before replacement. On cancellation, stop the waiter and record the same host evidence; never infer owner release from a deadline or result receipt. Saved targets remain valid recovery history after the PR head or workflow state changes; a fresh registration or owner binding must match the current active PR head.

An adopted legacy record additionally carries `adopted: true` and an unknown null deadline. Missing legacy owner records block child replacement and another native review/test reservation of the same kind until explicit adoption and host terminal reconciliation. Reusable completed gate results still return without dispatch. No migration fabricates a passing gate or refunds a reservation.

Use one portable JSON checkpoint as the source of truth for a task across Claude Code, Codex, OpenCode, Copilot CLI and Sail. It is both resumable workflow state and the task context supplied to review and test gates.

## Location and identity

Resolve the data root once as `${XDG_DATA_HOME:-$HOME/.local/share}/sai/ship-it/checkpoints/`. Create it with owner-only permissions. Never store checkpoints in a repository, plugin cache or system temporary directory.

Normalize a repository identity from `remote.origin.url`: convert SCP-style SSH to its URL host/path form, lowercase the host and case-insensitive forge path, and remove credentials, query, fragment, trailing slash and `.git`. When no remote exists, resolve `git rev-parse --git-common-dir` against the repository, then use its physical absolute path. Linked worktrees therefore share an identity; independent no-remote clones cannot share a checkpoint automatically.

Canonicalize the task source before deriving its key:

- GitHub: lowercase host and owner/repository plus issue number, for example `github:github.com/owner/repo#154`.
- Jira: lowercase site host plus uppercase key, for example `jira:example.atlassian.net/ABC-12`.
- Description: normalized repository identity plus the exact resolved objective and acceptance criteria.

Encode the canonical source as compact JSON with lexicographically sorted object keys and UTF-8 text: `{sourceType, repository, issue}` for GitHub, `{sourceType, site, key}` for Jira, or `{sourceType, repository, objective, acceptanceCriteria}` for a description. Store that exact JSON serialization as the `task.canonicalSource` string. The checkpoint ID is the lowercase hexadecimal SHA-256 digest of those exact bytes. Store the document as `<checkpoint-id>.json`. This makes the same task resolve to the same file across worktrees and harnesses. Treat a hash collision or an existing file with another canonical source as a mismatch and stop.

## Format

Write UTF-8 JSON with these fields. Preserve unknown fields so a newer harness can safely add data.

```json
{
  "schemaVersion": 1,
  "checkpointId": "64 lowercase hexadecimal characters",
  "task": {
    "sourceType": "github|jira|description",
    "canonicalSource": "canonical source used for the ID",
    "sourceUrl": "URL or null",
    "title": "resolved task title",
    "objective": "resolved outcome",
    "acceptanceCriteria": ["testable criterion"]
  },
  "repository": {
    "identity": "normalized remote or absolute path",
    "defaultBranch": "main",
    "branch": "current task branch or null"
  },
  "workflow": {
    "phase": "resolve|orchestrate|explore|branch|implement|publish|review|test|pr|wait|complete",
    "status": "active|blocked|completed|cancelled|failed",
    "revision": "full commit SHA or null",
    "blocker": "specific blocker or null",
    "unresolvedQuestions": [],
    "nextAction": "one concrete action or none"
  },
  "delivery": {
    "pullRequestUrl": "URL or null",
    "pullRequestHead": "full commit SHA or null",
    "pullRequestState": "open|closed-unmerged|merged|null",
    "mergeCommit": "full commit SHA or null",
    "mergedAt": "RFC 3339 UTC timestamp or null",
    "reconciliation": {
      "status": "matched|unreachable",
      "checkedAt": "RFC 3339 UTC timestamp",
      "error": "failure text or null"
    }
  },
  "evidence": {
    "revision": "full commit SHA or null",
    "recordPath": "absolute evidence record path or null",
    "status": "disabled|missing|collecting|complete|failed|blocked|stale",
    "updatedAt": "RFC 3339 UTC timestamp or null"
  },
  "gateVerdicts": [],
  "claim": null,
  "authorization": {"grants": []},
  "bookkeeping": {
    "claims": false,
    "evidence": false,
    "telemetry": true,
    "policySource": "bundled default|repository path|explicit user request"
  },
  "risk": {
    "level": "low|medium|high|null",
    "diffClass": "docs|code|null",
    "policySource": "repository-relative path|bundled default|null",
    "matchedRules": [],
    "requiredGates": [],
    "overrideAuthorization": "exact user authorization or null"
  },
  "releasePolicy": null,
  "hostedReviewDecision": null,
  "convergence": {
    "mode": "bounded",
    "authorizedBy": null,
    "startedAt": null,
    "reviewCycles": 0,
    "fixPasses": 0,
    "fullQualityGateRuns": 0,
    "broadTestRuns": 0,
    "reservations": [],
    "reassessment": null,
    "reviewedRevision": null,
    "findings": [],
    "followUpIssues": []
  },
  "ciTriage": {
    "failures": []
  },
  "orchestration": null,
  "outcome": null,
  "createdAt": "RFC 3339 UTC timestamp",
  "updatedAt": "RFC 3339 UTC timestamp"
}
```

For a single change, a delivered `outcome` is an object with `result: merged`, `pullRequestUrl`, `pullRequestHead`, `mergeCommit`, `sourceState` (`closed`, `unchanged` or `not-applicable`), `branchCleanup` (`deleted`, `preserved` or `not-applicable`) and `completedAt`. A terminal undelivered outcome has `result: cancelled|failed`, null delivery fields, the unchanged source state, `branchCleanup: not-applicable`, a non-empty `reason` and `completedAt`. For orchestration it has `result: coordinated`, `umbrellaUrl`, each child's final PR head and merge commit, `sourceState: closed` and `completedAt`. Use JSON `null`, never an empty string, for unknown optional values. Timestamps use `Z`; commit IDs are full hexadecimal SHAs.

`delivery` records authoritative PR facts independently from workflow compliance and cleanup. `pullRequestState: merged` with its head, merge commit and `mergedAt` remains delivered while the workflow is active or blocked on a separate audit. Reconciliation failure changes only `reconciliation`; it never clears or downgrades confirmed delivery facts.

`orchestration` is null for a single change. For an approved plan or umbrella, it is an object with `umbrellaUrl` and a `children` array. Every child records `issueUrl`, dependency issue URLs, status, worker identity, worktree, branch, revision, `evidenceRevision`, `evidenceRecordPath`, `evidenceStatus`, gated head, PR URL, unresolved-thread count, merge commit, issue state and next action. Unknown optional values are null. This state supplements rather than replaces live GitHub and worker reconciliation.

`bookkeeping` is resolved from `.sai/ship-it-bookkeeping.json` or the current user's explicit request. The bundled default disables claims and revision evidence and enables local telemetry. A repository policy may disable telemetry. The checkpoint itself is mandatory in every mode. When claims are disabled, `claim` stays null and no claim comment is created. When evidence is disabled, `gateVerdicts` records each selected gate's ID, status, exact revision, provider, timestamp and bounded summary directly, and evidence status is `disabled`. When telemetry is disabled, no telemetry file or event is created.

With claims enabled, `claim` is null for Jira and description sources. For a GitHub implementation issue it repeats the claim comment's `commentId`, `commentUrl`, `holder`, `status`, `acquiredAt`, `renewedAt`, `expiresAt`, `releasedAt`, `releaseReason` and `takeover`. Before the first comment, `status` may be `pending`, with a generated holder and null comment and lease fields; resume uses that holder for the acquisition attempt. Once a comment exists, the issue comment is authoritative and status is `active` or `released`. An umbrella coordinator keeps its own claim null and stores each worker's claim fields in that child's orchestration entry.

`hostedReviewDecision` is null only until release-policy resolution. Then it is written and reused after compaction, with `status`, `reason` and `decidedAt`. `not-required` means no hosted reviewer is configured; `serviceable` names an available configured reviewer; `fallback` names the immediately activated policy fallback; `blocked` names the required reviewer and exact policy action. It is immutable except for one permitted `serviceable` to `fallback|blocked` transition after the first request reports quota, permission or unavailable service; persist that transition before continuing. Never request or poll that reviewer afterward.

`ciTriage.failures` preserves CI observations that conform to `ci-triage.schema.json`. Failure IDs are unique. A failed CI result names its observations; resolution and recurrence remain recorded after a rerun, provider recovery or source-changing fix. Unknown fields in a triage record are preserved for forward compatibility.

`authorization.grants` records scoped user authority separately from internal validation budgets. Each grant has a stable `id`, `source` (`kind: user-request|user-reply`, original `message`, `reference`, and `request`, null only for an initial request), non-empty `scope` (an array of non-empty strings; a validation extension names its counter, for example `reviewCycles`), `limits` (resource, non-negative integer `maximum` and `used`) and `status: active|ambiguous|revoked|exhausted`. Preserve explicit limits, consumed amounts and revocations. Empty limits retain bounded optional validation; they never authorize unlimited loops. A scoped reply records the concrete pending request and original reply; it needs no special phrase. Workers and resumed sessions reconcile original sources before acting; copied authority never widens scope. See [authorization.md](authorization.md).

`convergence.acceptanceRecovery`, when present, records focused confirmed acceptance failures, criterion, active grant ID, revision, correction, verification and attempt results after an internal limit. It preserves counters and does not authorize optional expansion.

### Orchestration and recovery commands

Use these section commands through `scripts/bookkeeping.py`; they share the checkpoint lock, full validation, backup and atomic replacement used by other mutations. They never replace authorization or convergence counters.

- `set-orchestration --checkpoint FILE --orchestration-json OBJECT` initializes or extends a graph with exactly `umbrellaUrl`, `children` and `nextAction`. The umbrella must match the task's `sourceUrl`. Each child input has exactly `issueUrl` and `dependencies` (other recorded child issue URLs). Identities are unique, cycles and missing dependencies are rejected, recorded children cannot be removed, and dispatched dependencies cannot change.
- `record-orchestration-event --checkpoint FILE --event-json OBJECT` takes exactly `eventId`, `kind`, `issueUrl`, `dispatchId`, `expectedRevision`, `data` and the parent's `nextAction`. Use a stable event ID across retries. An identical retry returns `applied: false`; reusing an ID with different content rejects. New events require the child's current revision and dispatch identity. A terminal child rejects delayed updates. A blocked or failed child accepts a fresh dispatch ID after live reconciliation; a completed child stays terminal.
- `record-acceptance-recovery --checkpoint FILE --recovery-json OBJECT` accepts an orchestration event form with exactly `eventId`, `failure`, `criterion`, `grantId`, `revision`, `correction`, `verification` (executed reproduction command) and `result` (`passed`, `failed` or `blocked`). The criterion must equal a recorded acceptance criterion, the revision must be current, and the referenced original grant must remain active with unspent explicit limits. Use one event ID per attempt and the same ID on delivery retry. The released `id`/`attempt` record form documented below also remains supported; both forms share the history without rewriting prior entries. Do not mix the two payload forms. Recording evidence grants no authority and replenishes no allowance.
- `relocate-checkpoint --checkpoint FILE` moves the complete validated document to the default durable checkpoint directory, preserving all state. It locks both locations, validates canonical identity, writes and verifies the destination before removing the source, rejects a conflicting destination, and accepts retries. `XDG_DATA_HOME` selects the normal durable root. Do not recreate a scratch checkpoint to relocate it.

Orchestration event data:

| Kind | Exact data fields | Checks |
| --- | --- | --- |
| `dispatch` | `worker`, `worktree`, `branch`, `revision` | Unique dispatch ID; every dependency completed; full commit ID. Use null for all three worker and checkout fields when the host assigns them at launch. |
| `child-update` | Any non-empty subset of `revision`, `evidenceRevision`, `evidenceRecordPath`, `evidenceStatus`, `gatedHead`, `pullRequestUrl`, `unresolvedThreadCount`, `mergeCommit`, `issueState`, `nextAction`, `requiredGates`, `checkpointPath`, `investigation` | Typed facts; a revision change invalidates child gates and gated head |
| `capacity-request` | `leaseId`, `gate` | Unique lease ID; records a queued request, not permission to spawn |
| `capacity-grant` | `leaseId`, `gate` | Matching requested lease; coordinator grants only after host capacity is available |
| `capacity-release` | `leaseId`, `gate` | Matching requested or active lease |
| `gate` | `gate`, `status`, `revision`, `leaseId` | Current revision; matching active lease (`leaseId: null` for `ci`, `hosted-review` and `local-checks`); status `passed`, `failed` or `blocked` |
| `terminal` | `status`, `nextAction` | Status `completed`, `blocked` or `failed`; leases released; completion requires closed issue, PR and merge facts, zero unresolved threads, matching gated head and all selected passing gates; enabled evidence must also match |

A child investigation uses `investigation: {"reason": "...", "evidence": ["..."], "verifiedRevision": "<full SHA>"}` in a child update. Its terminal completion requires a closed issue, zero unresolved threads, current gated head and selected passing gates, while PR and merge fields remain null. A revision change invalidates investigation and evidence facts.

Redispatch requires an unused historical dispatch ID and clears the prior dispatch's delivery and evidence facts. Reconcile those facts again for the replacement worker before recording completion.

Live GitHub, worker and host-capacity reconciliation remains mandatory. Recording a fact does not perform a dispatch, grant host capacity, merge a PR or close an issue.

An investigation that proves all criteria already satisfied may complete through `transition --phase complete --status completed --outcome-json OBJECT`. Use `result: already-satisfied`, a non-empty `reason`, `evidence` (non-empty array of observed facts or reproduction references), `verifiedRevision`, `sourceState: closed`, `branchCleanup: preserved|not-applicable` and `completedAt`. Delivery fields remain null. Every selected gate must pass on the verified workflow revision. With evidence enabled, the helper reads the current complete record in the configured durable evidence directory and checks its task identity, revision, acceptance criteria and selected results. Close and verify the source issue before recording this outcome; never manufacture a PR or merge commit for an investigation.

`convergence` is the shared cross-harness budget state. In bounded mode, `authorizedBy` is null, `startedAt` is set when the first review worker starts, counters are monotonic, and follow-up issue URLs are unique. `reviewCycles` counts Code Adversary dispatches, `fixPasses` counts fix passes spent before their first edit and `fullQualityGateRuns` counts complete local quality-gate runs inside the validation loop. `reviewedRevision` is the full SHA the last completed review cycle attested, or null. `findings` holds that cycle's surviving findings as bounded entries with `id` (`F1`, `F2`, …), `label` (`blocking|issue|question`), `location` (`path:line`), `summary` (one sentence) and `disposition` (`open|fixed|follow-up|blocked`); a `follow-up` entry has its issue URL in `followUpIssues`. Exhaustive mode requires an original user request or a clear approval of a concrete bounded pending request recorded in `authorization.grants` and referenced by `authorizedBy`. No repository risk level, harness, coordinator, worker-rules file, spawn prompt or compaction summary may create or widen it; a verified original grant remains valid across resume.

Validate these invariants in addition to field presence and types:

- `checkpointId` equals the filename and the digest of `task.canonicalSource`; `acceptanceCriteria` is non-empty.
- `status: blocked` has a non-empty `blocker` and actionable `nextAction`; other statuses have a null blocker.
- `phase: complete` and a non-null `outcome` occur together with `status: completed|cancelled|failed`; active and blocked states have a null outcome. Completed means delivered, cancelled means explicitly cancelled, and failed means a terminal failure ended the run.
- A merge commit requires a PR URL and PR head. A completed single-change outcome repeats the matching delivery values.
- A matched merged delivery has `pullRequestState: merged`, a non-null `mergedAt` and a null reconciliation error. Open and closed-unmerged PRs have no merge facts. A later unreachable observation preserves the last confirmed PR state and merge facts.
- Evidence is `disabled` when bookkeeping evidence is off. When enabled, it is `missing` before the first task commit; otherwise its revision and record path identify the current revision's valid evidence record, and `complete` requires the exact workflow revision.
- With claims enabled, an active GitHub implementation checkpoint has exactly one claim comment for its holder. Repository or GitHub writes require `status: active`, an unexpired `expiresAt`, and values reconciled with the authoritative issue comment. A completed checkpoint with a claim has released it with reason `merged`. With claims disabled, `claim` remains null and writes need no claim lease.
- Before validation, risk has a level, a diff class, a policy source and unique required gates. A lower level than an earlier revision, matching rule or resumed checkpoint requires non-null explicit override authorization; a null level recorded before the first commit is not a floor.
- Before validation, `releasePolicy` is non-null, normalized from repository instructions and live forge policy, and has a successful reconciliation timestamp. A material policy change invalidates hosted-review and CI evidence.
- Before validation, convergence mode and counters conform to `convergence-policy.json`. Review, test, CI and hosted feedback update the same counters; bounded optional validation never exceeds two review cycles, one fix pass, one full local quality gate inside the validation loop or 90 elapsed minutes. Focused acceptance recovery follows active scoped authority without resetting those counters. `reviewedRevision` is non-null only when `reviewCycles` is positive; a `blocked` finding occurs only with `status: blocked`; every `follow-up` finding has a URL in `followUpIssues`.
- Every CI triage failure has a unique identity derived from revision, workflow, job and attempt. A resolved failure has a resolution; an open failure does not. Rerun authorization never exceeds its recorded limit.
- An orchestration checkpoint has one child entry for every native subissue; each dependency names another recorded child. With evidence enabled, a completed child has `evidenceStatus: complete` and its evidence revision equals its gated PR head. With evidence disabled, its evidence status is `disabled` and its checkpoint gate verdicts all pass on the gated PR head.
- `createdAt` never changes and is not later than `updatedAt`.

## Phase handoffs

Optional `handoffs` retains one receipt per `draft-published` and `before-pr-loop` boundary: stable `id`, `boundary`, `status` (`pending|accepted|fallback`), `revision`, compact `brief`, `claimBinding` (existing comment ID and holder, or null), plus accepted `worker` and `inputTokens` or fallback `reason`. Legacy checkpoints omit the array. Update only with `bookkeeping.py handoff --checkpoint FILE --handoff-json OBJECT`; see [handoff.md](handoff.md). Handoffs preserve all other checkpoint state and never reset budgets or verdicts.

## Safe writes

Validate the complete next document before replacing state. Write it to a same-directory temporary file with owner-only permissions, flush and sync it, preserve the current valid file as `<checkpoint-id>.json.bak`, then atomically rename the temporary file over the checkpoint. Never record successful completion before its operation succeeds. Allowance reservations intentionally persist before work starts; failed/interrupted attempts retain consumption. A failed write leaves the previous checkpoint authoritative.

Use `python3 <skill-dir>/scripts/bookkeeping.py policy --repository <root>` once during resolve, adding `--enable claims,evidence,telemetry` only for features the current user explicitly enabled. Use `bookkeeping.py transition` for every checkpoint phase or status transition so each transition is one validated call; pass the complete outcome object through `--outcome-json` for a terminal transition. Never write an ad-hoc state helper and never hand-edit the checkpoint JSON: every write below takes the checkpoint lock, validates the whole document and replaces it atomically. Claim and evidence operations run only when enabled. Telemetry runs by default and is skipped only when the returned policy disables it.

```text
bookkeeping.py create --repository ROOT --identity IDENTITY --source-json SOURCE --title T --objective O --criteria-json ARRAY [--source-url U] [--default-branch B] [--branch B] [--enable FEATURES] [--grant-json GRANT]... [--checkpoint-dir DIR]
bookkeeping.py set-risk --checkpoint FILE --risk-json OBJECT
bookkeeping.py set-release-policy --checkpoint FILE --policy-json OBJECT
bookkeeping.py set-hosted-review-decision --checkpoint FILE --decision-json OBJECT
bookkeeping.py record-gate --checkpoint FILE --verdict-json OBJECT
bookkeeping.py add-grant --checkpoint FILE --grant-json OBJECT
bookkeeping.py record-acceptance-recovery --checkpoint FILE --recovery-json OBJECT
bookkeeping.py set-findings --checkpoint FILE --dispositions-json OBJECT
bookkeeping.py resolve-reassessment --checkpoint FILE --resolution-json OBJECT
bookkeeping.py attest-review --checkpoint FILE --revision SHA --summary TEXT [--gate GATE] [--command TEXT]...
bookkeeping.py record-ci-failure --checkpoint FILE --failure-json OBJECT
bookkeeping.py request-ci-rerun --checkpoint FILE --request-json OBJECT
bookkeeping.py settle-ci-rerun --checkpoint FILE --settlement-json OBJECT
```

- `create` takes the canonical source object (`{sourceType, repository, issue}`, `{sourceType, site, key}` or `{sourceType, repository, objective, acceptanceCriteria}`), derives `task.canonicalSource`, the checkpoint ID and the file name, defaults `--checkpoint-dir` to the data root above and writes owner-only at phase `resolve`. An existing file for the same source is reported with `created: false` and left untouched; another source at that name stops. Claims stay `null`: their protocol writes them.
- `set-risk` takes `level`, `diffClass`, `policySource`, `matchedRules`, `requiredGates` and optional `overrideAuthorization`; a level below the recorded one needs the override, which later calls keep. An absent or null `overrideAuthorization` keeps the recorded one; any other value that is not a non-empty string is refused.
- `set-release-policy` takes exactly the normalized object and enums from the release contract and rejects anything else. A material change (anything but `resolvedAt`) marks passed `ci` and `hosted-review` verdicts `stale`.
- `set-hosted-review-decision` takes `status` (`not-required|serviceable|fallback|blocked`), `reason` (at most 500 characters) and optional `decidedAt` (RFC 3339 UTC, default now), and stores exactly `status`, `reason` and `decidedAt`. A present `decidedAt` that is not a strict UTC RFC 3339 timestamp (`YYYY-MM-DDTHH:MM:SSZ`, optional fractional seconds, `Z` or `+00:00`) is refused with exit 2 and the file unchanged; only an absent one defaults to now. The first call accepts any status. Afterward only `serviceable` to `fallback` or `blocked` is accepted, once; every other call, including a repeat of the same status, is refused and leaves the file unchanged.
- `record-gate` takes `gate`, `status` (`passed|failed|blocked`), `revision` (the current workflow revision), `provider`, `summary` (at most 500 characters) and optional `timestamp`, `model`, `url`; a present `timestamp` must be a strict UTC RFC 3339 timestamp, otherwise it is refused with exit 2 and the file unchanged; it replaces a verdict with the same gate, revision and provider. It is refused while evidence is enabled, because the evidence record owns verdicts.
- `add-grant` appends one complete grant (same object as `create --grant-json`) to an existing checkpoint for a resumed run or a later user reply. It refuses an ID already recorded, an empty `source.message` and a `scope` that is not a non-empty array of non-empty strings, and leaves every recorded grant, revoked or exhausted included, unchanged.
- `record-acceptance-recovery` appends an entry to `convergence.acceptanceRecovery`: `id`, `failure`, `criterion`, `grantId`, `revision` (full SHA), `correction`, `verification` (the focused command) and an `attempts` array. The first call takes those fields and an optional `attempt` (`result` `passed|failed|blocked`, `revision`, `summary` of at most 500 characters); a recorded `id` takes only `{id, attempt}`, which appends a timestamped attempt and changes nothing else. It refuses a `grantId` that is unknown or not `active`, including on a later attempt, and never touches a convergence counter or reservation.
- `set-findings` maps finding IDs to `open|fixed|blocked` or `{"disposition":"follow-up","followUpIssue":URL}`, which also appends the URL to `followUpIssues`; `blocked` needs a blocked workflow, and any unresolved finding marks a re-attestation `stale`.
- `record-ci-failure` takes one complete triage record (`ci-triage.schema.json`) and appends it or replaces the record with the same `failureId`. It checks the record against the schema constraints (required fields, enums, patterns, bounds, exact keys, strict UTC timestamps, encodable text), then runs the full-set validation of `ci_triage.py validate` and writes nothing when either fails. A resolved record is never reopened and no command deletes a record, so history stays. `rerunsUsed`, `rerunRequest` and an absent `rerunAuthorization` come from the stored rerun group; a new group starts at `rerunsUsed: 0` and `rerunRequest: null`.
- `request-ci-rerun` takes `rerunGroupId` and optional `recordedAt` and sets `rerunRequest` (`requestedAttempt: rerunsUsed + 1`) on every record of the group, within `rerunAuthorization.maxAttempts`. `settle-ci-rerun` takes `rerunGroupId` and `outcome` (`accepted|not-accepted`), clears the request on every group record and, for `accepted`, advances `rerunsUsed` to the requested attempt. Both refuse a missing or wrong-state request. See [ci-triage.md](ci-triage.md).
- `resolve-reassessment` records the owner's decision on a pending `convergence.reassessment` and unblocks the workflow. It takes `grantId`, `decision` (at most 500 characters), `revision` (the current workflow revision), `findings` (one `{id, disposition: fixed}` or `{id, disposition: follow-up, followUpIssue: URL}` for exactly each reassessment finding) and an optional `nextAction`. The grant must be active, scoped to `reassessment` and unused by an earlier resolution: record the owner's reply with `add-grant` first. `fixed` needs a revision other than the reassessed one. It sets those dispositions, appends follow-up URLs, appends `{reassessment, grantId, decision, revision, findings, resolvedAt}` to `convergence.reassessmentResolutions`, sets `reassessment` to null and the workflow to active. Counters, reservations and grant limits stay unchanged, so it grants no review or fix allowance. An identical retry returns `applied: false`; any other call without a pending reassessment is refused.
- `attest-review` records the `ship-it-convergence` re-attestation for the current revision from the stored findings, and is refused unless the completed review failed with findings that are all `fixed` or `follow-up`; a clean review is carried to a new head by `assess` and `reserve`.

## Creation and resume

On a fresh task, run `bookkeeping.py create` to write the checkpoint with `phase: resolve`, `status: active`, no revision, and task resolution as `nextAction`. Then advance to `explore` only after the source and acceptance criteria are complete.

When the file exists, migrate only the known legacy shapes before validating current required fields. A schema v1 checkpoint that has every previously required field may lack any subset of `risk`, `claim`, `ciTriage` and `convergence`, including only one of those fields, and may also lack `releasePolicy`, `bookkeeping`, `gateVerdicts` or `hostedReviewDecision` because they were added in successive ship-it versions. This preserves the older migration case including only `ciTriage` among the newer optional fields. A previously valid terminal single-change outcome may lack `branchCleanup`; add `branchCleanup: not-applicable` so its recorded delivery remains reportable without inventing cleanup. Validate that legacy document, add a null claim or release policy when absent, add empty `gateVerdicts`, and add `hostedReviewDecision: null` for resolution after resume. Legacy runs used mandatory bookkeeping, so when `bookkeeping` is absent add claims enabled only for a GitHub implementation source, evidence and telemetry enabled, and `policySource: legacy compatibility`; do not silently apply the new default-off policy to in-progress state. Add `authorization: {"grants": []}` when absent without inventing a grant; recover the original user source before action. Add the risk object with `level`, `diffClass` and `policySource` null and empty `matchedRules` and `requiredGates` when absent, add `diffClass: null` to a risk object that lacks it, add `ciTriage: {"failures": []}` when absent, and add bounded convergence with null start and zero counters when absent. For a convergence object written before `reviewedRevision` and `findings` existed, add `reviewedRevision: null` and `findings: []` only when `reviewCycles` is zero. When `reviewCycles` is positive, reconstruct both fields only from unambiguous revision-bound review evidence; if that evidence lacks the attested revision or structured surviving findings, stop with the checkpoint path and the action to rerun review rather than inventing empty review state. Preserve every other field, then write atomically with `overrideAuthorization` null. This migration adds unknown state; it never selects or lowers risk, invents ownership, invents a CI observation, spends validation budget or invents release requirements. Missing any other required field remains invalid. Do not silently repair or replace invalid state.

1. Recompute the ID from `task.canonicalSource`; it must match both `checkpointId` and the filename.
2. Compare the resolved task source and repository identity with the checkpoint. They must match exactly after normalization.
3. Reconcile Git before edits: current repository identity, default branch, task branch, `HEAD`, dirty files and ancestry.
4. For GitHub work, resolve the checkpoint's stored PR URL before using issue links, then read that exact PR with `gh pr view <url> --json url,state,headRefOid,mergeCommit,mergedAt`. Pass the successful object to `bookkeeping.py reconcile-delivery --pull-request-json`; on a remote read failure pass its bounded error to `--failure`, preserve confirmed facts, report the failure and stop before planning or delivery work. When claims are enabled, also reread the claim comment and reconcile it with checkpoint ownership. For Jira, reread its status without mutating it.
5. Route the helper result before planning: `merged` advances directly to completion verification without push, merge, local validation or hosted validation; `open` resumes the recorded PR at its authoritative head; `closed-unmerged` stops with reopening or replacement as the recovery action. An identity mismatch or conflict with confirmed merge facts stops without changing the checkpoint.
6. Reread the source issue separately from the PR. Issue closure never follows from `pullRequestState`; apply and verify the resolved closure policy during completion.
7. Update other stale but unambiguous facts atomically, then continue from `workflow.nextAction` rather than replaying completed phases.

Safe reconciliation cases:

- `HEAD` equals the recorded revision: continue after external-state checks.
- `HEAD` descends from the recorded revision and every intervening commit belongs to this task: inspect it, update the revision, and invalidate review or test evidence from the older revision.
- The current evidence record matches `HEAD`: validate it and continue collecting only the results still pending for that revision.
- GitHub already shows the recorded PR merged: preserve delivery, record its actual head, merge commit and `mergedAt`, then advance directly to completion verification even when compliance or cleanup remains blocked.
- The issue is closed and its linked PR is merged: finalize only after verifying the merge contains the task revision.

## Recovery stops

Stop before repository changes and report the checkpoint path plus exactly one recovery action:

- Invalid JSON, missing required fields, bad enums or an ID mismatch: restore the `.bak` after inspecting it, or move the invalid file aside and explicitly restart the task.
- Different canonical source or repository identity: open the task in the matching repository, or explicitly start a distinct task; never rewrite identity in place.
- Recorded revision descends from the current `HEAD`, histories diverge, unrelated dirty files overlap, or intervening commits cannot be attributed: switch to the recorded task branch/worktree or reconcile the Git history manually.
- A different PR URL conflicts with the stored identity: inspect the issue and choose the authoritative PR before resuming. A matching open PR uses its remote head; a matching closed-unmerged PR needs an explicit reopen or replacement decision.
- With claims enabled, a missing, expired, conflicting or mismatched GitHub claim follows the claim contract's reconciliation or audited takeover flow; never rewrite ownership in the checkpoint alone. With claims disabled, any non-null claim is invalid.
- Missing, invalid or mismatched evidence: restore its `.bak` after inspection, or rerun the required evidence for the current revision; never advance with an older record.
- Closed issue without a verifiable merged PR, or merged PR that does not contain the recorded revision: inspect the external state and correct it before completion.
- `status: blocked`: perform the named `nextAction`; resume only after verifying the blocker is gone.
- `status: completed`: report the recorded outcome after checking it still matches GitHub. If the PR, merge or issue state no longer matches, stop and inspect that external state; do not reopen or overwrite the task.
- `status: cancelled|failed`: report the recorded reason and released claim, then stop. Resume only on an explicit restart instruction; atomically clear the terminal outcome, set status active, and follow audited claim takeover before any repository or GitHub write.

Never infer success from an advanced phase name. Revision, PR, issue and merge facts must agree before advancing or finalizing.

Validation reservations use `bookkeeping.py reserve` and `finish` under the same checkpoint lock as transitions. Do not manually change counters. `reservations` preserves request, ordinal, status and immutable completed result; `broadTestRuns` counts broad passes. Legacy checkpoints gain empty receipts without resetting any counter. A spent review lacking historical attestation requires evidence recovery. See [convergence.md](convergence.md) for receipt reconciliation and reassessment.

Structured reservations retain `inputManifest`, its captured `inputSnapshot`, the canonical input fingerprint and completed `outputArtifact` path/digest. `convergence.validityDecisions` records each current-head assessment and changed dimensions without spending a gate allowance. Verified unchanged results retain their original receipt and current-head gate provenance; invalidated verdicts become stale. See [validation-reuse.md](validation-reuse.md). Never replace missing criterion evidence with a blanket passing attestation.

For a verified coordinator restart, [bookkeeping.py recover-test-path](t3-code.md#test-receipt-after-a-coordinator-restart) stores the one-use grant, original and completion PATH digests and T3 references in the reservation's `pathRecovery`. It retains the original inputs and the partial result's untested criteria.

## Repository identity recovery

Creation requires the supplied repository identity to equal the canonical task repository. To recover an existing GitHub checkpoint with an issue URL or `github:owner/repo:issue` stored as its repository identity, run:

```bash
python3 scripts/bookkeeping.py repair-repository --checkpoint FILE --repository WORKTREE --source-json '{"sourceType":"github","repository":"github.com/owner/repo","issue":123}'
```

Supply the exact stored canonical source, including a legacy `owner/repo` repository when present. The helper preserves that representation and checkpoint hash while deriving the normalized GitHub repository identity, then verifies the worktree's single Git origin identifies that same repository. It rejects conflicting issue numbers, different repositories and ambiguous legacy identities. It changes only `repository.identity` and appends provenance to `repository.identityRepairs`; task data, timestamps, grants, counters, receipts and unknown state remain intact. Retrying an already repaired checkpoint performs no write. Replacement uses the existing checkpoint lock, atomic write and backup mechanism.
