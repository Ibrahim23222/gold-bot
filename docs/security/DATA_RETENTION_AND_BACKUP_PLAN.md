# Data Retention, Erasure, and Backup Protection Plan

Status: partial development implementation; NOT production-ready. The owner-approved schedule is policy v1.2 (2026-12-14). retention_manager.py provides owner-controlled legal holds, read-only dry-run planning, and explicitly gated test-database cleanup. It remains test-only, is not imported by the live bot, has no scheduler, and refuses production hosting paths. No production data has been purged. Linked legal holds are checked before profile minimization, including both parties in referral relationships. Encrypted off-host backups, external signed audit checkpoints, full customer erasure, production scheduling, and production execution remain unimplemented.

## 1. Current state

- The admin SQLite database contains account identifiers and profile fields, admin-role records, subscription records, payment requests and chain-verification metadata, referral/discount records, VIP membership/invite state, operational notifications, and audit events.
- `vip_memberships.invite_link` and `vip_membership_actions.invite_link` are bearer-like access URLs. Restrict access to owner/operator workflows, never copy them into audit details or logs, revoke them when expired/cancelled/consumed as applicable, and include any retained values in the backup and expiry review.
- Referral codes, reward codes, discount codes, redemption rows, and referral beneficiary IDs are commercial/customer-linked data. Keep only the records needed to enforce one-use/non-stacking rewards, resolve disputes, and reconcile subscriptions; include them in the retention schedule.
- `app_settings` currently stores the TRON receiving address and its update actor/time. The receiving address is configuration/payment-routing data, not a wallet private key; do not store private keys, bot tokens, or backup keys in this table.
- Admin records contain Telegram IDs, role, activation state, and who added the operator. Retain only as needed for access control and accountability, and remove/deactivate access promptly when no longer authorized.
- Payment requests retain the TXID, sender/receiver addresses, amount, token contract, network/chain metadata, and receiver-address snapshot needed for reconciliation and accounting. The same primary record also has a free-text rejection_reason field (bounded by the admin backend to 500 characters); it is not duplicated into audit details, but it remains personal/operator-entered data that must be included in the approved retention and erasure review.
- The payment_requests table also has a nullable `notes` column. No writer was found in the reviewed application modules; treat it as unused legacy/free-text storage, do not populate it without a defined purpose and length/format controls, and include any existing values in a retention/erasure review.
- The schema also contains a generic `notifications` table with message and error fields. No active writer was found in the reviewed owner-console, background-job, payment, VIP, report, or trade modules; confirm its intended use and sanitize any future writer before activation.
- The separate `trade_notifications` outbox stores the exact rendered signal/result message in `message_text` so delivery can be retried or reconciled without changing the published content. Treat this as retained trading/operational content, restrict access, and include it in the approved retention and backup lifecycle. Current templates do not require customer payment details in this field.
- The trade ledger also stores `trade_events.details_json`, `trades.close_reason`, and Telegram publication message IDs. These are trading/operational records, not customer support notes; keep details limited to fixed trading metadata and bounded close reasons, never put customer identifiers, payment evidence, invite URLs, secrets, or free-form customer text in them.
- Audit details have been minimized in the development branch: payment confirmation does not duplicate TXID or customer Telegram ID; referral reward events do not duplicate beneficiary IDs; discount-code creation records that a code was created without duplicating the redeemable code; user block events redact the customer ID; payment rejection and subscription events record that a reason was supplied without copying the free-form reason into audit details. Audit actor IDs and some admin-target IDs remain for operator accountability and must be included in the approved retention schedule.
- Local backup files are currently plaintext. Local file permissions and integrity checks do not provide encryption, off-host disaster recovery, or protection from a compromised host administrator.
- Retention durations are approved in policy v1.2. Only the limited test-only actions described above have code and tests; the remaining class-to-table/column mapping and review must be completed before any scheduler or production erasure job is enabled.

## 2. Data classes and retention decision required

| Data class | Examples | Approved policy mapping / remaining implementation work |
| --- | --- | --- |
| Account/profile | Telegram ID, username, first/last name, blocked status | Retain while subscription is active; remove unnecessary personal data or anonymize within 6 months after expiry, subject to holds and recordkeeping obligations. Map each profile column before enabling deletion. |
| Payment evidence | TXID, sender/receiver addresses, amount, contract, chain status, timestamps, receiver snapshot, rejection reason | Incomplete/rejected requests: 6 months after closure. TXID/payment/accounting/tax evidence: applicable statutory period; at least 6 years where Saudi tax-record rules apply, or longer if required. Confirm the applicable basis with qualified local advice before deletion. |
| Subscription/access | Package, start/end, status, VIP membership action | Account/subscription data remains while active; unnecessary personal data is removed/anonymized within 6 months after expiry. VIP membership logs: 12 months after expiry. |
| Audit/security events | Actor, action, internal target, timestamp, limited reason metadata | 12 months under approved policy v1.2; deletion is blocked until signed external checkpoints or a verified segmented-chain anchor exists. Map audit rows/fields and implement deletion only with a tested legal-hold and payment-evidence exception workflow. |
| System error logs | Sanitized application error records | 45 days under approved policy v1.2 for sent rendered Outbox message text; unresolved delivery states remain retained. No automatic log deletion is currently enabled. |
| Delivery/operational records | Outbox text, Telegram message IDs, retry/error states | Sent rendered Outbox message text: 45 days after successful send. Outbox idempotency/metadata: 12 months after action completion. Uncertain/pending/in-flight/retry states remain until resolved; message IDs and dependent trade references are preserved until safe metadata expiry. |
| Trade ledger/events | Signal levels, event type, `details_json`, close reason, channel publication message IDs | Closed/cancelled-maintenance trade and dependent event/publication records: 12 months from closure/cancellation. Open trades are never deleted. Test-only cleanup requires dependent notification metadata to be safely expired and no hold. |
| Admin identity/access | Admin Telegram IDs, roles, activation state, added_by | Remove/deactivate access promptly when authorization ends. The retention period for historical admin identity records needs explicit table-level mapping; audit events follow the 12-month policy unless a hold applies. |
| VIP access links/actions | Invite URLs, customer ID, subscription/action state, expiry and delivery status | Invite URLs are bearer-like and must be revoked immediately on use, cancellation, or expiry. VIP membership logs: 12 months after subscription expiry. |
| Discounts/referrals | Redeemable codes, referrer/beneficiary IDs, redemption and reward rows | 12 months after use or expiry under approved policy v1.2; referral rewards have no business expiry and remain preserved; payment-linked rows are not deleted until FK-safe archival and statutory evidence separation are implemented. |
| Application configuration | TRON receiving address, setting key, update actor/time | No specific duration is approved. Retain only current routing configuration and necessary change evidence; never store private keys or service tokens. |
| Backups | SQLite copies and off-host copies | 15-day target only after secure, encrypted, restorable backups exist. Current local backups are plaintext; no production retention job is active. |
| Secrets | Bot token, integration/bootstrap secrets, backup encryption keys | Never store in database, source control, logs, or backup metadata; use a dedicated secret manager/environment injection and rotate on exposure. |

## 3. Customer erasure workflow — not implemented

1. Accept an authenticated owner request and identify the account internally.
2. Check active subscriptions, unsettled payment requests, disputes, fraud/duplicate-payment investigations, legal holds, and any applicable recordkeeping obligations.
3. Produce a dry-run report listing affected tables and dependent records without changing data.
4. Separate profile data from records that must be retained. Where permitted, delete or anonymize profile fields while retaining the minimum payment/accounting evidence under a non-public internal reference.
5. Apply the approved changes transactionally with foreign-key and referential-integrity checks. Never cascade-delete payment evidence or audit events by default.
6. Write a minimal audit event containing the action, actor, timestamp, and internal request reference; do not reinsert the deleted Telegram ID or free-form personal data into the audit event.
7. Verify that active access is revoked where required, that no orphan rows remain, and that user-facing systems no longer expose erased profile data.
8. Propagate deletion/anonymization to backups according to their lifecycle. If immediate selective deletion from immutable backups is impractical, document the backup expiry window and prevent restoration from reintroducing erased data without replaying the erasure ledger.
9. Record completion and any retained categories with the reason and approved retention basis.

No automated erasure endpoint or retention scheduler may be enabled until policy v1.1 is mapped to concrete tables/columns, unresolved trade/admin/configuration categories are decided, a qualified review confirms applicable obligations, and dry-run, legal-hold, referential-integrity, backup-expiry, and restore tests pass.

## 4. Encrypted off-host backup target architecture — not implemented

- Generate a fresh data-encryption key for each backup; use authenticated encryption from a vetted cryptographic library (for example AES-256-GCM) and a unique nonce per encryption key.
- Wrap each data key with a key-encryption key held in a separate managed key service or equivalent isolated secret manager. The decryption key must not live beside the backup or solely on the same FadeHost volume.
- Encrypt before transfer. Avoid plaintext staging files; use restrictive temporary-file permissions and securely remove temporary plaintext after successful verification.
- Upload to a separate account/provider with private access, TLS, least-privilege credentials, versioning/object lock where supported, and a documented retention/lifecycle policy.
- Store only non-sensitive backup metadata (backup ID, creation time, schema version, ciphertext checksum, encryption key version, and integrity result). Never put bot tokens, wallet private keys, customer IDs, TXIDs, or raw payment data in object names or metadata.
- Verify ciphertext checksum and authenticated decryption in an isolated restore environment; run SQLite integrity checks and application-level reconciliation before accepting a restore.
- Test key rotation, revoked credentials, unavailable key service, partial upload, corrupted ciphertext, and recovery from a separate operator identity.
- Define backup frequency, recovery-point objective, recovery-time objective, retention, and deletion propagation only after the owner approves the operational and recordkeeping requirements.

## 5. Release gates

- Map the owner-approved policy v1.1 to every table/column and resolve categories without an approved duration.
- Implement and test the erasure/legal-hold workflow, including dry-run, payment-record exceptions, rollback, and restore verification.
- Encrypted off-host backup implementation with separate key custody.
- Successful isolated restore drill and reconciliation report.
- Monitoring for backup age, upload failures, integrity failures, and restore readiness.
- Explicit owner approval before any production data mutation or FadeHost integration.


## 6. Audit hash-chain limitations

- Schema v11 adds a SHA-256 hash chain over the ordered audit record fields and provides an integrity-check function. New audit writes verify the entire existing hash chain before appending and refuse to append if any earlier link or record hash is invalid.
- The integrity checker validates the complete chain and reports the first broken record. This detects ordinary row edits, deletions, insertions, and reordering that do not also rebuild the chain.
- This is application-level tamper evidence, not tamper-proof storage. A privileged actor with direct database access can rewrite the entire chain. No external signed checkpoint or off-host immutable anchor exists yet.
- SQLite requires hash metadata on new audit inserts and prevents rewriting the two hash-link columns. Updates to the underlying event fields and DELETE remain possible so an approved erasure/retention workflow is not blocked. A hard append-only rule could conflict with approved erasure, retention expiry, correction, or legal-hold workflows. Do not add those triggers until the approved class-level policy is mapped to tables/columns and the owner approves the resulting erasure/retention implementation.
- The approved audit-log retention window is 12 months, but the current chain assumes the full retained history begins at the zero-hash genesis. Deleting expired oldest rows would make the remaining chain fail verification. Do not purge audit rows until a signed external checkpoint/segmented-chain design is implemented and tested so the first retained record can be verified against a trusted pre-purge anchor.
- The initial v11 migration hashes existing rows as a baseline. It cannot prove that historical rows were not altered before migration.
- Provider-supplied verification labels are normalized before storage: unknown chain-status/source text is not retained, and non-official contract strings are not copied into payment or audit records.


## 7. External audit checkpoint target — design only

- A future checkpoint should contain only repository/database identity, schema version, highest audit record ID, highest audit hash, checkpoint time, and a format version. It must not contain customer identifiers, payment details, event details, or secrets.
- The checkpoint should be signed by a key held outside the application host (preferably a managed signing service or hardware-backed key). The signing key must never be stored in SQLite, GitHub source, application logs, or the same backup volume.
- Store signed checkpoints in a separate security account or immutable object store with independent credentials, versioning, and access alerts. Application credentials should be write-only for checkpoint creation and must not be able to rewrite or delete prior checkpoints.
- Verification should compare the current database chain head with the latest signed checkpoint and verify checkpoint signature/key version. A restore should verify both the checkpoint and all audit records after it.
- Checkpoint frequency, signing provider, checkpoint-specific retention, legal hold, and incident response still require separate approval before implementation. No provider, key, schedule, or upload integration is configured by this document.


## 8. Payment evidence access boundary

- The full payment-request listing includes TXIDs, sender/receiver wallet addresses, customer identifiers, and rejection details. It is now restricted to the owner role; admin and support roles cannot retrieve this full evidence listing through the backend API.
- This restriction does not change customer payment submission, automated chain verification, owner review, or the owner-only confirmation/rejection controls. The owner console continues to call the listing as the owner.
- If support staff later need limited payment visibility, introduce a separate allowlisted projection containing only the minimum fields required for support; do not relax access to the full payment record.


## 9. Customer directory and subscription-list access boundary

- Bulk user listing and search are limited to owner/admin roles. Support cannot enumerate or search customer Telegram IDs, usernames, or profile names through these backend functions.
- Subscription listings are also limited to owner/admin because they combine customer identity with package and entitlement dates/status. The query uses an explicit field projection rather than `SELECT *`, so future schema columns are not exposed by default.
- This is a bulk-read boundary only; customer self-service subscription lookup remains a separate non-admin path, and owner-only account blocking/payment controls are unchanged.
- No support-specific customer lookup projection is currently exposed. If support later needs case-level access, add a narrowly scoped lookup requiring a specific customer/request reference and return only the minimum fields needed for that task.

## 10. Backup directory-entry handling hardening

- Backup retention and listing sort entries using `lstat` metadata rather than following symlinks with `stat`. Dangling symlinks and stale entries therefore cannot make a listing/retention sort follow an external target or fail before validation.
- Every listed backup is still validated as a regular non-symlink SQLite file; invalid entries return a fixed generic error and do not expose raw filesystem or SQLite diagnostics.
- A regression test covers a dangling symlink inside the backup directory.
- This is local filesystem hardening only. It does not provide encryption, off-host copies, protection against a compromised host administrator, or proof of FadeHost filesystem semantics.
- Invalid backup-list entries expose only the backup basename and a fixed validation message, not the absolute filesystem path or raw SQLite error. Valid backup paths remain available to the trusted local operator function for restore selection.


## 11. FadeHost-managed off-node backup option — assessment only

FadeHost's current App Hosting documentation describes an optional daily backup of the app's `/data` directory for an additional monthly fee, stored off-node and retained for seven days. The documentation says restore stops the app, restores the data, and starts it again if it was running.

- This may provide a short-window off-node recovery copy if the account plan supports it and the owner explicitly enables it.
- The published documentation reviewed here does not establish customer-controlled encryption keys, independent key custody, immutable retention, longer retention, or a separate customer security account. Do not treat the feature as satisfying those requirements without written provider confirmation.
- A seven-day window is not a complete long-term retention policy.
- Restore is a process-affecting operation. Do not use it against the live GOLD AI ELITE app while a trade is open or without a verified HOLD/NO-START procedure and a reviewed recovery plan.
- No FadeHost backup setting was enabled, no backup was requested, and no restore was performed as part of this review.

Reference: https://fadehost.com/docs/app-hosting/


## 8. Implemented development-only retention controls (2026-12-15)

- `retention_manager.py` creates `retention_holds` and `retention_runs` on demand. Active holds can be global or scoped to a trade, trade notification, payment request, user, or audit-log record. Only an active owner can create or release a hold; hold reasons are fixed reason codes rather than free text.
- `plan_retention(db_path=..., now=...)` is read-only with respect to business data. It reports eligible internal record IDs and counts only; it does not expose message bodies, customer identifiers, TXIDs, or payment contents.
- `apply_test_retention(...)` requires the literal test environment and confirmation phrase, rejects `/data` production paths and FadeHost environment, and is not scheduled or imported by the live bot.
- Implemented test-only actions: blank the rendered `trade_notifications.message_text` for sent rows older than 45 days while retaining delivery/idempotency metadata; delete closed or maintenance-cancelled trades older than 365 days only when no notification row still references them, deleting their dependent trade events/publications transactionally.
- Active trades, unresolved Outbox states, held records, and trades with remaining Outbox metadata are retained. Test coverage includes dry-run non-mutation, age boundaries, active/uncertain protection, owner-only holds, legal hold behavior, and test-only apply.
- GitHub Actions validated the new tests in the repository's Python 3.10, 3.11, and 3.12 matrix. This validates isolated fixtures, not FadeHost data or production database behavior.

### Still blocked / not implemented

- `admin_logs`: no purge until signed external checkpoints or a segmented-chain anchor are implemented and verified; deleting the oldest rows currently breaks full-chain verification.
- Payment requests, TXID/payment evidence, customer profiles, subscriptions, discounts/referrals, VIP membership/action rows, generic notifications, performance reports/deliveries, and backup files: no automated deletion yet. Their foreign-key, statutory-retention, external Telegram revocation, and/or unresolved lifecycle rules need explicit mappings and tests.
- No automated schedule, no live database migration, no production invocation, no backup encryption/restore implementation, and no FadeHost integration.


## 7. Implementation update — 2026-12-15 (development branch only)

The following limited test-only controls have since been added; this section supersedes the earlier statements above only for the specific behaviors listed:

- `retention_manager.py` now migrates legal-hold scopes to cover subscription, discount code/redemption, referral code/referral/reward/redemption, VIP membership/action, generic notification, performance report/delivery, and backup records. Existing hold history is copied during the migration.
- Profile minimization clears only `users.username`, `first_name`, and `last_name` after six calendar months from the latest subscription end (or account creation if there is no subscription), and only when there is no active subscription, unresolved payment request, unresolved VIP membership/action, or user hold. It retains Telegram ID and all FK-linked financial/referral history; it is not full anonymization.
- Expired or exhausted discount codes are deactivated, not deleted. Redemption, referral and payment evidence is retained.
- Local VIP invite URLs are cleared only after the recorded Telegram expiry time and only for resolved membership states (`joined`/`removed`) or completed actions (`done`). No Telegram API request or membership removal is performed by this cleanup.
- Old no-TXID rejected/expired payment requests are listed for owner review after six calendar months only. No payment row is deleted. TXID and accounting evidence remains protected.
- `database_backup.py` no longer prunes older local backups. The current SQLite backups remain plaintext, so no backup expiry job is permitted.

All actions above are still invoked only through the explicit test-only apply function, which requires an existing regular database under the OS temporary directory and a test confirmation. No production scheduler, live-bot import, FadeHost deployment, or production data mutation exists. The full encrypted off-host backup/key-custody/restore lifecycle and signed audit-chain checkpoint design remain blocked and are not represented as complete.


## 12. Current authoritative implementation status — 2026-12-15

The earlier descriptive tables in sections 1–5 are background architecture and must be read together with policy v1.2, the current table/column map, and the explicit gates below. Where older wording says a retention duration is undecided or cites policy v1.1, policy v1.2 is authoritative; this does not mean the deletion action is implemented or safe to run.

- Implemented only in isolated test databases: dry-run planning; legal-hold create/release with active-owner check; 45-day sent Outbox text cleanup; 12-month eligible closed/cancelled trade cleanup with dependent rows; resolved VIP invite URL local-field cleanup; expired/exhausted discount-code deactivation; limited profile-field minimization. Current profile minimization fails closed on active holds attached to the user and linked subscription, payment request, VIP membership/action, discount redemption/code, referral code/referral, referral reward, or reward redemption records. Referral reward checks cover both the referrer and referred party.
- Verified: code/test head fcbd07d35422ae54bc920313f7b345817fad5fdb passed 334 unit tests on Python 3.10, 3.11, and 3.12 in GitHub Actions run 49432659599. A later documentation-only commit records this status; it does not change executable behavior.
- Not implemented: production scheduler/invocation; customer-request erasure workflow; deletion of subscription/referral/discount/payment evidence; audit-log purge; encrypted off-host backup; independent key custody; signed external audit checkpoints; backup deletion propagation; restore drill.
- Do not delete: TXID/payment/accounting evidence before the applicable statutory period; active/open trades; pending, uncertain, in-flight, retryable, or unresolved delivery/payment/VIP actions; records under legal hold; audit rows before a trusted external checkpoint/segmented-chain design exists.
- Backups: database_backup.py creates local plaintext SQLite backups with restrictive local permissions and integrity checks, but it deliberately does not prune them. This is not encryption or disaster recovery. The owner deferred FadeHost daily backups; no provider backup setting has been enabled.
- Release gate: no production scheduler, migration, deletion, or backup pruning until encrypted off-host backup, independent key custody, restore drill, signed audit anchor, support/dispute hold workflow, complete mapping, and explicit owner approval are in place.

## 8. Encrypted backup implementation (development branch)

- `encrypted_backup.py` adds optional AES-256-GCM authenticated encryption around the existing SQLite backup validation and restore helpers.
- The key is supplied through `GOLD_AI_BACKUP_ENCRYPTION_KEY` as URL-safe base64 encoding of exactly 32 random bytes. The module does not auto-generate, persist, print, or rotate the key. Generate a key in a trusted operator environment and store it in a dedicated secret manager; never commit it or place it in backup storage.
- The encrypted envelope contains a format marker, a fresh 96-bit nonce, and AES-GCM ciphertext plus authentication tag. Wrong keys and tampering fail closed before SQLite restore.
- Restore requires the same key and continues to use the existing SQLite integrity/schema/foreign-key checks. Existing restore targets are not overwritten unless the caller explicitly opts in; creating a backup also refuses to replace an existing encrypted backup.
- Plaintext staging is created only in a private temporary directory with restrictive permissions and is removed on normal completion. Filesystem deletion is not guaranteed secure erasure on SSD, copy-on-write, or managed storage; use encrypted persistent volumes and host-level controls as an additional layer.
- The first implementation has a 256 MiB database size limit because the authenticated-encryption operation currently buffers the database in memory. Increase only after a streaming design and memory/load tests.
- This module is not connected to bot startup, a scheduler, retention pruning, or any production path. Existing plaintext backup helpers remain unchanged for compatibility. Do not enable production use until the external key custody, off-host destination, upload verification, key recovery/rotation procedure, and isolated restore drill are implemented and approved.


## 9. Provider-neutral storage boundary (development only)

- `backup_storage.py` defines a provider-neutral contract for storing, retrieving, listing, and deleting already-encrypted backup objects. It contains no network client, cloud SDK, account credentials, or bot startup integration.
- `LocalDirectoryBackupStore` is a local-only contract-test adapter. It accepts only the current encrypted-backup envelope marker, validates regular non-symlink files, calculates a SHA-256 ciphertext checksum, uses restrictive local permissions, and publishes copies atomically without overwriting existing objects.
- The local adapter is not off-host storage, disaster recovery, immutable storage, or a production destination. A future provider adapter must implement the same contract and separately demonstrate private access, TLS, least privilege, create-only/version-safe writes, retention controls, independent credentials, and recovery from a separate operator identity.
- Tests cover ciphertext-only transfer, checksum preservation, restore after download, plaintext/wrong-format rejection, path traversal and symlink rejection, no-overwrite behavior, and deletion/listing.
- No storage adapter is called by the bot, scheduler, or encrypted-backup creation path. No files are uploaded and no provider account is configured.

## 10. Independent key custody runbook

- `docs/security/BACKUP_KEY_CUSTODY_RUNBOOK.md` records the operator procedure for independent key custody, recovery, incident handling, and the prerequisites for key rotation.
- Envelope v2 now embeds a non-secret key ID authenticated as AES-GCM additional data, and restore accepts a caller-supplied keyring mapping key IDs to base64 keys. Legacy v1 backups remain restorable with the existing single-key environment variable. This provides the code path for controlled multi-key recovery, but no vault integration, keyring secret injection, automatic rotation, or key retirement process is active; old keys must be retained until every dependent backup expires or is re-encrypted.
- Before production use, a versioned envelope with a non-secret key ID, a controlled old/new keyring, and restore tests for every retained key are required. The key itself must remain in an independent secret vault/offline vault and never in source, SQLite, logs, backup storage, or this repository.
- All provider selection, external upload, key configuration, scheduling, pruning, and production use remain explicitly deferred. No cost-bearing service was enabled by this development change.
