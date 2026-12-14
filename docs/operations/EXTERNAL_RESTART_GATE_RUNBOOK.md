# External Restart Gate — Operator Runbook

Status: design and operator procedure only. No FadeHost control-plane setting, deployment secret, process supervisor, or production restart behavior has been changed or verified by this document.

## 1. Purpose and safety invariant

The bot must not start trading after a persistence failure until an owner has inspected and reconciled the durable state. The in-process persistence latch and the marker under `/data` are not sufficient: the marker is best-effort and may be impossible to write when the persistent volume is unavailable.

The required invariant is:

> If the bot reports a persistence failure, every automatic restart path remains held outside the affected `/data` volume until an authorized operator explicitly releases the hold after state reconciliation.

A successful process restart, a healthy container status, or the absence of a marker is not evidence that the saved trading state is current.

## 2. Required control-plane properties

The selected host-level mechanism must:

- Be controlled outside the bot process and outside the `/data` persistent volume.
- Default to HOLD when its state is missing, unreadable, expired, or inconsistent.
- Prevent all restart paths: crash restart, health-check restart, manual restart, deploy/redeploy, scale-up, host recovery, and scheduled restart.
- Remain held across container replacement and host restart.
- Require authenticated owner/operator action to release; bot code must never clear the hold.
- Record who set/released the hold, when, why, and the reviewed state/backup identifiers.
- Expose a verifiable status to the operator before any process start.
- Avoid storing bot tokens, customer data, TXIDs, wallet addresses, or trade state in the gate metadata.

If the hosting platform cannot provide a durable external hold with these properties, the deployment must remain stopped after a persistence incident until a human-controlled platform procedure can guarantee that no automatic start is possible.

## 3. Incident procedure — persistence failure

1. Treat the process as unsafe for further trading. Do not restart it to see whether it recovers.
2. Set the independent host-level control to HOLD/NO-START using the hosting control plane or the documented human escalation path.
3. Verify the hold is active and covers every restart/deploy/recovery path. Capture the control-plane confirmation reference.
4. Preserve the existing persistent volume. Do not delete, rename, overwrite, or repair the JSON state in place.
5. Export a read-only copy of the state and relevant sanitized operational logs. Keep the original untouched.
6. Create a separate backup copy and record checksums, timestamps, file sizes, and filesystem errors. Do not treat a successful copy as proof that the original was current.
7. Reconcile the last known trade lifecycle, channel message IDs, public quota date/count, candle identity, and persistence-failure time against Telegram and the operator's records.
8. If any notification outcome is ambiguous, keep it uncertain and inspect the target channel manually. Never resend solely because a local acknowledgement is missing.
9. Validate the sanitized state with the development importer/startup guard in an isolated environment. This is a compatibility check, not permission to deploy.
10. Require an owner-reviewed recovery decision and a tested restore/rollback plan before changing the production volume.

## 4. Release procedure

Release HOLD only after all of the following are recorded:

- The exact failure cause is understood or bounded.
- A verified backup and rollback copy exist.
- The actual state file passes schema and semantic validation.
- The active trade and every channel publication pointer are reconciled.
- No uncertain Telegram send is being blindly retried.
- The operator confirms the persistent volume is mounted and writable and that file and directory durability behavior is acceptable.
- The owner explicitly authorizes release for a single controlled start.
- Monitoring and a human operator are available during that start.

Release the external gate first, then start one instance only. Do not run old and new senders concurrently. If any state mismatch, persistence error, or ambiguous delivery appears, reassert HOLD immediately.

## 5. Mandatory verification tests before production use

Run these against a non-production service and document evidence:

- Set HOLD, then attempt each restart path listed in section 2; every attempt must remain stopped.
- Restart the host/control plane while HOLD is active; the hold must survive.
- Remove or make unreadable the gate metadata; the system must fail closed.
- Simulate `/data` unavailable/read-only and prove the independent hold still prevents restart.
- Attempt release with an unauthorized identity; it must be rejected and audited.
- Release with the authorized operator, verify a single start, and verify the audit trail.
- Confirm deploy/redeploy cannot bypass the hold.
- Exercise rollback and prove the old state remains recoverable.

A screenshot or written operator assertion alone is not sufficient evidence for restart-path coverage; retain platform audit events or test records for each path.

## 6. Current GOLD AI ELITE status

- The development branch has an in-process fail-closed persistence latch and a best-effort marker under `/data`.
- The marker cannot guarantee safety if the same volume is unavailable.
- This runbook does not implement a host-level gate and does not prove FadeHost supports the required control-plane behavior.
- No sanitized production state file has been supplied or validated.
- No production restart, migration, merge, or deployment is authorized by this document.

## 7. Owner acceptance record

Before production use, record: platform mechanism and configuration reference; tested restart paths; operator identity; test date; state/backup checksums; recovery decision; and explicit owner release approval. Do not put secrets or customer/payment data in this record.
