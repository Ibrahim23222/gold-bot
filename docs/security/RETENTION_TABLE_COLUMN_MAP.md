# Retention table/column map — GOLD AI ELITE

**Status:** reviewed development-branch mapping; not a production deletion plan.  
**Reviewed ref:** `codex/gold-ai-elite-integration`  
**Rule:** no customer/payment/VIP/audit/backup purge is enabled by this document. All dates below are anchored to the approved policy v1.2 (2026-12-14); unresolved or ambiguous timestamps block deletion.

## 1. Relationship and dependency map

| Table | Sensitive / lifecycle columns | Retention trigger and approved period | Hold / dependency | Safe action now |
|---|---|---|---|---|
| `users` | `telegram_id`, `username`, `first_name`, `last_name`, `created_at`, `updated_at`, `is_blocked` | While any subscription is active; then minimize/anonymize unnecessary profile fields within 6 months after the latest relevant subscription expiry | Referenced by payment requests, subscriptions, discount redemptions, referral codes, referrals (both parties), rewards, VIP membership/actions, notifications; user hold exists | No row deletion. Test-only minimization clears username/first_name/last_name after 6 calendar months from last subscription expiry (or account creation if never subscribed), only with no active subscription, unresolved payment, unresolved VIP action, or any active hold on the user or linked subscription, payment request, VIP membership/action, discount redemption/code, referral code/referral, referral reward, or referral reward redemption. Telegram ID and all financial/referral references remain; this is profile minimization, not full anonymization |
| `payment_requests` | `txid`, sender/receiver addresses, receiver snapshot, amounts, chain metadata, rejection reason, notes, status, submitted/verified/confirmed timestamps | TXID/payment/accounting evidence: at least 6 years where Saudi tax-record duties apply, or longer applicable period. No-TXID rejected/expired requests: 6 months after a reliably recorded final resolution | FK to users; referenced by subscriptions, discount redemptions and referral reward redemptions; payment-request hold exists | Preserve TXID evidence. Pending, needs-review, verified-waiting-owner and ambiguous requests never purge. Schema v12 adds `resolved_at_utc`, populated when requests become confirmed, rejected, or expired. Six-month no-TXID candidates are now listed in dry-run only; no payment row is deleted |
| `subscriptions` | `telegram_id`, `payment_request_id`, package, start/end, status, creation actor/time | Active for lifetime of access; after expiry, unnecessary personal data may be minimized within 6 months. VIP action logs separately 12 months after subscription expiry | FK to users and payment_requests; referenced by vip_memberships and vip_membership_actions | No deletion until VIP links/actions are reconciled and all payment/audit references are preserved. Keep subscription accounting linkage |
| `admins` | Telegram ID, role, added_by, active flag, timestamps | Deactivate access promptly when authorization ends; historical retention period needs a specific approved mapping | Referenced by payment confirmation, discount creator, subscription creator, settings updater; admin_logs actor is intentionally not FK-bound | Deactivate, do not delete automatically; preserve accountable historical identity where required |
| `admin_logs` | actor ID, action, target type/ID, details, timestamps, previous/audit hash | 12 months policy | Hash chain depends on full ordered history; admin_log hold exists; no external signed checkpoint/segmented chain | Retain all rows until external signed checkpoints or segmented-chain anchoring is implemented and tested |
| `notifications` | Telegram ID, message, error, status, created/sent times | Generic notification purpose/writer not confirmed; no safe trigger | Optional customer ID; no active writer identified in reviewed modules | Preserve; identify writers and classify each type before retention code |
| `trades` | Signal key, levels, status, close outcome/reason, open/close times | Closed/cancelled-maintenance: 12 months from closure/cancellation; open: never while open | Referenced by trade_events, trade_publications, trade_notifications; trade hold exists | Existing test-only path handles eligible trade rows only after dependent outbox metadata is removed and no hold exists |
| `trade_events` | Event key/type, details JSON, event timestamps | Same lifecycle as parent trade; no independent purge | FK to trades | Delete only transactionally with an eligible parent trade after all dependent records are resolved |
| `trade_publications` | Channel, Telegram message ID, publication flag, created time | Same lifecycle as parent trade | FK to trades | Delete only with eligible parent trade |
| `trade_notifications` | Idempotency key, rendered message, Telegram ID, retry/lease/error fields, sent time | Sent text: 45 days; resolved metadata/idempotency: 12 months from completion. Unresolved states: retain until owner resolves | FK to trades; trade_notification and trade holds exist | Test-only code erases sent text and later deletes sent metadata after dependency checks; pending/sending/retryable/uncertain/dead are not auto-purged |
| `performance_reports` | Aggregate metrics, Telegram message ID, period and send time | No distinct approved duration | Referenced by performance_report_deliveries | Preserve until report retention and delivery reconciliation are approved |
| `performance_report_deliveries` | Delivery state, claim token, attempts, errors, Telegram ID, timestamps | No distinct approved duration; uncertain/in-flight must remain until resolved | FK to performance_reports | Preserve; never purge pending/sending/retryable/uncertain records |
| `discount_codes` | Redeemable code, percentage, use counters, dates, creator | 12 months after use or expiry | Referenced by payment_requests and discount_redemptions | Test-only retention deactivates expired or exhausted codes; never deletes codes or redemption/payment history. `discount_code` hold blocks deactivation |
| `discount_redemptions` | User ID, payment request, discount and redemption time | 12 months after use under policy, subject to financial evidence duties | FK to discount_codes, users, payment_requests | Preserve until payment evidence and FK-safe archive design are approved |
| `referral_codes` | Referrer ID, code, active flag, creation time | 12 months after use/expiry under policy; expiry lifecycle is not currently explicit | FK to users; code may be needed to enforce referral integrity | Deactivate first; no deletion until referral and reward history is reconciled |
| `referrals` | Referrer/referred IDs, status, created/rewarded times | 12 months after use/expiry under policy | FK to both user rows; referenced by referral_rewards | Preserve referral relationship and reward audit trail; no cascade deletion |
| `referral_rewards` | Beneficiary ID, reward code, percentage, redeemed/created time | 12 months after use/expiry under policy | FK to referrals/users; referenced by payment_requests and reward redemptions | Preserve until payment and redemption evidence can be retained independently |
| `referral_reward_redemptions` | Beneficiary, payment request, reward and redemption time | 12 months after use subject to financial evidence period | FK to referral_rewards, users, payment_requests | Preserve financial link; no deletion |
| `vip_memberships` | Telegram ID, subscription, invite URL, status, joined/removed times, error | Membership logs: 12 months after subscription expiry. Invite URL: revoke immediately on use/cancel/expiry and clear local copy after confirmed revocation | FK to users/subscriptions; invite URL is bearer-like | Test-only cleanup clears local invite URLs only after the stored Telegram expiry timestamp and only for joined/removed memberships; no Telegram API call or membership deletion. `vip_membership` hold blocks cleanup |
| `vip_membership_actions` | action key/type/status, invite URL, lease/claim/error, completion time | 12 months after subscription expiry for resolved action history; unresolved states retained | FK to users/subscriptions; invite URL is bearer-like | Test-only cleanup clears expired local invite URLs only for `done` actions; unresolved statuses remain untouched. `vip_membership_action` hold blocks cleanup; no action-row deletion |
| `app_settings` | Key/value, updater/time | Current settings required for operation; historical settings lifecycle not defined | FK to admins | Preserve current values; never store secrets or private keys; no automated purge |
| `retention_holds` | Scope, reason code, creator/releaser and timestamps | Retain while active and preserve a durable record of released holds | Expanded scopes include global, trade, trade_notification, payment_request, user, subscription, discount_code, discount_redemption, referral_code, referral, referral_reward, referral_reward_redemption, vip_membership, vip_membership_action, notification, performance_report, performance_report_delivery, admin_log, and backup. Existing legacy hold rows are migrated without loss. Never purge active holds |
| `retention_runs` | Mode, timestamps, aggregate summary | Operational audit history; no duration approved | No FK; summary must remain aggregate and non-identifying | Preserve until a retention period is approved; do not include identifiers or deleted content |

## 2. Critical FK paths

- `users` is a parent for payment, subscription, discount, referral, reward, VIP and generic notification records. A direct user DELETE is unsafe.
- `payment_requests` is a parent of subscriptions and redemption records, and it points to discount/reward records. Preserve TXID/accounting evidence independently of profile minimization.
- `subscriptions` is a parent of VIP membership/action rows. Do not remove subscription history before external Telegram access is reconciled.
- `referrals` is a parent of rewards; rewards are linked to payment requests and redemptions. Keep the reward ledger intact.
- `trades` is a parent of events/publications/outbox rows. The current test-only cleanup respects this ordering.
- `performance_reports` is a parent of delivery rows. Do not purge a report with unresolved delivery.

## 3. Required schema / implementation work before broader cleanup

1. Schema v12 now adds `payment_requests.resolved_at_utc`; confirmed, rejected, and expired transitions populate it transactionally. Do not infer closure time from `submitted_at`. The retention dry-run lists no-TXID rejected/expired requests after six calendar months for owner review only; it does not delete them.
2. Referral codes/rewards have no explicit expiry timestamp and reward discounts do not expire by business rule; keep them and all redemption history. Discount codes are now deactivated when expired/exhausted in test-only apply, but never deleted. Preserve payment evidence for the full statutory period.
3. Legal-hold scopes have been extended to subscription, discount, referral, VIP membership/action, generic notification, report/delivery and backup objects. These scopes are available for holds; most corresponding data remains preserved.
4. Test-only profile minimization now clears username/first_name/last_name after the six-month gate, with active subscription, unresolved payment, unresolved VIP action and user-hold checks. Telegram ID remains; full anonymization is not achieved. A support/dispute case store and statutory review remain external gates.
5. Implement Telegram invite revocation/member removal as a separately confirmed external operation; local DB cleanup must wait for its confirmed outcome.
6. Implement audit-chain signed checkpoints before any admin-log purge.
7. Implement encrypted off-host backups, separate key custody, verified restore drill, and deletion propagation before any backup expiry job.

## 4. Backup deletion safety correction

The current backup helper previously pruned older plaintext backup files according to a `keep` count. This was inconsistent with the approved policy gate requiring encrypted, restorable backups before lifecycle cleanup. The development branch now disables backup pruning; the legacy `keep` argument is accepted for compatibility but does not delete files. This is a code change only on the development branch and is not deployed.


## 6. Additional test-only controls added 2026-12-15

- Legal-hold scopes now cover subscription, discount code/redemption, referral code/referral/reward/redemption, VIP membership/action, generic notification, performance report/delivery, and backup records. The scope-table migration preserves legacy active and released hold rows.
- Customer profile minimization clears only `username`, `first_name`, and `last_name` after six calendar months from the latest subscription end (or account creation if no subscription exists), and only if no active subscription, unresolved payment, unresolved VIP state, or user hold exists. The Telegram ID is retained to preserve FK/accounting/referral integrity. This is not full anonymization.
- Expired or exhausted discount codes are deactivated, not deleted. All code, redemption, referral and payment history is preserved.
- Local VIP invite URLs are cleared only after their recorded expiry and only for resolved `joined`/`removed` membership records or `done` actions. No Telegram API calls or membership deletion occur in retention cleanup; unresolved actions and legal holds remain.
- The six-month no-TXID payment queue is review-only. TXID/payment evidence remains outside automatic deletion.
- The backup helper does not prune backups. Current backups remain plaintext; encrypted off-host backup, key custody and restore drill remain unimplemented.
- These controls remain gated to an existing regular test DB under the OS temporary directory. No scheduler, production invocation, or live database access is added.

## 7. Execution boundary

- The retention manager remains test-only, is not imported by the live bot, and has no scheduler.
- No production database, FadeHost, Telegram customer account, or real backup was changed by this mapping.
- A green test run proves only isolated test behavior; it does not authorize production deletion.


## 8. Linked legal-hold enforcement update — 2026-12-15

- Profile-minimization dry-run and test-apply now fail closed if an active hold exists on the user or any linked subscription, payment request, VIP membership/action, discount redemption/code, referral code/referral, referral reward, or referral reward redemption.
- Referral reward checks cover both the referrer and referred customer through the referral relationship, not only the reward beneficiary.
- Added regression tests for subscription, VIP action, and referral-code holds. The current code/test head `fcbd07d35422ae54bc920313f7b345817fad5fdb` passed **334 unit tests on Python 3.10, 3.11, and 3.12** (GitHub Actions run 49432659599).
- This remains test-only. No customer profile was changed in a real database; no scheduler or production invocation exists.
